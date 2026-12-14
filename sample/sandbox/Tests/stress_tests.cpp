// Stress / exploit tests for the ledger + sandbox sync layer.
#include "SandboxSim.h"
#include "SandboxService.h"
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <sys/wait.h>
#include <sys/socket.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <thread>

using namespace sandbox;

static int g_checks = 0, g_failed = 0;
#define CHECK(cond) do { g_checks++; if (!(cond)) { g_failed++; std::printf("    CHECK FAILED %s:%d: %s\n", __FILE__, __LINE__, #cond); } } while (0)
static void section(const char* name) { std::printf("\n== %s\n", name); }

static const uint64_t kNow = 1000000000ULL;

static Policy bigPolicy()
{
    Policy p; p.maxFutureSkewSeconds = 1ULL << 40; p.maxPendingCommands = 1000000; p.maxBatchCommands = 100000; return p;
}

struct Scenario
{
    uint64_t serverSeed = 0;
    std::string state0, finalState;
    std::vector<SyncBatch> batches;
    uint64_t notifHash = 0, notifCount = 0;
};

static Scenario makeScenario(uint32_t seed, int batches, int batchSize, uint32_t maxStep = 2400)
{
    Scenario sc;
    sc.serverSeed = 0xABCDEF00ULL + seed;
    ServerSession tmp("s1", 1, sc.serverSeed, kNow, bigPolicy());
    sc.state0 = tmp.StateJson();

    ClientLedger c;
    std::string err;
    CHECK(c.InitFromServerState("s1", sc.state0, err));
    SandboxNotificationRecorder rec;
    c.View()->AddListener(&rec);
    PlayerSim sim(seed, c.View()->GetTimestamp(), maxStep);
    for (int b = 0; b < batches; ++b) sim.RunBatch(c, batchSize);
    sc.batches.assign(c.Sealed().begin(), c.Sealed().end());
    sc.finalState = c.CurrentStateJson();
    sc.notifHash = rec.GetHash();
    sc.notifCount = rec.GetCount();
    return sc;
}

static std::shared_ptr<ServerSession> freshServer(const Scenario& sc, const Policy& p = bigPolicy())
{
    return std::make_shared<ServerSession>("s1", 1, sc.serverSeed, kNow, p);
}

static void expectConverged(const Scenario& sc, ServerSession& s, size_t expectedCheckpoints)
{
    SessionStats st = s.Stats();
    CHECK(s.StateJson() == sc.finalState);
    CHECK(st.checkpointsMismatched == 0);
    CHECK(st.checkpointsMatched == expectedCheckpoints);
    CHECK(st.notificationHash == sc.notifHash);
    CHECK(st.notificationCount == sc.notifCount);
    CHECK(!st.faulted);
}

static void testOrdered()
{
    section("ordered delivery, 10 commands per batch (the basic scenario)");
    for (uint32_t seed = 1; seed <= 20; ++seed)
    {
        Scenario sc = makeScenario(seed, 30, 10);
        auto s = freshServer(sc);
        for (auto& b : sc.batches) { ApplyResult r = s->ApplyBatch(b, kNow); CHECK(r.accepted); CHECK(r.verdicts.size() == 1 && r.verdicts[0].match); }
        expectConverged(sc, *s, sc.batches.size());
    }
}

static void testReordering()
{
    section("random order + duplicates (400 permutations)");
    Scenario sc = makeScenario(77, 40, 10);
    for (uint32_t k = 0; k < 400; ++k)
    {
        std::mt19937 rng(k);
        std::vector<SyncBatch> order = sc.batches;
        if (k == 0) std::reverse(order.begin(), order.end());
        else std::shuffle(order.begin(), order.end(), rng);
        // sprinkle duplicates
        size_t extra = k % 17;
        for (size_t i = 0; i < extra; ++i) order.insert(order.begin() + rng() % (order.size() + 1), sc.batches[rng() % sc.batches.size()]);

        auto s = freshServer(sc);
        for (auto& b : order) CHECK(s->ApplyBatch(b, kNow).accepted);
        expectConverged(sc, *s, sc.batches.size());
        CHECK(s->NextSeq() == 400);
    }
}

