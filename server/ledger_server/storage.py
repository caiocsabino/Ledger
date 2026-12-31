"""Player storage on SQLite. Swap this class for a PostgreSQL one with the same methods when needed.

The player state is kept as the exact text the game binary produced, so it can be compared byte for byte.
Commands are kept forever (a player can be replayed from its creation), compressed: one zlib blob per accepted sync."""

import hashlib
import json
import sqlite3
import threading
import time
import zlib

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
-- the commands of one accepted sync, in order: sequence numbers first_seq .. first_seq + count - 1
CREATE TABLE IF NOT EXISTS command_batches (
    player_id INTEGER NOT NULL,
    first_seq INTEGER NOT NULL,
    count     INTEGER NOT NULL,
    sync_id   INTEGER NOT NULL,
    raw_bytes INTEGER NOT NULL,               -- size of the JSON before compression
    commands  BLOB NOT NULL,                  -- zlib of the JSON array, as the client sent it
    PRIMARY KEY (player_id, first_seq)
);
CREATE TABLE IF NOT EXISTS syncs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id    INTEGER NOT NULL,
    received_at  REAL NOT NULL,
    status       TEXT NOT NULL,               -- accepted | desync
    reason       TEXT,
    first_seq    INTEGER NOT NULL,
    count        INTEGER NOT NULL,
    evidence     BLOB                         -- desyncs only: zlib of {"commands", "clientState", "serverState"}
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


def pack(value):
    text = json.dumps(value, separators=(",", ":")).encode()
    return len(text), zlib.compress(text, 9)


def unpack(blob):
    return json.loads(zlib.decompress(blob))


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

    def commit_sync(self, player_id, expected_seq, logic, data, state, commands, joined_matches=()):
        """Stores the verified state and its commands, and marks the matches the player started.
        False if another sync changed the player first."""
        now = time.time()
        raw_bytes, blob = pack(commands)
        with self._db() as db:
            cur = db.execute(
                "UPDATE players SET logic_version=?, data_version=?, state=?, state_hash=?, seq=?, updated_at=?"
                " WHERE id=? AND seq=? AND flagged=0",
                (logic, data, state, sha256(state), sequence_of(state), now, player_id, expected_seq))
            if cur.rowcount != 1:
                db.rollback()
                return False
            sync_id = db.execute("INSERT INTO syncs (player_id, received_at, status, first_seq, count) VALUES (?, ?, 'accepted', ?, ?)",
                                 (player_id, now, expected_seq, len(commands))).lastrowid
            db.execute("INSERT INTO command_batches (player_id, first_seq, count, sync_id, raw_bytes, commands) VALUES (?, ?, ?, ?, ?, ?)",
                       (player_id, expected_seq, len(commands), sync_id, raw_bytes, blob))
            for match_id in joined_matches:
                db.execute("UPDATE matches SET white_joined = white_joined OR white_id=?, black_joined = black_joined OR black_id=?"
                           " WHERE id=?", (player_id, player_id, match_id))
            return True

    def flag_desync(self, player_id, first_seq, reason, commands, client_state, server_state):
        """Flags the player and keeps everything needed to look at the case later."""
        now = time.time()
        _, evidence = pack({"commands": commands, "clientState": client_state, "serverState": server_state})
        with self._db() as db:
            db.execute("UPDATE players SET flagged=1, flag_reason=?, updated_at=? WHERE id=?", (reason, now, player_id))
            db.execute("INSERT INTO syncs (player_id, received_at, status, reason, first_seq, count, evidence)"
                       " VALUES (?, ?, 'desync', ?, ?, ?, ?)", (player_id, now, reason, first_seq, len(commands), evidence))

    def history(self, player_id):
        """The player and all its accepted commands, read in one transaction (a sync cannot land in between)."""
        db = self._db().conn
        db.execute("BEGIN")
        try:
            row = db.execute(f"SELECT {', '.join(PLAYER_COLUMNS)} FROM players WHERE id=? AND state != ''", (player_id,)).fetchone()
            batches = db.execute("SELECT first_seq, count, commands FROM command_batches WHERE player_id=? ORDER BY first_seq",
                                 (player_id,)).fetchall()
        finally:
            db.execute("COMMIT")
        if row is None:
            return None, None
        commands = []
        for batch in batches:
            if batch["first_seq"] != len(commands):
                raise ValueError(f"player {player_id}: commands from {len(commands)} to {batch['first_seq']} are missing")
            decoded = unpack(batch["commands"])
            if len(decoded) != batch["count"]:
                raise ValueError(f"player {player_id}: batch at {batch['first_seq']} is damaged")
            commands += decoded
        return dict(row), commands

    def storage_stats(self, player_id):
        row = self._db().conn.execute(
            "SELECT COUNT(*) AS batches, COALESCE(SUM(count), 0) AS commands, COALESCE(SUM(raw_bytes), 0) AS raw_bytes,"
            " COALESCE(SUM(LENGTH(commands)), 0) AS stored_bytes FROM command_batches WHERE player_id=?", (player_id,)).fetchone()
        syncs = self._db().conn.execute(
            "SELECT status, COUNT(*) AS n FROM syncs WHERE player_id=? GROUP BY status", (player_id,)).fetchall()
        return {**dict(row), "syncs": {r["status"]: r["n"] for r in syncs}}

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

    def player_matches(self, player_id):
        rows = self._db().conn.execute(f"SELECT {', '.join(MATCH_COLUMNS)} FROM matches WHERE white_id=? OR black_id=? ORDER BY id",
                                       (player_id, player_id)).fetchall()
        return [dict(r) for r in rows]

    def match_moves(self, match_id, from_ply=0):
        rows = self._db().conn.execute("SELECT ply, move FROM match_moves WHERE match_id=? AND ply>=? ORDER BY ply",
                                       (match_id, from_ply)).fetchall()
        return [{"ply": r["ply"], **json.loads(r["move"])} for r in rows]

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
