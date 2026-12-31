package ledger;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.math.BigInteger;
import java.net.StandardProtocolFamily;
import java.net.UnixDomainSocketAddress;
import java.nio.ByteBuffer;
import java.nio.channels.ServerSocketChannel;
import java.nio.channels.SocketChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Game worker in Java: the same command line and socket protocol as the C++ one (ledger/cpp/src/main.cpp).
 *
 *     java -cp CLASSES ledger.Worker --logicVersion V --dataVersion ID [--dataDir DIR] --socket PATH
 *     java -cp CLASSES ledger.Worker --logicVersion V --dataVersion ID --dumpData | --info
 *
 * CLASSES has this runtime and the generated Java of one logic version, one data version and the logic's server rules
 * (&lt;game&gt;/generated/java/{logic/&lt;version&gt;, data/&lt;id&gt;, server/&lt;version&gt;}). It knows nothing about the game: it
 * finds the game in ledger_generated.LogicEntry and the referee in ledger_generated.ServerEntry.
 */
public final class Worker {
    private static final long MAX_TIMESTAMP = Long.MAX_VALUE - 1;
    private static Game game;
    private static Referee referee;
    private static String logicVersion = "", dataVersion = "";

    private Worker() {}

    // ---------------------------------------------------------------- replies

    private static Map<String, Object> failure(String error) {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("ok", false); r.put("error", error); r.put("applied", 0L); r.put("executed", new ArrayList<>()); r.put("switchTo", null);
        return r;
    }

    private static Map<String, Object> playerReply(long applied, List<Object> executed, Object switchTo, LedgerPlayerModel player, String error) {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("ok", error == null);
        if (error != null) r.put("error", error);
        r.put("applied", applied); r.put("executed", executed); r.put("switchTo", switchTo); r.put("playerModel", player.serialize());
        return r;
    }

    private static Map<String, Object> sessionReply(boolean ok, String error, boolean executed, String reason, String session, String result, String action) {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("ok", ok);
        if (!ok) r.put("error", error);
        r.put("executed", executed);
        if (!reason.isEmpty()) r.put("reason", reason);
        r.put("session", session); r.put("result", result); r.put("action", action);
        return r;
    }

    // ---------------------------------------------------------------- requests

    static Map<String, Object> createPlayer(long playerId) {
        LedgerPlayerModel player = game.createPlayer(playerId);
        player.initVersions(logicVersion, dataVersion);
        return playerReply(0, new ArrayList<>(), null, player, null);
    }

    static Map<String, Object> simulate(String playerJson, Object commands, long maxTimestamp) {
        LedgerPlayerModel player;
        try { player = game.loadPlayer(Lrl.obj(Json.parse(playerJson))); }
        catch (JsonError e) { return failure("invalid player model: " + e.getMessage()); }
        if (!player.getLogicVersion().equals(logicVersion) || !player.getDataVersion().equals(dataVersion))
            return failure("player model uses " + player.getLogicVersion() + "/" + player.getDataVersion() + ", this worker is " + logicVersion + "/" + dataVersion);
        if (!(commands instanceof List)) return failure("commands must be an array");
        LedgerManager manager = new LedgerManager();
        manager.initializeWithModel(player);
        manager.setMaxAcceptedTimestamp(maxTimestamp);
        long applied = 0;
        List<Object> executed = new ArrayList<>();
        Object switchTo = null;
        String error = null;
        for (Object json : (List<?>) commands) {
            LedgerCommand command;
            try {
                command = game.createCommand(Lrl.obj(json));
                if (command == null) { error = "unknown command id"; break; }
            } catch (Game.CommandError e) { error = e.getMessage(); break; }
            catch (JsonError e) { error = "command invalid: " + e.getMessage(); break; }
            if (command.getSequenceNumber() < 0) { error = "command without a sequence number"; break; }
            int issued = manager.issueCommandEx(command, command.getTimestamp(), command.getSequenceNumber());
            if (!IssueResult.consumesSequenceNumber(issued)) { error = "command rejected by the ledger (code " + issued + ")"; break; }
            applied++;
            executed.add(issued == IssueResult.EXECUTED);
            if (command instanceof SelectDataAndVersionCommand && issued == IssueResult.EXECUTED) {
                Map<String, Object> target = new LinkedHashMap<>();
                target.put("data", ((SelectDataAndVersionCommand) command).getData());
                target.put("version", ((SelectDataAndVersionCommand) command).getVersion());
                switchTo = target;
                break;
            }
        }
        return playerReply(applied, executed, switchTo, player, error == null ? null : "command " + applied + ": " + error);
    }

