package ledger;

/** The server's rules for a session (generated from the game's referee, which only the server builds). */
public interface Referee {
    /** How many players a session has (matchmaking groups this many). */
    int seats();
    /** May the player in this seat act now (for example: is it its turn). */
    boolean canAct(LedgerModel session, int seat);
    /** "ongoing" while the session goes on, then a label for how it ended. */
    String result(LedgerModel session);
}
