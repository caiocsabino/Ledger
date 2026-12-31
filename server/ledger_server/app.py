"""HTTP API (JSON in, JSON out).

    GET    /health
    GET    /versions                                  logic versions, data versions, the workers' runtime and pairs
    GET    /data/<data version>                       the data JSON (clients simulate with it)
    POST   /players                                   new player -> playerId, token, sessionId, state, data; {"device"}
    GET    /auth/providers                            the sign-in providers this server has enabled
    POST   /auth/email/code                           {"email"}: sends a sign-in code to the address
    POST   /auth/login                                {"provider", "credential", "device", "create"}: a session (token) for
                                                      the player linked to the identity; create: a new player if none
  with "Authorization: Bearer <token>" (a session: one per device):
    GET    /players/<id>                              stored state, sequence and versions (a device loads this to go on)
    GET    /players/<id>/identities                   the identities linked to the player
    POST   /players/<id>/identities                   {"provider", "credential"}: link one, to sign in on other devices
    DELETE /players/<id>/identities/<provider>        unlink it
    GET    /players/<id>/sessions                     the player's signed-in devices
    DELETE /players/<id>/sessions/<session id>        sign a device out ("current": this one, "others": all but this one)
    POST   /players/<id>/sync                         {"commands": [...], "state": "<player model json>"}
    POST   /players/<id>/matchmaking                  join the queue for a multiplayer session (as many players as the
                                                      game's referee has seats, seated in queue order); {"requestId"}
                                                      makes a resend after a lost reply harmless
    DELETE /players/<id>/matchmaking                  leave the queue
    GET    /players/<id>/inbox?wait=20&after=<cursor> session and action messages (waits up to `wait` seconds); every
                                                      device reads every message, from where it last read (or `after`)
    GET    /players/<id>/multiplayer                  the player's sessions (to catch up after lost messages)
    GET    /players/<id>/multiplayer/<id>?from=N      a session and its actions from index N
    POST   /players/<id>/multiplayer/<id>/actions     {"action": a session command with its header}: checked with the
                                                      server's copy of the session and the referee, then sent to everyone
  with "Authorization: Bearer <admin token>" (LEDGER_ADMIN_TOKEN; without it these routes do not exist):
    GET    /admin/players/<id>                        stored player, flag, command storage sizes, sessions, identities, audit
    POST   /admin/players/<id>/replay                 rebuild the player from its creation, compare with the stored state
    POST   /admin/players/<id>/recover                {"reason", "revokeSessions" (default true), "device"}: a new token
    POST   /admin/players/<id>/identities             {"provider", "subject", "reason", "replace"}: link an identity support checked
    DELETE /admin/players/<id>/identities/<provider>?reason=...
    GET    /admin/identities/<provider>?subject=...   which player an identity signs in to
"""

import hmac
import json
import re
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .cache import LockTimeout
from .service import ServiceError

MAX_BODY_BYTES = 16 * 1024 * 1024

ROUTES = [
    ("GET", r"/health", "health", False),
    ("GET", r"/versions", "versions", False),
    ("GET", r"/data/([\w.\-]+)", "data", False),
    ("POST", r"/players", "create_player", False),
    ("GET", r"/auth/providers", "providers", False),
    ("POST", r"/auth/email/code", "email_code", False),
    ("POST", r"/auth/login", "login", False),
    ("GET", r"/players/(\d+)", "player", True),
    ("GET", r"/players/(\d+)/identities", "identities", True),
    ("POST", r"/players/(\d+)/identities", "link_identity", True),
    ("DELETE", r"/players/(\d+)/identities/([a-z][a-z0-9_]{0,31})", "unlink_identity", True),
    ("GET", r"/players/(\d+)/sessions", "sessions", True),
    ("DELETE", r"/players/(\d+)/sessions/(\d+|current|others)", "revoke_session", True),
    ("POST", r"/players/(\d+)/sync", "sync", True),
    ("POST", r"/players/(\d+)/matchmaking", "matchmaking", True),
    ("DELETE", r"/players/(\d+)/matchmaking", "cancel_matchmaking", True),
    ("GET", r"/players/(\d+)/inbox", "inbox", True),
    ("GET", r"/players/(\d+)/multiplayer", "multiplayer_sessions", True),
    ("GET", r"/players/(\d+)/multiplayer/(\d+)", "multiplayer_session", True),
    ("POST", r"/players/(\d+)/multiplayer/(\d+)/actions", "action", True),
    ("GET", r"/admin/players/(\d+)", "admin_player", "admin"),
    ("POST", r"/admin/players/(\d+)/replay", "replay", "admin"),
    ("POST", r"/admin/players/(\d+)/recover", "recover", "admin"),
    ("POST", r"/admin/players/(\d+)/identities", "admin_link_identity", "admin"),
    ("DELETE", r"/admin/players/(\d+)/identities/([a-z][a-z0-9_]{0,31})", "admin_unlink_identity", "admin"),
    ("GET", r"/admin/identities/([a-z][a-z0-9_]{0,31})", "find_player", "admin"),
]

INBOX_CURSOR = re.compile(r"\d{1,20}-\d{1,20}")


class _Server(ThreadingHTTPServer):
    # connections waiting to be accepted: the default (5) drops bursts of clients (a proxy in front, such as
    # Docker's, then closes them without a reply)
    request_queue_size = 256


