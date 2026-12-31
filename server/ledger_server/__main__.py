"""Starts the server: builds the game binaries and data JSONs, then serves HTTP.

    python -m ledger_server --game-dir ../chess

Settings come from arguments or environment variables (Docker): see --help."""

import argparse
import os
import signal
import sys

import redis

from .app import make_server
from .builder import build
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
    p.add_argument("--game-dir", default=env("LEDGER_GAME_DIR", os.path.join(repo, "chess")))
    p.add_argument("--build-dir", default=env("LEDGER_BUILD_DIR", os.path.join(repo, "build", "server")))
    p.add_argument("--db", default=env("LEDGER_DB", os.path.join(repo, "build", "server", "ledger.sqlite3")))
    p.add_argument("--redis-url", default=env("REDIS_URL", "redis://localhost:6379/0"))
    p.add_argument("--host", default=env("LEDGER_HOST", "0.0.0.0"))
    p.add_argument("--port", type=int, default=int(env("LEDGER_PORT", "8080")))
    p.add_argument("--cxx", default=env("CXX", "c++"))
    p.add_argument("--workers-per-binary", type=int, default=int(env("LEDGER_WORKERS_PER_BINARY", "2")))
    p.add_argument("--new-player-logic", default=env("LEDGER_NEW_PLAYER_LOGIC", ""), help="default: the latest logic version")
    p.add_argument("--new-player-data", default=env("LEDGER_NEW_PLAYER_DATA", ""),
                   help='A/B weights such as "2026_12_28:50,2026_12_29:50" (default: the newest data)')
    p.add_argument("--max-clock-skew", type=int, default=int(env("LEDGER_MAX_CLOCK_SKEW", "300")),
                   help="seconds a command timestamp may be ahead of the server clock")
    p.add_argument("--admin-token", default=env("LEDGER_ADMIN_TOKEN", ""),
                   help="enables the /admin routes (replay) for this bearer token")
    a = p.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(a.db)), exist_ok=True)
    catalog = build(a.repo_root, a.game_dir, a.build_dir, cxx=a.cxx)
    workers = WorkerPool(catalog, a.workers_per_binary)
    redis_client = redis.Redis.from_url(a.redis_url, decode_responses=True)
    redis_client.ping()
    service = GameService(catalog, workers, Storage(a.db), Cache(redis_client),
                          new_player_logic=a.new_player_logic or None, new_player_data=parse_weights(a.new_player_data),
                          max_clock_skew=a.max_clock_skew)

    server = make_server(service, a.host, a.port, admin_token=a.admin_token or None)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"[server] listening on {a.host}:{a.port}, new players get logic {service.new_player_logic} "
          f"and data {service.new_player_data}, admin routes {'on' if a.admin_token else 'off'}", flush=True)
    try:
        server.serve_forever()
    finally:
        workers.stop()


if __name__ == "__main__":
    main()
