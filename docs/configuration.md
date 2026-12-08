# Configuration

Each instance owns exactly one `config.json`:

```json
{
  "version": 1,
  "instance": "demo",
  "server": {
    "host": "127.0.0.1",
    "port": 8800,
    "request_timeout_seconds": 30,
    "max_body_bytes": 1048576,
    "allow_remote": false
  },
  "auth": { "enabled": true, "tokens_file": "tokens.json" },
  "provider": { "type": "mock", "options": {} },
  "logging": { "level": "INFO", "file": "state/gateway.log" }
}
```

Rules:

* `version` must be `1`; unknown keys anywhere are rejected, so a typo surfaces immediately.
* `server.port` must be `1024–65535` and must not already belong to another instance of the same data root.
* `server.host` must be loopback unless `server.allow_remote` is `true`.
* `auth.tokens_file` must be a plain file name; `logging.file` must stay inside the instance directory.
* `instance` must match the directory name, and the name pattern `[a-z0-9][a-z0-9._-]{0,31}`.

Validation is a pure function (`config.parse_config`) and is unit-tested, so the
same rules apply to a generated config, a hand-edited config and the files under
`examples/`.