static void testReplayAndConflicts()
{
    section("replay idempotence and conflicting replays");
    Scenario sc = makeScenario(5, 10, 10);
    auto s = freshServer(sc);
    for (auto& b : sc.batches) s->ApplyBatch(b, kNow);
    std::string before = s->StateJson();
    for (int round = 0; round < 3; ++round)
        for (auto& b : sc.batches) { ApplyResult r = s->ApplyBatch(b, kNow); CHECK(r.accepted); CHECK(r.executed == 0); CHECK(r.duplicates == b.commands.size()); }
    CHECK(s->StateJson() == before);

    // Same sequence numbers, different content: must be refused.
    SyncBatch forged = sc.batches[3];
    std::string& c = forged.commands[2];
    size_t p = c.find("\"m_timestamp\":");
    CHECK(p != std::string::npos);
    c.insert(p + 14, "1"); // changes the timestamp digits
    ApplyResult r = s->ApplyBatch(forged, kNow);
    CHECK(!r.accepted);
    CHECK(s->StateJson() == before);

    // Two different claimed states for the same pending end sequence.
    auto s2 = freshServer(sc);
    SyncBatch late = sc.batches[5];
    CHECK(s2->ApplyBatch(late, kNow).accepted);
    SyncBatch lie = late;
    lie.clientState += " ";
    lie.clientStateHash = HashHex(Fnv1a64(lie.clientState));
    CHECK(!s2->ApplyBatch(lie, kNow).accepted);
}

static void testTamper()
{
    section("tampering is detected");
    int detected = 0, attempts = 0;
    for (uint32_t seed = 100; seed < 130; ++seed)
    {
        // (a) hacked client edits its own memory, then reports honest-looking commands.
        Scenario sc;
        sc.serverSeed = seed;
        ServerSession tmp("s1", 1, sc.serverSeed, kNow, bigPolicy());
        ClientLedger c; std::string err;
        c.InitFromServerState("s1", tmp.StateJson(), err);
        PlayerSim sim(seed, c.View()->GetTimestamp());
        for (int i = 0; i < 10; ++i) sim.Step(c);
        c.TEST_MutableModel()->CheatSetCoins(c.View()->GetCoins() + 12345);
        c.Seal();
        ServerSession s("s1", 1, sc.serverSeed, kNow, bigPolicy());
        ApplyResult r = s.ApplyBatch(c.Sealed().front(), kNow);
        attempts++;
        CHECK(r.accepted && r.verdicts.size() == 1);
        if (r.accepted && !r.verdicts.empty() && !r.verdicts[0].match) detected++;
        CHECK(s.StateJson() != c.CurrentStateJson()); // server stays authoritative
    }
    CHECK(detected == attempts);

    // (b) command edited after execution (bigger bet) while the honest state is reported.
    int detectedB = 0, tried = 0;
    for (uint32_t seed = 200; seed < 230; ++seed)
    {
        Scenario sc = makeScenario(seed, 1, 12);
        SyncBatch b = sc.batches[0];
        bool edited = false;
        for (auto& cmd : b.commands)
        {
            size_t p = cmd.find("\"m_bet\":");
            if (p != std::string::npos) { cmd.replace(p, 8, "\"m_bet\":1"); edited = true; break; } // bet -> 1xx, changes the outcome
        }
        if (!edited) continue;
        tried++;
        auto s = freshServer(sc);
        ApplyResult r = s->ApplyBatch(b, kNow);
        if (r.accepted && !r.verdicts.empty() && !r.verdicts[0].match) detectedB++;
    }
    std::printf("    edited-command batches flagged: %d/%d\n", detectedB, tried);
    CHECK(tried > 10 && detectedB >= tried - 2); // a rare edit can legitimately leave the same state (failed command)

    // (c) hash that does not match the state it ships with.
    Scenario sc = makeScenario(3, 1, 5);
    SyncBatch bad = sc.batches[0]; bad.clientStateHash = "0000000000000000";
    CHECK(!freshServer(sc)->ApplyBatch(bad, kNow).accepted);
}

