"""Redis: per-player sync locks, a cache of verified states, the matchmaking queue, each player's inbox and email codes.

Redis is never the only copy of a player's state: SQLite is the source of truth."""

import json
import time
import uuid
from contextlib import contextmanager

import redis


class LockTimeout(Exception):
    pass


class Cache:
    def __init__(self, redis, prefix="ledger:", state_ttl=3600):
        self.redis, self.prefix, self.state_ttl = redis, prefix, state_ttl

    def _key(self, *parts):
        return self.prefix + ":".join(str(p) for p in parts)

    # ---- one sync at a time per player ----

    @contextmanager
    def player_lock(self, player_id, ttl_ms=60000, wait_s=30):
        key, token = self._key("lock", player_id), uuid.uuid4().hex
        deadline = time.time() + wait_s
        while not self.redis.set(key, token, nx=True, px=ttl_ms):
            if time.time() > deadline:
                raise LockTimeout(f"player {player_id} is busy")
            time.sleep(0.02)
        try:
            yield
        finally:
            # delete only our own lock (it may have expired and been taken by someone else)
            with self.redis.pipeline() as pipe:
                try:
                    pipe.watch(key)
                    if pipe.get(key) == token:
                        pipe.multi()
                        pipe.delete(key)
                        pipe.execute()
                    else:
                        pipe.unwatch()
                except Exception:
                    pass

    # ---- verified states ----

    def get_player(self, player_id):
        text = self.redis.get(self._key("player", player_id))
        return json.loads(text) if text else None

    def set_player(self, player):
        self.redis.set(self._key("player", player["id"]), json.dumps(player), ex=self.state_ttl)

    def drop_player(self, player_id):
        self.redis.delete(self._key("player", player_id))

    # ---- matchmaking: one queue per logic + data version, oldest request first, the first one plays white ----
    # (both players of a match must run the same rules, or their copies of the match would differ)

    def enqueue(self, player_id, queue):
        self.redis.zadd(self._key("matchmaking", queue), {str(player_id): time.time()}, nx=True)

    def dequeue(self, player_id, queue):
        self.redis.zrem(self._key("matchmaking", queue), str(player_id))

    def pop_pair(self, queue):
        """The two oldest requests as (white, black), or None while fewer than two players wait.

        Atomic: a player leaves the queue only inside a pair, so the last request of two always sees both
        (popping one at a time and putting it back could leave two players waiting next to each other)."""
        key = self._key("matchmaking", queue)
        with self.redis.pipeline() as pipe:
            while True:
                try:
                    pipe.watch(key)
                    oldest = pipe.zrange(key, 0, 1)
                    if len(oldest) < 2:
                        pipe.unwatch()
                        return None
                    pipe.multi()
                    pipe.zrem(key, *oldest)
                    pipe.execute()
                    return int(oldest[0]), int(oldest[1])
                except redis.WatchError:
                    continue

    def first_request(self, player_id, request_id, ttl_s=24 * 3600):
        """True the first time this request id is seen: a request resent after a lost reply is done only once."""
        return bool(self.redis.set(self._key("request", player_id, request_id), "1", nx=True, ex=ttl_s))

    # ---- messages for the clients ----
    # One stream per player, read by every device: each session has its own cursor, so a message reaches the
    # desktop and the phone alike (a list that one device pops would hide it from the other). Messages are only a
    # wake-up: the content always comes from the match endpoints, so trimming old ones loses nothing. (The key is
    # not "inbox": servers before this kept a list there, which expires by itself.)

    INBOX_MAX, INBOX_TTL_S = 1000, 7 * 24 * 3600

    def push(self, player_id, message):
        key = self._key("inbox-stream", player_id)
        self.redis.xadd(key, {"m": json.dumps(message)}, maxlen=self.INBOX_MAX, approximate=True)
        self.redis.expire(key, self.INBOX_TTL_S)

    def _inbox_end(self, player_id):
        last = self.redis.xrevrange(self._key("inbox-stream", player_id), count=1)
        return last[0][0] if last else "0-0"

    def start_inbox(self, player_id, session_id):
        """A new session reads the messages from now on (it catches up from the match endpoints, not old messages)."""
        self.redis.set(self._key("inbox-cursor", session_id), self._inbox_end(player_id), ex=self.INBOX_TTL_S)

    def read_inbox(self, player_id, session_id, wait_s=0, after=None):
        """Messages after the session's cursor (or after `after`, a cursor the client kept), and the new cursor."""
        key, cursor_key = self._key("inbox-stream", player_id), self._key("inbox-cursor", session_id)
        cursor = after or self.redis.get(cursor_key) or self._inbox_end(player_id)
        kwargs = {"count": 100}
        if wait_s > 0:
            kwargs["block"] = wait_s * 1000
        entries = self.redis.xread({key: cursor}, **kwargs)
        messages = []
        for _, items in entries or []:
            for message_id, fields in items:
                cursor = message_id
                messages.append(json.loads(fields["m"]))
        self.redis.set(cursor_key, cursor, ex=self.INBOX_TTL_S)
        return messages, cursor

    def drop_inbox_cursor(self, session_id):
        self.redis.delete(self._key("inbox-cursor", session_id))
