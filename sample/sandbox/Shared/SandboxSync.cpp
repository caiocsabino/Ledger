#include "SandboxSync.h"
#include "SandboxCommands.h"
#include <algorithm>

namespace sandbox
{
    uint64_t Fnv1a64(const std::string& data)
    {
        uint64_t h = 1469598103934665603ULL;
        for (unsigned char c : data) { h ^= c; h *= 1099511628211ULL; }
        return h;
    }

    std::string HashHex(uint64_t hash)
    {
        static const char* digits = "0123456789abcdef";
        std::string s(16, '0');
        for (int i = 15; i >= 0; --i) { s[i] = digits[hash & 0xF]; hash >>= 4; }
        return s;
    }

    std::string SerializeModel(const SandboxModel& model)
    {
        return model.ToJson();
    }

    std::string EncodeBatch(const SyncBatch& b)
    {
        ledger::Json::Array commands;
        for (const std::string& c : b.commands) commands.push_back(ledger::Str(c));
        return ledger::Dump(ledger::Json::object({
            { "session", ledger::Str(b.session) },
            { "firstSeq", ledger::Int(b.firstSeq) },
            { "commands", ledger::Json::array(std::move(commands)) },
            { "state", ledger::Str(b.clientState) },
            { "stateHash", ledger::Str(b.clientStateHash) },
        }));
    }

    bool DecodeBatch(const std::string& body, SyncBatch& out, std::string& error)
    {
        ledger::Json doc;
        if (!ledger::ParseJsonSafe(body, doc, error)) return false;

        if (!ledger::ReadString(doc, "session", out.session, 64) || !ledger::ReadInt64(doc, "firstSeq", out.firstSeq) ||
            !ledger::ReadString(doc, "state", out.clientState) || !ledger::ReadString(doc, "stateHash", out.clientStateHash, 32))
        {
            error = "missing or mistyped batch fields";
            return false;
        }
        const ledger::Json* arr = doc.find("commands");
        if (!arr || !arr->isArray()) { error = "commands is not an array"; return false; }

        out.commands.clear();
        for (const ledger::Json& c : arr->asArray())
        {
            if (!c.isString()) { error = "command entry is not a string"; return false; }
            out.commands.push_back(c.asString());
        }
        return true;
    }

    // ------------------------------------------------------------------ ServerSession

    ServerSession::ServerSession(const std::string& sessionID, uint32_t modelID, uint64_t seed, uint64_t now, const Policy& policy)
        : m_id(sessionID), m_modelID(modelID), m_policy(policy)
    {
        m_model = std::make_shared<SandboxModel>();
        m_model->SetModelID(modelID);
        m_model->InitialSetup(seed, now);
        m_manager.InitializeWithModel(m_model);
        m_model->AddListener(&m_recorder);
    }

