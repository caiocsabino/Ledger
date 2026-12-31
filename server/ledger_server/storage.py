"""Player storage on SQLite. Swap this class for a PostgreSQL one with the same methods when needed.

The player state is kept as the exact text the game binary produced, so it can be compared byte for byte.
Commands are kept forever (a player can be replayed from its creation), compressed: one zlib blob per accepted sync.
A player has one session (bearer token) per device and may have identities (Apple, Google, email) to sign in with."""

import hashlib
import json
import sqlite3
import threading
import time
import zlib

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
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
    evidence     BLOB,                        -- desyncs only: zlib of {"commands", "clientState", "serverState"}
    session_id   INTEGER                      -- the device that sent it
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
-- one per signed-in device: the token is only stored as its SHA-256
CREATE TABLE IF NOT EXISTS sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id    INTEGER NOT NULL,
    token_hash   TEXT NOT NULL UNIQUE,
    label        TEXT NOT NULL DEFAULT '',  -- what the client calls the device ("Desktop", "iPhone")
    origin       TEXT NOT NULL,             -- created | login:<provider> | recovery | migrated
    created_at   REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    revoked_at   REAL                       -- set: the token no longer works
);
CREATE INDEX IF NOT EXISTS sessions_player ON sessions (player_id);
-- ways to sign in to a player from any device: at most one per provider for a player
CREATE TABLE IF NOT EXISTS identities (
    provider   TEXT NOT NULL,               -- apple | google | email | ...
    subject    TEXT NOT NULL,               -- the provider's stable user id (the address for email)
    player_id  INTEGER NOT NULL,
    display    TEXT,                        -- a verified email address, if the provider gave one
    created_at REAL NOT NULL,
    PRIMARY KEY (provider, subject),
    UNIQUE (player_id, provider)
);
-- what admins did (recoveries, identity changes)
CREATE TABLE IF NOT EXISTS admin_actions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id  INTEGER NOT NULL,
    action     TEXT NOT NULL,
    detail     TEXT NOT NULL,               -- JSON
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS admin_actions_player ON admin_actions (player_id, id);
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

