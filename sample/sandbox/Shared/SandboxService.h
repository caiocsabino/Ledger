#ifndef SANDBOX_SERVICE_H
#define SANDBOX_SERVICE_H

#include "SandboxSync.h"
#include "ledger/MiniHttp.h"
#include <atomic>
#include <functional>
#include <map>
#include <memory>
#include <mutex>

namespace sandbox
{
    // HTTP front end for ServerSession objects.
    //   POST /session            -> {"session","modelId","state"}      creates a player at state 0
    //   POST /sync               -> applies a SyncBatch, replies with verdicts
    //   GET  /session/<id>       -> {"nextSeq","state","stateHash",...}
    //   GET  /stats              -> totals
    class SandboxService
    {
    public:
        typedef std::function<uint64_t()> Clock;
        typedef std::function<void(const std::string&)> Logger;

        SandboxService(const Policy& policy, Clock clock, Logger logger, size_t maxSessions = 10000);

        HttpResponse Handle(const HttpRequest& request);

        // In-process access (tests).
        std::shared_ptr<ServerSession> Find(const std::string& id) const;
        uint64_t TotalMatched() const { return m_matched; }
        uint64_t TotalMismatched() const { return m_mismatched; }
        uint64_t TotalRejected() const { return m_rejected; }

    private:
        HttpResponse createSession(const HttpRequest&);
        HttpResponse sync(const HttpRequest&);
        HttpResponse getSession(const std::string& id);
        HttpResponse stats();
        void log(const std::string& s) { if (m_logger) m_logger(s); }

        Policy m_policy;
        Clock m_clock;
        Logger m_logger;
        size_t m_maxSessions;

        mutable std::mutex m_mutex;
        std::map<std::string, std::shared_ptr<ServerSession>> m_sessions;
        uint32_t m_nextModelID;
        std::atomic<uint64_t> m_matched, m_mismatched, m_rejected;
    };
}

#endif
