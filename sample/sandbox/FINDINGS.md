# Ledger review (ledger core + original game model)

Items marked **[demo]** are reproduced by `build/stress_tests` (F-numbers match its output).

## Status
**Fixed:** F1 (null model), F2 (model id), F3 (sequence desync: new `IssueCommandEx` returns `IssueResult`; `Rejected*` never consume a sequence number, optional expected-sequence check), F4 (seq -1 is written as a signed integer and round-trips; default ctor initialises every field), F6 (timestamps: `UINT64_MAX` always refused, `SetMaxAcceptedTimestamp` ceiling), F7 (serialisation moved to cpp2json: `ledger::LoadStrict` rejects missing, mistyped, out-of-range and unknown fields and never asserts), F8 (virtual destructors), F9 (`RemoveListener` of an unknown listener returns `nullptr`; `NotifyClients` iterates a copy). Random numbers: the framework's `det::Random` (`cpp/include/ledger/DeterministicRandom.h`) replaces the original `GameRandom` (MT19937 + integer range mapping, no `std::uniform_int_distribution`, bounded replay on restore); the sandbox's player simulation uses it too, so the golden state hash no longer depends on the standard library. **Still open:** F5, F8 leftovers (manager stubs), F10, F11 and the game-model items below.

## Ledger core (cpp/include/ledger, cpp/src)
| # | Severity | Finding |
|---|---|---|
| F1 [demo] | High | `LedgerManager::IssueCommand` dereferences `m_model` (`m_model->GetTimestamp()`) *before* the `m_model == nullptr` check → crash. |
| F2 [demo] | High | Manager never checks `command->GetModelID()` against the model; a command for another player is applied. Commands use `static_pointer_cast` to the game model (UB if the type is wrong); sandbox uses `dynamic_cast`. |
| F3 [demo] | High | Sequence numbers are assigned by the manager (`= totalCommandsExecuted`), so the client's own number is never validated. A failed command consumes a number, but a timestamp-rejected command returns early and does not → a replay/offline log that omits either kind desyncs permanently. Clients must log every command that bumped the counter; servers must treat regressions as protocol errors. |
| F4 [demo] | Medium | Unsent command has seq -1, written with `Uint64` (18446744073709551615) but read with `IsInt64` → doesn't round-trip. Default ctor `LedgerCommand()` leaves `m_modelID`/`m_sequenceNumber` uninitialised. |
| F5 [demo] | Medium | `AddListener/RemoveListener/ClearListeners` are `const` + `mutable m_listeners`: any holder of a `const` model can wipe every other listener (visuals can silence each other / game UI). |
| F6 [demo] | High | Timestamps are caller-supplied and unbounded: one command with `ts = UINT64_MAX` freezes the model (every later command is rejected) and lets time-based rewards be claimed early. Server must bound timestamps vs its clock (sandbox: `maxFutureSkewSeconds`). |
| F7 | Medium | `CustomDeserialization` of models/commands silently ignores missing or mistyped fields (leaves defaults). The old serializer's `DeserializeRootObject` only `assert(false)`ed on parse errors → in release builds a malformed network body continued with a broken document. |
| F8 | Low | `~LedgerCommand`, `~LedgerNotification`, `~LedgerNotificationListener` are non-virtual (ok only because `shared_ptr` captures the deleter). `GetCurrentTimestamp()` always returns 0. `InitializeFromSerializedString` is a stub; `CreateModelFromSerializedString` calls a non-existent `Deserialize`. `ReleaseModel` leaves null map entries. |
| F9 [demo] | Medium | `RemoveListener` dereferences/erases `end()` when the listener isn't registered (UB). `NotifyClients` iterates `m_listeners` while callbacks may add/remove listeners (iterator invalidation). |
| F10 | High | No thread safety anywhere (manager, model, listeners). Server must serialize per player (sandbox: per-session mutex). |
| F11 | Info | "Only commands mutate" is enforced by `const` access + `friend` only. It holds at compile time (17 compile-fail checks) but is bypassable with `const_pointer_cast`, and every public mutator on the model is callable by whoever holds a non-const pointer (notifications are built from non-const `shared_ptr<GamePlayerModel>`). |

## Original game model (not part of this repository) — determinism and exploit risks
* `MODEL_PRODUCTION` is commented out in `GameModelMacros.h`: `GameCheatCommand` (level skip, coins, seed) is compiled in. Server must reject cheat commands and `CHEAT_/DEBUG_` paths must not exist in server builds.
* `GameRandom`: `std::uniform_int_distribution` (used when reseeding, and under `USE_UNIFORM_DISTRIBUTION`) is implementation-defined → libc++ (iOS) vs libstdc++/MSVC (server/Android) can diverge. `abs(Seed)` is UB for INT_MIN; `max - min + 1 <= 0` → modulo by zero.
* `TimeBasedRewardCollected`: if probabilities sum < 1, `index == size` → `.at()` throws out_of_range. `HasTimeBasedReward` underflows (unsigned) if `last > now`. Label typo `GamePlayerModel:AnalyticsSourceCurrency`.
* `IAPPurchaseCompleted`: no receipt validation or de-duplication (same receipt/payload replayed = free coins); `float price`; coins are `double` (FP determinism and `int32_t(m_coins)` truncation in `CanPurchasePowerUp`).
* `AddOrConsumePowerUp`: `value + delta` can overflow int32 (UB), silent clamp at 0.
* `SetLatestLoginInfo`: with `MaxLoginInfosToStore == 1` the just-added entry is erased; duplicates evict the oldest entry.
* `GamePlayerModel::SetTimestamp`: `dt` computed after the set (always 0, dead code). Model methods call static analytics (`AnalyticsCustomEvent`) = side effects inside the deterministic model; stub them on the server.
* `GameWordInputCommand`/`GameActionOnGridCommand` dereference `GetCurrentLevel()` without null check; `GameCheatCommand` has `totalLevels - 1` underflow.
* Commands store client-only results (`m_addedBlocks`, …) written during `Execute`; they are not serialized, so a server replay never has them.

## Sandbox (what was built)
`Shared/` model, 7 commands, 4 notifications (all derive from the framework classes in `cpp/include/ledger`), sequencing/verification layer (`SandboxSync`), HTTP server (`ledger/MiniHttp.h`, `SandboxService`). `Server/main.cpp`, `Client/main.cpp`, `Tests/`.
Sync protocol: each batch = `firstSeq`, commands (with seq + timestamp), the state after the last command and its hash. The server buffers out-of-order commands, executes only when contiguous, and compares against the claimed state when it reaches that sequence number. Duplicates are ignored; conflicting duplicates, gaps, cheat/unknown/foreign commands, backwards or future timestamps, oversized batches and pending floods are rejected atomically.
Transport is plain HTTP on loopback (no TLS library is bundled); terminate TLS in a reverse proxy or swap `MiniHttp` for an OpenSSL-backed one.
