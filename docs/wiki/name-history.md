# Name history: MathQuest → EulerQuest

Why the project was renamed and what stays compatible.

## Name: EulerQuest (formerly MathQuest) — 0.17.0

The project is now called **EulerQuest** (`eulerquest.de`) — Euler is the mascot everywhere in
the app and "MathQuest" was already used by several unrelated apps. The rename follows a
**hybrid** approach so running instances keep working without config changes:

- **Public surface renamed:** UI titles/header, PWA manifest, README/docs, HA add-on
  (`name: EulerQuest`, `slug: eulerquest`), Unraid template (`unraid/eulerquest.xml`, old
  `mathquest.xml` stays as an alias), container/image names (`ghcr.io/kduchrow/eulerquest`),
  MCP `serverInfo.name` = `eulerquest`, webhook signature header `X-EulerQuest-Signature`
  (legacy `X-MathQuest-Signature` is still sent), User-Agent strings.
- **Internals kept for compatibility:** API paths (`/api/v1/...`), SQLite schema, database file
  `mathquest.db`, backup filenames `mathquest-*.db`, relay protocol, and the env-var prefix.
- **Env vars:** `EULERQUEST_*` is the new spelling; the legacy `MATHQUEST_*` names still work.
  `app/envcompat.py` mirrors `EULERQUEST_<X>` ↔ `MATHQUEST_<X>` at import time, so either spelling
  configures the same setting (existing `.env`, Unraid and add-on configs stay valid).
- **Old URLs** (`github.com/kduchrow/MathQuest`, GHCR `mathquest` tags) keep working via GitHub's
  repository redirect and the previously published images; new releases publish to
  `ghcr.io/kduchrow/eulerquest`.


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