    std::string ServerSession::StateJson() const
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        return SerializeModel(*m_model);
    }

    int64_t ServerSession::NextSeq() const
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        return static_cast<int64_t>(m_model->GetTotalCommandsExecuted());
    }

    SessionStats ServerSession::Stats() const
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        SessionStats s = m_stats;
        s.notificationCount = m_recorder.GetCount();
        s.notificationHash = m_recorder.GetHash();
        return s;
    }

    ApplyResult ServerSession::ApplyBatch(const SyncBatch& batch, uint64_t serverNow)
    {
        ApplyResult result;
        auto reject = [&](const std::string& why) -> ApplyResult
        {
            std::lock_guard<std::mutex> lock(m_mutex);
            m_stats.batchesRejected++;
            result.accepted = false;
            result.error = why;
            result.nextSeq = static_cast<int64_t>(m_model->GetTotalCommandsExecuted());
            return result;
        };

        // ---- 1. stateless validation + parsing (no lock needed) ----
        if (batch.session != m_id) return reject("wrong session");
        if (batch.commands.empty()) return reject("empty batch");
        if (batch.commands.size() > m_policy.maxBatchCommands) return reject("batch too large");
        if (batch.firstSeq < 0) return reject("negative sequence number");
        if (batch.clientState.size() > m_policy.maxStateBytes) return reject("state too large");
        if (HashHex(Fnv1a64(batch.clientState)) != batch.clientStateHash) return reject("client state hash does not match client state");

        struct Parsed { std::shared_ptr<LedgerCommand> cmd; uint64_t rawHash; int64_t seq; };
        std::vector<Parsed> parsed;
        parsed.reserve(batch.commands.size());

        uint64_t previousTs = 0;
        for (size_t i = 0; i < batch.commands.size(); ++i)
        {
            std::string err;
            std::shared_ptr<LedgerCommand> cmd = CreateCommandFromJson(batch.commands[i], err);
            if (!cmd) return reject("command " + std::to_string(i) + ": " + err);

            if (cmd->GetModelID() != m_modelID) return reject("command " + std::to_string(i) + ": wrong model id");
            if (!m_policy.allowCheatCommands && IsCheatCommand(cmd->GetCommandID())) return reject("command " + std::to_string(i) + ": cheat commands are not allowed");
            if (cmd->GetSequenceNumber() != batch.firstSeq + static_cast<int64_t>(i)) return reject("command " + std::to_string(i) + ": sequence number is not contiguous");
            if (cmd->GetTimestamp() < previousTs) return reject("command " + std::to_string(i) + ": timestamp goes backwards");
            if (cmd->GetTimestamp() > serverNow + m_policy.maxFutureSkewSeconds) return reject("command " + std::to_string(i) + ": timestamp is in the future");
            previousTs = cmd->GetTimestamp();

            parsed.push_back({ cmd, Fnv1a64(batch.commands[i]), cmd->GetSequenceNumber() });
        }

        // ---- 2. everything touching the model happens under the session lock ----
        std::lock_guard<std::mutex> lock(m_mutex);
        auto nextSeq = [&]() { return static_cast<int64_t>(m_model->GetTotalCommandsExecuted()); };

        if (m_stats.faulted) { m_stats.batchesRejected++; result.error = "session is faulted"; result.nextSeq = nextSeq(); return result; }

        auto rejectLocked = [&](const std::string& why) -> ApplyResult
        {
            m_stats.batchesRejected++;
            result.accepted = false;
            result.error = why;
            result.nextSeq = nextSeq();
            return result;
        };

        const int64_t endSeq = batch.firstSeq + static_cast<int64_t>(batch.commands.size()) - 1;

        // Conflict check first so a rejected batch leaves no trace (atomic).
        size_t newPending = 0;
        for (const Parsed& p : parsed)
        {
            if (p.seq < nextSeq())
            {
                auto it = m_executedRawHash.find(p.seq);
                if (it != m_executedRawHash.end() && it->second != p.rawHash) return rejectLocked("conflicting replay of sequence " + std::to_string(p.seq));
            }
            else
            {
                auto it = m_pending.find(p.seq);
                if (it != m_pending.end()) { if (it->second.second != p.rawHash) return rejectLocked("conflicting command for pending sequence " + std::to_string(p.seq)); }
                else newPending++;
            }
        }
        if (m_pending.size() + newPending > m_policy.maxPendingCommands) return rejectLocked("too many out-of-order commands pending");

        if (endSeq >= nextSeq())
        {
            auto it = m_checkpoints.find(endSeq);
            if (it != m_checkpoints.end() && it->second.hash != batch.clientStateHash) return rejectLocked("conflicting state claimed for sequence " + std::to_string(endSeq));
        }

        // Commit.
        for (const Parsed& p : parsed)
        {
            if (p.seq < nextSeq() || m_pending.count(p.seq)) { result.duplicates++; m_stats.duplicatesIgnored++; }
            else { m_pending[p.seq] = std::make_pair(p.cmd, p.rawHash); result.queued++; }
        }
        if (endSeq >= nextSeq()) m_checkpoints[endSeq] = Checkpoint{ batch.clientState, batch.clientStateHash };

        // Drain everything that is now contiguous.
        while (!m_pending.empty() && m_pending.begin()->first == nextSeq())
        {
            auto entry = m_pending.begin();
            std::shared_ptr<LedgerCommand> cmd = entry->second.first;
            const int64_t seq = entry->first;
            const uint64_t raw = entry->second.second;
            m_pending.erase(entry);

            // The manager enforces model id, timestamp bounds and the expected sequence number
            // itself. A Rejected* outcome consumes no sequence number, so the stream can never
            // continue: the session is faulted instead of silently desyncing.
            m_manager.SetMaxAcceptedTimestamp(serverNow + m_policy.maxFutureSkewSeconds);
            LedgerManager::IssueResult outcome = m_manager.IssueCommandEx(cmd, cmd->GetTimestamp(), seq);
            if (!LedgerManager::ConsumesSequenceNumber(outcome))
            {
                m_stats.faulted = true;
                m_pending.clear();
                m_stats.batchesRejected++;
                result.accepted = false;
                result.error = "command refused by ledger at sequence " + std::to_string(seq) + " (code " + std::to_string(static_cast<int>(outcome)) + ")";
                result.nextSeq = nextSeq();
                return result;
            }
            bool ok = (outcome == LedgerManager::IssueResult::Executed);

            m_executedRawHash[seq] = raw;
            m_stats.commandsExecuted++;
            if (!ok) m_stats.commandsFailedInModel++;
            result.executed++;

            auto cp = m_checkpoints.find(seq);
            if (cp != m_checkpoints.end())
            {
                std::string serverState = SerializeModel(*m_model);
                Verdict v;
                v.endSeq = seq;
                v.serverHash = HashHex(Fnv1a64(serverState));
                v.clientHash = cp->second.hash;
                v.match = (serverState == cp->second.state);
                if (!v.match)
                {
                    size_t i = 0;
                    while (i < serverState.size() && i < cp->second.state.size() && serverState[i] == cp->second.state[i]) ++i;
                    v.detail = "first difference at byte " + std::to_string(i) + ": server=..." + serverState.substr(i > 20 ? i - 20 : 0, 60) +
                               "... client=..." + cp->second.state.substr(i > 20 ? i - 20 : 0, 60) + "...";
                    m_stats.checkpointsMismatched++;
                }
                else m_stats.checkpointsMatched++;
                result.verdicts.push_back(v);
                m_checkpoints.erase(cp);
            }
        }

        m_stats.batchesAccepted++;
        result.accepted = true;
        result.nextSeq = nextSeq();
        return result;
    }

    // ------------------------------------------------------------------ ClientLedger

    ClientLedger::ClientLedger() {}

    bool ClientLedger::InitFromServerState(const std::string& sessionID, const std::string& stateJson, std::string& error)
    {
        auto model = std::make_shared<SandboxModel>();
        std::string detail;
        if (!ledger::LoadStrict(stateJson, *model, &detail)) { error = "state invalid: " + detail; return false; }

        m_session = sessionID;
        m_model = model;
        m_manager.InitializeWithModel(m_model);
        m_outbox.clear();
        m_sealed.clear();
        return true;
    }

    bool ClientLedger::Issue(std::shared_ptr<LedgerCommand> command, uint64_t timestamp)
    {
        timestamp = std::max(timestamp, m_model->GetTimestamp());

        LedgerManager::IssueResult outcome = m_manager.IssueCommandEx(command, timestamp);
        bool ok = (outcome == LedgerManager::IssueResult::Executed);

        // A command that failed inside the model still consumed a sequence number, so it
        // must be stored and sent too, otherwise the server's counter would diverge. Rejected
        // commands never reached the model and must not be logged.
        if (LedgerManager::ConsumesSequenceNumber(outcome))
        {
            if (m_outbox.empty()) m_outboxFirstSeq = command->GetSequenceNumber();
            m_outbox.push_back(command->ToJson());
        }
        return ok;
    }

    bool ClientLedger::Seal()
    {
        if (m_outbox.empty()) return false;
        SyncBatch b;
        b.session = m_session;
        b.firstSeq = m_outboxFirstSeq;
        b.commands = std::move(m_outbox);
        m_outbox.clear();
        b.clientState = SerializeModel(*m_model);
        b.clientStateHash = HashHex(Fnv1a64(b.clientState));
        m_sealed.push_back(std::move(b));
        return true;
    }
}