    static Map<String, Object> applySessionAction(String sessionJson, long sessionId, int seat, Object actionJson) {
        if (!game.hasSessions() || referee == null) return sessionReply(false, "this game has no sessions", false, "", "", "", "");
        if (seat < 0 || seat >= referee.seats()) return sessionReply(false, "invalid seat", false, "", "", "", "");
        LedgerModel session;
        try { session = sessionJson.isEmpty() ? game.createSession(sessionId, referee.seats()) : game.loadSession(Lrl.obj(Json.parse(sessionJson))); }
        catch (JsonError e) { return sessionReply(false, "invalid session: " + e.getMessage(), false, "", "", "", ""); }
        if (session.getModelId() != sessionId) return sessionReply(false, "session id mismatch", false, "", "", "", "");
        LedgerSessionCommand action;
        try {
            action = game.createSessionCommand(Lrl.obj(actionJson));
            if (action == null) return sessionReply(false, "invalid action: unknown command id", false, "", "", "", "");
        } catch (JsonError e) { return sessionReply(false, "invalid action: command invalid: " + e.getMessage(), false, "", "", "", ""); }
        String before = session.serialize();
        String result = referee.result(session);
        if (!result.equals("ongoing")) return sessionReply(true, "", false, "finished", before, result, "");
        if (!referee.canAct(session, seat)) return sessionReply(true, "", false, "not_allowed", before, result, "");
        LedgerManager manager = new LedgerManager();
        manager.initializeWithModel(session);
        action.setSeat(seat);
        int issued = manager.issueCommandEx(action, action.getTimestamp(), action.getSequenceNumber());
        if (issued != IssueResult.EXECUTED)
            return sessionReply(true, "", false, issued == IssueResult.FAILED ? "illegal" : "rejected", before, result, "");
        return sessionReply(true, "", true, "", session.serialize(), referee.result(session), action.serialize());
    }

    static Map<String, Object> info() {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("ok", true); r.put("logicVersion", logicVersion); r.put("dataVersion", dataVersion);
        r.put("sessions", game.hasSessions() && referee != null); r.put("seats", (long) (referee != null ? referee.seats() : 0));
        return r;
    }

    private static boolean isLong(Object v, long lo, long hi) { return v instanceof Long && (Long) v >= lo && (Long) v <= hi; }

    static Map<String, Object> handle(String line) {
        Object parsed;
        try { parsed = Json.parse(line); } catch (JsonError e) { return failure("invalid request: " + e.getMessage()); }
        if (!(parsed instanceof Map)) return failure("request must be an object");
        @SuppressWarnings("unchecked") Map<String, Object> request = (Map<String, Object>) parsed;
        if (request.containsKey("info")) return info();
        if (request.containsKey("session")) {
            Object session = request.get("session"), id = request.get("sessionId"), seat = request.get("seat");
            if (!(session instanceof String) || !isLong(id, 0, 4294967295L) || !isLong(seat, Integer.MIN_VALUE, Integer.MAX_VALUE) || !request.containsKey("action"))
                return sessionReply(false, "a session request needs session, sessionId, seat and action", false, "", "", "", "");
            return applySessionAction((String) session, (Long) id, (int) (long) (Long) seat, request.get("action"));
        }
        if (request.containsKey("newPlayerId")) {
            Object id = request.get("newPlayerId");
            if (!isLong(id, 0, 4294967295L)) return failure("invalid newPlayerId");
            return createPlayer((Long) id);
        }
        if (!(request.get("playerModel") instanceof String) || !request.containsKey("commands"))
            return failure("expected newPlayerId, or playerModel and commands");
        long maxTimestamp = MAX_TIMESTAMP;
        if (request.containsKey("maxTimestamp")) {
            Object t = request.get("maxTimestamp");
            if (t instanceof Long && (Long) t >= 0) maxTimestamp = Math.min((Long) t, MAX_TIMESTAMP);
            else if (!(t instanceof BigInteger) || ((BigInteger) t).signum() < 0 || ((BigInteger) t).bitLength() > 64) return failure("invalid maxTimestamp");
        }
        return simulate((String) request.get("playerModel"), request.get("commands"), maxTimestamp);
    }

    static String handleSafely(String line) {
        try { return write(handle(line)); }
        catch (RuntimeException e) { return write(failure("worker error: " + e)); } // a bug in the rules must not stop the worker
    }

    // ---------------------------------------------------------------- JSON writer (replies only)

    static String write(Object v) {
        StringBuilder b = new StringBuilder();
        write(b, v);
        return b.toString();
    }

