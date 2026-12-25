# Architecture

Processes, modules, data flow, SQLite schema and federation export.

## Architecture

```
app/
  db.py          SQLite schema (users, sessions, days, lessons, tasks, peers, meta, api_keys, receipts, attestations)
  auth.py        PBKDF2 passwords, session tokens, Matrix MXID → account, MCP API keys
  xp.py          deterministic XP engine (engine version 1)
  ledger.py      XP receipts, hash chain, peer verification (issue #2)
  mcp.py         MCP server (JSON-RPC 2.0, tools) for AI agents (issue #1)
  generators.py  task generators + tolerant answer checker
  engine.py      daily sets, points, streak, feedback/level, federation
  chat.py        chat commands (shared by Matrix bot and web UI)
  matrix_bot.py  Matrix client (login/sync/send) + daily scheduler
  wolfram.py     optional Wolfram|Alpha enrichment
  server.py      HTTP server, JSON API, static UI
  static/index.html  web UI incl. mascot “Euler” (inline SVG)
relay/           relay-cluster prototype (issue #42, not wired into the app yet)
  relay.py       WebSocket relay: register/directory/discoverable, cluster gossip,
                 hop-limited task routing (budget = max(1, ceil(log2 N)))
  client.py      small relay client helper (tests / future app transport)
  selftest.py    4-relay experiments: mesh, star, chain (discovery + hop TTL)
```

Web and chat share `chat.handle_chat()` — same text, same flow.


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
