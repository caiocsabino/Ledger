package ledger;

import java.util.Map;

/** Switches the player to another data and logic version; the worker that runs it stops after it. */
public final class SelectDataAndVersionCommand extends LedgerCommand {
    public static final String COMMAND_ID = "SelectDataAndVersion";
    private final String data, version;

    public SelectDataAndVersionCommand(long playerId, String data, String version) {
        super(playerId, COMMAND_ID); this.data = data; this.version = version;
    }

    public String getData() { return data; }
    public String getVersion() { return version; }

    public String serialize() {
        return headerJson() + ",\"m_data\":" + Lrl.jsonStr(data) + ",\"m_version\":" + Lrl.jsonStr(version) + "}";
    }

    static SelectDataAndVersionCommand fromJson(Map<String, Object> d) {
        Lrl.onlyKeys(d, "m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_data", "m_version");
        SelectDataAndVersionCommand c = new SelectDataAndVersionCommand(0, Lrl.toStr(Lrl.req(d, "m_data")), Lrl.toStr(Lrl.req(d, "m_version")));
        c.restoreHeader(d);
        return c;
    }

    @Override protected boolean run(LedgerModel model, long ts, long seq) {
        if (!(model instanceof LedgerPlayerModel) || data.isEmpty() || version.isEmpty()) return false;
        ((LedgerPlayerModel) model).selectDataAndVersion(data, version);
        return true;
    }
}
