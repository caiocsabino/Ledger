// Ledger sandbox console client. Plays random commands locally through the ledger, stores
// them in batches, and sends them (with the state it reached) to the sandbox server.
//   usage: sandbox_client [--port 8080] [--batches 5] [--batch-size 10] [--seed N]
//                         [--offline K]   play K batches offline, then send them all at once
//                         [--shuffle]     send stored batches in random order
//                         [--dup]         send every batch twice
//                         [--tamper]      simulate a hacked client (expects the server to report MISMATCH)
//                         [--warp]        advance the clock up to 40 min per action (server needs --max-skew 100000000)
//                         [--verbose]     print notifications seen by the "view"

#include "SandboxSim.h"
#include "ledger/MiniHttp.h"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>

using namespace sandbox;
using namespace ledger;

static std::string stateSummary(const SandboxModel& m)
{
    return "coins=" + std::to_string(m.GetCoins()) + " xp=" + std::to_string(m.GetXP()) + " rounds=" + std::to_string(m.GetRoundsPlayed()) +
           " seq=" + std::to_string(m.GetTotalCommandsExecuted());
}

int main(int argc, char** argv)
{
    uint16_t port = 8080;
    int batches = 5, batchSize = 10, offline = 0;
    uint32_t seed = static_cast<uint32_t>(std::chrono::system_clock::now().time_since_epoch().count());
    bool shuffle = false, dup = false, tamper = false, verbose = false, warp = false;

    for (int i = 1; i < argc; ++i)
    {
        if (!std::strcmp(argv[i], "--port") && i + 1 < argc) port = static_cast<uint16_t>(std::atoi(argv[++i]));
        else if (!std::strcmp(argv[i], "--batches") && i + 1 < argc) batches = std::atoi(argv[++i]);
        else if (!std::strcmp(argv[i], "--batch-size") && i + 1 < argc) batchSize = std::atoi(argv[++i]);
        else if (!std::strcmp(argv[i], "--seed") && i + 1 < argc) seed = static_cast<uint32_t>(std::strtoul(argv[++i], nullptr, 10));
        else if (!std::strcmp(argv[i], "--offline") && i + 1 < argc) offline = std::atoi(argv[++i]);
        else if (!std::strcmp(argv[i], "--shuffle")) shuffle = true;
        else if (!std::strcmp(argv[i], "--dup")) dup = true;
        else if (!std::strcmp(argv[i], "--tamper")) tamper = true;
        else if (!std::strcmp(argv[i], "--verbose")) verbose = true;
        else if (!std::strcmp(argv[i], "--warp")) warp = true;
        else { std::fprintf(stderr, "unknown argument %s\n", argv[i]); return 2; }
    }

    // 1. Ask the server for a new player: that is "state 0".
    HttpClientResult created = HttpRequestSync("127.0.0.1", port, "POST", "/session", "");
    if (!created.ok || created.status != 200) { std::fprintf(stderr, "cannot create session: %s\n", created.ok ? created.body.c_str() : created.error.c_str()); return 1; }

    Json doc; std::string err, sessionID, state0;
    if (!ParseJsonSafe(created.body, doc, err) || !ReadString(doc, "session", sessionID, 64) || !ReadString(doc, "state", state0)) { std::fprintf(stderr, "bad session reply\n"); return 1; }

    ClientLedger ledger;
    if (!ledger.InitFromServerState(sessionID, state0, err)) { std::fprintf(stderr, "bad state 0: %s\n", err.c_str()); return 1; }

    SandboxNotificationRecorder view; // visuals: only ever sees const model + const notifications
    view.SetPrint(verbose);
    ledger.View()->AddListener(&view);

    std::printf("session %s: server state 0 -> %s (hash %s)\n", sessionID.c_str(), stateSummary(*ledger.View()).c_str(), HashHex(Fnv1a64(state0)).c_str());

    PlayerSim sim(seed, ledger.View()->GetTimestamp(), warp ? 2400 : 3);
    int verdictsMatch = 0, verdictsMismatch = 0, rejected = 0;

    auto sendBatch = [&](const SyncBatch& b)
    {
        HttpClientResult r = HttpRequestSync("127.0.0.1", port, "POST", "/sync", EncodeBatch(b));
        if (!r.ok) { std::printf("  send failed: %s\n", r.error.c_str()); rejected++; return; }

        Json reply; std::string e;
        if (!ParseJsonSafe(r.body, reply, e)) { std::printf("  unparsable reply\n"); rejected++; return; }

        bool accepted = false; ReadBool(reply, "accepted", accepted);
        std::string error; ReadString(reply, "error", error);
        if (!accepted) { std::printf("  seq %lld..: server REJECTED batch: %s\n", (long long)b.firstSeq, error.c_str()); rejected++; return; }

        uint32_t executed = 0, queued = 0, dups = 0;
        ReadUint32(reply, "executed", executed); ReadUint32(reply, "queued", queued); ReadUint32(reply, "duplicates", dups);
        std::printf("  seq %lld..%lld sent: server executed %u, queued %u, duplicates %u\n", (long long)b.firstSeq, (long long)(b.firstSeq + b.commands.size() - 1), executed, queued, dups);

        const Json* verdicts = reply.find("verdicts");
        if (verdicts && verdicts->isArray())
        {
            const Json::Array& vs = verdicts->asArray();
            for (size_t i = 0; i < vs.size(); ++i)
            {
                bool match = false; int64_t endSeq = 0; std::string sh, ch, detail;
                ReadBool(vs[i], "match", match); ReadInt64(vs[i], "endSeq", endSeq);
                ReadString(vs[i], "serverHash", sh, 64); ReadString(vs[i], "clientHash", ch, 64); ReadString(vs[i], "detail", detail);
                if (match) { verdictsMatch++; std::printf("    state after seq %lld: server == client  [%s]\n", (long long)endSeq, sh.c_str()); }
                else { verdictsMismatch++; std::printf("    state after seq %lld: MISMATCH server %s vs client %s\n      %s\n", (long long)endSeq, sh.c_str(), ch.c_str(), detail.c_str()); }
            }
        }
    };

    auto flush = [&]()
    {
        std::vector<SyncBatch> toSend(ledger.Sealed().begin(), ledger.Sealed().end());
        ledger.Sealed().clear();
        if (shuffle) sim.Shuffle(toSend);
        for (const SyncBatch& b : toSend) { sendBatch(b); if (dup) sendBatch(b); }
    };

    for (int b = 1; b <= batches; ++b)
    {
        for (int i = 0; i < batchSize; ++i) sim.Step(ledger);

        if (tamper && b == std::min(2, batches))
        {
            std::printf("batch %d: [tamper] hacked client rewrites its own coin counter in memory\n", b);
            ledger.TEST_MutableModel()->CheatSetCoins(ledger.View()->GetCoins() + 1000);
        }

        ledger.Seal();
        std::printf("batch %d: %d commands applied locally -> client state %d: %s%s\n", b, batchSize, b, stateSummary(*ledger.View()).c_str(), offline ? " (stored offline)" : "");

        if (offline == 0 || (int)ledger.Sealed().size() >= offline || b == batches) flush();
    }

    // Final comparison of the complete state.
    HttpClientResult fin = HttpRequestSync("127.0.0.1", port, "GET", "/session/" + sessionID, "");
    Json finDoc; std::string finState;
    bool finalMatch = false;
    if (fin.ok && ParseJsonSafe(fin.body, finDoc, err) && ReadString(finDoc, "state", finState))
    {
        finalMatch = (finState == ledger.CurrentStateJson());
        std::string nh; ReadString(finDoc, "notificationHash", nh, 64);
        std::printf("\nfinal: client notifications seen by view=%llu hash=%s | server notification hash=%s\n", (unsigned long long)view.GetCount(), HashHex(view.GetHash()).c_str(), nh.c_str());
    }
    std::printf("final: state %s  (matched checkpoints %d, mismatched %d, rejected batches %d)\n", finalMatch ? "IDENTICAL on client and server" : "DIFFERENT", verdictsMatch, verdictsMismatch, rejected);

    if (tamper) return verdictsMismatch > 0 && !finalMatch ? 0 : 1;
    return verdictsMismatch == 0 && rejected == 0 && finalMatch ? 0 : 1;
}
