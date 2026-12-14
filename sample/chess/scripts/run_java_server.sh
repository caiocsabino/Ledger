#!/usr/bin/env bash
# Java chess server (default port 8081).  extra args: --port N --allow-cheats
source "$(dirname "$0")/common.sh"; need_java
[ -d "$JAVA_CLASSES" ] || "$CHESS_DIR/scripts/build_all.sh" java
exec "$JAVA_HOME/bin/java" -cp "$JAVA_CLASSES" app.ServerMain --port "$JAVA_PORT" "$@"
