"""Player storage on SQLite. Swap this class for a PostgreSQL one with the same methods when needed.

The player state is kept as the exact text the game worker produced, so it can be compared byte for byte.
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
-- multiplayer sessions (a chess match, ...): the server's own copy of the shared session model. Every action is
-- checked with it (and the game's referee) before the other players receive it
CREATE TABLE IF NOT EXISTS mp_sessions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    logic_version  TEXT NOT NULL,             -- every player is on these versions (matchmaking groups only those)
    data_version   TEXT NOT NULL,
    seats          INTEGER NOT NULL,
    state          TEXT NOT NULL DEFAULT '',  -- the session model JSON, '' before the first action
    actions        INTEGER NOT NULL DEFAULT 0, -- actions accepted so far
    last_action_ts INTEGER NOT NULL DEFAULT 0,
    result         TEXT NOT NULL DEFAULT 'ongoing',  -- the referee's result: ongoing, then how it ended
    created_at     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mp_players (
    session_id INTEGER NOT NULL,
    seat       INTEGER NOT NULL,              -- 0 .. seats - 1, the matchmaking order
    player_id  INTEGER NOT NULL,
    joined     INTEGER NOT NULL DEFAULT 0,    -- the player synced its JoinSession command
    PRIMARY KEY (session_id, seat)
);
CREATE INDEX IF NOT EXISTS mp_players_player ON mp_players (player_id, session_id);
CREATE TABLE IF NOT EXISTS mp_actions (
    session_id INTEGER NOT NULL,
    idx        INTEGER NOT NULL,              -- 0 = the first action (the action's m_sequenceNumber)
    seat       INTEGER NOT NULL,
    player_id  INTEGER NOT NULL,
    action     TEXT NOT NULL,                 -- the session command JSON, as the worker serialized it
    created_at REAL NOT NULL,
    PRIMARY KEY (session_id, idx)
);
-- one per signed-in device: the token is only stored as its SHA-256
CREATE TABLE IF NOT EXISTS sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id    INTEGER NOT NULL,
    token_hash   TEXT NOT NULL UNIQUE,
    label        TEXT NOT NULL DEFAULT '',  -- what the client calls the device ("Desktop", "iPhone")
    origin       TEXT NOT NULL,             -- created | login:<provider> | recovery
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
"""

MP_SESSION_COLUMNS = ("id", "logic_version", "data_version", "seats", "state", "actions", "last_action_ts", "result")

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

    def commit_sync(self, player_id, expected_seq, logic, data, state, commands, joined_sessions=(), session_id=None):
        """Stores the verified state and its commands, and marks the multiplayer sessions the player joined.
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
            for mp_session_id in joined_sessions:
                db.execute("UPDATE mp_players SET joined=1 WHERE session_id=? AND player_id=?", (mp_session_id, player_id))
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

    # ---- multiplayer sessions ----

    def create_mp_session(self, players, logic, data):
        """A new session; players in seat order."""
        with self._db() as db:
            mp_session_id = db.execute("INSERT INTO mp_sessions (logic_version, data_version, seats, created_at) VALUES (?, ?, ?, ?)",
                                       (logic, data, len(players), time.time())).lastrowid
            db.executemany("INSERT INTO mp_players (session_id, seat, player_id) VALUES (?, ?, ?)",
                           [(mp_session_id, seat, player_id) for seat, player_id in enumerate(players)])
            return mp_session_id

    def get_mp_session(self, mp_session_id):
        """The session with "players" (ids in seat order) and "joined" (per seat), or None."""
        if type(mp_session_id) is not int:
            return None
        db = self._db().conn
        row = db.execute(f"SELECT {', '.join(MP_SESSION_COLUMNS)} FROM mp_sessions WHERE id=?", (mp_session_id,)).fetchone()
        if row is None:
            return None
        seats = db.execute("SELECT player_id, joined FROM mp_players WHERE session_id=? ORDER BY seat", (mp_session_id,)).fetchall()
        return {**dict(row), "players": [r["player_id"] for r in seats], "joined": [bool(r["joined"]) for r in seats]}

    def add_mp_action(self, mp_session_id, index, seat, player_id, action, timestamp, state, result):
        """Stores an accepted action and the session after it. False if this index was taken first (a resend or a race)."""
        with self._db() as db:
            cur = db.execute("UPDATE mp_sessions SET state=?, actions=actions+1, last_action_ts=?, result=?"
                             " WHERE id=? AND actions=? AND result='ongoing'", (state, timestamp, result, mp_session_id, index))
            if cur.rowcount != 1:
                db.rollback()
                return False
            db.execute("INSERT INTO mp_actions (session_id, idx, seat, player_id, action, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                       (mp_session_id, index, seat, player_id, action, time.time()))
            return True

    def player_mp_sessions(self, player_id):
        rows = self._db().conn.execute("SELECT DISTINCT session_id FROM mp_players WHERE player_id=? ORDER BY session_id",
                                       (player_id,)).fetchall()
        return [self.get_mp_session(r["session_id"]) for r in rows]

    def mp_actions(self, mp_session_id, from_index=0):
        rows = self._db().conn.execute("SELECT idx, seat, action FROM mp_actions WHERE session_id=? AND idx>=? ORDER BY idx",
                                       (mp_session_id, from_index)).fetchall()
        return [{"index": r["idx"], "seat": r["seat"], "action": json.loads(r["action"])} for r in rows]

    def get_mp_action(self, mp_session_id, index):
        if type(index) is not int:
            return None
        row = self._db().conn.execute("SELECT seat, action FROM mp_actions WHERE session_id=? AND idx=?", (mp_session_id, index)).fetchone()
        return {"seat": row["seat"], "action": json.loads(row["action"])} if row else None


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
