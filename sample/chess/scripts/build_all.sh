#!/usr/bin/env bash
# Generates C++/Java/Python from chess.lrl and builds everything.   usage: build_all.sh [cpp|java|python]...
source "$(dirname "$0")/common.sh"
need_python
targets=("$@"); [ ${#targets[@]} -eq 0 ] && targets=(cpp java python)
has() { local t; for t in "${targets[@]}"; do [ "$t" = "$1" ] && return 0; done; return 1; }

echo "== generate (chess.lrl -> build/{cpp,java,python})"
python3 "$GENERATOR/lrlgen.py" "$RULES" \
  --python "$BUILD/python/chess_gen.py" --java "$BUILD/java/src" --cpp "$BUILD/cpp/chess_gen.h"

if has python; then
  echo "== python"
  python3 -m py_compile "$BUILD/python/chess_gen.py" "$LEDGER_PY"/*.py "$CHESS_DIR"/python/*.py
fi

if has java; then
  need_java
  echo "== java ($JAVA_HOME)"
  rm -rf "$JAVA_CLASSES"; mkdir -p "$JAVA_CLASSES"
  "$JAVA_HOME/bin/javac" -Xlint:-unchecked -d "$JAVA_CLASSES" \
    "$LEDGER_JAVA"/ledger/*.java "$LEDGER_JAVA"/sync/*.java "$CHESS_DIR"/java/app/*.java "$BUILD"/java/src/chess/*.java
fi

if has cpp; then
  [ -n "$CXX" ] || { echo "no C++ compiler (clang++/g++) found" >&2; exit 1; }
  need_cpp2json
  echo "== c++ ($CXX) against the ledger framework in cpp/"
  mkdir -p "$CPP_BIN"
  FLAGS=(-std=c++17 -O2 -w -pthread -I"$LEDGER_CPP/include" -I"$LEDGER_CPP/lrl" -I"$CPP2JSON" -I"$BUILD/cpp")
  SRCS=("$LEDGER_CPP"/src/Ledger*.cpp "$LEDGER_CPP"/src/MiniHttp.cpp)  # not main.cpp: that is the server's game binary
  for t in server_main:chess_server client_main:chess_client rules_test:rules_test; do
    "$CXX" "${FLAGS[@]}" "$CHESS_DIR/cpp/${t%%:*}.cpp" "${SRCS[@]}" -o "$CPP_BIN/${t##*:}" &
  done
  wait
  for b in chess_server chess_client rules_test; do [ -x "$CPP_BIN/$b" ] || { echo "C++ build failed ($b)" >&2; exit 1; }; done
fi
echo "build ok"
