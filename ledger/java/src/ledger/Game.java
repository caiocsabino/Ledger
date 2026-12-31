package ledger;

import java.util.Map;

/** Registry implemented by the generated code for one game. */
public interface Game {
    LedgerModel createModel(long modelId, long now);
    LedgerModel loadModel(Map<String, Object> state);
    /** Parses a command (header + body); throws JsonError on any malformed or out-of-range field. */
    LedgerCommand createCommand(Map<String, Object> json);
    boolean isCheat(String commandId);
}
