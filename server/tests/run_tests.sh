#!/usr/bin/env bash
# Runs the tests against the full server: the Docker image with SQLite and Redis, started from docker-compose.yml
# as its own project (ledger-test) on port 18080, with empty volumes that are deleted afterwards.
#
#     server/tests/run_tests.sh              every test
#     server/tests/run_tests.sh server       only test_server.py      (also: runtimes, identity, accounts, stress,
#                                            multiplayer: a server on the 3-seat test game tests/game_tally)
#     LEDGER_RUNTIME=python ...              the server's workers in Python (or java, with LEDGER_INSTALL_JAVA=1; default cpp)
#     LEDGER_TEST_CLIENT_RUNTIME=java ...    the test clients' workers in that language (default cpp)
#     LEDGER_TEST_KEEP=1 ...                 leave the containers running afterwards (docker compose -p ledger-test down -v)
#     STRESS_PAIRS / STRESS_GAMES / STRESS_LOSS / STRESS_SEED       see test_stress.py
#
# First the game's LRL rules are checked and translated again (build_models.sh --all), so the generated code the
# server builds is the code of the rules. The test clients simulate locally like a game does: they need python3 and
# a C++17 compiler on this machine (test_runtimes.py also uses a JDK if there is one).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
WORK="${LEDGER_TEST_WORK:-${TMPDIR:-/tmp}/ledger-test}"
WHICH="${1:-all}"

export COMPOSE_PROJECT_NAME=ledger-test
export LEDGER_HTTP_PORT="${LEDGER_HTTP_PORT:-18080}"
export LEDGER_ADMIN_TOKEN="${LEDGER_ADMIN_TOKEN:-test-admin-$RANDOM$RANDOM}"
export LEDGER_NEW_PLAYER_LOGIC=1.0.0
export LEDGER_NEW_PLAYER_DATA=2026_12_28
export LEDGER_WORKERS_PER_VERSION=4
export LEDGER_DEV_IDENTITIES=1   # the "dev" sign-in provider and email codes in the replies: test servers only

export LEDGER_TEST_URL="http://127.0.0.1:$LEDGER_HTTP_PORT"
export LEDGER_TEST_ADMIN_TOKEN="$LEDGER_ADMIN_TOKEN"
export LEDGER_TEST_COMPOSE_PROJECT="$COMPOSE_PROJECT_NAME"
export LEDGER_TEST_BUILD_DIR="$WORK/client-build"

mkdir -p "$WORK"
cd "$REPO"

echo "== the games' rules: LRL -> C++, Java, Python (game_chess/generated, server/tests/game_tally/generated)"
./build_models.sh --pathToGameLogic game_chess --all
./build_models.sh --pathToGameLogic server/tests/game_tally --all

cleanup() {
    docker compose logs server > "$WORK/server.log" 2>&1 || true
    if [ -z "${LEDGER_TEST_KEEP:-}" ]; then
        docker compose down -v --remove-orphans > /dev/null 2>&1 || true
    fi
    echo "server log: $WORK/server.log"
}
trap cleanup EXIT

echo "== starting the server (Docker, project $COMPOSE_PROJECT_NAME, port $LEDGER_HTTP_PORT)"
docker compose down -v --remove-orphans > /dev/null 2>&1 || true
docker compose up --build -d --wait --wait-timeout 600

echo "== test client environment ($WORK/venv)"
if [ ! -x "$WORK/venv/bin/python" ]; then
    python3 -m venv "$WORK/venv"
fi
"$WORK/venv/bin/pip" install --quiet -r "$HERE/requirements.txt"

status=0
for test in runtimes identity server accounts stress; do
    if [ "$WHICH" = all ] || [ "$WHICH" = "$test" ]; then
        echo "== test_$test.py"
        "$WORK/venv/bin/python" "$HERE/test_$test.py" || status=1
    fi
done

# the same server image on another game: sessions of three players
if [ "$WHICH" = all ] || [ "$WHICH" = multiplayer ]; then
    echo "== restarting the server on server/tests/game_tally"
    docker compose logs server > "$WORK/server-chess.log" 2>&1 || true
    docker compose down -v --remove-orphans > /dev/null 2>&1 || true
    LEDGER_GAME_PATH=./server/tests/game_tally LEDGER_NEW_PLAYER_LOGIC=1.0.0 LEDGER_NEW_PLAYER_DATA=2027_01_01 \
        docker compose up --build -d --wait --wait-timeout 600
    echo "== test_multiplayer.py"
    "$WORK/venv/bin/python" "$HERE/test_multiplayer.py" || status=1
fi
exit $status
