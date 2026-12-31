package ledger;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.Function;

/**
 * Base of a game's player model: the logic and data versions that created it and that it uses now, and the
 * multiplayer sessions it is in. JSON: the ledger header, m_createdLogicVersion, m_createdDataVersion, m_logicVersion,
 * m_dataVersion, m_sessions: [{"id", "seat", "players", "model"}], then the game's fields.
 */
public abstract class LedgerPlayerModel extends LedgerModel {
    /** A multiplayer session the player is in: its own copy of the session model every player of it shares. */
    public static final class SessionEntry {
        public final long id;
        public final int seat;
        private final List<Long> players;
        LedgerModel model;

        SessionEntry(long id, int seat, List<Long> players, LedgerModel model) {
            this.id = id; this.seat = seat; this.players = new ArrayList<>(players); this.model = model;
        }

        public List<Long> getPlayers() { return new ArrayList<>(players); }
        public LedgerModelView getModel() { return model.view(); }
    }

    private String createdLogicVersion = "", createdDataVersion = "", logicVersion = "", dataVersion = "";
    final List<SessionEntry> sessions = new ArrayList<>();

    public String getCreatedLogicVersion() { return createdLogicVersion; }
    public String getCreatedDataVersion() { return createdDataVersion; }
    public String getLogicVersion() { return logicVersion; }
    public String getDataVersion() { return dataVersion; }
    public List<SessionEntry> getSessions() { return new ArrayList<>(sessions); }

    /** Called once, when the server creates the player. */
    public final void initVersions(String logic, String data) {
        createdLogicVersion = logicVersion = logic;
        createdDataVersion = dataVersion = data;
    }

    public final SessionEntry findSession(long id) {
        for (SessionEntry e : sessions) if (e.id == id) return e;
        return null;
    }

    final void selectDataAndVersion(String data, String version) { dataVersion = data; logicVersion = version; }

    /** The game's rules for its sessions (generated from sessionJoined / sessionChanged). */
    protected void sessionJoinedHook(LedgerModel session, int seat) {}

    /** After every action in one of the player's sessions; false removes the session from the player. */
    protected boolean sessionChangedHook(LedgerModel session, int seat) { return true; }

    protected final String playerJsonPrefix() {
        StringBuilder b = new StringBuilder(ledgerJsonPrefix());
        b.append(",\"m_createdLogicVersion\":").append(Lrl.jsonStr(createdLogicVersion));
        b.append(",\"m_createdDataVersion\":").append(Lrl.jsonStr(createdDataVersion));
        b.append(",\"m_logicVersion\":").append(Lrl.jsonStr(logicVersion));
        b.append(",\"m_dataVersion\":").append(Lrl.jsonStr(dataVersion));
        b.append(",\"m_sessions\":[");
        for (int i = 0; i < sessions.size(); i++) {
            SessionEntry e = sessions.get(i);
            if (i > 0) b.append(',');
            b.append("{\"id\":").append(e.id).append(",\"seat\":").append(e.seat).append(",\"players\":[");
            for (int p = 0; p < e.players.size(); p++) { if (p > 0) b.append(','); b.append(e.players.get(p)); }
            b.append("],\"model\":").append(e.model.serialize()).append('}');
        }
        return b.append(']').toString();
    }

    protected final void restorePlayer(Map<String, Object> d, Function<Map<String, Object>, LedgerModel> loadSession) {
        restoreLedgerFrom(d);
        createdLogicVersion = Lrl.toStr(Lrl.req(d, "m_createdLogicVersion"));
        createdDataVersion = Lrl.toStr(Lrl.req(d, "m_createdDataVersion"));
        logicVersion = Lrl.toStr(Lrl.req(d, "m_logicVersion"));
        dataVersion = Lrl.toStr(Lrl.req(d, "m_dataVersion"));
        sessions.clear();
        for (Object o : Lrl.toList(Lrl.req(d, "m_sessions"))) {
            Map<String, Object> s = Lrl.obj(o);
            Lrl.onlyKeys(s, "id", "seat", "players", "model");
            List<Long> players = new ArrayList<>();
            for (Object p : Lrl.toList(Lrl.req(s, "players"))) players.add(Lrl.toUint32(p));
            SessionEntry e = new SessionEntry(Lrl.toUint32(Lrl.req(s, "id")), Lrl.toInt(Lrl.req(s, "seat")), players,
                                              loadSession.apply(Lrl.obj(Lrl.req(s, "model"))));
            if (e.seat < 0 || e.seat >= players.size() || e.model.getModelId() != e.id) throw new JsonError("bad session");
            sessions.add(e);
        }
    }
}
