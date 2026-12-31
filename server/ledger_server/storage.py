"""Player storage on SQLite. Swap this class for a PostgreSQL one with the same methods when needed.

The player state is kept as the exact text the game binary produced, so it can be compared byte for byte."""

import hashlib
import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash            TEXT NOT NULL,
    created_logic_version TEXT NOT NULL,
    created_data_version  TEXT NOT NULL,
    logic_version         TEXT NOT NULL,
    data_version          TEXT NOT NULL,
    assigned_data_version TEXT NOT NULL,   -- the data this player should use (A/B tests)
    state                 TEXT NOT NULL,
    state_hash            TEXT NOT NULL,
    seq                   INTEGER NOT NULL, -- commands executed so far (m_totalCommandsExecuted)
    flagged               INTEGER NOT NULL DEFAULT 0,
    flag_reason           TEXT,
    created_at            REAL NOT NULL,
    updated_at            REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS commands (
    player_id INTEGER NOT NULL,
    seq       INTEGER NOT NULL,
    command   TEXT NOT NULL,
    sync_id   INTEGER NOT NULL,
    PRIMARY KEY (player_id, seq)
);
CREATE TABLE IF NOT EXISTS syncs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id    INTEGER NOT NULL,
    received_at  REAL NOT NULL,
    status       TEXT NOT NULL,               -- accepted | desync
    reason       TEXT,
    commands     TEXT NOT NULL,
    client_state TEXT,
    server_state TEXT
);
CREATE INDEX IF NOT EXISTS syncs_player ON syncs (player_id, id);
-- the server's own copy of every match: moves are checked with it before the opponent receives them
CREATE TABLE IF NOT EXISTS matches (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    white_id      INTEGER NOT NULL,
    black_id      INTEGER NOT NULL,
    logic_version TEXT NOT NULL,              -- both players are on these versions (matchmaking pairs only those)
    data_version  TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT '',   -- the match model JSON, '' before the first move
    plies         INTEGER NOT NULL DEFAULT 0, -- moves accepted so far
    last_move_ts  INTEGER NOT NULL DEFAULT 0,
    result        TEXT NOT NULL DEFAULT 'ongoing',  -- ongoing | white | black | draw
    white_joined  INTEGER NOT NULL DEFAULT 0, -- the player synced its PlayerInitiateMatchCommand
    black_joined  INTEGER NOT NULL DEFAULT 0,
    created_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS match_moves (
    match_id   INTEGER NOT NULL,
    ply        INTEGER NOT NULL,              -- 0 = white's first move
    player_id  INTEGER NOT NULL,
    move       TEXT NOT NULL,                 -- {"whiteTurn", "moverIndex", "targetIndex", "promotionType"}
    created_at REAL NOT NULL,
    PRIMARY KEY (match_id, ply)
);
"""

MATCH_COLUMNS = ("id", "white_id", "black_id", "logic_version", "data_version", "state", "plies", "last_move_ts", "result",
                 "white_joined", "black_joined")

PLAYER_COLUMNS = ("id", "created_logic_version", "created_data_version", "logic_version", "data_version",
                  "assigned_data_version", "state", "state_hash", "seq", "flagged", "flag_reason")


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def sequence_of(state):
    return int(json.loads(state)["m_totalCommandsExecuted"])


class Storage:
    def __init__(self, path):
        self.path = path
        self.local = threading.local()
        self._db().conn.executescript(SCHEMA)

    def _db(self):
        if not hasattr(self.local, "db"):
            db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.row_factory = sqlite3.Row
            self.local.db = _Transaction(db)
        return self.local.db

    # ---- players ----

    def reserve_player_id(self, token):
        """A new row whose id is the player's unique id; its state is set by finish_player."""
        now = time.time()
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO players (token_hash, created_logic_version, created_data_version, logic_version, data_version,"
                " assigned_data_version, state, state_hash, seq, created_at, updated_at) VALUES (?, '', '', '', '', '', '', '', 0, ?, ?)",
                (sha256(token), now, now))
            return cur.lastrowid

    def finish_player(self, player_id, logic, data, state):
        with self._db() as db:
            db.execute(
                "UPDATE players SET created_logic_version=?, created_data_version=?, logic_version=?, data_version=?,"
                " assigned_data_version=?, state=?, state_hash=?, seq=? WHERE id=?",
                (logic, data, logic, data, data, state, sha256(state), sequence_of(state), player_id))

    def delete_player(self, player_id):
        with self._db() as db:
            db.execute("DELETE FROM players WHERE id=?", (player_id,))

    def get_player(self, player_id):
        row = self._db().conn.execute(
            f"SELECT {', '.join(PLAYER_COLUMNS)} FROM players WHERE id=? AND state != ''", (player_id,)).fetchone()
        return dict(row) if row else None

    def check_token(self, player_id, token):
        row = self._db().conn.execute("SELECT token_hash FROM players WHERE id=?", (player_id,)).fetchone()
        return row is not None and row["token_hash"] == sha256(token)

    # ---- syncs ----

    def commit_sync(self, player_id, expected_seq, logic, data, state, commands, client_state, joined_matches=()):
        """Stores the verified state and its commands, and marks the matches the player started.
        False if another sync changed the player first."""
        now = time.time()
        with self._db() as db:
            cur = db.execute(
                "UPDATE players SET logic_version=?, data_version=?, state=?, state_hash=?, seq=?, updated_at=?"
                " WHERE id=? AND seq=? AND flagged=0",
                (logic, data, state, sha256(state), sequence_of(state), now, player_id, expected_seq))
            if cur.rowcount != 1:
                db.rollback()
                return False
            sync_id = db.execute(
                "INSERT INTO syncs (player_id, received_at, status, commands, client_state, server_state)"
                " VALUES (?, ?, 'accepted', ?, NULL, NULL)", (player_id, now, json.dumps(commands))).lastrowid
            db.executemany("INSERT INTO commands (player_id, seq, command, sync_id) VALUES (?, ?, ?, ?)",
                           [(player_id, c["m_sequenceNumber"], json.dumps(c, separators=(",", ":")), sync_id) for c in commands])
            for match_id in joined_matches:
                db.execute("UPDATE matches SET white_joined = white_joined OR white_id=?, black_joined = black_joined OR black_id=?"
                           " WHERE id=?", (player_id, player_id, match_id))
            return True

    def flag_desync(self, player_id, reason, commands, client_state, server_state):
        """Flags the player and keeps everything needed to replay the case later."""
        now = time.time()
        with self._db() as db:
            db.execute("UPDATE players SET flagged=1, flag_reason=?, updated_at=? WHERE id=?", (reason, now, player_id))
            db.execute(
                "INSERT INTO syncs (player_id, received_at, status, reason, commands, client_state, server_state)"
                " VALUES (?, ?, 'desync', ?, ?, ?, ?)", (player_id, now, reason, json.dumps(commands), client_state, server_state))

    def command_count(self, player_id):
        return self._db().conn.execute("SELECT COUNT(*) FROM commands WHERE player_id=?", (player_id,)).fetchone()[0]

    # ---- matches ----

    def create_match(self, white_id, black_id, logic, data):
        with self._db() as db:
            return db.execute("INSERT INTO matches (white_id, black_id, logic_version, data_version, created_at) VALUES (?, ?, ?, ?, ?)",
                              (white_id, black_id, logic, data, time.time())).lastrowid

    def get_match(self, match_id):
        if type(match_id) is not int:
            return None
        row = self._db().conn.execute(f"SELECT {', '.join(MATCH_COLUMNS)} FROM matches WHERE id=?", (match_id,)).fetchone()
        return dict(row) if row else None

    def add_match_move(self, match_id, ply, player_id, move, timestamp, state, result):
        """Stores an accepted move and the match after it. False if this ply was taken first (a resend or a race)."""
        with self._db() as db:
            cur = db.execute("UPDATE matches SET state=?, plies=plies+1, last_move_ts=?, result=?"
                             " WHERE id=? AND plies=? AND result='ongoing'", (state, timestamp, result, match_id, ply))
            if cur.rowcount != 1:
                db.rollback()
                return False
            db.execute("INSERT INTO match_moves (match_id, ply, player_id, move, created_at) VALUES (?, ?, ?, ?, ?)",
                       (match_id, ply, player_id, json.dumps(move), time.time()))
            return True

    def get_match_move(self, match_id, ply):
        if type(ply) is not int:
            return None
        row = self._db().conn.execute("SELECT move FROM match_moves WHERE match_id=? AND ply=?", (match_id, ply)).fetchone()
        return json.loads(row["move"]) if row else None


class _Transaction:
    """`with storage._db() as db:` runs the block in one transaction (BEGIN IMMEDIATE ... COMMIT)."""

    def __init__(self, conn):
        self.conn = conn
        self.rolled_back = False

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        self.rolled_back = False
        return self

    def execute(self, *args):
        return self.conn.execute(*args)

    def executemany(self, *args):
        return self.conn.executemany(*args)

    def rollback(self):
        self.conn.execute("ROLLBACK")
        self.rolled_back = True

    def __exit__(self, exc_type, *rest):
        if self.rolled_back:
            return False
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False
