# Clients

## MCP over stdio

```json
{"mcpServers": {"gardaneh-demo": {"command": ["gardaneh", "mcp", "demo"]}}}
```

Diagnostics go to stderr; stdout carries JSON-RPC only.

## MCP over HTTP

`POST http://127.0.0.1:8803/mcp` with `Authorization: Bearer <token>`. Single
messages and batches are accepted; a batch containing only notifications answers
`202` with an empty body.

## OpenAI-compatible HTTP

```bash
curl -s http://127.0.0.1:8800/v1/models -H "Authorization: Bearer $TOKEN"
curl -s -X POST http://127.0.0.1:8800/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"model":"mock-small","messages":[{"role":"user","content":"hi"}]}'
```

The answer carries `x_gardaneh_service` naming the chain member that actually
served the request. Requests that a member answers with a tool call return
`finish_reason: "tool_calls"` together with `message.tool_calls`.

## Operations

```bash
curl -s http://127.0.0.1:8800/healthz                       # active member, no token
curl -s http://127.0.0.1:8800/status -H "Authorization: Bearer $TOKEN"
gardaneh services demo
```
