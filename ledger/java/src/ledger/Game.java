package ledger;

import java.util.Map;

/** What a game gives the framework: implemented by the generated GameLogic (GameLogic.GAME). */
public abstract class Game {
    public abstract String defaultDataJson();
    /** Loads a data version's values (throws JsonError). */
    public abstract void loadData(Map<String, Object> data);
    /** A new player, initialSetup already called. */
    public abstract LedgerPlayerModel createPlayer(long playerId);
    public abstract LedgerPlayerModel loadPlayer(Map<String, Object> state);
    /** One of the game's own player commands, or null if the ID is not one of them (throws JsonError). */
    public abstract LedgerCommand createGameCommand(Map<String, Object> json);

    public boolean hasSessions() { return false; }
    public LedgerModel createSession(long sessionId, int seats) { return null; }
    public LedgerModel loadSession(Map<String, Object> state) { throw new JsonError("this game has no sessions"); }
    /** One of the session commands, or null if the ID is not one of them (throws JsonError). */
    public LedgerSessionCommand createSessionCommand(Map<String, Object> json) { throw new JsonError("this game has no sessions"); }

    /** An invalid command whose message is complete (the worker reports it as it is, like the C++ and Python ones). */
    public static final class CommandError extends JsonError {
        public CommandError(String message) { super(message); }
    }

    /** Any player command, the built-in ones and the game's: null if the ID is unknown, throws JsonError if it is invalid. */
    public final LedgerCommand createCommand(Map<String, Object> d) {
        String id = Lrl.toStr(Lrl.req(d, "m_commandID"));
        if (id.equals(SelectDataAndVersionCommand.COMMAND_ID)) return SelectDataAndVersionCommand.fromJson(d);
        if (id.equals(JoinSessionCommand.COMMAND_ID)) return JoinSessionCommand.fromJson(this, d);
        if (id.equals(ApplySessionActionCommand.COMMAND_ID)) {
            LedgerSessionCommand action;
            try { action = createSessionCommand(Lrl.obj(Lrl.req(d, "m_action"))); }
            catch (CommandError e) { throw e; }
            catch (JsonError e) { throw new CommandError("m_action: command invalid: " + e.getMessage()); }
            if (action == null) throw new CommandError("m_action: unknown command id");
            return ApplySessionActionCommand.fromJson(this, d, action);
        }
        return createGameCommand(d);
    }
}
