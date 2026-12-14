package ledger;

/** Outcome of LedgerManager.issueCommandEx (same values as the C++ LedgerManager::IssueResult). */
public final class IssueResult {
    private IssueResult() {}
    public static final int EXECUTED = 0, FAILED = 1, REJECTED_NO_MODEL = 2, REJECTED_MODEL_MISMATCH = 3,
        REJECTED_TIMESTAMP_REGRESSION = 4, REJECTED_TIMESTAMP_TOO_LARGE = 5, REJECTED_SEQUENCE_MISMATCH = 6;

    public static boolean consumesSequenceNumber(int r) { return r == EXECUTED || r == FAILED; }
}
