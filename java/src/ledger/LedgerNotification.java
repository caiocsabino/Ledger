package ledger;

/** Base of generated notifications. Carries a read-only view of the model. */
public abstract class LedgerNotification {
    private final String id;
    private final LedgerModelView model;

    protected LedgerNotification(String id, LedgerModelView model) { this.id = id; this.model = model; }

    public String getId() { return id; }
    public LedgerModelView getModel() { return model; }
    /** Canonical one-line description, identical across the C++/Java/Python ports. */
    public abstract String describe();
}
