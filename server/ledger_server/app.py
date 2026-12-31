"""HTTP API (JSON in, JSON out).

    GET    /health
    GET    /versions                                  logic versions, data versions, available binaries
    GET    /data/<data version>                       the data JSON (clients simulate with it)
    POST   /players                                   new player -> playerId, token, state, data
  with "Authorization: Bearer <token>":
    GET    /players/<id>                              stored state and versions
    POST   /players/<id>/sync                         {"commands": [...], "state": "<player model json>"}
    POST   /players/<id>/matchmaking                  join the queue (the first one in plays white); {"requestId"}
                                                      makes a resend after a lost reply harmless
    DELETE /players/<id>/matchmaking                  leave the queue
    GET    /players/<id>/inbox?wait=20                match and move messages (waits up to `wait` seconds)
    GET    /players/<id>/matches                      the player's matches (to catch up after lost messages)
    GET    /players/<id>/matches/<match id>?from=N    a match and its moves from ply N
    POST   /players/<id>/matches/<match id>/moves     {"ply", "whiteTurn", "moverIndex", "targetIndex", "promotionType"}
                                                      checked with the server's copy of the match, then sent to the opponent
  with "Authorization: Bearer <admin token>" (LEDGER_ADMIN_TOKEN; without it these routes do not exist):
    GET    /admin/players/<id>                        stored player, flag, command storage sizes
    POST   /admin/players/<id>/replay                 rebuild the player from its creation, compare with the stored state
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
    ("GET", r"/players/(\d+)", "player", True),
    ("POST", r"/players/(\d+)/sync", "sync", True),
    ("POST", r"/players/(\d+)/matchmaking", "matchmaking", True),
    ("DELETE", r"/players/(\d+)/matchmaking", "cancel_matchmaking", True),
    ("GET", r"/players/(\d+)/inbox", "inbox", True),
    ("GET", r"/players/(\d+)/matches", "matches", True),
    ("GET", r"/players/(\d+)/matches/(\d+)", "match", True),
    ("POST", r"/players/(\d+)/matches/(\d+)/moves", "move", True),
    ("GET", r"/admin/players/(\d+)", "admin_player", "admin"),
    ("POST", r"/admin/players/(\d+)/replay", "replay", "admin"),
]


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
                        if needs_auth == "admin":
                            self.authorize_admin()
                        elif needs_auth:
                            self.authorize(args[0])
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
            header = self.headers.get("Authorization", "")
            if not header.startswith("Bearer ") or not service.storage.check_token(player_id, header[7:]):
                raise ServiceError(401, {"error": "invalid token for this player"})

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
            return service.create_player()

        def route_player(self, player_id, body, query):
            return service.player_info(player_id)

        def route_sync(self, player_id, body, query):
            return service.sync(player_id, body.get("commands"), body.get("state"))

        def route_matchmaking(self, player_id, body, query):
            return service.request_match(player_id, body.get("requestId") if isinstance(body, dict) else None)

        def route_cancel_matchmaking(self, player_id, body, query):
            return service.cancel_match_request(player_id)

        def route_inbox(self, player_id, body, query):
            wait = min(max(int((query.get("wait") or ["0"])[0] or 0), 0), 30)
            return service.inbox(player_id, wait)

        def route_matches(self, player_id, body, query):
            return service.matches(player_id)

        def route_match(self, player_id, match_id, body, query):
            from_ply = (query.get("from") or ["0"])[0]
            if not from_ply.isdigit():
                raise ServiceError(400, {"error": "from must be a ply number"})
            return service.match(player_id, match_id, int(from_ply))

        def route_move(self, player_id, match_id, body, query):
            return service.send_move(player_id, match_id, body)

        def route_admin_player(self, player_id, body, query):
            return service.admin_player(player_id)

        def route_replay(self, player_id, body, query):
            return service.replay(player_id)

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server
