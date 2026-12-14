package sync;

import ledger.*;
import java.util.*;

/** One hosted game: the authoritative model, its ledger manager, the command history and the reorder buffer. */
public final class ServerSession {
    public static final class Result {
        public final long seq; public final String status;
        Result(long seq, String status) { this.seq = seq; this.status = status; }
    }

    private final Game game;
    private final Policy policy;
    final LedgerModel model;
    private final LedgerManager mgr = new LedgerManager();
    private final List<String> history = new ArrayList<>();
    private final TreeMap<Long, LedgerCommand> pending = new TreeMap<>();

    public ServerSession(Game game, long modelId, long now, Policy policy) {
        this.game = game; this.policy = policy;
        model = game.createModel(modelId, now);
        mgr.initializeWithModel(model);
        mgr.setMaxAcceptedTimestamp(policy.maxTimestamp);
    }

    public long seq() { return model.getTotalCommandsExecuted(); }
    public String stateJson() { return model.serialize(); }
    public String hash() { return Hash.fnv(stateJson()); }

    private static final String[] REASONS = {"", "", "no model", "model mismatch", "timestamp regression", "timestamp too large", "sequence mismatch"};

    private String issue(LedgerCommand c) {
        int r = mgr.issueCommandEx(c, c.getTimestamp(), c.getSequenceNumber());
        if (r == IssueResult.EXECUTED || r == IssueResult.FAILED) {
            history.add(c.serialize());
            return r == IssueResult.EXECUTED ? "executed" : "failed";
        }
        return "rejected:" + REASONS[r];
    }

    private String submit(LedgerCommand c, List<Result> drained) {
        long seq = c.getSequenceNumber(), cur = seq();
        if (seq < cur) return history.get((int) seq).equals(c.serialize()) ? "duplicate" : "conflict";
        if (seq > cur) {
            LedgerCommand old = pending.get(seq);
            if (old != null) return old.serialize().equals(c.serialize()) ? "duplicate" : "conflict";
            if (pending.size() >= policy.maxPending) return "rejected:pending buffer full";
            pending.put(seq, c);
            return "buffered";
        }
        String st = issue(c);
        boolean ran = st.equals("executed") || st.equals("failed");
        while (ran && pending.containsKey(seq())) {
            LedgerCommand n = pending.remove(seq());
            drained.add(new Result(n.getSequenceNumber(), issue(n)));
        }
        return st;
    }

    /** Returns the response body, or throws IllegalArgumentException(message) for a 400. */
    public synchronized String sync(Map<String, Object> body) {
        Object cmds = body.get("commands");
        if (!(cmds instanceof List) || ((List<?>) cmds).size() > policy.maxBatch)
            throw new IllegalArgumentException("commands must be an array of at most " + policy.maxBatch);
        List<Result> results = new ArrayList<>();
        for (Object raw : (List<?>) cmds) {
            if (!(raw instanceof Map)) { results.add(new Result(-1, "invalid:command must be an object")); continue; }
            LedgerCommand c;
            try {
                @SuppressWarnings("unchecked") Map<String, Object> m = (Map<String, Object>) raw;
                c = game.createCommand(m);
            } catch (JsonError e) { results.add(new Result(-1, "invalid:" + e.getMessage())); continue; }
            if (c == null) { results.add(new Result(-1, "invalid:unknown command id")); continue; }
            if (game.isCheat(c.getCommandId()) && !policy.allowCheats) { results.add(new Result(c.getSequenceNumber(), "rejected:cheat command")); continue; }
            if (c.getSequenceNumber() < 0) { results.add(new Result(c.getSequenceNumber(), "invalid:missing sequence")); continue; }
            List<Result> drained = new ArrayList<>();
            results.add(new Result(c.getSequenceNumber(), submit(c, drained)));
            results.addAll(drained);
        }
        long seq = seq(); String h = hash();
        Object cs = body.get("clientSeq"), ch = body.get("clientHash");
        boolean inSync = cs instanceof Long && (Long) cs == seq && h.equals(ch);
        StringBuilder b = new StringBuilder("{\"ok\":true,\"seq\":" + seq + ",\"hash\":\"" + h + "\",\"inSync\":" + inSync + ",\"results\":[");
        for (int i = 0; i < results.size(); i++) {
            if (i > 0) b.append(',');
            b.append("{\"seq\":").append(results.get(i).seq).append(",\"status\":").append(Lrl.jsonStr(results.get(i).status)).append('}');
        }
        return b.append("]}").toString();
    }
}