def make_server(service, host, port, admin_token=None, log=print):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            self.dispatch("GET")

        def do_POST(self):
            self.dispatch("POST")

        def do_DELETE(self):
            self.dispatch("DELETE")

        def dispatch(self, method):
            url = urlparse(self.path)
            try:
                body = self.read_body()
                for route_method, pattern, name, needs_auth in ROUTES:
                    match = re.fullmatch(pattern, url.path)
                    if match and route_method == method:
                        args = [int(a) if a.isdigit() else a for a in match.groups()]
                        self.session_id = None
                        if needs_auth == "admin":
                            self.authorize_admin()
                        elif needs_auth:
                            self.session_id = self.authorize(args[0])
                        return self.reply(200, getattr(self, "route_" + name)(*args, body=body, query=parse_qs(url.query)))
                self.reply(404, {"error": "not found"})
            except ServiceError as e:
                self.reply(e.status, e.body)
            except LockTimeout as e:
                self.reply(503, {"error": str(e)})
            except Exception:
                log(traceback.format_exc())
                self.reply(500, {"error": "internal error"})

        def read_body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                raise ServiceError(413, {"error": "body too large"})
            if length == 0:
                return {}
            try:
                return json.loads(self.rfile.read(length))
            except ValueError:
                raise ServiceError(400, {"error": "body is not JSON"})

        def authorize(self, player_id):
            """The session id of the bearer token; 401 unless it is a live session of this player."""
            header = self.headers.get("Authorization", "")
            session_id = service.authenticate(player_id, header[7:]) if header.startswith("Bearer ") else None
            if session_id is None:
                raise ServiceError(401, {"error": "invalid token for this player"})
            return session_id

        def authorize_admin(self):
            header = self.headers.get("Authorization", "")
            if not admin_token:
                raise ServiceError(404, {"error": "not found"})
            if not header.startswith("Bearer ") or not hmac.compare_digest(header[7:].encode(), admin_token.encode()):
                raise ServiceError(401, {"error": "invalid admin token"})

        def reply(self, status, payload):
            data = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        # ---- routes ----

        def route_health(self, body, query):
            return {"status": "ok"}

        def route_versions(self, body, query):
            return service.versions()

        def route_data(self, data_version, body, query):
            return service.data(data_version)

        def route_create_player(self, body, query):
            return service.create_player(body.get("device") if isinstance(body, dict) else None)

        def route_providers(self, body, query):
            return service.providers()

        def route_email_code(self, body, query):
            return service.email_code(body.get("email") if isinstance(body, dict) else None)

        def route_login(self, body, query):
            if not isinstance(body, dict):
                raise ServiceError(400, {"error": "expected {\"provider\", \"credential\"}"})
            return service.login(body.get("provider"), body.get("credential"), body.get("device"), body.get("create") is True)

        def route_identities(self, player_id, body, query):
            return service.player_identities(player_id)

        def route_link_identity(self, player_id, body, query):
            if not isinstance(body, dict):
                raise ServiceError(400, {"error": "expected {\"provider\", \"credential\"}"})
            return service.link_identity(player_id, body.get("provider"), body.get("credential"))

        def route_unlink_identity(self, player_id, provider, body, query):
            return service.unlink_identity(player_id, provider)

        def route_sessions(self, player_id, body, query):
            return service.sessions(player_id, self.session_id)

        def route_revoke_session(self, player_id, which, body, query):
            target = {"current": self.session_id, "others": None}.get(which, which)
            return service.revoke_session(player_id, target, self.session_id)

        def route_player(self, player_id, body, query):
            return service.player_info(player_id)

        def route_sync(self, player_id, body, query):
            return service.sync(player_id, body.get("commands"), body.get("state"), self.session_id)

        def route_matchmaking(self, player_id, body, query):
            return service.request_match(player_id, body.get("requestId") if isinstance(body, dict) else None)

        def route_cancel_matchmaking(self, player_id, body, query):
            return service.cancel_match_request(player_id)

        def route_inbox(self, player_id, body, query):
            wait = (query.get("wait") or ["0"])[0] or "0"
            after = (query.get("after") or [None])[0]
            if not wait.isdigit() or (after is not None and not INBOX_CURSOR.fullmatch(after)):
                raise ServiceError(400, {"error": "wait is seconds, after a cursor from an earlier reply"})
            return service.inbox(player_id, self.session_id, min(int(wait), 30), after)

        def route_multiplayer_sessions(self, player_id, body, query):
            return service.multiplayer_sessions(player_id)

        def route_multiplayer_session(self, player_id, mp_session_id, body, query):
            from_index = (query.get("from") or ["0"])[0]
            if not from_index.isdigit():
                raise ServiceError(400, {"error": "from must be an action index"})
            return service.multiplayer_session(player_id, mp_session_id, int(from_index))

        def route_action(self, player_id, mp_session_id, body, query):
            return service.post_action(player_id, mp_session_id, body)

        def route_admin_player(self, player_id, body, query):
            return service.admin_player(player_id)

        def route_replay(self, player_id, body, query):
            return service.replay(player_id)

        def route_recover(self, player_id, body, query):
            return service.recover(player_id, body)

        def route_admin_link_identity(self, player_id, body, query):
            return service.admin_link_identity(player_id, body)

        def route_admin_unlink_identity(self, player_id, provider, body, query):
            return service.admin_unlink_identity(player_id, provider, (query.get("reason") or [None])[0])

        def route_find_player(self, provider, body, query):
            subject = (query.get("subject") or [None])[0]
            if not subject:
                raise ServiceError(400, {"error": "expected ?subject="})
            return service.find_player(provider, subject)

    server = _Server((host, port), Handler)
    server.daemon_threads = True
    return server
