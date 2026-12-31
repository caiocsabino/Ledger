"""Server session + client ledger for the generated game (protocol shared by the C++/Java/Python ports).

Protocol (all JSON):
  POST /new    {"modelId":N,"timestamp":T}                 -> {"ok":true,"seq":0,"hash":"..","state":{..}}
  GET  /state?model=N                                      -> {"ok":true,"seq":n,"hash":"..","state":{..}}
  POST /sync   {"modelId":N,"commands":[cmd..],"clientSeq":n,"clientHash":".."}
               -> {"ok":true,"seq":n,"hash":"..","inSync":bool,"results":[{"seq":s,"status":".."}]}
Statuses: executed | failed | duplicate | buffered | conflict | invalid:<why> | rejected:<why>
"""
import json
import threading

from ledger import LedgerManager, IssueResult
from lrl_support import json_str, JsonError

FNV_OFFSET = 0xcbf29ce484222325
FNV_PRIME = 0x100000001b3


def state_hash(text):
    h = FNV_OFFSET
    for b in text.encode("utf-8"):
        h = ((h ^ b) * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
    return "%016x" % h


class Policy:
    def __init__(self, allow_cheats=False, max_timestamp=10 ** 13, max_batch=1000, max_pending=256, max_body=1 << 20):
        self.allow_cheats = allow_cheats
        self.max_timestamp = max_timestamp
        self.max_batch = max_batch
        self.max_pending = max_pending
        self.max_body = max_body


def _reject_const(c):
    raise ValueError("bad json constant " + c)


def parse_json(text):
    return json.loads(text, parse_constant=_reject_const)


REASONS = {IssueResult.REJECTED_NO_MODEL: "no model", IssueResult.REJECTED_MODEL_MISMATCH: "model mismatch",
           IssueResult.REJECTED_TIMESTAMP_REGRESSION: "timestamp regression",
           IssueResult.REJECTED_TIMESTAMP_TOO_LARGE: "timestamp too large",
           IssueResult.REJECTED_SEQUENCE_MISMATCH: "sequence mismatch"}


class ServerSession:
    def __init__(self, game, model_id, now, policy):
        self.game = game
        self.policy = policy
        self.model = game.create_model(model_id, now)
        self.mgr = LedgerManager()
        self.mgr.initialize_with_model(self.model)
        self.mgr.set_max_accepted_timestamp(policy.max_timestamp)
        self.history = []            # canonical serialization of every consumed command, index == sequence
        self.pending = {}            # sequence -> command waiting for its predecessors
        self.lock = threading.Lock()

    def seq(self):
        return self.model.get_total_commands_executed()

    def state_json(self):
        return self.model.serialize()

    def hash(self):
        return state_hash(self.state_json())

    def _issue(self, cmd):
        res = self.mgr.issue_command_ex(cmd, cmd.get_timestamp(), cmd.get_sequence_number())
        if res == IssueResult.EXECUTED or res == IssueResult.FAILED:
            self.history.append(cmd.serialize())
            return "executed" if res == IssueResult.EXECUTED else "failed"
        return "rejected:" + REASONS.get(res, "unknown")

    def submit(self, cmd):
        """Returns status for this command; may also drain buffered successors (their statuses go to `drained`)."""
        drained = []
        seq = cmd.get_sequence_number()
        cur = self.seq()
        if seq < cur:
            return ("duplicate" if self.history[seq] == cmd.serialize() else "conflict"), drained
        if seq > cur:
            old = self.pending.get(seq)
            if old is not None:
                return ("duplicate" if old.serialize() == cmd.serialize() else "conflict"), drained
            if len(self.pending) >= self.policy.max_pending:
                return "rejected:pending buffer full", drained
            self.pending[seq] = cmd
            return "buffered", drained
        status = self._issue(cmd)
        while self.seq() in self.pending and status in ("executed", "failed"):
            nxt = self.pending.pop(self.seq())
            drained.append((nxt.get_sequence_number(), self._issue(nxt)))
        return status, drained

    def sync(self, body):
        game = self.game
        cmds = body.get("commands")
        if not isinstance(cmds, list) or len(cmds) > self.policy.max_batch:
            return None, "commands must be an array of at most %d" % self.policy.max_batch
        results = []
        with self.lock:
            for raw in cmds:
                if not isinstance(raw, dict):
                    results.append((-1, "invalid:command must be an object")); continue
                cmd, err = game.create_command(raw)
                if cmd is None:
                    results.append((-1, "invalid:" + err)); continue
                if cmd.get_command_id() in game.CHEAT_COMMANDS and not self.policy.allow_cheats:
                    results.append((cmd.get_sequence_number(), "rejected:cheat command")); continue
                if cmd.get_sequence_number() < 0:
                    results.append((cmd.get_sequence_number(), "invalid:missing sequence")); continue
                st, drained = self.submit(cmd)
                results.append((cmd.get_sequence_number(), st))
                results.extend(drained)
            seq, h = self.seq(), self.hash()
        cs, ch = body.get("clientSeq"), body.get("clientHash")
        in_sync = (type(cs) is int and cs == seq and ch == h)
        return ('{"ok":true,"seq":%d,"hash":"%s","inSync":%s,"results":[%s]}' % (
            seq, h, "true" if in_sync else "false",
            ",".join('{"seq":%d,"status":%s}' % (s, json_str(t)) for s, t in results))), None


class Server:
    def __init__(self, game, policy=None, clock=None):
        self.game = game
        self.policy = policy or Policy()
        self.sessions = {}
        self.lock = threading.Lock()

    @staticmethod
    def err(code, msg):
        return code, '{"ok":false,"error":%s}' % json_str(msg)

    def handle(self, method, path, body_text):
        """Returns (http_status, body_text)."""
        route, _, query = path.partition("?")
        try:
            if route == "/health" and method == "GET":
                return 200, '{"ok":true}'
            if method == "POST" and len(body_text) > self.policy.max_body:
                return self.err(413, "body too large")
            if route == "/new" and method == "POST":
                body = parse_json(body_text)
                mid, ts = body["modelId"], body["timestamp"]
                if type(mid) is not int or type(ts) is not int or not (0 <= mid <= 4294967295) or not (0 <= ts <= self.policy.max_timestamp):
                    return self.err(400, "bad modelId/timestamp")
                with self.lock:
                    if mid in self.sessions:
                        return self.err(409, "model exists")
                    s = ServerSession(self.game, mid, ts, self.policy)
                    self.sessions[mid] = s
                return 200, self._state_body(s)
            if route == "/state" and method == "GET":
                s = self._session_q(query)
                if s is None: return self.err(404, "no such model")
                with s.lock:
                    return 200, self._state_body(s)
            if route == "/sync" and method == "POST":
                body = parse_json(body_text)
                if not isinstance(body, dict): return self.err(400, "body must be an object")
                mid = body.get("modelId")
                s = self.sessions.get(mid) if type(mid) is int else None
                if s is None: return self.err(404, "no such model")
                out, e = s.sync(body)
                return (200, out) if out is not None else self.err(400, e)
            return self.err(404, "unknown route")
        except (ValueError, KeyError, TypeError, RecursionError) as ex:
            return self.err(400, "bad request")

    def _session_q(self, query):
        for part in query.split("&"):
            k, _, v = part.partition("=")
            if k == "model" and v.isdigit():
                return self.sessions.get(int(v))
        return None

    @staticmethod
    def _state_body(s):
        return '{"ok":true,"seq":%d,"hash":"%s","state":%s}' % (s.seq(), s.hash(), s.state_json())


class ClientLedger:
    """Client side: executes commands locally through its own LedgerManager, queues them, syncs in batches."""

    def __init__(self, game, transport, model_id, now):
        self.game = game
        self.transport = transport        # callable(method, path, body)->(status, text)
        self.model_id = model_id
        self.mgr = LedgerManager()
        self.model = None
        self.unsent = []                  # commands applied locally and not yet acknowledged
        self.sent_upto = 0
        self.resyncs = 0
        self.last_results = []
        self.listeners = []

    def add_listener(self, l):
        self.listeners.append(l)
        if self.model is not None: self.view().add_listener(l)

    def connect(self, now):
        st, text = self.transport("POST", "/new", '{"modelId":%d,"timestamp":%d}' % (self.model_id, now))
        if st == 409:
            st, text = self.transport("GET", "/state?model=%d" % self.model_id, "")
        if st != 200:
            raise RuntimeError("connect failed: %s" % text)
        self._load_state(json.loads(text))

    def _load_state(self, d):
        self.model = self.game.MODEL_CLASS().load_state(d["state"])
        self.mgr = LedgerManager()
        self.mgr.initialize_with_model(self.model)
        self.unsent = []
        for l in self.listeners: self.view().add_listener(l)

    def view(self):
        return self.mgr.get_model()

    def issue(self, cmd, ts):
        """Local-first: execute now, remember for the next sync. Returns IssueResult."""
        res = self.mgr.issue_command_ex(cmd, ts)
        if IssueResult.consumes_sequence_number(res):
            self.unsent.append(cmd)
        return res

    def sync(self, order=None, dup=False, tamper=None):
        cmds = list(self.unsent)
        if order is not None: cmds = order(cmds)
        if dup and cmds: cmds = cmds + [cmds[0]]
        body = '{"modelId":%d,"commands":[%s],"clientSeq":%d,"clientHash":"%s"}' % (
            self.model_id, ",".join(c.serialize() for c in cmds), self.model.get_total_commands_executed(),
            tamper if tamper else state_hash(self.model.serialize()))
        st, text = self.transport("POST", "/sync", body)
        if st != 200:
            raise RuntimeError("sync failed: %s" % text)
        r = json.loads(text)
        self.last_results = r["results"]
        if r["inSync"]:
            self.unsent = []
            return True
        self.resync()
        return False

    def resync(self):
        st, text = self.transport("GET", "/state?model=%d" % self.model_id, "")
        if st != 200: raise RuntimeError("resync failed")
        self._load_state(json.loads(text))
        self.resyncs += 1