static SyncBatch withCommandEdit(const Scenario& sc, size_t cmdIndex, const std::string& from, const std::string& to)
{
    SyncBatch b = sc.batches[0];
    std::string& c = b.commands[cmdIndex];
    size_t p = c.find(from);
    if (p != std::string::npos) c.replace(p, from.size(), to);
    return b;
}

static void testPolicyExploits()
{
    section("protocol / policy exploits are rejected and leave state untouched");
    Scenario sc = makeScenario(9, 1, 6, 3);
    Policy strict; // real policy: 300 s skew, no cheats
    auto fresh = [&]() { return freshServer(sc, strict); };
    std::string s0 = fresh()->StateJson();

    auto expectReject = [&](const char* name, const SyncBatch& b, uint64_t now = kNow)
    {
        auto s = fresh();
        ApplyResult r = s->ApplyBatch(b, now);
        std::printf("    %-34s -> %s\n", name, r.accepted ? "ACCEPTED (bad!)" : r.error.c_str());
        CHECK(!r.accepted);
        CHECK(s->StateJson() == s0);
        CHECK(s->NextSeq() == 0);
    };
    {   // sanity: untouched batch is fine with the strict policy
        auto s = fresh(); CHECK(s->ApplyBatch(sc.batches[0], kNow + 100).accepted);
    }

    { // cheat command created on a client
        ClientLedger c; std::string err; c.InitFromServerState("s1", s0, err);
        c.Issue(std::make_shared<SandboxCheatSetCoinsCommand>(1, 999999999), kNow);
        CHECK(c.View()->GetCoins() == 999999999);  // the client can do this locally...
        c.Seal();
        expectReject("cheat command", c.Sealed()[0]); // ...but the server will not replay it
    }
    expectReject("wrong model id", withCommandEdit(sc, 1, "\"m_modelID\":1", "\"m_modelID\":2"));
    expectReject("unknown command id", withCommandEdit(sc, 0, "Sandbox", "Hacked"));
    expectReject("negative sequence", [&]{ SyncBatch b = sc.batches[0]; b.firstSeq = -1; return b; }());
    expectReject("sequence gap inside batch", [&]{ SyncBatch b = sc.batches[0]; b.commands.erase(b.commands.begin() + 2); return b; }());
    expectReject("timestamp goes backwards", [&]{
        SyncBatch b = sc.batches[0];
        std::string& c = b.commands[3];
        const size_t at = c.find("\"m_timestamp\":") + 14, end = c.find(',', at);
        c.replace(at, end - at, "0");
        return b; }());
    expectReject("timestamp far in the future", withCommandEdit(sc, 0, "\"m_timestamp\":", "\"m_timestamp\":9"));
    expectReject("empty batch", [&]{ SyncBatch b = sc.batches[0]; b.commands.clear(); return b; }());
    expectReject("wrong session", [&]{ SyncBatch b = sc.batches[0]; b.session = "s2"; return b; }());
    expectReject("garbage command", [&]{ SyncBatch b = sc.batches[0]; b.commands[0] = "{\"m_commandID\":5}"; return b; }());
    expectReject("string for number", withCommandEdit(sc, 0, "\"m_modelID\":1", "\"m_modelID\":\"1\""));
    expectReject("huge batch", [&]{ SyncBatch b = sc.batches[0]; Policy p; for (int i = 0; i < 2000; ++i) b.commands.push_back(b.commands[0]); return b; }());

    { // pending flood is bounded
        Policy p; p.maxFutureSkewSeconds = 1ULL << 40; p.maxPendingCommands = 100;
        auto s = freshServer(sc, p);
        int accepted = 0;
        for (int i = 1; i <= 50; ++i)
        {
            SyncBatch b = sc.batches[0]; b.firstSeq = 1000 * i;
            for (size_t k = 0; k < b.commands.size(); ++k) // renumber
            {
                std::string& c = b.commands[k];
                size_t pos = c.find("\"m_sequenceNumber\":");
                size_t end = c.find_first_of(",}", pos);
                c.replace(pos, end - pos, "\"m_sequenceNumber\":" + std::to_string(b.firstSeq + (int64_t)k));
            }
            if (s->ApplyBatch(b, kNow).accepted) accepted++;
        }
        std::printf("    pending flood: %d/50 far-future batches accepted (cap 100 commands)\n", accepted);
        CHECK(accepted <= 100 / 6 + 1);
        CHECK(s->NextSeq() == 0);
    }

    { // time travel: a client may not claim the 1h reward early by lying about the clock
        ClientLedger c; std::string err; c.InitFromServerState("s1", s0, err);
        int64_t coins = c.View()->GetCoins();
        c.Issue(std::make_shared<SandboxCollectRewardCommand>(1), kNow + 299);
        c.Seal();
        auto s = fresh();
        CHECK(s->ApplyBatch(c.Sealed()[0], kNow).accepted);
        CHECK(c.View()->GetCoins() == coins);
        CHECK(s->Stats().commandsFailedInModel == 1);
    }
}

