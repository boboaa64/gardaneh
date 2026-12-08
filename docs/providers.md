# Providers

| type | network | credential | notes |
|---|---|---|---|
| `mock` | none | none | deterministic; scriptable failures and tool calls |
| `openai_compatible` | yes | `session.json.api_key` or env named by `api_key_env` | any endpoint exposing `/chat/completions` and `/models` |
| `http_template` | yes | values from `session.json` | operator-supplied endpoint, headers and body template |
| `chain` | via members | per member | ordered failover; chains cannot be nested |

`mock` options: `models`, `fail_times`, `always_fail`, `error_kind`, `latency_ms`, `tool_call`, `prefix`.
`chain` options: `services[]`, `strategy` (`failover`/`round_robin`), `cooldown_seconds`, `health_interval_seconds`,
`max_attempts`, `health_probe_enabled`, `persist_health`.

A member entry is:

```json
{"name": "deepseek", "type": "openai_compatible",
 "options": {"base_url": "https://api.deepseek.com/v1", "api_key_env": "DEEPSEEK_API_KEY"}}
```

A member may add `"session_key": "deepseek"` to read its credential block from the
instance's own `session.json` instead of the shared session, keeping credentials
separated even inside one instance.

`http_template` substitutes `{{model}}`, `{{prompt}}`, `{{messages_json}}` and
`{{session.<key>}}` literally — never by evaluation — and reads the answer by
walking `text_path` such as `choices.0.message.content`.
