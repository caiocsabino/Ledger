# Game server

Python server for a live game written on the ledger framework (here `chess/`). It:

* builds one C++ binary for every **game logic version x data version** when it starts
  (`chess/logic/<version>` + `chess/data/<id>`), and a JSON of each data's defaults;
* creates players: unique ID, A/B-selected data, the latest logic version (both recorded in the player model);
* verifies syncs: replays the client's cached commands from the stored state in the right binary and compares
  the result with the state the client sent. A mismatch flags the player;
* follows `SelectDataAndVersion` commands: the state is saved, and the remaining commands continue in the binary
  of the new version and data;
* matchmaking (first request plays white, only players on the same logic and data version are paired);
* referees matches: it keeps its own copy of every match, checks each posted move with it and stores it, and only
  then sends it to the opponent. At sync, a player's match commands must match those records (see below).

## Run

```
docker compose up --build -d          # from the repository root; the first start compiles the binaries (about a minute)
curl -X POST localhost:8080/players
```

SQLite and the compiled binaries live in the `server-data` volume, Redis in `redis-data`. `chess/` is mounted
read-only: to publish a new logic or data version, add its folder and `docker compose restart server`.

Settings (environment variables in `docker-compose.yml`, or `python -m ledger_server --help`):

| Variable | Default | |
|---|---|---|
| `LEDGER_NEW_PLAYER_DATA` | newest data | A/B weights, e.g. `2026_12_28:50,2026_12_29:50` (a player always lands in the same group) |
| `LEDGER_NEW_PLAYER_LOGIC` | latest logic | logic version for new players |
| `LEDGER_WORKERS_PER_BINARY` | 2 | processes per binary (requests to one process run one at a time) |
| `LEDGER_MAX_CLOCK_SKEW` | 300 | seconds a command timestamp may be ahead of the server clock |

Without Docker: `pip install -r requirements.txt`, start Redis, then `python -m ledger_server` from this folder.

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
| `POST /players` | new player: `playerId`, `token`, `state`, `data`, versions |
| `GET /versions`, `GET /data/<id>` | available versions and binaries; a data JSON |
| `GET /players/<id>` | stored state, versions, `availableLogicVersion` / `availableDataVersion` |
| `POST /players/<id>/sync` | `{"commands": [...], "state": "<player model JSON text>"}` |
| `POST`/`DELETE /players/<id>/matchmaking` | join / leave the queue |
| `GET /players/<id>/inbox?wait=20` | `match` and `move` messages (long poll) |
| `POST /players/<id>/matches/<match>/moves` | `{"ply", "whiteTurn", "moverIndex", "targetIndex", "promotionType"}` |

Calls on `/players/<id>/...` need `Authorization: Bearer <token>` (the token from `POST /players`).

Sync replies: `200 ok`; `409 out_of_order` with `serverSequence` (a resend or a gap: resend from there, not a
desync); `409 desync` (the player is now flagged); `403 flagged`; `409 unknown_version` / `logic_downgrade`
(a `SelectDataAndVersion` to a version this server does not have); `409 move_not_posted` (the sync has one of
the player's own moves that was never posted: post it and sync again, not a desync).

Move replies: `200 accepted` with the `result` (`ongoing`, `white`, `black`, `draw`); `409 wrong_ply` with `plies`
(a resend, or the opponent's last move was not applied yet); `403` not your turn; `422 illegal_move`;
`409 match_finished`. The ply is the move's position in the match: 0 is white's first move.

### Checking what comes from outside the player

Replaying a sync only proves the commands agree with each other, so a client could make up an opponent, or
the opponent's moves, and win. `game.py` checks every command that executed against the server's records:

* `PlayerInitiateMatchCommand`: the match exists, with this player, this opponent and these colors, and the
  player has not started it before (starting it again would replay its moves and give its points again);
* `ApplyMoveToMatchCommand`: the move at that ply was posted and has the same fields. Since the player model
  also requires the plies in order, each copy of a match is exactly the server's moves, and so are its points.

A move is posted before the sync that contains it. Both players of a match are on the logic and data version
the match was created with: do not switch versions (`SelectDataAndVersion`) while matches are ongoing.

The state is the player model JSON **as text**: it is compared byte for byte, so send it exactly as the binary
or the game wrote it.

## Game binaries

`cpp/src/main.cpp` is compiled with `-DLOGIC_VERSION -DDATA_VERSION` and the version's folders as `logic/` and
`data/`. It talks to the server over a unix socket and also works from the command line:

```
chess_1.0.0_2026_12_28 --dumpData
chess_1.0.0_2026_12_28 --dataVersion 2026_12_28 --dataDir data --newPlayerId 7            # writes 7.json
chess_1.0.0_2026_12_28 --dataVersion 2026_12_28 --dataDir data \
    --playerModel 7.json --commandsToApply commands.json --output result.json
```

A game provides `logic/player.h` with a `PlayerModel` (derived from `LedgerPlayerModel`, with
`using DataType = ...` and `SetData(...)`) and registers each command with `LEDGER_REGISTER_COMMAND`.

## Storage

* SQLite (`storage.py`) is the source of truth: `players` (state text, its hash, versions, flag), `commands`
  (every accepted command), `syncs` (every batch; desyncs keep the client's and the server's state), `matches`
  (players, versions, the server's copy of the match, result) and `match_moves` (every accepted move by ply).
  The schema changed when match moves were added: an older database file must be deleted.
  A sync is stored only if the player's sequence number is still the one it started from.
* Redis (`cache.py`): one sync at a time per player, a cache of verified states, the matchmaking queue and the
  inboxes (one matchmaking queue per logic + data version). Losing Redis loses queued matchmaking requests and unread messages, never player state.

## Test

```
pip install fakeredis redis && python tests/test_e2e.py
docker compose run --rm -e TEST_REDIS_URL=redis://redis:6379/15 server python tests/test_e2e.py   # real Redis
```

Two clients play a checkmate on logic 1.0.0, then switch to 2.0.0 and the new data inside one sync batch and
win by taking the king; a resent batch, an unknown version, a tampered state and an invalid command are checked.
