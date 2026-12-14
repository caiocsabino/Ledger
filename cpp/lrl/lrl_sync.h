#pragma once
// Generic server session / server / client ledger over a generated Game (same protocol as the Python and Java ports).
#include <map>
#include <mutex>
#include <functional>
#include "lrl_runtime.h"
#include "ledger/LedgerManager.h"
#include "ledger/LedgerCommand.h"
#include "ledger/LedgerNotification.h"
#include "ledger/LedgerJson.h"   // ParseJsonSafe
#include "ledger/MiniHttp.h"     // HttpRequest/HttpResponse + client

namespace lrl {

inline std::string fnv(const std::string& s) {
    uint64_t h = 0xcbf29ce484222325ULL;
    for (unsigned char c : s) { h ^= c; h *= 0x100000001b3ULL; }
    char b[17]; snprintf(b, sizeof b, "%016llx", (unsigned long long)h);
    return b;
}

struct Policy {
    bool allowCheats = false;
    uint64_t maxTimestamp = 10000000000000ULL;
    size_t maxBatch = 1000, maxPending = 256, maxBody = 1 << 20;
};

struct SyncResult { int64_t seq; std::string status; };

template <class G>
class ServerSession {
public:
    ServerSession(uint32_t id, uint64_t now, const Policy& p) : m_policy(p) {
        m_model = G::createModel(id, now);
        m_mgr.InitializeWithModel(m_model);
        m_mgr.SetMaxAcceptedTimestamp(p.maxTimestamp);
    }
    int64_t seq() const { return (int64_t)m_model->GetTotalCommandsExecuted(); }
    std::string stateJson() const { return G::serialize(*m_model); }
    std::string hash() const { return fnv(stateJson()); }
    std::mutex& mutex() { return m_mutex; }

    std::string sync(const Json& body) {
        const Json* cmdsValue = body.find("commands");
        if (!cmdsValue || !cmdsValue->isArray() || cmdsValue->asArray().size() > m_policy.maxBatch)
            throw std::invalid_argument("commands must be an array of at most " + std::to_string(m_policy.maxBatch));
        std::vector<SyncResult> results;
        std::lock_guard<std::mutex> lock(m_mutex);
        for (const Json& cmd : cmdsValue->asArray()) {
            if (!cmd.isObject()) { results.push_back({-1, "invalid:command must be an object"}); continue; }
            std::string err;
            std::shared_ptr<LedgerCommand> c = G::createCommand(cmd, err);
            if (!c) { results.push_back({-1, "invalid:" + err}); continue; }
            CommandIface* ci = dynamic_cast<CommandIface*>(c.get());
            if (G::isCheat(ci->commandId()) && !m_policy.allowCheats) { results.push_back({ci->wireSequence(), "rejected:cheat command"}); continue; }
            if (ci->wireSequence() < 0) { results.push_back({ci->wireSequence(), "invalid:missing sequence"}); continue; }
            std::vector<SyncResult> drained;
            std::string st = submit(c, drained);
            results.push_back({ci->wireSequence(), st});
            results.insert(results.end(), drained.begin(), drained.end());
        }
        int64_t s = seq(); std::string h = hash();
        int64_t clientSeq = 0; std::string clientHash;
        bool inSync = ledger::ReadInt64(body, "clientSeq", clientSeq) && clientSeq == s
                   && ledger::ReadString(body, "clientHash", clientHash) && h == clientHash;
        std::string out = "{\"ok\":true,\"seq\":" + std::to_string(s) + ",\"hash\":\"" + h + "\",\"inSync\":" + (inSync ? "true" : "false") + ",\"results\":[";
        for (size_t i = 0; i < results.size(); i++) {
            if (i) out += ',';
            out += "{\"seq\":" + std::to_string(results[i].seq) + ",\"status\":";
            jsonStr(out, results[i].status); out += '}';
        }
        return out + "]}";
    }

private:
    static std::string key(const std::shared_ptr<LedgerCommand>& c) { return dynamic_cast<CommandIface*>(c.get())->serialize(); }

    std::string issue(const std::shared_ptr<LedgerCommand>& c) {
        CommandIface* ci = dynamic_cast<CommandIface*>(c.get());
        LedgerManager::IssueResult r = m_mgr.IssueCommandEx(c, ci->wireTimestamp(), ci->wireSequence());
        if (LedgerManager::ConsumesSequenceNumber(r)) {
            m_history.push_back(key(c));
            return r == LedgerManager::IssueResult::Executed ? "executed" : "failed";
        }
        static const char* reasons[] = {"", "", "no model", "model mismatch", "timestamp regression", "timestamp too large", "sequence mismatch"};
        return std::string("rejected:") + reasons[(int)r];
    }