static void testConcurrentSameSession()
{
    section("race: many threads deliver batches of ONE session concurrently");
    Scenario sc = makeScenario(31, 60, 10);
    for (int rep = 0; rep < 40; ++rep)
    {
        auto s = freshServer(sc);
        std::atomic<bool> go(false);
        const int T = 8;
        std::vector<std::thread> ts;
        std::vector<SyncBatch> order = sc.batches;
        std::mt19937 rng(rep);
        std::shuffle(order.begin(), order.end(), rng);
        std::atomic<int> rejected(0);
        for (int t = 0; t < T; ++t)
            ts.emplace_back([&, t]()
            {
                while (!go) std::this_thread::yield();
                for (size_t i = t; i < order.size(); i += T)            // own slice
                    if (!s->ApplyBatch(order[i], kNow).accepted) rejected++;
                for (size_t i = (t * 7) % order.size(), n = 0; n < 15; ++n, i = (i + 3) % order.size()) // plus racing duplicates
                    if (!s->ApplyBatch(order[i], kNow).accepted) rejected++;
            });
        go = true;
        for (auto& th : ts) th.join();
        CHECK(rejected == 0);
        expectConverged(sc, *s, sc.batches.size());
    }
}

static void testManySessionsParallel()
{
    section("race: 16 independent sessions in parallel through the HTTP service");
    SandboxService service(bigPolicy(), []() { return kNow; }, nullptr);
    MiniHttpServer server([&](const HttpRequest& r) { return service.Handle(r); });
    std::string err;
    CHECK(server.Start(0, err));
    uint16_t port = server.Port();

    std::atomic<int> okSessions(0);
    std::vector<std::thread> ts;
    for (int t = 0; t < 16; ++t)
        ts.emplace_back([&, t]()
        {
            HttpClientResult cr = HttpRequestSync("127.0.0.1", port, "POST", "/session", "");
            ledger::Json d; std::string e, sid, state0;
            if (!cr.ok || !ledger::ParseJsonSafe(cr.body, d, e) || !ledger::ReadString(d, "session", sid, 64) || !ledger::ReadString(d, "state", state0)) return;
            ClientLedger c; c.InitFromServerState(sid, state0, e);
            PlayerSim sim(1000 + t, c.View()->GetTimestamp());
            for (int b = 0; b < 25; ++b) sim.RunBatch(c, 10);
            std::vector<SyncBatch> order(c.Sealed().begin(), c.Sealed().end());
            std::mt19937 rng(t);
            std::shuffle(order.begin(), order.end(), rng);

            // two threads of the same client racing on the same session
            std::thread twin([&]() { for (size_t i = 0; i < order.size(); i += 2) HttpRequestSync("127.0.0.1", port, "POST", "/sync", EncodeBatch(order[i])); });
            for (size_t i = 1; i < order.size(); i += 2) HttpRequestSync("127.0.0.1", port, "POST", "/sync", EncodeBatch(order[i]));
            twin.join();

            HttpClientResult fin = HttpRequestSync("127.0.0.1", port, "GET", "/session/" + sid, "");
            ledger::Json fd; std::string fs;
            if (fin.ok && ledger::ParseJsonSafe(fin.body, fd, e) && ledger::ReadString(fd, "state", fs) && fs == c.CurrentStateJson()) okSessions++;
        });
    for (auto& th : ts) th.join();
    CHECK(okSessions == 16);
    CHECK(service.TotalMismatched() == 0);
    CHECK(service.TotalMatched() == 16 * 25);
    std::printf("    %llu checkpoints matched, %llu mismatched\n", (unsigned long long)service.TotalMatched(), (unsigned long long)service.TotalMismatched());

    section("hostile HTTP input does not hurt the server");
    auto raw = [&](const std::string& bytes) -> std::string
    {
        int fd = ::socket(AF_INET, SOCK_STREAM, 0);
        sockaddr_in a{}; a.sin_family = AF_INET; a.sin_port = htons(port); inet_pton(AF_INET, "127.0.0.1", &a.sin_addr);
        if (::connect(fd, (sockaddr*)&a, sizeof(a)) != 0) { ::close(fd); return "connect failed"; }
        ::send(fd, bytes.data(), bytes.size(), 0);
        char buf[256]; ssize_t n = ::recv(fd, buf, sizeof(buf) - 1, 0);
        ::close(fd);
        return n > 0 ? std::string(buf, n).substr(0, 24) : "";
    };
    std::printf("    garbage request      -> %s\n", raw("garbage\r\n\r\n").c_str());
    std::printf("    huge content-length  -> %s\n", raw("POST /sync HTTP/1.1\r\nContent-Length: 99999999999\r\n\r\n").c_str());
    std::printf("    negative length      -> %s\n", raw("POST /sync HTTP/1.1\r\nContent-Length: -5\r\n\r\n").c_str());
    std::string bomb(200000, '['), big(5 << 20, 'a');
    CHECK(HttpRequestSync("127.0.0.1", port, "POST", "/sync", bomb).status == 400);
    CHECK(HttpRequestSync("127.0.0.1", port, "POST", "/sync", std::string("{\"a\":\"x\0y\"}", 11)).status == 400);
    CHECK(HttpRequestSync("127.0.0.1", port, "POST", "/sync", "{\"session\":\"s1\"}").status == 400);
    CHECK(HttpRequestSync("127.0.0.1", port, "POST", "/session", "[1,2").status == 400);
    CHECK(HttpRequestSync("127.0.0.1", port, "GET", "/nothing", "").status == 404);
    HttpClientResult huge = HttpRequestSync("127.0.0.1", port, "POST", "/sync", big);
    CHECK(huge.status == 413 || !huge.ok);
    CHECK(HttpRequestSync("127.0.0.1", port, "GET", "/stats", "").status == 200); // still alive
    server.Stop();
}

