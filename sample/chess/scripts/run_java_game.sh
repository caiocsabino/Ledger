#!/usr/bin/env bash
# Java chess console client (needs a running server).  same options as the C++ client.
source "$(dirname "$0")/common.sh"; need_java
[ -d "$JAVA_CLASSES" ] || "$CHESS_DIR/scripts/build_all.sh" java
exec "$JAVA_HOME/bin/java" -cp "$JAVA_CLASSES" app.ClientMain --port "$JAVA_PORT" "$@"
