package app;

import chess.Chess;
import ledger.*;

import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.*;

/** Runs tests/rules_spec.json against the generated Java game. */
public final class RulesTest {
    static int fails = 0;
    static final String[] NAMES = {"executed", "failed", "norm", "mismatch", "regression", "toolarge", "seqmismatch"};

    static void check(String label, boolean ok, String detail) {
        if (!ok) { fails++; System.out.println("FAIL " + label + " " + detail); }
    }

    static long num(Object o) { return (Long) o; }

    public static void main(String[] args) throws Exception {
        String path = args.length > 0 ? args[0] : "tests/rules_spec.json";
        Map<String, Object> spec = Lrl.obj(Json.parse(new String(Files.readAllBytes(Paths.get(path)), "UTF-8")));
        List<Object> perft = Lrl.toList(spec.get("perft")), games = Lrl.toList(spec.get("games"));
        for (Object o : perft) {
            Map<String, Object> t = Lrl.obj(o);
            Chess.Position p = Chess.Position.start();
            if (!p.setFen((String) t.get("fen"))) { check("perft setFen", false, ""); continue; }
            long n = p.perft((int) num(t.get("depth")));
            check("perft " + t.get("name"), n == num(t.get("nodes")), "got " + n + " want " + t.get("nodes"));
        }
        Game game = new Chess.GameImpl();
        for (Object o : games) {
            Map<String, Object> gm = Lrl.obj(o);
            String name = (String) gm.get("name");
            LedgerModel m = game.createModel(1, 1000);
            LedgerManager mgr = new LedgerManager();
            mgr.initializeWithModel(m); mgr.setMaxAcceptedTimestamp(num(spec.get("ceiling")));
            if (gm.get("setup") != null) {
                Map<String, Object> s = Lrl.obj(gm.get("setup"));
                mgr.issueCommandEx(new Chess.SetupPositionCommand(1, (String) s.get("fen"), num(s.get("w")), num(s.get("b"))), 1500, -1);
            }
            List<Object> steps = Lrl.toList(gm.get("steps"));
            Chess.ChessModelView v = (Chess.ChessModelView) m.view();
            for (int i = 0; i < steps.size(); i++) {
                Map<String, Object> s = Lrl.obj(steps.get(i));
                long mid = Boolean.TRUE.equals(s.get("wrongModel")) ? 2 : 1;
                String op = (String) s.get("op");
                LedgerCommand c;
                if (op.equals("move")) c = new Chess.MoveCommand(mid, v.parseUci((String) s.get("uci")));
                else if (op.equals("resign")) c = new Chess.ResignCommand(mid, (int) num(s.get("color")));
                else if (op.equals("tick")) c = new Chess.TickCommand(mid);
                else if (op.equals("new")) c = new Chess.NewGameCommand(mid, num(s.get("base")), num(s.get("inc")));
                else c = new Chess.SetupPositionCommand(mid, (String) s.get("fen"), num(s.get("white")), num(s.get("black")));
                long seq = s.containsKey("seq") ? num(s.get("seq")) : -1;
                String r = NAMES[mgr.issueCommandEx(c, num(s.get("ts")), seq)];
                String want = s.containsKey("expect") ? (String) s.get("expect") : "executed";
                check(name + " step " + i, r.equals(want), "got " + r);
            }
            Map<String, Object> e = Lrl.obj(gm.get("expect"));
            check(name + ".fen", v.fen().equals(e.get("fen")), "got " + v.fen());
            check(name + ".status", v.getStatus() == num(e.get("status")), "got " + v.getStatus());
            check(name + ".result", v.getResult() == num(e.get("result")), "got " + v.getResult());
            check(name + ".moveCount", v.getMoveCount() == num(e.get("moveCount")), "got " + v.getMoveCount());
            check(name + ".totalElapsed", v.getTotalElapsed() == num(e.get("totalElapsed")), "got " + v.getTotalElapsed());
            check(name + ".white", v.clockOf(1) == num(e.get("white")), "got " + v.clockOf(1));
            check(name + ".black", v.clockOf(-1) == num(e.get("black")), "got " + v.clockOf(-1));
            check(name + ".gamesPlayed", v.getGamesPlayed() == num(e.get("gamesPlayed")), "got " + v.getGamesPlayed());
            check(name + ".sequence", v.getTotalCommandsExecuted() == num(e.get("sequence")), "got " + v.getTotalCommandsExecuted());
            List<Object> mt = Lrl.toList(e.get("moveTimes"));
            boolean same = mt.size() == v.getMoveCount();
            for (int i = 0; same && i < mt.size(); i++) same = v.getMoveTime(i) == num(mt.get(i));
            check(name + ".moveTimes", same, "");
            LedgerModel again = game.loadModel(Lrl.obj(Json.parse(m.serialize())));
            check(name + " roundtrip", again.serialize().equals(m.serialize()), "");
        }
        System.out.println("java rules test: " + perft.size() + " perft, " + games.size() + " games, " + (fails > 0 ? "FAILED " + fails : "all passed"));
        System.exit(fails > 0 ? 1 : 0);
    }
}
