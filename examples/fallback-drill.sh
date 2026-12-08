#!/usr/bin/env bash
# Demonstrate automatic failover inside one instance, with no real account:
# the first member fails, the standby answers, and the health loop later
# restores the first member. Nothing but the standard library is used.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT/src"
GARDANEH="${GARDANEH:-python3 -m gardaneh}"

DATA_ROOT="$(mktemp -d)"
trap 'rm -rf "$DATA_ROOT"; [ -n "${SERVER:-}" ] && kill "$SERVER" 2>/dev/null || true' EXIT
export GARDANEH_HOME="$DATA_ROOT"

$GARDANEH init drill --provider chain --options-json '{
  "strategy": "failover",
  "cooldown_seconds": 3,
  "health_interval_seconds": 1,
  "max_attempts": 3,
  "services": [
    {"name": "flaky",   "type": "mock", "options": {"models": ["m1"], "fail_times": 1}},
    {"name": "standby", "type": "mock", "options": {"models": ["m1"], "prefix": "[standby]"}}
  ]
}' > /dev/null

DRILL_TOKEN="$($GARDANEH token add drill --label drill | sed -n 's/^token *: *//p')"
export DRILL_TOKEN

$GARDANEH run drill > "$DATA_ROOT/server.log" 2>&1 &
SERVER=$!
for _ in $(seq 1 40); do
  curl -sf -o /dev/null http://127.0.0.1:8800/healthz && break
  sleep 0.25
done

ask() {
  python3 - "$1" <<'PY'
import json, os, sys, urllib.request

prompt = sys.argv[1]
payload = json.dumps({"model": "m1",
                      "messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
request = urllib.request.Request("http://127.0.0.1:8800/v1/chat/completions",
                                data=payload, method="POST")
request.add_header("Content-Type", "application/json")
request.add_header("Authorization", "Bearer " + os.environ["DRILL_TOKEN"])
with urllib.request.urlopen(request, timeout=10) as response:
    answer = json.load(response)
print("asked {!r:<12} -> answered by {:<8} : {}".format(
    prompt,
    answer.get("x_gardaneh_service"),
    answer["choices"][0]["message"]["content"][:44],
))
PY
}

echo "1) the first member is scripted to fail, so the standby answers"
ask "attempt 1"
echo "2) while the cooldown lasts, the standby keeps answering"
ask "attempt 2"
echo "3) the health loop has meanwhile restored the first member"
sleep 4
ask "attempt 3"
echo
$GARDANEH services drill
