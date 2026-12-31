package ledger;

/** Base of the commands of a session model. The seat is the player who acts (set before the command runs). */
public abstract class LedgerSessionCommand extends LedgerCommand {
    private int seat;

    protected LedgerSessionCommand(long sessionId, String commandId) { super(sessionId, commandId); }

    public int getSeat() { return seat; }
    public void setSeat(int seat) { this.seat = seat; }
}
