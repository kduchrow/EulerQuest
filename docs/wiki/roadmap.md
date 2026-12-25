# Roadmap & known limits

Open ideas and deliberate PoC limits.

## Roadmap & open ideas

- **#42** Relay cluster & discovery (main topic, prototype available)
- **#43** Later: microservice split (app / relay / validator / bot)
- **#44** Reconsider points → EXP/level system
- **#45** Whiteboard expansion (eraser, pressure, export)


## Known PoC limits

- No email / password-reset-by-mail (admins can set a new password in the admin card)
- Federation export is unsigned.
- Feedback only takes effect on the next day's set.
- Wolfram is enrichment only, not a task source.
- XP engine v1 changes the point values compared to the first PoC (level factor
  + time bonus).
- MCP: no SSE streaming, request/response only; no OAuth (bearer keys only).
- The Docker image is built in CI; local Docker builds require a Docker daemon
  (the reference deployment ran the same code natively as a process).


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
