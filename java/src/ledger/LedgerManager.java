package ledger;

public final class LedgerManager {
    private static final long MAX_U64 = -1L; // unsigned compare not needed: timestamps are validated < 2^63
    private LedgerModel model;
    private long maxAcceptedTimestamp = Long.MAX_VALUE - 1;

    public void initializeWithModel(LedgerModel m) { model = m; }
    public LedgerModelView getModel() { return model == null ? null : model.view(); }
    public void setMaxAcceptedTimestamp(long v) { maxAcceptedTimestamp = v; }

    /** @param expectedSequence -1 = do not check. */
    public int issueCommandEx(LedgerCommand command, long timestamp, long expectedSequence) {
        if (command == null || model == null) return IssueResult.REJECTED_NO_MODEL;
        if (command.getModelId() != model.getModelId()) return IssueResult.REJECTED_MODEL_MISMATCH;
        if (timestamp < model.getTimestamp()) return IssueResult.REJECTED_TIMESTAMP_REGRESSION;
        if (timestamp > maxAcceptedTimestamp || timestamp < 0 || timestamp == Long.MAX_VALUE) return IssueResult.REJECTED_TIMESTAMP_TOO_LARGE;
        long seq = model.getTotalCommandsExecuted();
        if (expectedSequence != -1 && expectedSequence != seq) return IssueResult.REJECTED_SEQUENCE_MISMATCH;
        command.stamp(timestamp, seq);
        boolean ok = command.run(model, timestamp, seq);
        model.commit(timestamp, ok);
        return ok ? IssueResult.EXECUTED : IssueResult.FAILED;
    }

    public boolean issueCommand(LedgerCommand c, long ts) { return issueCommandEx(c, ts, -1) == IssueResult.EXECUTED; }
}
