# Admin tools, operations & reliability

Admin page, rate limits, health checks, backups and watchdogs.

## Admin tools (instance maintenance)

Maintenance actions are exposed as **MCP admin tools** instead of open HTTP endpoints. They only
appear in `tools/list` and only execute when the authenticated account's username is listed in
`MATHQUEST_ADMIN_USERS` (comma separated, case-insensitive) and — with OIDC enabled — a provider
role configured via `EULERQUEST_OIDC_ADMIN_ROLE` (see [OpenID Connect login](oidc.md); the admin
page then also has a **Single Sign-on** section to map/unmap accounts). With the variable unset, no admin
tool exists at all — a regular player key cannot even see them.

| Tool | What it does |
|---|---|
| `admin_list_users` | all accounts: points, streak, created/last, deleted flag, lessons/receipts/active keys |
| `admin_delete_user {username, confirm}` | hard-deletes accounts **without receipts** (lesson rows gone too); accounts **with receipts** are soft-deleted: `users.deleted_at` set, sessions and API keys revoked, hidden from leaderboard/export — receipts stay so the hash chain remains verifiable. `confirm` must repeat the username; you cannot delete yourself. |
| `admin_restore_user {username}` | clears the soft-delete flag (sessions/API keys stay revoked, log in again) |
| `admin_rename_user {username, new_username}` | renames an account (login uses the new name; existing receipts keep the old username text) |
| `admin_set password` | via HTTP: `POST /api/v1/admin/users/{name}/password {password}` (also in the admin card) |

**Web UI (admin page):** when the logged-in account is an admin (`is_admin` in `GET /api/v1/me`), the
app shows the card “🛠 Admin – Benutzer”: every account with points/streak/lessons/receipts/keys
and buttons *Rename*, *Delete* (asks to repeat the username; hard delete without receipts, soft with
receipts) and *Restore*. Same operations via HTTP:

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/admin/users` | admin only: user list |
| POST | `/api/v1/admin/users/{name}/delete` · `/rename` · `/restore` | admin only (403 otherwise); body `{confirm}` / `{new_username}` |

Example with any MCP client: `tools/call` → `{"name":"admin_delete_user","arguments":{"username":"ghost","confirm":"ghost"}}`.
Deleted or soft-deleted accounts can no longer log in and their API keys stop working.


## Operations & reliability

- **Backups**: one automatic snapshot per day (sqlite3 online backup API, safe
  under WAL) into `MATHQUEST_BACKUP_DIR` (default `<db dir>/backups`), pruned to
  `MATHQUEST_BACKUP_KEEP` (default 14). Manual: admin card button, `POST
  /api/v1/admin/backup`, or `python3 scripts/backup_db.py`. Download via admin
  card or `GET /api/v1/admin/backups/{name}`. Disable auto with
  `MATHQUEST_BACKUP_AUTO=0`.
- **Rate limits** (in-memory, per client IP): login 10/min per IP+username,
  register 40/min; over the limit → HTTP 429.
- **Passwords**: self-service `POST /api/v1/account/password` (web card “Konto &
  Passwort”) and admin reset `POST /api/v1/admin/users/{name}/password`; other
  sessions of the account are invalidated in both cases.
- **Friends**: only admins add/remove peer servers; the UI shows peer health
  (`last_seen` / `last_error`); the public export can be switched off.
- **Audit log**: admin actions (user delete/rename/restore/password, backup
  create/download, friend add/remove, federation toggle, own password change)
  land in the `audit` table, shown in the admin card and at
  `GET /api/v1/admin/audit`.
- **Healthcheck**: Docker `HEALTHCHECK` polls `/api/v1/health`.
- **PWA / installable app**: `/manifest.json` + `/sw.js` (network-first, offline
  shell fallback) with PNG icons 192/512 + maskable + apple-touch-icon 180,
  `display: standalone`, shortcuts ("Heute", "Highscore"), safe-area padding and
  an in-app "Installieren" card (`beforeinstallprompt`, iOS hint for
  Share → Add to Home Screen). Chrome reports no installability errors.
  No app store, no native build – the website *is* the app.
- **Weekly review**: `!weekly` in chat, or a Sunday cron calling
  `POST /api/v1/bridge/weekly` (`scripts/mathquest_weekly.py`).
- **Per-kind stats**: `/api/v1/me` now includes `by_kind`
  (`answered/correct/accuracy/avg_seconds`) and `freeze_available`.


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
