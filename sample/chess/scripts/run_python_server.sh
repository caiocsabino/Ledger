#!/usr/bin/env bash
# Python chess server (default port 8082).  extra args: --port N --allow-cheats
source "$(dirname "$0")/common.sh"; need_python
[ -f "$BUILD/python/chess_gen.py" ] || "$CHESS_DIR/scripts/build_all.sh" python
exec python3 "$CHESS_DIR/python/server_main.py" --port "$PY_PORT" "$@"
