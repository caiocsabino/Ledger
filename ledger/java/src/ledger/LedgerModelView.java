package ledger;

/** What clients may touch: reads and listener registration. Generated views extend it with the game's const methods. */
public interface LedgerModelView {
    long getModelId();
    long getTimestamp();
    long getTotalCommandsExecuted();
    void addListener(LedgerListener l);
    void removeListener(LedgerListener l);
}
