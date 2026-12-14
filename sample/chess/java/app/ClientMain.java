package app;

import chess.Chess;
import ledger.LedgerListener;
import ledger.LedgerNotification;
import sync.ClientLedger;
import sync.Hash;
import sync.HttpService;
import ledger.Lrl;
import ledger.Json;

import java.util.*;

/** Java chess console client: local-first commands, batched sync. Exit 0 iff final hashes match. */
public final class ClientMain {
    static final String PIECES = ".PNBRQK";

    static String board(Chess.ChessModelView v) {
        StringBuilder b = new StringBuilder();
        for (int r = 7; r >= 0; r--) {
            b.append(r + 1).append(' ');
            for (int f = 0; f < 8; f++) {
                int p = v.pieceAt(r * 8 + f);
                char c = PIECES.charAt(Math.abs(p));
                b.append(p > 0 ? c : Character.toLowerCase(c)).append(' ');
            }
            b.append('\n');
        }
        return b.append("  a b c d e f g h").toString();
    }

    public static void main(String[] args) {
        int port = 8081, moves = 60, batch = 5; long model = 1, seed = 1; String scenario = "random";
        boolean shuffle = false, dup = false, tamper = false, verbose = false;
        for (int i = 0; i < args.length; i++) {
            switch (args[i]) {
                case "--port": port = Integer.parseInt(args[++i]); break;
                case "--model": model = Long.parseLong(args[++i]); break;
                case "--moves": moves = Integer.parseInt(args[++i]); break;
                case "--batch": batch = Integer.parseInt(args[++i]); break;
                case "--seed": seed = Long.parseLong(args[++i]); break;
                case "--scenario": scenario = args[++i]; break;
                case "--shuffle": shuffle = true; break;
                case "--dup": dup = true; break;
                case "--tamper": tamper = true; break;
                case "--verbose": verbose = true; break;
                default: System.err.println("unknown option " + args[i]); System.exit(2);
            }
        }
        Random rng = new Random(seed);
        long now = 1_000_000;
        ClientLedger cl = new ClientLedger(new Chess.GameImpl(), HttpService.transport("127.0.0.1", port), model);
        cl.connect(now);
        final Map<String, Integer> counts = new TreeMap<>();
        final boolean vb = verbose;
        cl.addListener(new LedgerListener() {
            public void onLedgerEvent(String id, LedgerNotification n) {
                counts.merge(id, 1, Integer::sum);
                if (vb) System.out.println("  event " + n.describe());
            }
        });
        class Flush { void run(boolean shuf, boolean d, boolean t, Random r, ClientLedger c, boolean v) {
            boolean ok = c.sync(shuf ? r : null, d, t);
            if (v) System.out.println("sync: " + (ok ? "in sync" : "RESYNC") + " " + c.lastResults);
        } }
        Flush fl = new Flush();
        Chess.ChessModelView v = (Chess.ChessModelView) cl.view();
        if (scenario.equals("foolsmate")) {
            for (String u : new String[]{"f2f3", "e7e5", "g2g4", "d8h4"}) {
                now += 1500; cl.issue(new Chess.MoveCommand(model, v.parseUci(u)), now);
            }
        } else if (scenario.equals("timeout")) {
            now += 650_000; cl.issue(new Chess.TickCommand(model), now);
        } else {
            for (int i = 0; i < moves; i++) {
                v = (Chess.ChessModelView) cl.view();
                if (v.getStatus() != 0) break;
                List<Integer> legal = v.legalMoves();
                if (legal.isEmpty()) break;
                now += 200 + rng.nextInt(19800);
                cl.issue(new Chess.MoveCommand(model, legal.get(rng.nextInt(legal.size()))), now);
                if ((i + 1) % batch == 0) fl.run(shuffle, dup, tamper, rng, cl, verbose);
            }
        }
        fl.run(shuffle, dup, tamper, rng, cl, verbose);
        sync.Server.Response r = cl.transport().call("GET", "/state?model=" + model, "");
        Map<String, Object> srv = Lrl.obj(Json.parse(r.body));
        String mine = Hash.fnv(cl.rawModelForHash().serialize());
        v = (Chess.ChessModelView) cl.view();
        System.out.println(board(v));
        System.out.println("fen: " + v.fen());
        System.out.printf("status=%d result=%d moves=%d elapsed=%dms white=%dms black=%dms%n", v.getStatus(), v.getResult(),
            v.getMoveCount(), v.getTotalElapsed(), v.remainingTime(1, now), v.remainingTime(-1, now));
        System.out.println("events: " + counts + " resyncs: " + cl.resyncs + " server_hash: " + srv.get("hash") + " client_hash: " + mine);
        boolean ok = mine.equals(srv.get("hash"));
        System.out.println(ok ? "IN SYNC" : "OUT OF SYNC");
        System.exit(ok ? 0 : 1);
    }
}
