package ledger;

import java.util.ArrayList;
import java.util.List;

/** Base of generated models. Mutating members are protected/package-private; clients only ever get {@link #view()}. */
public abstract class LedgerModel {
    private long modelId, timestamp, total;
    private final List<LedgerListener> listeners = new ArrayList<>();

    public long getModelId() { return modelId; }
    public long getTimestamp() { return timestamp; }
    public long getTotalCommandsExecuted() { return total; }
    public abstract LedgerModelView view();
    /** Canonical JSON of the whole model (ledger header first). */
    public abstract String serialize();

    protected final void addListener(LedgerListener l) { listeners.add(l); }
    protected final void removeListener(LedgerListener l) { listeners.remove(l); }

    protected final void notifyClients(LedgerNotification n) {
        for (LedgerListener l : new ArrayList<>(listeners)) l.onLedgerEvent(n.getId(), n);
    }

    protected final void restoreLedger(long modelId, long timestamp, long total) {
        this.modelId = modelId; this.timestamp = timestamp; this.total = total;
    }

    /** Reads the ledger header of a model JSON (throws JsonError). */
    protected final void restoreLedgerFrom(java.util.Map<String, Object> d) {
        long id = Lrl.toUint32(Lrl.req(d, "m_modelID")), ts = Lrl.toLong(Lrl.req(d, "m_timestamp")), n = Lrl.toLong(Lrl.req(d, "m_totalCommandsExecuted"));
        if (ts < 0 || n < 0) throw new JsonError("bad ledger header");
        restoreLedger(id, ts, n);
    }

    protected final String ledgerJsonPrefix() {
        return "{\"m_modelID\":" + modelId + ",\"m_timestamp\":" + timestamp + ",\"m_totalCommandsExecuted\":" + total;
    }

    // package-private: only LedgerManager advances the ledger
    final void commit(long ts, boolean ok) { total++; if (ok) timestamp = ts; }
}
