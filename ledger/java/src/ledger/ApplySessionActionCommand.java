package ledger;

import java.util.Map;

/**
 * Applies an action the server accepted (m_action, a session command with its own header) to the player's copy of the
 * session; m_seat is the player who made it. Fails, changing nothing, if the action does not execute.
 */
public final class ApplySessionActionCommand extends LedgerCommand {
    public static final String COMMAND_ID = "ApplySessionAction";
    private final Game game;
    private final long sessionId;
    private final int seat;
    private final LedgerSessionCommand action;

    public ApplySessionActionCommand(Game game, long playerId, long sessionId, int seat, LedgerSessionCommand action) {
        super(playerId, COMMAND_ID); this.game = game; this.sessionId = sessionId; this.seat = seat; this.action = action;
    }

    public String serialize() {
        return headerJson() + ",\"m_sessionID\":" + sessionId + ",\"m_seat\":" + seat + ",\"m_action\":" + action.serialize() + "}";
    }

    static ApplySessionActionCommand fromJson(Game game, Map<String, Object> d, LedgerSessionCommand action) {
        Lrl.onlyKeys(d, "m_modelID", "m_timestamp", "m_sequenceNumber", "m_commandID", "m_sessionID", "m_seat", "m_action");
        ApplySessionActionCommand c = new ApplySessionActionCommand(game, 0, Lrl.toUint32(Lrl.req(d, "m_sessionID")), Lrl.toInt(Lrl.req(d, "m_seat")), action);
        c.restoreHeader(d);
        return c;
    }

    @Override protected boolean run(LedgerModel model, long ts, long seq) {
        if (!(model instanceof LedgerPlayerModel)) return false;
        LedgerPlayerModel player = (LedgerPlayerModel) model;
        LedgerPlayerModel.SessionEntry entry = player.findSession(sessionId);
        if (entry == null || seat < 0 || seat >= entry.getPlayers().size()) return false;
        // the action runs on a copy: if it fails the session stays as it was
        LedgerModel session = game.loadSession(Lrl.obj(Json.parse(entry.model.serialize())));
        LedgerManager manager = new LedgerManager();
        manager.initializeWithModel(session);
        action.setSeat(seat);
        if (manager.issueCommandEx(action, action.getTimestamp(), action.getSequenceNumber()) != IssueResult.EXECUTED) return false;
        entry.model = session;
        if (!player.sessionChangedHook(session, entry.seat)) player.sessions.remove(entry);
        return true;
    }
}
