// C++ chess console client.  usage: chess_client [--port 8080] [--model 1] [--moves 60] [--batch 5] [--seed 1]
//   [--scenario random|foolsmate|timeout] [--shuffle] [--dup] [--tamper] [--verbose]
// Exit code 0 iff the final client and server state hashes match.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <random>
#include "chess_gen.h"
#include "lrl_sync.h"

using chess::ChessModel;

struct Printer : LedgerNotificationListener {
    bool verbose = false; std::map<std::string, int> counts;
    void OnLedgerEvent(const std::string& id, std::shared_ptr<const LedgerNotification> n) override {
        counts[id]++;
        if (verbose) printf("  event %s\n", chess::Game::describe(id, *n).c_str());
    }
};

static void printBoard(const ChessModel& v) {
    const char* P = ".PNBRQK";
    for (int r = 7; r >= 0; r--) {
        printf("%d ", r + 1);
        for (int f = 0; f < 8; f++) { int p = v.pieceAt(r * 8 + f); char c = P[p < 0 ? -p : p]; printf("%c ", p > 0 ? c : (char)tolower(c)); }
        printf("\n");
    }
    printf("  a b c d e f g h\n");
}

int main(int argc, char** argv) {
    int port = 8080, moves = 60, batch = 5; long long model = 1, seed = 1; std::string scenario = "random";
    bool shuffle = false, dup = false, tamper = false, verbose = false;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--port" && i + 1 < argc) port = atoi(argv[++i]);
        else if (a == "--model" && i + 1 < argc) model = atoll(argv[++i]);
        else if (a == "--moves" && i + 1 < argc) moves = atoi(argv[++i]);
        else if (a == "--batch" && i + 1 < argc) batch = atoi(argv[++i]);
        else if (a == "--seed" && i + 1 < argc) seed = atoll(argv[++i]);
        else if (a == "--scenario" && i + 1 < argc) scenario = argv[++i];
        else if (a == "--shuffle") shuffle = true; else if (a == "--dup") dup = true;
        else if (a == "--tamper") tamper = true; else if (a == "--verbose") verbose = true;
        else { fprintf(stderr, "unknown option %s\n", a.c_str()); return 2; }
    }
    std::mt19937_64 rng((uint64_t)seed);
    uint64_t now = 1000000;
    lrl::ClientLedger<chess::Game> cl([port](const std::string& m, const std::string& p, const std::string& b) {
        HttpClientResult r = HttpRequestSync("127.0.0.1", (uint16_t)port, m, p, b);
        if (!r.ok) throw std::runtime_error("transport: " + r.error);
        HttpResponse out; out.status = r.status; out.body = r.body; return out;
    }, (uint32_t)model);
    cl.connect(now);
    Printer pr; pr.verbose = verbose; cl.addListener(&pr);
    uint64_t shuffleSeed = 0;
    auto flush = [&]() {
        bool ok = cl.sync(shuffle ? (shuffleSeed = rng() | 1) : 0, dup, tamper);
        if (verbose) { printf("sync: %s [", ok ? "in sync" : "RESYNC"); for (auto& s : cl.lastResults()) printf("%s ", s.c_str()); printf("]\n"); }
    };
    if (scenario == "foolsmate") {
        for (const char* u : {"f2f3", "e7e5", "g2g4", "d8h4"}) { now += 1500; cl.issue(std::make_shared<chess::MoveCommand>((uint32_t)model, cl.view()->parseUci(u)), now); }
    } else if (scenario == "timeout") {
        now += 650000; cl.issue(std::make_shared<chess::TickCommand>((uint32_t)model), now);
    } else {
        for (int i = 0; i < moves; i++) {
            auto v = cl.view();
            if (v->getStatus() != 0) break;
            std::vector<int32_t> legal = v->legalMoves();
            if (legal.empty()) break;
            now += 200 + rng() % 19800;
            cl.issue(std::make_shared<chess::MoveCommand>((uint32_t)model, legal[rng() % legal.size()]), now);
            if ((i + 1) % batch == 0) flush();
        }
    }
    flush();
    HttpResponse r = cl.transport()("GET", "/state?model=" + std::to_string(model), "");
    lrl::Json d; std::string err, serverHash;
    if (!ledger::ParseJsonSafe(r.body, d, err) || !ledger::ReadString(d, "hash", serverHash)) { fprintf(stderr, "bad state reply\n"); return 1; }
    std::string mine = cl.stateHash();
    auto v = cl.view();
    printBoard(*v);
    printf("fen: %s\n", v->fen().c_str());
    printf("status=%d result=%d moves=%d elapsed=%lldms white=%lldms black=%lldms\n", v->getStatus(), v->getResult(), v->getMoveCount(),
           (long long)v->getTotalElapsed(), (long long)v->remainingTime(1, (int64_t)now), (long long)v->remainingTime(-1, (int64_t)now));
    printf("events: {"); bool first = true; for (auto& kv : pr.counts) { printf("%s%s=%d", first ? "" : ", ", kv.first.c_str(), kv.second); first = false; }
    printf("} resyncs: %d server_hash: %s client_hash: %s\n", cl.resyncs(), serverHash.c_str(), mine.c_str());
    bool ok = serverHash == mine;
    printf(ok ? "IN SYNC\n" : "OUT OF SYNC\n");
    return ok ? 0 : 1;
}
