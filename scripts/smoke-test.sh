#!/usr/bin/env bash
# End-to-end smoke test against a throw-away data root. No network required.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT/src"
GARDANEH_HOME="$(mktemp -d)"
export GARDANEH_HOME
trap 'rm -rf "$GARDANEH_HOME"; [ -n "${SERVER:-}" ] && kill "$SERVER" 2>/dev/null || true' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }

echo "== init =="
OUT="$(python -m gardaneh init smoke --token-label smoke)"
TOKEN="$(printf '%s\n' "$OUT" | sed -n 's/^access token.*$//; /^  gardaneh_/p' | tr -d ' ')"
[ -n "$TOKEN" ] || fail "init did not print a token"

echo "== permissions =="
MODE="$(stat -c '%a' "$GARDANEH_HOME/instances/smoke/tokens.json")"
[ "$MODE" = "600" ] || fail "tokens.json mode is $MODE, expected 600"

echo "== serve =="
python -m gardaneh run smoke >/tmp/gardaneh-smoke.log 2>&1 &
SERVER=$!
for _ in $(seq 1 40); do
  curl -sf -o /dev/null http://127.0.0.1:8800/healthz && break
  sleep 0.25
done

echo "== healthz =="
curl -sf http://127.0.0.1:8800/healthz | grep -q '"status": "ok"' || fail "healthz"

echo "== auth is enforced =="
CODE="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8800/v1/models)"
[ "$CODE" = "401" ] || fail "unauthenticated /v1/models returned $CODE"

echo "== chat =="
curl -sf -X POST http://127.0.0.1:8800/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"smoke"}]}' | grep -q 'chat.completion' \
  || fail "chat completion"

echo "== status =="
curl -sf http://127.0.0.1:8800/status -H "Authorization: Bearer $TOKEN" | grep -q 'active_service' \
  || fail "status endpoint"

echo "== mcp stdio =="
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' \
  | python -m gardaneh mcp smoke | grep -q 'chat_completion' || fail "mcp tools/list"

echo "== doctor =="
python -m gardaneh doctor || fail "doctor"

echo "smoke test passed"
