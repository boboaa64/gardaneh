# Architecture

```
cli  ──▶  instances ──▶  config
 │            │
 │            └──▶  secrets / paths / ports
 │
 ├──▶ server (HTTP: /healthz /readyz /status /v1/* /mcp) ──▶ service ──▶ providers ──▶ chain ──▶ members
 └──▶ mcp    (stdio: JSON-RPC)                          ──▶ service ──▶ providers
```

* `config.py` — strict schema validation for `config.json`. Unknown keys are rejected.
* `instances.py` — instance registry: create, resolve, list, `used_ports`.
* `paths.py` — the on-disk layout plus atomic, permission-aware writers.
* `ports.py` — availability probes and per-instance port allocation.
* `secrets.py` — token minting, SHA-256 storage, constant-time verification.
* `service.py` — one bound instance: config, session, token store, provider.
* `api.py` — OpenAI-compatible request parsing and response building.
* `server.py` — routing, bearer auth, request limits, single JSON envelope.
* `mcp.py` — MCP JSON-RPC: `initialize`, `ping`, `tools/list`, `tools/call`.
* `providers/` — `mock` (offline, scriptable), `openai_compatible`, `http_template`, `chain`.

Every process that touches an instance does so through `instances.resolve_instance`,
so a missing or malformed instance fails before any socket is opened.
