#ifndef SANDBOX_SYNC_H
#define SANDBOX_SYNC_H

#include "ledger/LedgerManager.h"
#include "ledger/LedgerCommand.h"
#include "SandboxModel.h"
#include "SandboxNotifications.h"
#include <deque>
#include <map>
#include <mutex>
#include <string>
#include <vector>

namespace sandbox
{
    uint64_t Fnv1a64(const std::string& data);
    std::string HashHex(uint64_t hash);
    std::string SerializeModel(const SandboxModel& model);

    // A batch of commands the client executed locally, plus the state it reached after them.
    // Commands carry sequence numbers (the model's executed-command counter at execution time),
    // so the server can apply them in order no matter how batches are delivered.
    struct SyncBatch
    {
        std::string session;
        int64_t firstSeq = 0;
        std::vector<std::string> commands; // each element: serialized command JSON
        std::string clientState;           // serialized model after the last command
        std::string clientStateHash;       // hex fnv1a64(clientState)
    };

    std::string EncodeBatch(const SyncBatch& batch);
    bool DecodeBatch(const std::string& body, SyncBatch& out, std::string& error);

    struct Policy
    {
        size_t   maxBatchCommands = 1000;
        size_t   maxPendingCommands = 20000;   // out-of-order commands held back
        size_t   maxStateBytes = 1 << 20;
        uint64_t maxFutureSkewSeconds = 300;   // command timestamps may not be ahead of server clock by more
        bool     allowCheatCommands = false;
    };

    struct Verdict
    {
        int64_t endSeq = 0;
        bool match = false;
        std::string serverHash, clientHash, detail;
    };

    struct ApplyResult
    {
        bool accepted = false;
        std::string error;
        int64_t nextSeq = 0;
        size_t executed = 0, duplicates = 0, queued = 0;
        std::vector<Verdict> verdicts;
    };

    struct SessionStats
    {
        uint64_t batchesAccepted = 0, batchesRejected = 0;
        uint64_t commandsExecuted = 0, commandsFailedInModel = 0, duplicatesIgnored = 0;
        uint64_t checkpointsMatched = 0, checkpointsMismatched = 0;
        uint64_t notificationCount = 0, notificationHash = 0;
        bool faulted = false;
    };

    // Server-side authoritative copy of one player's model. Thread-safe.
    class ServerSession
    {
    public:
        ServerSession(const std::string& sessionID, uint32_t modelID, uint64_t seed, uint64_t now, const Policy& policy);

        const std::string& GetID() const { return m_id; }
        uint32_t GetModelID() const { return m_modelID; }

        std::string StateJson() const;
        int64_t NextSeq() const;
        SessionStats Stats() const;

        ApplyResult ApplyBatch(const SyncBatch& batch, uint64_t serverNow);

    private:
        struct Checkpoint { std::string state; std::string hash; };

        const std::string m_id;
        const uint32_t m_modelID;
        const Policy m_policy;

        mutable std::mutex m_mutex;
        LedgerManager m_manager;
        std::shared_ptr<SandboxModel> m_model;
        SandboxNotificationRecorder m_recorder;

        std::map<int64_t, std::pair<std::shared_ptr<LedgerCommand>, uint64_t>> m_pending; // seq -> (cmd, rawHash)
        std::map<int64_t, uint64_t> m_executedRawHash;  // seq -> hash of the raw command JSON that was executed
        std::map<int64_t, Checkpoint> m_checkpoints;    // endSeq -> state the client claims it reached
        SessionStats m_stats;
    };

    // Client-side wrapper: executes commands through the ledger manager and records every
    // command that consumed a sequence number, so the stored log can be replayed on the server.
    class ClientLedger
    {
    public:
        ClientLedger();

        bool InitFromServerState(const std::string& sessionID, const std::string& stateJson, std::string& error);

        // Visuals get this: const only.
        std::shared_ptr<const SandboxModel> View() const { return m_model; }

        // Returns the command result. Timestamps are clamped so they never go backwards.
        bool Issue(std::shared_ptr<LedgerCommand> command, uint64_t timestamp);

        // Stores the commands executed since the last seal as one batch (with the resulting state).
        bool Seal();
        std::deque<SyncBatch>& Sealed() { return m_sealed; }

        const std::string& SessionID() const { return m_session; }
        uint32_t ModelID() const { return m_model ? m_model->GetModelID() : 0; }
        std::string CurrentStateJson() const { return SerializeModel(*m_model); }

        // For tests only: simulates a hacked client that mutates memory directly.
        std::shared_ptr<SandboxModel> TEST_MutableModel() { return m_model; }

    private:
        std::string m_session;
        LedgerManager m_manager;
        std::shared_ptr<SandboxModel> m_model;
        std::vector<std::string> m_outbox;
        int64_t m_outboxFirstSeq = 0;
        std::deque<SyncBatch> m_sealed;
    };
}

#endif
