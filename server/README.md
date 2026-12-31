# Game server

Python server for any game whose rules are written in LRL (the Ledger Rules Language, see `generator/README.md`).
It knows nothing about the game: `game_chess/` is a sample, and the tests also run it on `tests/game_tally/` (a
3-player game). It:

* builds one **worker** for every **game logic version x data version** when it starts, from the game's generated
  code (`<game>/generated/<runtime>/{logic,data,server}`, made by `build_models.sh`), in C++, Java or Python
  (`LEDGER_RUNTIME`; every worker speaks the same protocol and gives the same bytes), and a JSON of each data;
* creates players: unique ID, A/B-selected data, the latest logic version (both recorded in the player model);
* verifies syncs: replays the client's cached commands from the stored state in the right worker and compares
  the result with the state the client sent. A mismatch flags the player;
* follows `SelectDataAndVersion` commands: the state is saved, and the remaining commands continue in the worker
  of the new version and data;
* matchmaking: groups as many players as the game's referee has seats (seats in queue order), only players on
  the same logic and data version;
* referees **multiplayer sessions**: it keeps its own copy of every session (the game's `session model`), checks
  each posted action with it and with the game's `referee` (written by the game designer in `<game>/server/`),
  stores it, and only then sends it to the session's players. At sync, the players' session commands must match
  those records (see below).

## Run

```
./build_models.sh --pathToGameLogic game_chess --all   # the game's LRL rules -> game_chess/generated (committed)
docker compose up --build -d          # from the repository root; the first start builds the workers (about a minute)
curl -X POST localhost:8080/players
```

SQLite and the built workers live in the `server-data` volume, Redis in `redis-data`. The image has no game: the
game folder is mounted read-only at `/app/game` (`LEDGER_GAME_PATH`, by default `./game_chess`). To publish a new
logic or data version, add its LRL folder, run `build_models.sh` and `docker compose restart server`.

Settings (environment variables in `docker-compose.yml`, or `python -m ledger_server --help`):

| Variable | Default | |
|---|---|---|
| `LEDGER_NEW_PLAYER_DATA` | newest data | A/B weights, e.g. `2026_12_28:50,2026_12_29:50` (a player always lands in the same group) |
| `LEDGER_NEW_PLAYER_LOGIC` | latest logic | logic version for new players |
| `LEDGER_GAME_PATH` | `./game_chess` | the game folder the server runs (compose; `LEDGER_GAME_DIR` / `--game-dir` without Docker) |
| `LEDGER_RUNTIME` | cpp | the workers' language: `cpp`, `python` or `java` (java: build with `LEDGER_INSTALL_JAVA=1` for a JDK) |
| `LEDGER_WORKERS_PER_VERSION` | 2 | worker processes per logic + data version (requests to one process run one at a time) |
| `LEDGER_MAX_CLOCK_SKEW` | 300 | seconds a command timestamp may be ahead of the server clock |
| `LEDGER_ADMIN_TOKEN` | empty | bearer token for the `/admin` routes (replay, recovery); empty turns them off |
| `LEDGER_APPLE_AUDIENCES` | empty | Sign in with Apple: comma separated bundle ids / services ids; empty: off |
| `LEDGER_GOOGLE_AUDIENCES` | empty | Google Sign-In: comma separated OAuth client ids; empty: off |
| `LEDGER_SMTP_HOST`, `_PORT` (587), `_USER`, `_PASSWORD`, `LEDGER_EMAIL_FROM` | empty | email sign-in codes; no host: off |
| `LEDGER_DEV_IDENTITIES` | empty | `1`: the `dev` provider (trusts the client) and email codes in the reply. **Tests only** |
| `LEDGER_HTTP_PORT` | 8080 | port on the host (compose only) |

Without Docker: `pip install -r requirements.txt`, start Redis, then `python -m ledger_server --game-dir ../game_chess`
from this folder.

### On AWS EC2

Docker is the recommended way (Amazon Linux 2023):

```
sudo dnf install -y docker git && sudo systemctl enable --now docker
sudo mkdir -p /usr/local/lib/docker/cli-plugins
sudo curl -sSL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-$(uname -m) \
     -o /usr/local/lib/docker/cli-plugins/docker-compose && sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
git clone --recurse-submodules <repo> ledger && cd ledger && sudo docker compose up --build -d
```

Put it behind a load balancer with HTTPS: the API sends player tokens. Keep Redis private (it is not published by
the compose file).

## API

| | |
|---|---|
| `POST /players` | `{"device"}`: new player: `playerId`, `token`, `sessionId`, `state`, `data`, versions |
| `GET /versions`, `GET /data/<id>` | available versions, the workers' runtime and pairs; a data JSON |
| `GET /auth/providers` | the sign-in providers this server has on |
| `POST /auth/email/code` | `{"email"}`: sends a 6 digit sign-in code |
| `POST /auth/login` | `{"provider", "credential", "device", "create"}`: a new session for the player linked to the identity (`create`: make one if none) |
| `GET /players/<id>` | stored state, `sequence`, versions, `availableLogicVersion` / `availableDataVersion` |
| `GET`/`POST /players/<id>/identities`, `DELETE .../identities/<provider>` | list / link `{"provider", "credential"}` / unlink |
| `GET /players/<id>/sessions`, `DELETE .../sessions/<id \| current \| others>` | the signed-in devices; sign one (or all others) out |
| `POST /players/<id>/sync` | `{"commands": [...], "state": "<player model JSON text>"}` |
| `POST`/`DELETE /players/<id>/matchmaking` | join / leave the queue (`{"requestId"}`) |
| `GET /players/<id>/inbox?wait=20&after=<cursor>` | `session` and `action` messages (long poll), for every device |
| `GET /players/<id>/multiplayer` | the player's sessions: `players` (seat order), `seat`, versions, `actions`, `result`, `joined` |
| `GET /players/<id>/multiplayer/<session>?from=N` | a session and its `actionList` from index N: `{"index", "seat", "action"}` |
| `POST /players/<id>/multiplayer/<session>/actions` | `{"action": <session command JSON>}` (see below) |
| `GET /admin/players/<id>` | admin: stored player, flag, command storage sizes |
| `POST /admin/players/<id>/replay` | admin: rebuild the player from its creation, compare with the stored state |
| `POST /admin/players/<id>/recover` | admin: `{"reason", "revokeSessions" (true), "device"}`: a new token and the stored state |
| `POST /admin/players/<id>/identities`, `DELETE .../identities/<provider>?reason=` | admin: link `{"provider", "subject", "reason", "replace"}` / unlink |
| `GET /admin/identities/<provider>?subject=` | admin: which player an identity signs in to |

Calls on `/players/<id>/...` need `Authorization: Bearer <token>` (a session token), calls on `/admin/...` the
admin token.

### Accounts, devices and recovery

A player is its id and its stored state; **sessions** and **identities** only say who may act for it.

* **Sessions**: every device has its own token (`POST /players`, `/auth/login` or a recovery make one). The
  server keeps only its SHA-256, with the device name, where it came from and when it was last used. A device
  can be signed out (`DELETE .../sessions/<id>`, `others`, `current`) and its token stops working at once.
* **Identities**: a player links an Apple ID, a Google account or an email address it proves to have
  (`POST .../identities`); any device can then sign in with it (`POST /auth/login`) and gets its own session.
  An identity belongs to one player, a player has at most one per provider. `create: true` makes and links a
  player on the first sign-in (several devices doing that at once all get the same player).
  * `apple` / `google`: `{"idToken": "<JWT>", "nonce"?}` from Sign in with Apple / Google Sign-In on the client.
    The server checks the RS256 signature with the provider's published keys (fetched and cached), the issuer,
    the audience (the ids in the settings), the expiry and the nonce if one is sent.
  * `email`: `POST /auth/email/code` mails a code; `{"email", "code"}` is the credential. A code lasts 10
    minutes, 5 tries; at most one code every 30 seconds and 10 a day per address.
  * Another provider (Google Play Games, Game Center, Steam) is a class with `verify(credential)` in
    `identity.py` that returns the provider's stable user id.
* **Switching devices**: the device signs in, loads `GET /players/<id>` (state and `sequence`) and catches up
  from `GET .../multiplayer`, applying its own actions too (another device may have posted them). The sequence numbers
  make the commands of one device win at each position; the other gets `409 out_of_order` with
  `"sameDevice": false` and must reload, never resend the rest (its commands are built on another history and
  would be a desync). A session the player finished on a device that never synced has `joined: false`: join it
  and apply its actions, or what it gave the player is lost. Every device reads every inbox message (one cursor
  per device session).
* **Recovery** (the player lost every device and identity): support finds the player
  (`GET /admin/identities/<provider>?subject=`, or by id), checks who they are by other means, and calls
  `POST /admin/players/<id>/recover` with a reason. It returns a new token and the stored (verified) state, and
  by default signs every other device out (a lost or stolen device). Support can also link a new identity
  (`POST /admin/players/<id>/identities`) so the player signs in from then on. Every admin action is kept in
  `admin_actions` and shown by `GET /admin/players/<id>`.

### Lost requests and replies

Every call can be resent safely. A client recovers like this (`tests/ledger_client.py` does it):

* sync: a resend after a lost reply gets `409 out_of_order` with `serverSequence` and `"sameDevice": true`: drop
  the commands below it and send the rest (or nothing, if the server has them all);
* action: a resend gets `409 wrong_index` (or `session_finished` if that action ended the session): the action at
  that index in `GET .../multiplayer/<session>?from=<index>` says if it was ours;
* matchmaking: send `{"requestId": "<unique>"}` and resend the same id: it is queued once (`already_requested`);
* inbox: messages are only a wake-up. Sessions and actions are always read again from `GET .../multiplayer`.

### Replay

`POST /admin/players/<id>/replay` creates the player again with the worker of its created versions, applies
every stored command in order (following each `SelectDataAndVersion`), and compares the result with the stored
state, byte for byte. It changes nothing and can run while the player syncs (it reads one consistent snapshot).
`status` is `ok`, `mismatch` (the commands give another state) or `failed` (a command failed to load or apply,
commands are missing, or a version the player used is gone). It only proves the stored data is consistent:
a changed command that ends in the same state is not noticed. Old logic and data versions must stay as published.

Sync replies: `200 ok`; `409 out_of_order` with `serverSequence` (a resend or a gap: resend from there, not a
desync); `409 desync` (the player is now flagged); `403 flagged`; `409 unknown_version` / `logic_downgrade`
(a `SelectDataAndVersion` to a version this server does not have); `409 action_not_posted` (the sync applies one
of the player's own session actions that was never posted: post it and sync again, not a desync).

The state is the player model JSON **as text**: it is compared byte for byte, so send it exactly as the worker
or the game wrote it.

## Multiplayer sessions

A multiplayer session (a chess match, a table of a card game...) is a model that several players share: the
game's `session model`. Every player keeps a copy of it inside its own player model, and the server keeps one
more, the copy that counts. Nothing about sessions is game specific on the server: the game defines the model,
its actions (`session command`s) and its `referee`; the framework (C++, Java and Python alike) defines how
players join and apply actions; the server only stores, checks and relays.

| who | decides |
|---|---|
| the game's `session model` and `session command`s (`<game>/logic`) | what an action does, and whether it is legal |
| the game's `referee` (`<game>/server`, built only by the server) | how many seats a session has, which seat may act now, how it ended |
| the game's `player model` (`sessionJoined`, `sessionChanged`) | what a session gives the player (points...), when it is over for the player |
| the framework (`JoinSession`, `ApplySessionAction`) | how a player's copy is created and changed |
| the server (`service.py`, `game.py`) | which sessions exist, who sits where, which actions happened, in which order |

### Lifecycle

1. **Matchmaking.** `POST /players/<id>/matchmaking` puts the player in the queue of its logic + data version
   (only players on the same versions can share a session: they must run the same rules). When the queue has as
   many players as the referee's `seats()`, the oldest ones are taken at once (`cache.pop_group`, atomic) in
   queue order: the first is seat 0, the next seat 1, and so on.
2. **Creation.** The server stores the session (`mp_sessions`, `mp_players`) with those players, the versions
   and `result` `ongoing`, and pushes `{"type": "session", "sessionId", "players", "seat", "logicVersion",
   "dataVersion"}` to every player's inbox. Its own copy of the model does not exist yet: it is created with the
   game's `initialSetup(seats)` when the first action is posted.
3. **Joining.** Each player issues the built-in player command `JoinSession {m_sessionID, m_players}` with the
   players exactly as the server listed them. It adds an entry `{"id", "seat", "players", "model"}` to the
   player's `m_sessions`, with a model made by `initialSetup(seats)` (the same start as the server's copy) and
   the player's seat (its position in `m_players`), then calls the game's `sessionJoined` if it has one. It fails
   (and changes nothing) if the player is already in that session, is not in the list, or the list has duplicates.
4. **An action.** A player whose seat may act builds a session command with its header: `m_modelID` = the
   session id, `m_sequenceNumber` = the action's index (the number of actions so far: 0, 1, 2...),
   `m_timestamp`, `m_commandID` and the command's fields. It posts it, `POST .../multiplayer/<session>/actions`
   `{"action": ...}`, and the server checks and stores it (see *Verification*, below), then pushes
   `{"type": "action", "sessionId", "index", "seat"}` to every player of the session, the poster included (its
   other devices need it too). The message is only a wake-up: it carries neither the action nor any state.
5. **Applying actions.** Every player applies every action of the session, its own and the others', in index
   order, with the built-in player command `ApplySessionAction {m_sessionID, m_seat, m_action}`, where `m_action`
   is the action exactly as the server stored it (`GET .../multiplayer/<session>?from=<next index>` returns them).
   It runs the action on a copy of the player's session model with its own ledger (the action's index must be the
   next one and its timestamp not before the session's last), keeps the copy only if the action executed, and
   then calls the game's `sessionChanged(session, seat)`. A player may apply its own action before posting it or
   after (the server's reply has it); applying before is only safe in games where nobody else can take that index
   meanwhile (see *Offline players*).
6. **The end.** After each accepted action the server stores the referee's `result(session)`; once it is not
   `ongoing` the session is finished on the server and refuses further actions (`409 session_finished`). On the
   player's side the game's `sessionChanged` returns false when the session is over for it (after giving the
   points, for example) and the entry is removed from `m_sessions`. A finished session stays in the server's
   records for good: its actions are what the players' histories are checked against, now and in every replay.
7. **Syncing.** The player's `JoinSession` and `ApplySessionAction` commands reach the server with its normal
   syncs, among its other commands. A sync can come any time after the action was posted (minutes, or days for
   a player that was offline): it is checked against the stored records (see *Verification*).

The server's copy and the players' copies never exchange state: they are kept equal because all of them start
from `initialSetup(seats)` and apply the same actions, in the same order, with the same rules.

### Storage

On the server (SQLite, `storage.py`), the source of truth:

| table | one row per | columns |
|---|---|---|
| `mp_sessions` | session | `id`; `logic_version`, `data_version` (every player's, fixed at creation); `seats`; `state` (the server's copy of the session model, its JSON as the worker wrote it; empty before the first action); `actions` (how many were accepted, the next index); `last_action_ts`; `result` (the referee's, `ongoing` until the end); `created_at` |
| `mp_players` | seat of a session | `session_id`, `seat`, `player_id`; `joined` (set when a sync with the player's `JoinSession` is accepted) |
| `mp_actions` | accepted action | `session_id`, `idx` (the action's `m_sequenceNumber`); `seat`, `player_id` (who posted it); `action` (the session command JSON as the worker serialized it: what players must apply, byte for byte as JSON); `created_at` |

An action and the session state after it are written in one transaction, and only if `actions` still equals
the action's index and the session is `ongoing`: of two posts for the same index, exactly one is stored (the
other gets `409 wrong_index`). Actions that were refused are not stored anywhere.

In Redis (`cache.py`), nothing that cannot be rebuilt: the matchmaking queues (one sorted set per logic + data
version, oldest first) and each player's inbox (a stream read by every device, kept 7 days). A lost message
loses nothing: clients always read sessions and actions from `GET .../multiplayer`.

On the player's side, inside the player model (and so in every sync and every stored player state):
`m_sessions` with the sessions the player joined that are not over for it, each with its seat, its players and
the player's copy of the session model.

### Verification

Checked when an action is posted (`service.post_action`, then a worker's `applySessionAction`), so that the
other players only ever receive actions the server ran:

* the token is the player's, the player is not flagged and is in the session, and the session is `ongoing`;
* the seat is the one the session gives the player; it never comes from the request, so a player cannot act for
  another one;
* the index is the next one (`409 wrong_index` with `actions` otherwise: a resend, or the player is behind) and
  `m_modelID` is the session;
* the timestamp is not before the session's last action and not ahead of the server's clock by more than
  `LEDGER_MAX_CLOCK_SKEW`;
* in the worker for the session's versions: the action is one of the game's session commands, with valid
  fields and no unknown ones (`400 invalid_action` otherwise); the referee's `result` is `ongoing`; its
  `canAct(session, seat)` is true (`403 not_allowed`); the action executes on the server's copy
  (`422 illegal_action` when the rules refuse it).

Checked when a player syncs (`game.py`), for each of these commands that executed in the replay of the sync.
The replay proves the commands agree with the rules and with each other, and that the state the client sent is
theirs; these checks prove what they claim about the session really happened:

* `JoinSession`: the session exists and has this player; `m_players` is exactly the server's list (so the seat is
  the server's); the player has not joined it before (`mp_players.joined`, or earlier in the same sync).
  Joining again would replay the session and give its points again. Otherwise: desync;
* `ApplySessionAction`: the server stored an action of that session at the index `m_action.m_sequenceNumber`;
  it was posted by seat `m_seat`; and `m_action` is the same JSON. No action at that index: for the player's own
  seat it is `409 action_not_posted` (not cheating: post it, then sync again), for another seat it is a desync
  ("never made"); a different seat or JSON is a desync ("differs").

Together they make each player's copy of a session the server's: the copy starts like the server's, its ledger
only takes actions with the next index, and every action a player applied is the server's action at that index.
So a player cannot invent a session or a seat, join twice, make up or change another player's action, or skip
the referee. Its own moves can only be ones the server accepted. And what a session gave the player is what
the server's actions give, because the replay of the sync recomputes it.

### Offline players, ordering and conflicts

* An action counts when it is posted, not when it is synced. A player that is offline can still apply its own
  action locally; when it is back it posts it (the timestamp may be hours old: it only must not be before the
  session's last action), catches up on the others' actions, and syncs. Nothing on the server expires sessions
  or actions.
* In games where only one seat may act at a time (chess) the offline player's index cannot be taken meanwhile.
  Where several seats may act, it can: the late post gets `409 wrong_index`, and the player's local history now
  holds its own action at an index the server gave to someone else. Syncing that history would be a desync. The
  client must not sync it: it goes back to its last synced state, replays its pending commands without the
  refused action, applies the server's actions and tries again. Or, simpler, such games apply their own actions
  only after the server accepted them (showing them as pending until then).
* Every player of a session must stay on the session's logic and data version until it is over: do not issue
  `SelectDataAndVersion` while sessions are ongoing.
* The referee has no clock: a session waits as long as the seat that must act does not act (no timeout or
  forfeit yet).
* Nothing counts until it is posted, so a player can try actions locally and throw them away. Harmless when the
  session hides nothing; a game whose session model would reveal hidden information when an action is applied
  needs another design (every player has the whole session model).

## Workers

A worker runs one logic + data version of the game: `ledger/cpp/src/main.cpp` (compiled with
`-DLOGIC_VERSION -DDATA_VERSION` and the generated `logic/`, `data/` and `server/` headers),
`ledger/java/src/ledger/Worker.java` or `ledger/python/worker.py` (both load the generated code of the version).
They talk to the server over a unix socket (one JSON line per connection: a new player, a simulation of
commands, an action on the server's copy of a session, the info) and also work from the command line:

```
chess_1.0.0_2026_12_28 --dumpData | --info
chess_1.0.0_2026_12_28 --dataVersion 2026_12_28 --dataDir data --newPlayerId 7            # writes 7.json
chess_1.0.0_2026_12_28 --dataVersion 2026_12_28 --dataDir data \
    --playerModel 7.json --commandsToApply commands.json --output result.json
python3 ledger/python/worker.py --logic game_chess/generated/python/logic/1.0.0 --data .../data/2026_12_28 \
    --server .../server/1.0.0 --logicVersion 1.0.0 --dataVersion 2026_12_28 --dataDir data --info
```

The game itself is only LRL: `build_models.sh` writes every language's code (`generator/README.md`).

## Storage

* SQLite (`storage.py`) is the source of truth: `players` (state text, its hash, versions, flag),
  `command_batches` (every accepted command, kept forever: one zlib-compressed JSON array per accepted sync,
  about 9x smaller), `syncs` (every batch; a desync keeps the commands and both states, compressed),
  `mp_sessions` (versions, seats, the server's copy of the session, the referee's result), `mp_players` (the
  players by seat, joined), `mp_actions` (every accepted action by index, as the worker serialized it),
  `sessions` (one token hash per device), `identities` (provider + subject -> player) and `admin_actions`.
  A sync is stored only if the player's sequence number is still the one it started from.
  See *Multiplayer sessions* for what the session tables hold and when they change.
* Redis (`cache.py`): one sync at a time per player, a cache of verified states, the matchmaking queues and the
  inboxes (one matchmaking queue per logic + data version; one message stream per player with a cursor per
  session), email codes. Losing Redis loses queued matchmaking requests, unread messages and pending email codes,
  never player state.

## Test

```
server/tests/run_tests.sh            # Docker: builds and starts the full server (project ledger-test, port 18080)
server/tests/run_tests.sh server     # or: runtimes, identity, accounts, stress, multiplayer
LEDGER_RUNTIME=python server/tests/run_tests.sh                                     # the server's workers in Python
LEDGER_RUNTIME=java LEDGER_INSTALL_JAVA=1 LEDGER_TEST_CLIENT_RUNTIME=python server/tests/run_tests.sh
```

It first translates the games' LRL again (`build_models.sh --all`). The tests run against the real stack (the
image, SQLite, Redis) started with its own empty volumes, deleted afterwards (`LEDGER_TEST_KEEP=1` keeps it). The
test clients simulate locally like a game, with workers built on this machine (python3 and a C++17 compiler are
needed; `LEDGER_TEST_CLIENT_RUNTIME` picks their language), so they also check that the workers built here and in
the container give the same states.

* `test_runtimes.py` (no server): the C++, Java and Python workers of every version give byte-identical replies
  to the same requests (players, the sample's commands, a session with its referee, broken input).
* `test_multiplayer.py`: the same server image on `tests/game_tally` (3 seats): grouping three players, the
  referee and the rules refusing actions, syncs, the end of the session, cheats in a session of three.

* `test_server.py` (game_chess): every rule one step at a time, the cheats, replays, and the database changed inside the
  container (a changed state, a changed command, missing commands) to check that the replay notices. It also
  plays `testSample/opera_game.json`.
* `testSample/opera_game.json`: two players from creation to the end of a full game (Morphy's Opera Game:
  captures, a queenside castle, checkmate), with every command, the initial and final states. It is checked
  offline (the logic must still produce exactly those states) and through the server with the server's ids.
  `make_test_sample.py` makes it again.
* `test_identity.py` (no Docker): Apple / Google ID tokens signed with a test key, accepted or refused for each
  reason.
* `test_accounts.py`: identities, email codes, sign-in races, a player on two devices (both get every message,
  a device that was away reloads and is not flagged, a game finished on a device that never synced), signing
  devices out, admin recovery and identity changes with their audit log. The test server has
  `LEDGER_DEV_IDENTITIES=1`.
* `test_stress.py`: at once, pairs from matchmaking playing whole random games over a network losing requests and
  replies (half the players on two devices, switching in the middle of games), cheaters (each caught, their partners not), the same sync sent 8 times at once, 8 actions for one index
  at once, 20 players asking for a match at the same instant, and replays during the load. At the end every
  player is replayed, and every honest player's points must agree with the server's results.
  `STRESS_PAIRS=20 STRESS_GAMES=3 STRESS_LOSS=0.25 server/tests/run_tests.sh stress` for more.