static void testOfflineThenBurst()
{
    section("offline play: 100 batches stored locally, flushed shuffled");
    Scenario sc = makeScenario(555, 100, 10, 3);
    auto s = freshServer(sc);
    std::vector<SyncBatch> order = sc.batches;
    std::mt19937 rng(1);
    std::shuffle(order.begin(), order.end(), rng);
    for (auto& b : order) CHECK(s->ApplyBatch(b, kNow + 1000).accepted);
    expectConverged(sc, *s, 100);
}

static void testMixedBatchSizes()
{
    section("batch sizes 1..50 delivered out of order");
    for (uint32_t seed = 1; seed <= 25; ++seed)
    {
        Scenario sc;
        sc.serverSeed = seed;
        ServerSession tmp("s1", 1, seed, kNow, bigPolicy());
        sc.state0 = tmp.StateJson();
        ClientLedger c; std::string err; c.InitFromServerState("s1", sc.state0, err);
        SandboxNotificationRecorder rec; c.View()->AddListener(&rec);
        PlayerSim sim(seed, c.View()->GetTimestamp());
        for (int b = 0; b < 40; ++b) sim.RunBatch(c, 1 + sim.pick(0, 49));
        sc.batches.assign(c.Sealed().begin(), c.Sealed().end());
        sc.finalState = c.CurrentStateJson(); sc.notifHash = rec.GetHash(); sc.notifCount = rec.GetCount();
        std::mt19937 rng(seed);
        std::shuffle(sc.batches.begin(), sc.batches.end(), rng);
        auto s = freshServer(sc);
        for (auto& b : sc.batches) CHECK(s->ApplyBatch(b, kNow).accepted);
        expectConverged(sc, *s, 40);
    }
}

