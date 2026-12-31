package ledger;

public abstract class LedgerCommand {
    private long modelId, timestamp, sequence = -1;
    private final String commandId;

    protected LedgerCommand(long modelId, String commandId) { this.modelId = modelId; this.commandId = commandId; }

    public String getCommandId() { return commandId; }
    public long getModelId() { return modelId; }
    public long getTimestamp() { return timestamp; }
    public long getSequenceNumber() { return sequence; }

    public abstract String serialize();

    /** Used by the registry when parsing a command from the wire. */
    protected final void setHeader(long modelId, long timestamp, long sequence) {
        this.modelId = modelId; this.timestamp = timestamp; this.sequence = sequence;
    }

    /** Reads the header of a command JSON (throws JsonError). */
    protected final void restoreHeader(java.util.Map<String, Object> d) {
        long id = Lrl.toUint32(Lrl.req(d, "m_modelID")), ts = Lrl.toLong(Lrl.req(d, "m_timestamp")), seq = Lrl.toLong(Lrl.req(d, "m_sequenceNumber"));
        if (ts < 0 || seq < -1) throw new JsonError("bad command header");
        setHeader(id, ts, seq);
    }

    protected final String headerJson() {
        return "{\"m_modelID\":" + modelId + ",\"m_timestamp\":" + timestamp + ",\"m_sequenceNumber\":" + sequence
            + ",\"m_commandID\":" + Lrl.jsonStr(commandId);
    }

    /** Package-private: only the manager runs commands. */
    protected abstract boolean run(LedgerModel model, long timestamp, long sequence);

    final void stamp(long ts, long seq) { timestamp = ts; sequence = seq; }
}
