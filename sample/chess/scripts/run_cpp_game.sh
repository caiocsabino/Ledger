#!/usr/bin/env bash
# C++ chess console client (needs a running server).  args: --port --model --moves --batch --seed --scenario random|foolsmate|timeout --shuffle --dup --tamper --verbose
source "$(dirname "$0")/common.sh"
[ -x "$CPP_BIN/chess_client" ] || "$CHESS_DIR/scripts/build_all.sh" cpp
exec "$CPP_BIN/chess_client" --port "$CPP_PORT" "$@"