SESSION_TOUCH_S = 60  # last_seen_at is written at most this often per session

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
        self._migrate()

    def _migrate(self):
        """Databases from before sessions kept one token per player in players.token_hash: it becomes a session."""
        if "session_id" not in [r["name"] for r in self._db().conn.execute("PRAGMA table_info(syncs)")]:
            self._db().conn.execute("ALTER TABLE syncs ADD COLUMN session_id INTEGER")
        columns = [r["name"] for r in self._db().conn.execute("PRAGMA table_info(players)")]
        if "token_hash" not in columns:
            return
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO sessions (player_id, token_hash, origin, created_at, last_seen_at)"
                       " SELECT id, token_hash, 'migrated', created_at, updated_at FROM players WHERE token_hash != ''")
            db.execute("ALTER TABLE players DROP COLUMN token_hash")

    def _db(self):
        if not hasattr(self.local, "db"):
            db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.row_factory = sqlite3.Row
            self.local.db = _Transaction(db)
        return self.local.db

    # ---- players ----

    def reserve_player_id(self):
        """A new row whose id is the player's unique id; its state is set by finish_player."""
        now = time.time()
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO players (created_logic_version, created_data_version, logic_version, data_version,"
                " assigned_data_version, state, state_hash, seq, created_at, updated_at) VALUES ('', '', '', '', '', '', '', 0, ?, ?)",
                (now, now))
            return cur.lastrowid

    def finish_player(self, player_id, logic, data, state):
        with self._db() as db:
            db.execute(
                "UPDATE players SET created_logic_version=?, created_data_version=?, logic_version=?, data_version=?,"
                " assigned_data_version=?, state=?, state_hash=?, seq=? WHERE id=?",
                (logic, data, logic, data, data, state, sha256(state), sequence_of(state), player_id))

    def delete_player(self, player_id):
        """Only for a player that never synced (its creation failed, or it lost a race to an identity)."""
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE player_id=?", (player_id,))
            db.execute("DELETE FROM identities WHERE player_id=?", (player_id,))
            db.execute("DELETE FROM players WHERE id=?", (player_id,))

    def get_player(self, player_id):
        row = self._db().conn.execute(
            f"SELECT {', '.join(PLAYER_COLUMNS)} FROM players WHERE id=? AND state != ''", (player_id,)).fetchone()
        return dict(row) if row else None

    # ---- sessions: one token per device ----

    def create_session(self, player_id, token, label, origin):
        now = time.time()
        with self._db() as db:
            return db.execute("INSERT INTO sessions (player_id, token_hash, label, origin, created_at, last_seen_at)"
                              " VALUES (?, ?, ?, ?, ?, ?)", (player_id, sha256(token), label, origin, now, now)).lastrowid

    def authenticate(self, player_id, token):
        """The session id if the token is a live session of this player, else None."""
        row = self._db().conn.execute("SELECT id, player_id, last_seen_at FROM sessions WHERE token_hash=? AND revoked_at IS NULL",
                                      (sha256(token),)).fetchone()
        if row is None or row["player_id"] != player_id:
            return None
        now = time.time()
        if now - row["last_seen_at"] > SESSION_TOUCH_S:
            with self._db() as db:
                db.execute("UPDATE sessions SET last_seen_at=? WHERE id=?", (now, row["id"]))
        return row["id"]

    def sessions(self, player_id, include_revoked=False):
        rows = self._db().conn.execute(
            "SELECT id, label, origin, created_at, last_seen_at, revoked_at FROM sessions WHERE player_id=?"
            + ("" if include_revoked else " AND revoked_at IS NULL") + " ORDER BY id", (player_id,)).fetchall()
        return [dict(r) for r in rows]

    def revoke_sessions(self, player_id, session_id=None, keep_id=None):
        """Revokes one session (session_id) or all of the player's (except keep_id). Returns how many."""
        query, args = "UPDATE sessions SET revoked_at=? WHERE player_id=? AND revoked_at IS NULL", [time.time(), player_id]
        if session_id is not None:
            query, args = query + " AND id=?", args + [session_id]
        if keep_id is not None:
            query, args = query + " AND id!=?", args + [keep_id]
        with self._db() as db:
            return db.execute(query, args).rowcount

    # ---- identities: sign in to the same player from any device ----

    def find_identity(self, provider, subject):
        row = self._db().conn.execute("SELECT player_id FROM identities WHERE provider=? AND subject=?", (provider, subject)).fetchone()
        return row["player_id"] if row else None

    def link_identity(self, player_id, provider, subject, display=None):
        """linked | already (this player has it) | taken (another player has it) | provider_taken (this player has
        another identity of this provider)."""
        with self._db() as db:
            owner = db.execute("SELECT player_id FROM identities WHERE provider=? AND subject=?", (provider, subject)).fetchone()
            if owner is not None:
                return "already" if owner["player_id"] == player_id else "taken"
            if db.execute("SELECT 1 FROM identities WHERE player_id=? AND provider=?", (player_id, provider)).fetchone():
                return "provider_taken"
            db.execute("INSERT INTO identities (provider, subject, player_id, display, created_at) VALUES (?, ?, ?, ?, ?)",
                       (provider, subject, player_id, display, time.time()))
            return "linked"

    def unlink_identity(self, player_id, provider):
        with self._db() as db:
            return db.execute("DELETE FROM identities WHERE player_id=? AND provider=?", (player_id, provider)).rowcount == 1

    def identities(self, player_id):
        rows = self._db().conn.execute("SELECT provider, subject, display, created_at FROM identities WHERE player_id=? ORDER BY provider",
                                       (player_id,)).fetchall()
        return [dict(r) for r in rows]

    # ---- admin audit ----

    def log_admin(self, player_id, action, detail):
        with self._db() as db:
            db.execute("INSERT INTO admin_actions (player_id, action, detail, created_at) VALUES (?, ?, ?, ?)",
                       (player_id, action, json.dumps(detail), time.time()))

    def admin_actions(self, player_id):
        rows = self._db().conn.execute("SELECT action, detail, created_at FROM admin_actions WHERE player_id=? ORDER BY id",
                                       (player_id,)).fetchall()
        return [{"action": r["action"], "detail": json.loads(r["detail"]), "createdAt": r["created_at"]} for r in rows]

    # ---- syncs ----

    def commit_sync(self, player_id, expected_seq, logic, data, state, commands, joined_matches=(), session_id=None):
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
            sync_id = db.execute("INSERT INTO syncs (player_id, received_at, status, first_seq, count, session_id)"
                                 " VALUES (?, ?, 'accepted', ?, ?, ?)", (player_id, now, expected_seq, len(commands), session_id)).lastrowid
            db.execute("INSERT INTO command_batches (player_id, first_seq, count, sync_id, raw_bytes, commands) VALUES (?, ?, ?, ?, ?, ?)",
                       (player_id, expected_seq, len(commands), sync_id, raw_bytes, blob))
            for match_id in joined_matches:
                db.execute("UPDATE matches SET white_joined = white_joined OR white_id=?, black_joined = black_joined OR black_id=?"
                           " WHERE id=?", (player_id, player_id, match_id))
            return True

    def synced_by(self, player_id, from_seq, to_seq):
        """The sessions whose accepted syncs hold the commands from_seq .. to_seq - 1."""
        rows = self._db().conn.execute(
            "SELECT DISTINCT session_id FROM syncs WHERE player_id=? AND status='accepted' AND first_seq < ? AND first_seq + count > ?",
            (player_id, to_seq, from_seq)).fetchall()
        return {r["session_id"] for r in rows}

    def flag_desync(self, player_id, first_seq, reason, commands, client_state, server_state, session_id=None):
        """Flags the player and keeps everything needed to look at the case later."""
        now = time.time()
        _, evidence = pack({"commands": commands, "clientState": client_state, "serverState": server_state})
        with self._db() as db:
            db.execute("UPDATE players SET flagged=1, flag_reason=?, updated_at=? WHERE id=?", (reason, now, player_id))
            db.execute("INSERT INTO syncs (player_id, received_at, status, reason, first_seq, count, evidence, session_id)"
                       " VALUES (?, ?, 'desync', ?, ?, ?, ?, ?)", (player_id, now, reason, first_seq, len(commands), evidence, session_id))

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
