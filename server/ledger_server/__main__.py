"""Starts the server: builds the game workers and data JSONs, then serves HTTP.

    python -m ledger_server --game-dir ../game_chess [--runtime cpp|java|python]

The game folder is any game made of LRL rules (game_chess is a sample): the server only uses its generated code
(<game>/generated/<runtime>, made by build_models.sh) and knows nothing else about it.

Settings come from arguments or environment variables (Docker): see --help."""

import argparse
import os
import signal
import sys

import redis

from .app import make_server
from .builder import build
from . import identity
from .cache import Cache
from .service import GameService
from .storage import Storage
from .workers import WorkerPool


def env(name, default):
    return os.environ.get(name, default)


def parse_weights(text):
    """"2026_12_28:50,2026_12_29:50" -> {"2026_12_28": 50, "2026_12_29": 50}"""
    if not text:
        return None
    weights = {}
    for item in text.split(","):
        name, _, weight = item.strip().partition(":")
        weights[name] = int(weight or 1)
    return weights


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.abspath(os.path.join(here, "..", ".."))
    p = argparse.ArgumentParser(description="Ledger game server")
    p.add_argument("--repo-root", default=env("LEDGER_REPO_ROOT", repo))
    p.add_argument("--game-dir", default=env("LEDGER_GAME_DIR", ""), help="the game to run (for example ../game_chess); required")
    p.add_argument("--build-dir", default=env("LEDGER_BUILD_DIR", os.path.join(repo, "build", "server")))
    p.add_argument("--db", default=env("LEDGER_DB", os.path.join(repo, "build", "server", "ledger.sqlite3")))
    p.add_argument("--redis-url", default=env("REDIS_URL", "redis://localhost:6379/0"))
    p.add_argument("--host", default=env("LEDGER_HOST", "0.0.0.0"))
    p.add_argument("--port", type=int, default=int(env("LEDGER_PORT", "8080")))
    p.add_argument("--runtime", default=env("LEDGER_RUNTIME", "cpp"), choices=("cpp", "java", "python"),
                   help="the language of the workers that run the game's rules (default cpp)")
    p.add_argument("--cxx", default=env("CXX", "c++"))
    p.add_argument("--workers-per-version", type=int, default=int(env("LEDGER_WORKERS_PER_VERSION", "2")),
                   help="worker processes per logic + data version")
    p.add_argument("--new-player-logic", default=env("LEDGER_NEW_PLAYER_LOGIC", ""), help="default: the latest logic version")
    p.add_argument("--new-player-data", default=env("LEDGER_NEW_PLAYER_DATA", ""),
                   help='A/B weights such as "2026_12_28:50,2026_12_29:50" (default: the newest data)')
    p.add_argument("--max-clock-skew", type=int, default=int(env("LEDGER_MAX_CLOCK_SKEW", "300")),
                   help="seconds a command timestamp may be ahead of the server clock")
    p.add_argument("--admin-token", default=env("LEDGER_ADMIN_TOKEN", ""),
                   help="enables the /admin routes (replay, recovery) for this bearer token")
    # sign-in providers (each one is off without its settings)
    p.add_argument("--apple-audiences", default=env("LEDGER_APPLE_AUDIENCES", ""),
                   help="Sign in with Apple: comma separated bundle ids / services ids the ID tokens must be for")
    p.add_argument("--google-audiences", default=env("LEDGER_GOOGLE_AUDIENCES", ""),
                   help="Google Sign-In: comma separated OAuth client ids the ID tokens must be for")
    p.add_argument("--smtp-host", default=env("LEDGER_SMTP_HOST", ""), help="email sign-in codes are sent through this server")
    p.add_argument("--smtp-port", type=int, default=int(env("LEDGER_SMTP_PORT", "587")))
    p.add_argument("--smtp-user", default=env("LEDGER_SMTP_USER", ""))
    p.add_argument("--smtp-password", default=env("LEDGER_SMTP_PASSWORD", ""))
    p.add_argument("--smtp-starttls", default=env("LEDGER_SMTP_STARTTLS", "1"))
    p.add_argument("--email-from", default=env("LEDGER_EMAIL_FROM", ""))
    p.add_argument("--dev-identities", default=env("LEDGER_DEV_IDENTITIES", ""),
                   help="1: the 'dev' provider (trusts the client) and email codes in the reply. TESTS ONLY")
    a = p.parse_args()
    if not a.game_dir:
        p.error("--game-dir (or LEDGER_GAME_DIR) is required: the folder of the game to run")

    os.makedirs(os.path.dirname(os.path.abspath(a.db)), exist_ok=True)
    catalog = build(a.repo_root, a.game_dir, a.build_dir, runtime=a.runtime, cxx=a.cxx)
    workers = WorkerPool(catalog, a.workers_per_version)
    redis_client = redis.Redis.from_url(a.redis_url, decode_responses=True)
    redis_client.ping()
    identities = identity.from_settings(redis_client, a.apple_audiences, a.google_audiences, a.smtp_host, a.smtp_port,
                                        a.smtp_user, a.smtp_password, a.email_from, a.smtp_starttls not in ("0", "false", ""),
                                        dev=a.dev_identities in ("1", "true"))
    service = GameService(catalog, workers, Storage(a.db), Cache(redis_client),
                          new_player_logic=a.new_player_logic or None, new_player_data=parse_weights(a.new_player_data),
                          max_clock_skew=a.max_clock_skew, identities=identities)

    server = make_server(service, a.host, a.port, admin_token=a.admin_token or None)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"[server] listening on {a.host}:{a.port}, {a.runtime} workers, new players get logic {service.new_player_logic} "
          f"and data {service.new_player_data}, admin routes {'on' if a.admin_token else 'off'}, "
          f"sign-in with {identities.names() or 'nothing'}", flush=True)
    try:
        server.serve_forever()
    finally:
        workers.stop()


if __name__ == "__main__":
    main()
