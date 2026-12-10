#!/usr/bin/env bash
# Run every test suite against a freshly started server on a scratch port.
# Usage: ./run_tests.sh
set -euo pipefail
cd "$(dirname "$0")"
PORT="${TEST_PORT:-18099}"
export PORT
python3 app.py > /tmp/nightwatch-test.log 2>&1 &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT
for i in $(seq 1 50); do
  if curl -s -m 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then break; fi
  sleep 0.1
done
echo "== parser unit tests =="
python3 tests/test_parser.py
python3 tests/test_parser2.py
python3 tests/test_parser3.py
echo "== Night 0 replay =="
python3 tests/replay_night0.py "http://127.0.0.1:$PORT"
echo "== engine tests =="
python3 tests/test_engine.py "http://127.0.0.1:$PORT"
python3 tests/test_engine2.py "http://127.0.0.1:$PORT"
python3 tests/test_engine3.py "http://127.0.0.1:$PORT"
echo "ALL TESTS PASSED"