    private static void write(StringBuilder b, Object v) {
        if (v == null) b.append("null");
        else if (v instanceof String) b.append(Lrl.jsonStr((String) v));
        else if (v instanceof Boolean || v instanceof Long || v instanceof Integer) b.append(v);
        else if (v instanceof Map) {
            b.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> e : ((Map<?, ?>) v).entrySet()) {
                if (!first) b.append(',');
                first = false;
                b.append(Lrl.jsonStr((String) e.getKey())).append(':');
                write(b, e.getValue());
            }
            b.append('}');
        } else if (v instanceof List) {
            b.append('[');
            List<?> l = (List<?>) v;
            for (int i = 0; i < l.size(); i++) { if (i > 0) b.append(','); write(b, l.get(i)); }
            b.append(']');
        } else throw new IllegalArgumentException("cannot write " + v.getClass());
    }

    // ---------------------------------------------------------------- socket and command line

    static void serve(String path) throws IOException {
        Path socketPath = Path.of(path);
        Files.deleteIfExists(socketPath);
        try (ServerSocketChannel server = ServerSocketChannel.open(StandardProtocolFamily.UNIX)) {
            server.bind(UnixDomainSocketAddress.of(socketPath), 64);
            while (true) {
                try (SocketChannel connection = server.accept()) {
                    ByteArrayOutputStream data = new ByteArrayOutputStream();
                    ByteBuffer buffer = ByteBuffer.allocate(1 << 16);
                    boolean complete = false;
                    while (!complete) {
                        buffer.clear();
                        int n = connection.read(buffer);
                        if (n < 0) break;
                        data.write(buffer.array(), 0, n);
                        complete = n > 0 && buffer.array()[n - 1] == '\n';
                    }
                    if (!complete) continue;
                    String reply = handleSafely(data.toString(StandardCharsets.UTF_8)) + "\n";
                    ByteBuffer out = ByteBuffer.wrap(reply.getBytes(StandardCharsets.UTF_8));
                    while (out.hasRemaining()) connection.write(out);
                } catch (IOException e) {
                    // the server went away in the middle of a request: wait for the next one
                }
            }
        }
    }

    private static Object entry(String className, String method) throws ReflectiveOperationException {
        return Class.forName(className).getMethod(method).invoke(null);
    }

    public static void main(String[] argv) throws Exception {
        Map<String, String> args = new HashMap<>();
        for (int i = 0; i < argv.length; i++) {
            if (!argv[i].startsWith("--")) { System.err.println("unexpected argument " + argv[i]); System.exit(2); }
            args.put(argv[i], i + 1 < argv.length && !argv[i + 1].startsWith("--") ? argv[++i] : "");
        }
        game = (Game) entry("ledger_generated.LogicEntry", "game");
        try { referee = (Referee) entry("ledger_generated.ServerEntry", "referee"); }
        catch (ClassNotFoundException e) { referee = null; }
        logicVersion = args.getOrDefault("--logicVersion", "");
        dataVersion = args.getOrDefault("--dataVersion", "");
        if (args.containsKey("--dumpData")) { System.out.println(game.defaultDataJson()); return; }
        if (args.containsKey("--info")) { System.out.println(write(info())); return; }
        Path dataPath = Path.of(args.getOrDefault("--dataDir", "data"), dataVersion + ".json");
        try { game.loadData(Lrl.obj(Json.parse(Files.readString(dataPath)))); }
        catch (IOException | JsonError e) { System.err.println("cannot load " + dataPath + ": " + e.getMessage()); System.exit(2); }
        if (args.containsKey("--socket")) { serve(args.get("--socket")); System.exit(1); }
        if (args.containsKey("--newPlayerId")) {
            Map<String, Object> reply = createPlayer(Long.parseLong(args.get("--newPlayerId")));
            Files.writeString(Path.of(args.getOrDefault("--outDir", "."), args.get("--newPlayerId") + ".json"), (String) reply.get("playerModel"));
            return;
        }
        if (args.containsKey("--playerModel") && args.containsKey("--commandsToApply")) {
            String state = Files.readString(Path.of(args.get("--playerModel")));
            Object commands = Json.parse(Files.readString(Path.of(args.get("--commandsToApply"))));
            long maxTimestamp = args.containsKey("--maxTimestamp") ? Math.min(new BigInteger(args.get("--maxTimestamp")).min(BigInteger.valueOf(MAX_TIMESTAMP)).longValue(), MAX_TIMESTAMP) : MAX_TIMESTAMP;
            Map<String, Object> reply = simulate(state, commands, maxTimestamp);
            Object model = reply.remove("playerModel");
            if (model != null) Files.writeString(Path.of(args.getOrDefault("--output", "result.json")), (String) model);
            System.out.println(write(reply));
            System.exit(Boolean.TRUE.equals(reply.get("ok")) ? 0 : 1);
        }
        System.err.println("usage: see ledger/java/src/ledger/Worker.java");
        System.exit(2);
    }
}
