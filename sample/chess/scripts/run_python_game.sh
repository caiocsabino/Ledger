#!/usr/bin/env bash
# Python chess console client (needs a running server).  same options as the C++ client.
source "$(dirname "$0")/common.sh"; need_python
[ -f "$BUILD/python/chess_gen.py" ] || "$CHESS_DIR/scripts/build_all.sh" python
exec python3 "$CHESS_DIR/python/client_main.py" --port "$PY_PORT" "$@"
