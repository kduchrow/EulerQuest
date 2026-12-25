# MCP server & API keys

Model Context Protocol server for AI clients and API key management.

## MCP server & API keys (issue #1)

EulerQuest is an **MCP server** (Model Context Protocol, JSON-RPC 2.0,
Streamable HTTP without streaming):

- **Endpoint:** `POST https://<host>/mcp` (also `/api/v1/mcp`)
- **Auth:** `Authorization: Bearer mqk_…` — a **per-account API key** (not the
  web login).
- **Keys in the account:** web UI → card “🔑 MCP & API-Keys”, or via API:
  ```bash
  curl -s -H "Authorization: Bearer <session>" -H "Content-Type: application/json" \
       -d '{"label":"my-agent"}' https://<host>/api/v1/keys
  # -> {"key":"mqk_…","meta":{"prefix":"mqk_abc…","masked":"mqk_abc…"}}
  ```
  The full key appears **exactly once** in this response. Only its SHA-256
  hash (+ prefix for display) is stored — plaintext cannot be recovered.
  `POST /api/v1/keys/{id}/rotate` (old key invalid immediately) and `/revoke`
  are available at any time.
- **Scoping:** every MCP call runs with the key's `user_id` — tools can only
  read/write that account's data (tested: a key from account B never sees
  account A).
- **Tools:** `get_daily`, `submit_answer`, `set_feedback`, `get_stats`,
  `get_leaderboard`, `help`
- **Example (initialize + tool call):**
  ```bash
  curl -s -X POST https://<host>/mcp -H "Authorization: Bearer mqk_…" -H "Content-Type: application/json" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
  curl -s -X POST https://<host>/mcp -H "Authorization: Bearer mqk_…" -H "Content-Type: application/json" \
    -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_daily","arguments":{}}}'
  ```
  Responses are `{"jsonrpc":"2.0","id":…,"result":…}`; tool results are JSON
  text in `result.content[0].text`, tool errors have `result.isError=true`.
  Notifications (no `id`) → 202.
- **MCP client (e.g. Hermes):** register an HTTP server at `https://<host>/mcp`
  with header `Authorization: Bearer mqk_…` — no SSE/WebSocket required.


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
