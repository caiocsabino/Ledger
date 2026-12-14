package ledger;

public interface LedgerListener {
    void onLedgerEvent(String eventId, LedgerNotification notification);
}
