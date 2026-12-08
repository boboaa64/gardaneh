# Security

* Loopback by default. Binding anywhere else requires `server.allow_remote: true`.
* `instances/<name>` and `state/` are `0700`; `session.json`, `tokens.json` and the
  chain health file are `0600`; writes are atomic (temp file + `os.replace`).
* Tokens: 32 random bytes, `gardaneh_` prefix, only the SHA-256 digest is stored,
  comparison is constant time over every record. The raw value is printed once at
  creation and never logged.
* Log redaction rewrites credential-shaped substrings (`Bearer …`, `api_key`,
  `token`, `secret`, `password`) to `****`. It is best-effort pattern matching.
* Request handling refuses chunked bodies, caps `Content-Length` before reading,
  validates every JSON field with explicit ranges, and answers failures with one
  envelope: `{"error": {"message": …, "type": …}}`.
* MCP exposes three read-mostly tools; there is no shell, filesystem, or network
  tool a client could abuse.
* Instance names are allow-listed and cannot contain path separators, so an
  instance can never address another instance's directory.

Not provided: encryption at rest, TLS, multi-user isolation, rate limiting.
