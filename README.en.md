# gardaneh

> ✍️ **Edited and rewritten by “Khanom Mohandes”.**

`gardaneh` is a local, multi-instance gateway that fronts an ordered **chain** of
chat services with automatic failover.

- **Isolation per instance:** its own `config.json`, its own `session.json` and
  `tokens.json`, its own port. No instance reads another instance's files.
- **Chain with failover:** the first healthy member answers; a failing member is
  parked for a cooldown and re-probed by a background health loop.
- **Status address:** `GET /status` (authenticated) reports every member, its
  health and which one is active now; `GET /healthz` reports the active member
  without credentials. `gardaneh status <name>` does the same from a terminal.
- **Built-in mock provider:** works offline, can fail on purpose (`fail_times`,
  `always_fail`, `error_kind`, `latency_ms`) and can answer with a tool call
  (`tool_call`), so failover and tool paths are testable without an account.
- **Conservative by default:** binds to `127.0.0.1`, refuses a non-loopback bind
  unless `allow_remote` is acknowledged, writes credential files as `0600`,
  stores tokens hashed, and redacts credential-shaped strings from logs.

## Quick start

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
gardaneh init demo                 # prints the access token exactly once
gardaneh run demo                  # serves on 127.0.0.1:8800
curl -s http://127.0.0.1:8800/healthz
```

A chain with DeepSeek first and two successors:

```bash
gardaneh init deepseek-first --provider chain \
  --options-file examples/chain-options.deepseek.json
```

## Risks (read before pointing it anywhere real)

1. **Upstream terms of service** — connecting the chain to a free service or a
   web session is your responsibility; account suspension is a real outcome.
2. **Credentials on disk** — `session.json` / `tokens.json` are protected by file
   permissions only; there is no encryption at rest.
3. **Tokens in client configs** — coding clients keep the token in their own
   settings; mint one token per client so you can revoke just that one.
4. **No TLS** — the HTTP surface is for the loopback case; anything reachable
   beyond the host needs a reverse proxy with TLS.
5. **Failover changes behaviour** — different members answer in different voices
   at different quality; the chain raises availability, not consistency.
6. **Health probing generates traffic** — one small request per interval for a
   parked networked member.
7. **Log redaction is best-effort** — pattern based, not a guarantee.
8. **One instance = one trust boundary** — not designed for multi-user sharing.
9. **Data leaves the host** — every request sends the conversation to the members
   of that chain.
10. **The `mock` provider is not a real model** — a fresh instance is a
    rehearsal, not a working assistant.

## Compatibility

Written for Python 3.9+, exercised here on 3.11; `pyproject.toml` and the CI
matrix declare 3.9–3.12, but only 3.11 was actually run in this environment.

MIT licensed. See [LICENSE](LICENSE).