    std::string submit(const std::shared_ptr<LedgerCommand>& c, std::vector<SyncResult>& drained) {
        CommandIface* ci = dynamic_cast<CommandIface*>(c.get());
        int64_t sq = ci->wireSequence(), cur = seq();
        if (sq < cur) return m_history[(size_t)sq] == key(c) ? "duplicate" : "conflict";
        if (sq > cur) {
            auto it = m_pending.find(sq);
            if (it != m_pending.end()) return key(it->second) == key(c) ? "duplicate" : "conflict";
            if (m_pending.size() >= m_policy.maxPending) return "rejected:pending buffer full";
            m_pending[sq] = c;
            return "buffered";
        }
        std::string st = issue(c);
        bool ran = st == "executed" || st == "failed";
        while (ran) {
            auto it = m_pending.find(seq());
            if (it == m_pending.end()) break;
            std::shared_ptr<LedgerCommand> n = it->second; m_pending.erase(it);
            drained.push_back({dynamic_cast<CommandIface*>(n.get())->wireSequence(), issue(n)});
        }
        return st;
    }

    Policy m_policy;
    std::shared_ptr<LedgerModel> m_model;
    LedgerManager m_mgr;
    std::vector<std::string> m_history;
    std::map<int64_t, std::shared_ptr<LedgerCommand>> m_pending;
    std::mutex m_mutex;
};

template <class G>
class Server {
public:
    explicit Server(const Policy& p) : m_policy(p) {}
    const Policy& policy() const { return m_policy; }

    HttpResponse handle(const HttpRequest& rq) {
        std::string route = rq.path, query;
        size_t q = route.find('?');
        if (q != std::string::npos) { query = route.substr(q + 1); route = route.substr(0, q); }
        try {
            if (route == "/health" && rq.method == "GET") return {200, "{\"ok\":true}"};
            if (rq.method == "POST" && rq.body.size() > m_policy.maxBody) return err(413, "body too large");
            if (route == "/new" && rq.method == "POST") {
                Json d; std::string e;
                if (!ledger::ParseJsonSafe(rq.body, d, e)) return err(400, "bad request");
                int64_t mid = 0, ts = 0;
                if (!ledger::ReadInt64(d, "modelId", mid) || !ledger::ReadInt64(d, "timestamp", ts)) return err(400, "bad modelId/timestamp");
                if (mid < 0 || mid > 4294967295LL || ts < 0 || (uint64_t)ts > m_policy.maxTimestamp) return err(400, "bad modelId/timestamp");
                std::lock_guard<std::mutex> l(m_mutex);
                if (m_sessions.count(mid)) return err(409, "model exists");
                auto s = std::make_shared<ServerSession<G>>((uint32_t)mid, (uint64_t)ts, m_policy);
                m_sessions[mid] = s;
                return {200, stateBody(*s)};
            }
            if (route == "/state" && rq.method == "GET") {
                std::shared_ptr<ServerSession<G>> s;
                size_t pos = 0;
                while (pos <= query.size()) {
                    size_t amp = query.find('&', pos); if (amp == std::string::npos) amp = query.size();
                    std::string part = query.substr(pos, amp - pos);
                    if (part.compare(0, 6, "model=") == 0) {
                        std::string v = part.substr(6);
                        if (!v.empty() && v.size() <= 18 && v.find_first_not_of("0123456789") == std::string::npos) s = find(std::stoll(v));
                    }
                    pos = amp + 1;
                }
                if (!s) return err(404, "no such model");
                std::lock_guard<std::mutex> l(s->mutex());
                return {200, stateBody(*s)};
            }
            if (route == "/sync" && rq.method == "POST") {
                Json d; std::string e;
                if (!ledger::ParseJsonSafe(rq.body, d, e)) return err(400, "bad request");
                std::shared_ptr<ServerSession<G>> s;
                int64_t mid = 0;
                if (ledger::ReadInt64(d, "modelId", mid)) s = find(mid);
                if (!s) return err(404, "no such model");
                try { return {200, s->sync(d)}; } catch (const std::invalid_argument& ex) { return err(400, ex.what()); }
            }
            return err(404, "unknown route");
        } catch (const std::exception& ex) {
            return err(500, std::string("internal error: ") + ex.what());
        }
    }

private:
    std::shared_ptr<ServerSession<G>> find(int64_t id) {
        std::lock_guard<std::mutex> l(m_mutex);
        auto it = m_sessions.find(id);
        return it == m_sessions.end() ? nullptr : it->second;
    }
    static HttpResponse err(int code, const std::string& m) { std::string b = "{\"ok\":false,\"error\":"; jsonStr(b, m); return {code, b + "}"}; }
    static std::string stateBody(ServerSession<G>& s) {
        return "{\"ok\":true,\"seq\":" + std::to_string(s.seq()) + ",\"hash\":\"" + s.hash() + "\",\"state\":" + s.stateJson() + "}";
    }
    Policy m_policy;
    std::mutex m_mutex;
    std::map<int64_t, std::shared_ptr<ServerSession<G>>> m_sessions;
};

// ---------------------------------------------------------------- client
template <class G>
class ClientLedger {
public:
    typedef std::function<HttpResponse(const std::string&, const std::string&, const std::string&)> Transport;

