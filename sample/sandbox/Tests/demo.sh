#!/bin/bash
# Starts the server, runs several client scenarios against it, prints the server's verdict log.
cd "$(dirname "$0")/.." || exit 2
PORT=${PORT:-18090}
build/sandbox_server --port $PORT --max-skew 100000000 > /tmp/sandbox_server.log 2>&1 &
SRV=$!
trap 'kill -INT $SRV 2>/dev/null' EXIT
sleep 0.5
rc=0
echo "### 1. ten commands per batch, ordered"; build/sandbox_client --port $PORT --batches 3 --batch-size 10 --warp || rc=1
echo; echo "### 2. offline: 6 batches stored, sent shuffled and duplicated"; build/sandbox_client --port $PORT --batches 6 --offline 6 --shuffle --dup --warp || rc=1
echo; echo "### 3. hacked client (must be reported as MISMATCH)"; build/sandbox_client --port $PORT --batches 3 --tamper --warp || rc=1
echo; echo "### server log"; cat /tmp/sandbox_server.log
exit $rc
