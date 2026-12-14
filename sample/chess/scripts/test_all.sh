#!/usr/bin/env bash
# Full verification: build, checker + rules tests in all 3 languages, const-enforcement probes, then start all
# three servers and run the black-box conformance suite (incl. byte-identical state across languages) and self-play clients.
source "$(dirname "$0")/common.sh"; need_python; need_java
"$CHESS_DIR/scripts/build_all.sh"
fail=0
step() { echo; echo "### $*"; }
run() { "$@" || { echo "!! failed: $*"; fail=1; }; }

step "LRL checker negative tests"; run python3 "$GENERATOR/tests/checker_tests.py"
step "regenerating is deterministic (generated files unchanged)"
tmp="$(mktemp -d)"; python3 "$GENERATOR/lrlgen.py" "$RULES" --python "$tmp/p.py" --java "$tmp/j" --cpp "$tmp/c.h"
cmp -s "$tmp/p.py" "$BUILD/python/chess_gen.py" && cmp -s "$tmp/j/chess/Chess.java" "$BUILD/java/src/chess/Chess.java" && cmp -s "$tmp/c.h" "$BUILD/cpp/chess_gen.h" && echo ok || { echo "generated sources differ"; fail=1; }
rm -rf "$tmp"

step "rules tests (perft + 29 scenarios incl. clocks) per language"
run python3 "$CHESS_DIR/tests/rules_test.py"
run "$JAVA_HOME/bin/java" -cp "$JAVA_CLASSES" app.RulesTest "$CHESS_DIR/tests/rules_spec.json"
run "$CPP_BIN/rules_test" "$CHESS_DIR/tests/rules_spec.json"

step "const enforcement probes (each must be rejected)"
if "$CXX" -std=c++17 -w -fsyntax-only -I"$LEDGER_CPP/include" -I"$LEDGER_CPP/lrl" -I"$CPP2JSON" -I"$BUILD/cpp" "$CHESS_DIR/tests/const_probe/probe.cpp" 2>/dev/null; then echo "c++: MUTATOR REACHABLE"; fail=1; else echo "c++: mutators not callable through const model (ok)"; fi
if "$JAVA_HOME/bin/javac" -d "$(mktemp -d)" -cp "$JAVA_CLASSES" "$CHESS_DIR/tests/const_probe/Probe.java" 2>/dev/null; then echo "java: MUTATOR REACHABLE"; fail=1; else echo "java: view has no mutators (ok)"; fi
run python3 "$CHESS_DIR/tests/const_probe/probe.py"

step "start servers (cpp:$CPP_PORT java:$JAVA_PORT python:$PY_PORT)"
pids=()
cleanup() { for p in "${pids[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT
"$CPP_BIN/chess_server" --port "$CPP_PORT" >/dev/null 2>&1 & pids+=($!)
"$JAVA_HOME/bin/java" -cp "$JAVA_CLASSES" app.ServerMain --port "$JAVA_PORT" >/dev/null 2>&1 & pids+=($!)
python3 "$CHESS_DIR/python/server_main.py" --port "$PY_PORT" >/dev/null 2>&1 & pids+=($!)
for port in "$CPP_PORT" "$JAVA_PORT" "$PY_PORT"; do
  for i in $(seq 1 50); do curl -sf "http://127.0.0.1:$port/health" >/dev/null 2>&1 && break; sleep 0.2; done
  curl -sf "http://127.0.0.1:$port/health" >/dev/null || { echo "server on $port did not start"; fail=1; }
done

step "conformance suite against all three servers"
run python3 "$CHESS_DIR/tests/conformance.py" --ports "$CPP_PORT,$JAVA_PORT,$PY_PORT"

step "self-play clients (each language client against each language server)"
model=100
clients=("$CPP_BIN/chess_client" "$JAVA_HOME/bin/java -cp $JAVA_CLASSES app.ClientMain" "python3 $CHESS_DIR/python/client_main.py")
cn=(cpp java python); ports=("$CPP_PORT" "$JAVA_PORT" "$PY_PORT")
for ci in 0 1 2; do for si in 0 1 2; do
  model=$((model+1))
  # shellcheck disable=SC2086
  out=$(${clients[$ci]} --port "${ports[$si]}" --model $model --moves 60 --batch 6 --seed $model --shuffle --dup 2>&1 | tail -1)
  printf "  %-6s client -> %-6s server : %s\n" "${cn[$ci]}" "${cn[$si]}" "$out"
  [ "$out" = "IN SYNC" ] || fail=1
done; done

echo
if [ $fail -eq 0 ]; then echo "ALL TESTS PASSED"; else echo "SOME TESTS FAILED"; exit 1; fi
