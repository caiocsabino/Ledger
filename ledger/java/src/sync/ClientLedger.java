package sync;

import ledger.*;
import java.util.*;
import java.util.function.BiFunction;

/** Client side: executes commands locally, remembers them, syncs in batches; resyncs from the server on mismatch. */
public final class ClientLedger {
    public interface Transport { Server.Response call(String method, String path, String body); }

    private final Game game;
    private final Transport transport;
    public final long modelId;
    private LedgerManager mgr = new LedgerManager();
    private LedgerModel model;
    private final List<LedgerCommand> unsent = new ArrayList<>();
    private final List<LedgerListener> listeners = new ArrayList<>();
    public int resyncs;
    public List<String> lastResults = new ArrayList<>();

    public ClientLedger(Game game, Transport t, long modelId) { this.game = game; this.transport = t; this.modelId = modelId; }

    public Transport transport() { return transport; }
    public LedgerModelView view() { return mgr.getModel(); }
    public LedgerModel rawModelForHash() { return model; }

    public void addListener(LedgerListener l) { listeners.add(l); if (model != null) view().addListener(l); }

    public void connect(long now) {
        Server.Response r = transport.call("POST", "/new", "{\"modelId\":" + modelId + ",\"timestamp\":" + now + "}");
        if (r.status == 409) r = transport.call("GET", "/state?model=" + modelId, "");
        if (r.status != 200) throw new IllegalStateException("connect failed: " + r.body);
        load(r.body);
    }

    private void load(String text) {
        Map<String, Object> d = Lrl.obj(Json.parse(text));
        model = game.loadModel(Lrl.obj(d.get("state")));
        mgr = new LedgerManager();
        mgr.initializeWithModel(model);
        unsent.clear();
        for (LedgerListener l : listeners) view().addListener(l);
    }

    public int issue(LedgerCommand c, long ts) {
        int r = mgr.issueCommandEx(c, ts, -1);
        if (IssueResult.consumesSequenceNumber(r)) unsent.add(c);
        return r;
    }

    /** @param order optional reorder of the batch, dup resend the first command, tamper = bogus client hash */
    public boolean sync(Random shuffle, boolean dup, boolean tamper) {
        List<LedgerCommand> cmds = new ArrayList<>(unsent);
        if (shuffle != null) Collections.shuffle(cmds, shuffle);
        if (dup && !cmds.isEmpty()) cmds.add(cmds.get(0));
        StringBuilder b = new StringBuilder("{\"modelId\":" + modelId + ",\"commands\":[");
        for (int i = 0; i < cmds.size(); i++) { if (i > 0) b.append(','); b.append(cmds.get(i).serialize()); }
        b.append("],\"clientSeq\":").append(model.getTotalCommandsExecuted()).append(",\"clientHash\":\"")
         .append(tamper ? "deadbeefdeadbeef" : Hash.fnv(model.serialize())).append("\"}");
        Server.Response r = transport.call("POST", "/sync", b.toString());
        if (r.status != 200) throw new IllegalStateException("sync failed: " + r.body);
        Map<String, Object> d = Lrl.obj(Json.parse(r.body));
        lastResults.clear();
        for (Object o : Lrl.toList(d.get("results"))) { Map<String, Object> m = Lrl.obj(o); lastResults.add(m.get("seq") + ":" + m.get("status")); }
        if (Boolean.TRUE.equals(d.get("inSync"))) { unsent.clear(); return true; }
        resync();
        return false;
    }

    public void resync() {
        Server.Response r = transport.call("GET", "/state?model=" + modelId, "");
        if (r.status != 200) throw new IllegalStateException("resync failed");
        load(r.body);
        resyncs++;
    }
}
