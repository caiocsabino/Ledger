#!/usr/bin/env bash
# C++ chess server (default port 8080).  extra args: --port N --allow-cheats
source "$(dirname "$0")/common.sh"
[ -x "$CPP_BIN/chess_server" ] || "$CHESS_DIR/scripts/build_all.sh" cpp
exec "$CPP_BIN/chess_server" --port "$CPP_PORT" "$@"
