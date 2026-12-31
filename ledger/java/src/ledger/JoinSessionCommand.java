package ledger;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;

/** The player joins a session the server created (m_players: the players in seat order, the player among them). */
public final class JoinSessionCommand extends LedgerCommand {
    public static final String COMMAND_ID = "JoinSession";
    private final Game game;
    private final long sessionId;
    private final List<Long> players;

    public JoinSessionCommand(Game game, long playerId, long sessionId, List<Long> players) {
        super(playerId, COMMAND_ID); this.game = game; this.sessionId = sessionId; this.players = new ArrayList<>(players);
    }

    public String serialize() {
        StringBuilder b = new StringBuilder(headerJson()).append(",\"m_sessionID\":").append(sessionId).append(",\"m_players\":[");
        for (int i = 0; i < players.size(); i++) { if (i > 0) b.append(','); b.append(players.get(i)); }
        return b.append("]}").toString();
    }

    static JoinSessionCommand fromJson(Game game, Map<String, Object> d) {
        Lrl.onlyKeys(d, "m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_sessionID", "m_players");
        List<Long> players = new ArrayList<>();
        for (Object p : Lrl.toList(Lrl.req(d, "m_players"))) players.add(Lrl.toUint32(p));
        JoinSessionCommand c = new JoinSessionCommand(game, 0, Lrl.toUint32(Lrl.req(d, "m_sessionID")), players);
        c.restoreHeader(d);
        return c;
    }

    @Override protected boolean run(LedgerModel model, long ts, long seq) {
        if (!(model instanceof LedgerPlayerModel) || !game.hasSessions()) return false;
        LedgerPlayerModel player = (LedgerPlayerModel) model;
        if (player.findSession(sessionId) != null || players.isEmpty() || players.size() > 1024) return false;
        if (new HashSet<>(players).size() != players.size()) return false;
        int seat = players.indexOf(player.getModelId());
        if (seat < 0) return false;
        LedgerModel session = game.createSession(sessionId, players.size());
        if (session == null) return false;
        player.sessions.add(new LedgerPlayerModel.SessionEntry(sessionId, seat, players, session));
        player.sessionJoinedHook(session, seat);
        return true;
    }
}
