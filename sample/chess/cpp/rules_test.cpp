// Runs tests/rules_spec.json against the generated C++ game (through the framework's LedgerManager).
#include <cstdio>
#include <fstream>
#include <sstream>
#include "chess_gen.h"
#include "lrl_sync.h"

using namespace chess;
using lrl::Json;
static int fails = 0;
static void check(const std::string& label, bool ok, const std::string& detail = "") {
    if (!ok) { fails++; printf("FAIL %s %s\n", label.c_str(), detail.c_str()); }
}
static const char* NAMES[] = {"executed", "failed", "norm", "mismatch", "regression", "toolarge", "seqmismatch"};

// Spec accessors: a malformed spec throws (lrl::JsonError) instead of reading garbage.
static const Json& at(const Json& o, const char* k) { return lrl::req(o, k); }
static bool has(const Json& o, const char* k) { return o.find(k) != nullptr; }
static std::string S(const Json& j) { return lrl::toStr(j); }
static int32_t I(const Json& j) { return lrl::toInt(j); }
static int64_t L(const Json& j) { return lrl::toLong(j); }
static const Json::Array& A(const Json& j) { if (!j.isArray()) throw lrl::JsonError("bad list"); return j.asArray(); }

int main(int argc, char** argv) {
    std::ifstream f(argc > 1 ? argv[1] : "tests/rules_spec.json");
    std::stringstream ss; ss << f.rdbuf();
    Json spec; std::string err;
    if (!ledger::ParseJsonSafe(ss.str(), spec, err, 64)) { printf("cannot parse spec: %s\n", err.c_str()); return 2; }
    try {
        const Json::Array& perft = A(at(spec, "perft")); const Json::Array& games = A(at(spec, "games"));
        for (const Json& t : perft) {
            Position p = Position::start();
            if (!p.setFen(S(at(t, "fen")))) { check("perft setFen", false); continue; }
            int64_t n = p.perft(I(at(t, "depth")));
            check(std::string("perft ") + S(at(t, "name")), n == L(at(t, "nodes")), "got " + std::to_string(n));
        }
        for (const Json& gm : games) {
            std::string name = S(at(gm, "name"));
            std::shared_ptr<LedgerModel> m = Game::createModel(1, 1000);
            LedgerManager mgr; mgr.InitializeWithModel(m); mgr.SetMaxAcceptedTimestamp((uint64_t)L(at(spec, "ceiling")));
            if (!at(gm, "setup").isNull()) {
                const Json& s = at(gm, "setup");
                mgr.IssueCommandEx(std::make_shared<SetupPositionCommand>(1, S(at(s, "fen")), L(at(s, "w")), L(at(s, "b"))), 1500, -1);
            }
            std::shared_ptr<const ChessModel> v = std::static_pointer_cast<const ChessModel>(mgr.GetModel());
            const Json::Array& steps = A(at(gm, "steps"));
            for (size_t i = 0; i < steps.size(); i++) {
                const Json& s = steps[i];
                uint32_t mid = has(s, "wrongModel") ? 2 : 1;
                std::string op = S(at(s, "op"));
                std::shared_ptr<LedgerCommand> c;
                if (op == "move") c = std::make_shared<MoveCommand>(mid, v->parseUci(S(at(s, "uci"))));
                else if (op == "resign") c = std::make_shared<ResignCommand>(mid, I(at(s, "color")));
                else if (op == "tick") c = std::make_shared<TickCommand>(mid);
                else if (op == "new") c = std::make_shared<NewGameCommand>(mid, L(at(s, "base")), L(at(s, "inc")));
                else c = std::make_shared<SetupPositionCommand>(mid, S(at(s, "fen")), L(at(s, "white")), L(at(s, "black")));
                int64_t seq = has(s, "seq") ? L(at(s, "seq")) : -1;
                std::string r = NAMES[(int)mgr.IssueCommandEx(c, (uint64_t)L(at(s, "ts")), seq)];
                std::string want = has(s, "expect") ? S(at(s, "expect")) : "executed";
                check(name + " step " + std::to_string(i), r == want, "got " + r);
            }
            const Json& e = at(gm, "expect");
            check(name + ".fen", v->fen() == S(at(e, "fen")), "got " + v->fen());
            check(name + ".status", v->getStatus() == I(at(e, "status")), std::to_string(v->getStatus()));
            check(name + ".result", v->getResult() == I(at(e, "result")), std::to_string(v->getResult()));
            check(name + ".moveCount", v->getMoveCount() == I(at(e, "moveCount")), std::to_string(v->getMoveCount()));
            check(name + ".totalElapsed", v->getTotalElapsed() == L(at(e, "totalElapsed")), std::to_string(v->getTotalElapsed()));
            check(name + ".white", v->clockOf(1) == L(at(e, "white")), std::to_string(v->clockOf(1)));
            check(name + ".black", v->clockOf(-1) == L(at(e, "black")), std::to_string(v->clockOf(-1)));
            check(name + ".gamesPlayed", v->getGamesPlayed() == I(at(e, "gamesPlayed")), std::to_string(v->getGamesPlayed()));
            check(name + ".sequence", (int64_t)v->GetTotalCommandsExecuted() == L(at(e, "sequence")), std::to_string(v->GetTotalCommandsExecuted()));
            const Json::Array& mt = A(at(e, "moveTimes"));
            bool same = (int)mt.size() == v->getMoveCount();
            for (size_t i = 0; same && i < mt.size(); i++) same = v->getMoveTime((int)i) == L(mt[i]);
            check(name + ".moveTimes", same);
            Json back; std::string text = v->serialize();
            bool parsed = ledger::ParseJsonSafe(text, back, err);
            check(name + " roundtrip", parsed && Game::loadModel(back) && static_cast<const ChessModel&>(*Game::loadModel(back)).serialize() == text);
            check(name + " ToJson", v->ToJson() == text);
        }
        printf("c++ rules test: %zu perft, %zu games, ", perft.size(), games.size());
    } catch (const std::exception& ex) {
        printf("malformed spec: %s\n", ex.what());
        return 2;
    }
    if (fails) printf("FAILED %d\n", fails); else printf("all passed\n");
    return fails ? 1 : 0;
}
