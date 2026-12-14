package sync;

public final class Policy {
    public boolean allowCheats = false;
    public long maxTimestamp = 10_000_000_000_000L;
    public int maxBatch = 1000, maxPending = 256, maxBody = 1 << 20;
}