    ClientLedger(Transport t, uint32_t modelId) : m_transport(t), m_modelId(modelId) {}

    void addListener(LedgerNotificationListener* l) { m_listeners.push_back(l); if (m_model) m_model->AddListener(l); }
    std::shared_ptr<const typename G::Model> view() const { return std::static_pointer_cast<const typename G::Model>(m_mgr.GetModel()); }
    int resyncs() const { return m_resyncs; }
    const std::vector<std::string>& lastResults() const { return m_lastResults; }
    Transport& transport() { return m_transport; }
    std::string stateHash() const { return fnv(G::serialize(*m_model)); }

    void connect(uint64_t now) {
        HttpResponse r = m_transport("POST", "/new", "{\"modelId\":" + std::to_string(m_modelId) + ",\"timestamp\":" + std::to_string(now) + "}");
        if (r.status == 409) r = m_transport("GET", "/state?model=" + std::to_string(m_modelId), "");
        if (r.status != 200) throw std::runtime_error("connect failed: " + r.body);
        load(r.body);
    }

    LedgerManager::IssueResult issue(std::shared_ptr<LedgerCommand> c, uint64_t ts) {
        LedgerManager::IssueResult r = m_mgr.IssueCommandEx(c, ts, -1);
        if (LedgerManager::ConsumesSequenceNumber(r)) m_unsent.push_back(c);
        return r;
    }

    // shuffleSeed != 0 => shuffle the batch with that seed
    bool sync(uint64_t shuffleSeed, bool dup, bool tamper) {
        std::vector<std::shared_ptr<LedgerCommand>> cmds = m_unsent;
        if (shuffleSeed) {
            uint64_t s = shuffleSeed;
            for (size_t i = cmds.size(); i > 1; i--) { s = s * 6364136223846793005ULL + 1442695040888963407ULL; std::swap(cmds[i - 1], cmds[(size_t)((s >> 33) % i)]); }
        }
        if (dup && !cmds.empty()) cmds.push_back(cmds[0]);
        std::string b = "{\"modelId\":" + std::to_string(m_modelId) + ",\"commands\":[";
        for (size_t i = 0; i < cmds.size(); i++) { if (i) b += ','; b += dynamic_cast<CommandIface*>(cmds[i].get())->serialize(); }
        b += "],\"clientSeq\":" + std::to_string(m_model->GetTotalCommandsExecuted()) + ",\"clientHash\":\"" + (tamper ? std::string("deadbeefdeadbeef") : stateHash()) + "\"}";
        HttpResponse r = m_transport("POST", "/sync", b);
        if (r.status != 200) throw std::runtime_error("sync failed: " + r.body);
        Json d; std::string e;
        if (!ledger::ParseJsonSafe(r.body, d, e)) throw std::runtime_error("bad sync reply");
        m_lastResults.clear();
        const Json* res = d.find("results");
        bool inSync = false;
        if (!res || !res->isArray() || !ledger::ReadBool(d, "inSync", inSync)) throw std::runtime_error("bad sync reply");
        for (const Json& x : res->asArray()) {
            int64_t sq = 0; std::string status;
            if (!ledger::ReadInt64(x, "seq", sq) || !ledger::ReadString(x, "status", status)) throw std::runtime_error("bad sync reply");
            m_lastResults.push_back(std::to_string(sq) + ":" + status);
        }
        if (inSync) { m_unsent.clear(); return true; }
        resync();
        return false;
    }

    void resync() {
        HttpResponse r = m_transport("GET", "/state?model=" + std::to_string(m_modelId), "");
        if (r.status != 200) throw std::runtime_error("resync failed");
        load(r.body);
        m_resyncs++;
    }

private:
    void load(const std::string& text) {
        Json d; std::string e;
        if (!ledger::ParseJsonSafe(text, d, e) || !d.find("state")) throw std::runtime_error("bad state reply");
        m_model = G::loadModel(*d.find("state"));
        m_mgr = LedgerManager();
        m_mgr.InitializeWithModel(m_model);
        m_unsent.clear();
        for (auto* l : m_listeners) m_model->AddListener(l);
    }

    Transport m_transport;
    uint32_t m_modelId;
    LedgerManager m_mgr;
    std::shared_ptr<LedgerModel> m_model;
    std::vector<std::shared_ptr<LedgerCommand>> m_unsent;
    std::vector<LedgerNotificationListener*> m_listeners;
    std::vector<std::string> m_lastResults;
    int m_resyncs = 0;
};

} // namespace lrl
