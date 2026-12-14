#!/usr/bin/env bash
# Shared paths / tool detection for the chess sample scripts.
set -euo pipefail
CHESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # sample/chess
REPO_DIR="$(cd "$CHESS_DIR/../.." && pwd)"
LEDGER_CPP="$REPO_DIR/cpp"              # C++ framework (include/, src/, lrl/)
LEDGER_JAVA="$REPO_DIR/java/src"        # Java port
LEDGER_PY="$REPO_DIR/python"            # Python port
GENERATOR="$REPO_DIR/generator"         # LRL -> C++/Java/Python
CPP2JSON="$REPO_DIR/externals/cpp2json" # git submodule
RULES="$CHESS_DIR/chess.lrl"
BUILD="$CHESS_DIR/build"
CPP_BIN="$BUILD/cpp/bin"
JAVA_CLASSES="$BUILD/java/classes"
CPP_PORT="${CPP_PORT:-8080}"; JAVA_PORT="${JAVA_PORT:-8081}"; PY_PORT="${PY_PORT:-8082}"

find_java_home() {
  if [ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/javac" ]; then return 0; fi
  local c
  for c in /opt/homebrew/opt/openjdk@17 /opt/homebrew/opt/openjdk /usr/local/opt/openjdk@17 /usr/local/opt/openjdk \
           /usr/lib/jvm/default-java /usr/lib/jvm/java-17-openjdk-amd64; do
    if [ -x "$c/bin/javac" ]; then export JAVA_HOME="$c"; return 0; fi
  done
  if [ -x /usr/libexec/java_home ]; then
    c="$(/usr/libexec/java_home 2>/dev/null || true)"
    if [ -n "$c" ] && [ -x "$c/bin/javac" ]; then export JAVA_HOME="$c"; return 0; fi
  fi
  if command -v javac >/dev/null 2>&1; then
    c="$(dirname "$(dirname "$(readlink -f "$(command -v javac)" 2>/dev/null || command -v javac)")")"
    if [ -x "$c/bin/javac" ]; then export JAVA_HOME="$c"; return 0; fi
  fi
  return 1
}
need_java() { find_java_home || { echo "JDK (javac) not found: set JAVA_HOME (macOS: brew install openjdk@17)" >&2; exit 1; }; }
need_python() { command -v python3 >/dev/null || { echo "python3 not found" >&2; exit 1; }; }
CXX="${CXX:-$(command -v clang++ || command -v g++ || true)}"
need_cpp2json() { [ -f "$CPP2JSON/cpp2json.h" ] || { echo "cpp2json submodule missing: run 'git submodule update --init' in $REPO_DIR" >&2; exit 1; }; }