// ---------------------------------------------------------------- ledger defects (run in a forked child)
static int inChild(void (*fn)())
{
    fflush(stdout);
    pid_t pid = fork();
    if (pid == 0) { fn(); _exit(0); }
    int status = 0; waitpid(pid, &status, 0);
    return WIFSIGNALED(status) ? -WTERMSIG(status) : WEXITSTATUS(status);
}
static void childNullModel()
{
    LedgerManager m; // InitializeWithModel never called
    m.IssueCommand(std::make_shared<SandboxTimeElapsedCommand>(1), 5);
}
static void childRemoveUnknownListener()
{
    auto model = std::make_shared<SandboxModel>();
    SandboxNotificationRecorder r;
    model->RemoveListener(&r);
}

static void testLedgerFixes()
{
    section("ledger fixes (regression tests for former defects)");
    using R = LedgerManager::IssueResult;
    auto mk = [](uint64_t ts) { auto m = std::make_shared<SandboxModel>(); m->SetModelID(1); m->InitialSetup(1, ts); return m; };

    int rc = inChild(childNullModel);
    std::printf("    F1 IssueCommand without model: child %s\n", rc == 0 ? "returns cleanly" : "CRASHED");
    CHECK(rc == 0);
    { LedgerManager m; CHECK(m.IssueCommandEx(std::make_shared<SandboxTimeElapsedCommand>(1), 5) == R::RejectedNoModel); }
    { auto model = mk(10); LedgerManager m; m.InitializeWithModel(model); CHECK(m.IssueCommandEx(nullptr, 11) == R::RejectedNoModel); }

    { // F2: model id
        auto model = mk(10); LedgerManager m; m.InitializeWithModel(model);
        R r = m.IssueCommandEx(std::make_shared<SandboxSetNameCommand>(999, "intruder"), 11);
        std::printf("    F2 command for model 999 on model 1: %s\n", r == R::RejectedModelMismatch ? "rejected" : "APPLIED");
        CHECK(r == R::RejectedModelMismatch && model->GetPlayerName() == "player" && model->GetTotalCommandsExecuted() == 0);
    }
    { // F3: only commands that really ran consume a sequence number; every rejection is reported distinctly
        auto model = mk(100); LedgerManager m; m.InitializeWithModel(model);
        R failed = m.IssueCommandEx(std::make_shared<SandboxPlayRoundCommand>(1, 0), 101);
        R regress = m.IssueCommandEx(std::make_shared<SandboxTimeElapsedCommand>(1), 50);
        R wrongSeq = m.IssueCommandEx(std::make_shared<SandboxTimeElapsedCommand>(1), 102, 7);
        R okSeq = m.IssueCommandEx(std::make_shared<SandboxTimeElapsedCommand>(1), 102, 1);
        std::printf("    F3 failed=%d regress=%d wrongSeq=%d okSeq=%d, count=%llu\n", (int)failed, (int)regress, (int)wrongSeq, (int)okSeq, (unsigned long long)model->GetTotalCommandsExecuted());
        CHECK(failed == R::Failed && LedgerManager::ConsumesSequenceNumber(failed));
        CHECK(regress == R::RejectedTimestampRegression && !LedgerManager::ConsumesSequenceNumber(regress));
        CHECK(wrongSeq == R::RejectedSequenceMismatch);
        CHECK(okSeq == R::Executed);
        CHECK(model->GetTotalCommandsExecuted() == 2);
    }
    { // client logs only commands that consumed a number: a rejected one is not logged
        ServerSession tmp("s1", 1, 5, kNow, bigPolicy());
        ClientLedger c; std::string err; c.InitFromServerState("s1", tmp.StateJson(), err);
        c.Issue(std::make_shared<SandboxPlayRoundCommand>(1, 0), kNow + 1);       // fails: logged
        c.Issue(std::make_shared<SandboxSetNameCommand>(42, "x"), kNow + 2);      // wrong model: not logged
        c.Seal();
        CHECK(c.Sealed().size() == 1 && c.Sealed()[0].commands.size() == 1);
    }
    { // F6: timestamps
        auto model = mk(10); LedgerManager m; m.InitializeWithModel(model);
        R r = m.IssueCommandEx(std::make_shared<SandboxTimeElapsedCommand>(1), UINT64_MAX);
        bool next = m.IssueCommand(std::make_shared<SandboxTimeElapsedCommand>(1), 20);
        std::printf("    F6 ts=UINT64_MAX: %s, later command still accepted: %s\n", r == R::RejectedTimestampTooLarge ? "rejected" : "ACCEPTED", next ? "yes" : "NO");
        CHECK(r == R::RejectedTimestampTooLarge && next);

        m.SetMaxAcceptedTimestamp(1000);
        CHECK(m.IssueCommandEx(std::make_shared<SandboxTimeElapsedCommand>(1), 1001) == R::RejectedTimestampTooLarge);
        CHECK(m.IssueCommandEx(std::make_shared<SandboxTimeElapsedCommand>(1), 1000) == R::Executed);
    }
    { // server enforces the ceiling from its own clock even for commands queued earlier
        Scenario sc = makeScenario(8, 1, 5, 3);
        Policy p = bigPolicy(); p.maxFutureSkewSeconds = 300;
        auto s = freshServer(sc, p);
        CHECK(s->ApplyBatch(sc.batches[0], kNow + 10).accepted);
        CHECK(!s->Stats().faulted);
    }

    { // F4: an unsent command (sequence -1) serialises as -1 and round-trips
      SandboxTimeElapsedCommand cmd(1);
      std::string json = cmd.ToJson(), err;
      std::shared_ptr<LedgerCommand> back = CreateCommandFromJson(json, err);
      std::printf("    F4 unsent command round-trips: %s (%s)\n", back ? "yes" : "NO", json.c_str());
      CHECK(back && back->GetSequenceNumber() == -1 && back->ToJson() == json); }
    { // F7: strict loading -- missing, mistyped and unknown fields are all rejected
      std::string err;
      SandboxPlayRoundCommand ok(1, 5);
      std::string good = ok.ToJson();
      CHECK(CreateCommandFromJson(good, err) != nullptr);
      std::string missing = good; missing.replace(missing.find(",\"m_bet\":5"), 10, "");
      std::string mistyped = good; mistyped.replace(mistyped.find("\"m_bet\":5"), 9, "\"m_bet\":\"5\"");
      std::string unknown = good; unknown.insert(unknown.size() - 1, ",\"m_extra\":1");
      std::string negative = good; negative.replace(negative.find("\"m_bet\":5"), 9, "\"m_bet\":-5");
      CHECK(!CreateCommandFromJson(missing, err) && !CreateCommandFromJson(mistyped, err) && !CreateCommandFromJson(unknown, err) && !CreateCommandFromJson(negative, err));
      std::printf("    F7 strict command parsing: missing/mistyped/unknown/out-of-range fields rejected\n"); }
    rc = inChild(childRemoveUnknownListener);
    std::printf("    F9 RemoveListener(unregistered): child %s\n", rc == 0 ? "returns cleanly" : "CRASHED");
    CHECK(rc == 0);
}

static void testGoldenState(const char* printOnly)
{
    section("golden state: result must be bit-identical on every OS / CPU / compiler");
    Scenario sc = makeScenario(4242, 50, 20);
    auto s = freshServer(sc);
    for (auto& b : sc.batches) s->ApplyBatch(b, kNow);
    std::string hash = HashHex(Fnv1a64(s->StateJson()));
    std::printf("    final state hash after 1000 commands: %s (compound multiplier %s)\n", hash.c_str(), "see state");
    if (printOnly) return;
    CHECK(hash == "616525fbca89ba2a");
    CHECK(s->StateJson() == sc.finalState);
}

int main(int argc, char** argv)
{
    auto t0 = std::chrono::steady_clock::now();
    testLedgerFixes(); // forks first, before any threads exist
    testGoldenState(argc > 1 ? argv[1] : nullptr);
    testOrdered();
    testReordering();
    testReplayAndConflicts();
    testTamper();
    testPolicyExploits();
    testOfflineThenBurst();
    testMixedBatchSizes();
    testConcurrentSameSession();
    testManySessionsParallel();
    double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    std::printf("\n%d checks, %d failed, %.1fs\n", g_checks, g_failed, secs);
    return g_failed == 0 ? 0 : 1;
}
