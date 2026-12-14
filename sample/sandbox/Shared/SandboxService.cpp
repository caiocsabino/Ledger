#include "SandboxService.h"
#include <random>

namespace sandbox
{
    static HttpResponse jsonError(int status, const std::string& msg)
    {
        HttpResponse r; r.status = status; r.body = ledger::Dump(ledger::Json::object({ { "error", ledger::Str(msg) } }));
        return r;
    }

    SandboxService::SandboxService(const Policy& policy, Clock clock, Logger logger, size_t maxSessions)
        : m_policy(policy), m_clock(clock), m_logger(logger), m_maxSessions(maxSessions), m_nextModelID(1), m_matched(0), m_mismatched(0), m_rejected(0)
    {
    }

    std::shared_ptr<ServerSession> SandboxService::Find(const std::string& id) const
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        auto it = m_sessions.find(id);
        return it == m_sessions.end() ? nullptr : it->second;
    }

    HttpResponse SandboxService::Handle(const HttpRequest& req)
    {
        if (req.method == "POST" && req.path == "/session") return createSession(req);
        if (req.method == "POST" && req.path == "/sync") return sync(req);
        if (req.method == "GET" && req.path.compare(0, 9, "/session/") == 0) return getSession(req.path.substr(9));
        if (req.method == "GET" && req.path == "/stats") return stats();
        return jsonError(404, "unknown route");
    }

    HttpResponse SandboxService::createSession(const HttpRequest& req)
    {
        // Optional {"seed": N} (used by tests for reproducibility); otherwise the server picks the seed.
        uint64_t seed = 0;
        bool haveSeed = false;
        if (!req.body.empty())
        {
            ledger::Json doc; std::string err;
            if (!ledger::ParseJsonSafe(req.body, doc, err)) return jsonError(400, err);
            haveSeed = ledger::ReadUint64(doc, "seed", seed);
        }
        if (!haveSeed) { std::random_device rd; seed = (static_cast<uint64_t>(rd()) << 32) | rd(); }

        std::shared_ptr<ServerSession> session;
        {
            std::lock_guard<std::mutex> lock(m_mutex);
            if (m_sessions.size() >= m_maxSessions) return jsonError(503, "too many sessions");
            uint32_t modelID = m_nextModelID++;
            std::string id = "s" + std::to_string(modelID);
            session = std::make_shared<ServerSession>(id, modelID, seed, m_clock(), m_policy);
            m_sessions[id] = session;
        }

        std::string state = session->StateJson();
        const std::string body = ledger::Dump(ledger::Json::object({
            { "session", ledger::Str(session->GetID()) },
            { "modelId", ledger::Uint(session->GetModelID()) },
            { "state", ledger::Str(state) },
        }));

        log("[" + session->GetID() + "] created, state 0 hash " + HashHex(Fnv1a64(state)));
        HttpResponse r; r.body = body;
        return r;
    }

    HttpResponse SandboxService::sync(const HttpRequest& req)
    {
        SyncBatch batch; std::string err;
        if (!DecodeBatch(req.body, batch, err)) { m_rejected++; log("[?] rejected malformed request: " + err); return jsonError(400, err); }

        std::shared_ptr<ServerSession> session = Find(batch.session);
        if (!session) { m_rejected++; return jsonError(404, "unknown session"); }

        ApplyResult res = session->ApplyBatch(batch, m_clock());

        ledger::Json::Array verdicts;
        for (const Verdict& v : res.verdicts)
        {
            verdicts.push_back(ledger::Json::object({
                { "endSeq", ledger::Int(v.endSeq) },
                { "match", ledger::Bool(v.match) },
                { "serverHash", ledger::Str(v.serverHash) },
                { "clientHash", ledger::Str(v.clientHash) },
                { "detail", ledger::Str(v.detail) },
            }));
        }
        const std::string body = ledger::Dump(ledger::Json::object({
            { "accepted", ledger::Bool(res.accepted) },
            { "error", ledger::Str(res.error) },
            { "nextSeq", ledger::Int(res.nextSeq) },
            { "executed", ledger::Uint(res.executed) },
            { "duplicates", ledger::Uint(res.duplicates) },
            { "queued", ledger::Uint(res.queued) },
            { "verdicts", ledger::Json::array(std::move(verdicts)) },
        }));

        std::string head = "[" + session->GetID() + "] batch seq " + std::to_string(batch.firstSeq) + ".." +
                           std::to_string(batch.firstSeq + static_cast<int64_t>(batch.commands.size()) - 1);
        if (!res.accepted) { m_rejected++; log(head + " REJECTED: " + res.error); }
        else
        {
            log(head + " accepted (executed " + std::to_string(res.executed) + ", queued " + std::to_string(res.queued) +
                ", dup " + std::to_string(res.duplicates) + ", nextSeq " + std::to_string(res.nextSeq) + ")");
            for (const Verdict& v : res.verdicts)
            {
                if (v.match) { m_matched++; log("[" + session->GetID() + "]   state after seq " + std::to_string(v.endSeq) + ": MATCH (hash " + v.serverHash + ")"); }
                else { m_mismatched++; log("[" + session->GetID() + "]   state after seq " + std::to_string(v.endSeq) + ": MISMATCH server " + v.serverHash + " vs client " + v.clientHash + " -- " + v.detail); }
            }
        }

        HttpResponse r; r.status = res.accepted ? 200 : 422; r.body = body;
        return r;
    }

    HttpResponse SandboxService::getSession(const std::string& id)
    {
        std::shared_ptr<ServerSession> session = Find(id);
        if (!session) return jsonError(404, "unknown session");

        std::string state = session->StateJson();
        SessionStats st = session->Stats();
        HttpResponse r;
        r.body = ledger::Dump(ledger::Json::object({
            { "nextSeq", ledger::Int(session->NextSeq()) },
            { "stateHash", ledger::Str(HashHex(Fnv1a64(state))) },
            { "state", ledger::Str(state) },
            { "notificationHash", ledger::Str(HashHex(st.notificationHash)) },
            { "notificationCount", ledger::Uint(st.notificationCount) },
            { "faulted", ledger::Bool(st.faulted) },
        }));
        return r;
    }

    HttpResponse SandboxService::stats()
    {
        size_t sessions;
        { std::lock_guard<std::mutex> lock(m_mutex); sessions = m_sessions.size(); }
        HttpResponse r;
        r.body = ledger::Dump(ledger::Json::object({
            { "sessions", ledger::Uint(sessions) },
            { "checkpointsMatched", ledger::Uint(m_matched) },
            { "checkpointsMismatched", ledger::Uint(m_mismatched) },
            { "batchesRejected", ledger::Uint(m_rejected) },
        }));
        return r;
    }
}
