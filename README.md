# EulerQuest 🦉

**Open-source, gamified math learning for every level — from primary school to PhD — decentralized, self-hosted and mutually verified.**

Anyone can run their own instance. Friend groups connect their servers into a network,
recompute each other's XP and share a leaderboard — no central platform, no mandatory
account, and (with the relay cluster below) no need for a public IP.

## Vision

- **Every level:** daily units (warm-up, equations, challenge, mission, free practice)
  with adaptive difficulty; planned expansion up to high-school/university and PhD level
  (calculus, linear algebra, proofs, statistics).
- **Open source & self-hostable:** one instance per family, study group or classroom;
  Python stdlib + SQLite, no build step, no vendor.
- **Decentralized & verified:** XP are stored as hash-chained receipts and recomputed
  by peer servers ("confirmed" only at quorum); checkpoints notarise the history. No
  one has to blindly trust a single server operator.
- **No public IP required:** local servers (DS-Lite/CGNAT) connect to a **relay cluster**;
  discovery, friendships and validation are routed through relays (`relay/`, issue #42).
- **Gamified:** streak, XP, levels, trophies, missions, duels, blitz mode; turning the
  points system into an **EXP/level system** is on the roadmap (#44).
- **Later:** split into microservices (app / relay / validator / bot, #43) so the
  decentralized pieces become independently deployable.

A gamified math trainer in the spirit of Duolingo — but decentralized: everyone
runs their own server, friends are added as peers, and the highscore is shared.
Pure Python (stdlib only) + SQLite, no build step, no dependencies.

## How the Geometrium grows (visual example)

Every completed day and every confirmed validation mints a **seed**. Seeds alternate: odd seeds
build the crystal form, even seeds deepen the night sky behind it — like a longer exposure. The
artwork below is the same deterministic renderer the app uses (`growthSVG` in `app/static/index.html`,
algo v3), animated from 1 to 200 seeds.

![Geometrium growing from 1 to 200 seeds](docs/media/geometrium-howto.gif)

- Full-quality video: [`docs/media/geometrium-howto.mp4`](docs/media/geometrium-howto.mp4) (1080×720, 19 s)
- The form keeps growing step by step: first rings at 31 seeds, rays at 49, spokes at 63, branching at 75,
  lattice + satellites at 125, jewels at 149, third-order filigree at 187.
- The sky deepens with its own exposure: more stars, brighter hero stars, nebulae (first at 2, then 9, then
  20 sky-seeds), dust lane at 12, bokeh at 30.
- In the detail view the two layers can be toggled on/off to look at the form or the sky on its own.

![Form and sky layers toggled](docs/media/geometrium-layers.png)

![Eight seeds, eight skies](docs/media/geometrium-variations.png)

![Evolution of one seed](docs/media/geometrium-evolution.png)

## Installing

Step-by-step guides for every hosting option (Home Assistant add-on with the one-click button, Docker Compose, Unraid, plain Python, first user/admin, PWA, federation, backups, troubleshooting): **[docs/INSTALL.md](docs/INSTALL.md)**.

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

## Three units per day

1. **🧠 Warm-up** — 5 mental-arithmetic tasks (level 1–10, adaptive; level 6+
   adds fractions, decimals, squares/cubes, roots and percentages)
2. **✏️ Equation** — 3 equations to solve for x (level 1–10; level 7+ includes
   quadratics and 2×2 linear systems)
3. **🔥 Challenge** — 1 task *above* your level (at least base level + 1):
   quadratic, linear system, percentage/word problem, sequence. Failing is
   fine: you get points for attempting, followed by a step-by-step explanation.

Every task carries an explanation; a wrong answer keeps the task open for **one
retry** (explanation first, answer hidden) before it is scored.

Feedback per unit (`!leicht` / `!ok` / `!schwer`, or buttons in the web UI) shifts
the level of the **next** unit of that type by ±1 (max level 10). One missed day
per calendar month is forgiven by a **streak freeze**.

### Points & streak (XP engine v1, see `app/xp.py`)

- **Base XP = `KIND_BASE × level`**: warm-up 2, equation 4, challenge 10 —
  warm-up/equation only when correct, challenge already for an attempt
- **Correct bonus (challenge only)**: `20 × level`
- **Time bonus (correct answers only)**: `min(level, target seconds − seconds
  taken)`, targets 15 s / 40 s / 180 s; no measured time, no bonus. Timing
  starts when a task becomes the next open one (`tasks.served_at` → `elapsed_ms`).
- **Example, new account** (warm-up/equation level 2, challenge level 3 because
  it sits one above): 5×(4+2)=30 + 3×(8+2)=30 + (10×3 + 20×3 + 3)=93 → **153 XP**
  for a perfect day. The XP engine clamps the level factor at 5 (deterministic,
  `ENGINE_VERSION=1`); levels 6–10 make tasks harder without changing the XP cap.
- **Streak**: counts once warm-up **and** equation of a day are finished; a
  streak freeze covers one missed day per month (`users.freeze_month`)
- The rules are pure functions in `app/xp.py` (no I/O) — so any other node can
  recompute the same number (see “Decentralized XP validation”).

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

## API (v1)

All protected endpoints: `Authorization: Bearer <token>` (session token or
MCP API key `mqk_…`).

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/register` | `{username, password}` → `{token}` |
| POST | `/api/v1/login` | `{username, password}` → `{token}` |
| GET | `/api/v1/me` | points, streak, levels, accuracy |
| GET | `/api/v1/daily` | today's 3 units incl. open tasks |
| POST | `/api/v1/answer` | `{lesson_id, answer}` or `{lesson_id, seq, answer}` |
| POST | `/api/v1/feedback` | `{lesson_id, feedback: easy\|ok\|hard}` |
| POST | `/api/v1/chat` | `{text}` → chat reply (commands as in the bot) |
| GET | `/api/v1/leaderboard?scope=global\|friends\|local` | own + friend servers / friend servers only / own server only |
| GET/POST | `/api/v1/friends` | list / add friend server (admin only) |
| POST | `/api/v1/friends/remove` | `{url}` → remove a friend server (admin only) |
| POST | `/api/v1/account/password` | `{current_password, new_password}` (keeps current session, ends others) |
| GET | `/api/v1/admin/backups` | admin only: list SQLite snapshots |
| GET | `/api/v1/admin/backups/{name}` | admin only: download a snapshot |
| POST | `/api/v1/admin/backup` | admin only: create a snapshot now |
| GET | `/api/v1/admin/audit` | admin only: maintenance audit log |
| GET/POST | `/api/v1/admin/federation` | admin only: read/set public export (`{enabled}`) |
| POST | `/api/v1/bridge/weekly` | `X-Bridge-Key` → weekly review text (cron bridge) |
| GET | `/api/v1/admin/backups` … | see “Operations & reliability” |
| GET | `/api/v1/federation/export` | public score export |
| GET | `/api/v1/node` | node identity, features |
| GET | `/api/v1/health` | health check |
| GET/POST | `/api/v1/keys` | list MCP API keys (masked) / create one (key shown only in this response) |
| GET | `/api/v1/relay` | this node's relay connection status (enabled, url, server_id, discoverable, connected, relay_id, max_hops, relays) |
| GET | `/api/v1/relay/directory?query=` | discoverable servers across the relay cluster (query matches name/caps/id); 503 when the relay is down |
| POST | `/api/v1/relay/discoverable` | admin only: `{discoverable: bool}` — opt this server in/out of the public directory |
| POST | `/api/v1/relay/config` | admin only: `{url: "ws://…"}` (empty = off) — persist and switch the main relay at runtime |
| POST | `/api/v1/relay/require-secret` | admin only: `{require: bool}` — private servers only accept relay tasks that carry the shared secret (creates one if missing) |
| POST | `/api/v1/relay/secret` | admin only: `{action: "rotate"\|"clear"}` — rotate/remove the private-access secret (invite link `relay://<id>?secret=…`) |
| GET | `/api/v1/growth` | current Geometrium run (run_seed, days, seed_count, ordered seed kinds), gallery of archived runs, unread seed count |
| POST | `/api/v1/growth/seen` | mark the current run's seeds as seen (stops the Euler “evolved” hint until the next seed) |
| GET/POST | `/api/v1/prefs` | per-user UI preferences (`whiteboard`: `mode` auto/fullscreen/inline, `pen_width` 1–12, `grid`, `palm`, `landscape_hint`); POST accepts a partial patch, unknown keys → 400 |
| POST | `/api/v1/keys/{id}/revoke` · `/rotate` | revoke / rotate a key |
| POST | `/mcp` · `/api/v1/mcp` | MCP endpoint (JSON-RPC 2.0), auth via `mqk_` key |
| POST | `/api/v1/verify/receipt` | public: recompute a receipt + evidence (peer verification) |
| GET | `/api/v1/ledger` | own receipts (hash chain, status, confirmations) |
| GET | `/api/v1/verify/attested` | public: what this node has attested |
| POST | `/api/v1/receipts/verify` | resubmit pending receipts to peers |
| GET | `/api/v1/validators` | server leaderboard: witness credits (own + friend servers) |
| GET/POST | `/api/v1/admin/users` (`/delete`, `/rename`, `/restore`, `/password`) | admin tools (see “Admin tools”) |
| POST | `/api/v1/ledger/reverify` | re-send every own receipt to all peers (catch-up audit) |
| GET/POST | `/api/v1/checkpoints` | local ledger checkpoints / create + publish one now |
| POST | `/api/v1/checkpoint` | public: a peer stores our checkpoint (notarisation) |
| GET | `/api/v1/checkpoints/notarised` | public: checkpoints this node notarised for others |
| POST | `/api/v1/bridge/tasks` | `X-Bridge-Key` → daily task text (cron bridge, no login) |
| POST | `/api/v1/bridge/answer` | `X-Bridge-Key` → chat text through `chat.handle_chat`, `ignored` on small talk |
| POST | `/api/v1/admin/announce` | `X-Admin-Key` → daily message to all Matrix users |

## Chat commands (Matrix or web)

```
!heute            today's units        (aliases: !daily)
!1 <answer>       warm-up
!2 <answer>       equation
!3 <answer>       challenge
<answer>          no prefix → next open task
!leicht !ok !schwer   feedback on the last unit
!erklärung        worked solution of the last task
!me               stats                (alias: !stats)
!weekly           weekly review (points, accuracy, streak, credits)
!highscore        leaderboard global   (alias: !lb)
!highscore freunde / lokal   leaderboard scopes
!hilfe            overview             (alias: !help)
```

## Decentralized / federation

- Every node has its own `node_id` and its own SQLite file.
- A peer is just a URL. Add one with
  `POST /api/v1/friends {"name": "Alice's server", "url": "https://peer.example.org"}`.
- The leaderboard fetches the peer's `/api/v1/federation/export`
  (60 s cache; errors are stored per peer and never fatal).
- The export contains only `name, points, confirmed_points, streak, best_streak,
  level_sum` — no passwords, no task data.
- PoC limit: the export is unauthenticated (readable on the LAN / publicly).
  For production, add signing / a shared secret per peer.
- Admins can switch the export off (admin card checkbox / `POST
  /api/v1/admin/federation {"enabled": false}`) → `/federation/export` then
  returns `private: true` and an empty player list.
- Leaderboard scopes: `global` (own + all friend servers), `friends` (friend
  servers only), `local` (own server only). The web UI has tabs for all three;
  chat: `!highscore`, `!highscore freunde`, `!highscore lokal`.

## Relay cluster & discovery (idea + prototype, issue #42)

**Public default relay: `wss://relay.eulerquest.de`** (hosted by the project, TLS via Let's Encrypt;
the HA add-on defaults its `relay_url` option to it, elsewhere set `MATHQUEST_RELAY_URL=wss://relay.eulerquest.de`
or use **Admin-Seite → Relais & Mesh**). The prototype has no relay authentication yet — do not
route secrets through untrusted relays.

Today every peer needs a publicly reachable URL. The relay cluster decouples
reachability from identity:

- **Outbound instead of public:** a local server (DS-Lite/CGNAT) opens a **WebSocket**
  to **exactly one** relay and registers an opaque `server_id` (name, capabilities such
  as `validator`, discoverability flag). No port forwarding, no dynamic DNS, no public IP.
- **Discovery is opt-in:** only servers with `discoverable: true` show up in the
  directory (`{"type":"directory","query":"..."}` matches name/caps/id). Each admin
  decides and can toggle visibility at runtime (`set_discoverable`). Friendships and
  validation are addressed by alias instead of URL.
- **Relays mediate:** tasks (e.g. receipt + evidence for validation) are propagated
  through the cluster; every hop decrements the budget and the message is dropped at 0;
  duplicate message ids are ignored (no loops). `task_result` replies travel back the
  same way. Relays are only brokers — servers are meant to sign their envelopes
  end-to-end (Ed25519) later so a relay cannot forge anything.
- **Hop budget:** `budget = max(1, ceil(log2(N)))` with `N` = known relays in the
  cluster: 1 relay → 1, 2–4 → 2, 5–8 → 3, 9–16 → 4. That fits a densely meshed cluster;
  in a long chain the graph diameter exceeds the budget (prototype check: 4-relay
  chain = 3 hops > budget 2 → task dropped as designed). Therefore: keep relays close
  to a full mesh, keep the budget cap (default 6, `MATHQUEST_RELAY_HOP_CAP`) configurable.
- **Cluster sync:** relays discover each other via `relay_hello` (including their relay
  list) and gossip directory snapshots (origin-tagged: each relay is authoritative for
  its own servers; reconnect/disconnect produces a fresh snapshot). Gossip uses the
  same hop budget as tasks.
- **Prototype:** `relay/relay.py` + `relay/client.py` + `relay/selftest.py`
  (needs `pip install websockets`; the app itself stays stdlib-only). Run:
  `python3 relay/relay.py --id r1 --host 0.0.0.0 --port 8501 --peer ws://127.0.0.1:8502 ...`
  Self-test: `python3 relay/selftest.py` (mesh4: discovery + 1-hop roundtrip; star4:
  2-hop roundtrip; chain4: TTL drop; validation: strict register schema, hop cap,
  1.3 MB payload).
- **App integration (0.11.0):** the Docker image installs the optional `websockets`
  client (without it `app/relay.py` reports “websockets not installed” and stays off).
  Set `MATHQUEST_RELAY_URL=ws://relay:8501`
  (`MATHQUEST_RELAY_ENABLED=0` disables; `MATHQUEST_RELAY_DISCOVERABLE=1` initial
  visibility, later toggled per admin via the API/meta) and the server keeps one
  background WebSocket to its relay (`app/relay.py`, thread + asyncio, reconnect with
  backoff). Incoming relay tasks map to the same handlers as the HTTP API
  (`federation/export`, `verify/receipt`, `checkpoint`, `ping`). Peers added as
  `relay://<server_id>` are transparently routed through the relay by ledger
  (`verify_with_peers`, `_publish_checkpoint`) and `engine._peer_get`; plain
  `http(s)://` friends keep working unchanged. Discovery: `GET /api/v1/relay/directory`,
  status: `GET /api/v1/relay`. The main relay URL can be switched at runtime by an
  admin (`POST /api/v1/relay/config`, stored in meta, wins over the env default);
  relays advertise their own `ws://` URL and share cluster relay URLs in `relay_info`
  so the UI can offer the other relays of the cluster for switching.
- **UI (0.11.0, Konto tab → “🕸️ Relais & Mesh”):** shows connection state, main
  relay URL (source env/config), server id, cluster relays + max hops, discoverability;
  admins get the discoverable toggle, the main-relay field with “Wechseln”/“Aus”
  buttons and one-click chips for the other cluster relays; everyone can search the
  discoverable directory (name/id/caps); admins add a server as friend (`relay://<id>`).
- **Private access (not discoverable):** a hidden server stays reachable by its direct
  id (`relay://<id>`, “Per ID verbinden” in the UI). Optionally the admin enables
  “nur mit Secret erreichbar”: a generated secret turns the invite into
  `relay://<id>?secret=<token>`, which the friend adds as URL; relay requests for
  export/verify/checkpoint then carry `auth: <token>` and are rejected otherwise
  (`{"error": "auth required", "auth_required": true}` — verify attempts count as
  errors, not as rejections, so receipts are not marked disputed). Rotating the
  secret invalidates old invites. Secrets are only returned to admins via
  `GET /api/v1/relay`; `ping` stays unauthenticated. Note: as with all relay payloads
  the prototype relay can read the `auth` field — signing/keys remain the open item.
- **Robustness rules:** strict register/set_discoverable schema (wrong types → error,
  no coercion), hop budget capped (`MATHQUEST_RELAY_HOP_CAP`, default 6) and
  **clamped on receipt** (a sender cannot enlarge its own budget), max WebSocket
  message `MATHQUEST_RELAY_MAX_BYTES` (default 8 MiB — the `websockets` 1 MiB default
  killed the connection on large exports), presence heartbeats every 4 s with a 15 s
  lease (dead relays and their directory entries expire; own entries are re-asserted
  and rebroadcast periodically), and a foreign directory snapshot can no longer
  overwrite a server resident on a live relay (collision guard). Peer error caches
  retry after 15 s (`MATHQUEST_PEER_ERROR_CACHE_SECONDS`) so the leaderboard recovers
  right after a relay restart.

Open points (details in issue #42): **relay/server identity & signatures** (an
unauthenticated client can still `relay_hello` as a new relay, inject ghost entries or
send tasks — leases limit ghosts to ~15 s, but Ed25519-signed directory entries and
server keys are the real fix), relay auth/rate limits/quotas, no error reply when the
target is unreachable (caller times out), public test relays, privacy (relays see
metadata; private server ids are still needed for cluster routing — private entries
are only hidden from the *listings*), Docker packaging of the relay, microservice
split (#43).

## Roadmap & open ideas

- **#42** Relay cluster & discovery (main topic, prototype available)
- **#43** Later: microservice split (app / relay / validator / bot)
- **#44** Reconsider points → EXP/level system
- **#45** Whiteboard expansion (eraser, pressure, export)

## Running

```bash
python3 run.py                     # http://0.0.0.0:8488
MATHQUEST_PORT=8489 python3 run.py # second node for testing
python3 -m unittest discover -s tests
python3 scripts/e2e_federation.py  # two nodes + friendship + highscore
python3 scripts/e2e_consensus.py   # two nodes + receipt peer confirmation
python3 relay/selftest.py           # relay prototype: 4 relays (mesh / star / chain)
```

Docker:

```bash
docker compose up -d --build
```

## Matrix bot (messages & answers in chat)

`matrix_bot.py` is a full client (client-server API, long-poll `/sync`,
stdlib-only). It needs its own Matrix account, e.g.
`@mathquest-bot:matrix.example.org`, and either `MATHQUEST_MATRIX_TOKEN` or
`MATHQUEST_MATRIX_USER` + `MATHQUEST_MATRIX_PASSWORD`.

Flow:
1. The daily scheduler creates the units at `notify_hour` (default 08:00) and
   sends them as a DM to every linked Matrix user.
2. Answers in the DM are processed by the server directly (`!1 42`, `42`, …).
3. The first contact via `!start` creates a local account automatically
   (MXID → `users.matrix_user`), no web login needed.

Without bot credentials everything else keeps working; the daily message can
then be triggered via `POST /api/v1/admin/announce`.

## Chat delivery without a Matrix bot

EulerQuest needs **no** Matrix access at all. A cron job (e.g. Hermes cron,
`no_agent`) calls `POST /api/v1/bridge/tasks` with `X-Bridge-Key` at 08:00 and
delivers the answer verbatim into the chat. Answers from chat go back through
`POST /api/v1/bridge/answer`; `looks_like_answer()` filters out small talk
(`{"ignored": true}`) so ordinary messages never count as a solution.

Helper:

```bash
python3 scripts/bridge.py tasks          # daily message
python3 scripts/bridge.py answer "42"    # forward an answer (IGNORED on small talk)
```

The optional Matrix bot (`app/matrix_bot.py`, `MATHQUEST_MATRIX_*`) stays
available as an alternative but is off by default (`MATHQUEST_MATRIX_ENABLED=0`).

## Wolfram|Alpha

`WOLFRAM_APP_ID` enables the Full Results API (`v2/query`, `format=plaintext`).
For challenge tasks (quadratic, linear system, sequences) a cross-check line
is appended (“Wolfram|Alpha: x = 2, x = 3”); free-text word problems are
skipped because the short-answer pods are unreliable there. Tasks are always
generated and graded locally — without a key everything still works. Real
step-by-step pods are a pro feature of the API and not integrated.

## Docker

```bash
cp .env.example .env   # fill in values
docker compose up -d --build
docker compose ps      # healthcheck: GET /api/v1/health
```

The image is `python:3.12-slim`, drops privileges to `PUID`/`PGID` after fixing
`/data` ownership (default `mq`, UID 1000), stores data in the `/data` volume
(`MATHQUEST_DB=/data/mathquest.db`). `env_file: .env` passes all settings
through; the port is 8488.

## Prebuilt image (GHCR) & Unraid

Every push to `main` builds the image via GitHub Actions
(`.github/workflows/docker.yml`, tests first, then Buildx) and pushes it:

```
ghcr.io/<owner>/eulerquest:latest        # always the latest main
ghcr.io/<owner>/eulerquest:<short-sha>   # reproducible
ghcr.io/<owner>/eulerquest:v0.1.0        # tag push (optional)
```

**Unraid:** either the template (`unraid/eulerquest.xml`; Docker → Add Container → load template
from URL) or the Docker Compose stack [`unraid/docker-compose.yml`](unraid/docker-compose.yml) for
the Compose Manager plugin (instructions in [docs/INSTALL.md](docs/INSTALL.md#unraid-with-docker-compose-compose-manager-plugin)).

Template flow: in Unraid:
Docker → Add Container → load template from URL
(`https://raw.githubusercontent.com/<owner>/EulerQuest/main/unraid/eulerquest.xml`),
or copy the file to `/boot/config/plugins/dockerMan/templates-user/my-EulerQuest.xml`
and pick “Add Container”. Key fields:

- **Repository:** `ghcr.io/<owner>/eulerquest:latest`
- **Port:** `8488` (web UI + API; a WebUI button appears in the Docker tab)
- **Path:** `/data` → `/mnt/user/appdata/eulerquest`
- **Variables:** `MATHQUEST_NODE_NAME`, `MATHQUEST_NODE_URL` (e.g.
  `https://math.example.com`), `PUID=99`/`PGID=100` (Unraid appdata ownership;
  the entrypoint chowns `/data` then drops privileges), `TZ=Europe/Berlin`,
  optional `WOLFRAM_APP_ID`, `MATHQUEST_BRIDGE_KEY`, `MATHQUEST_BRIDGE_USER`,
  `MATHQUEST_ADMIN_USERS` (MCP admin tools + admin card; empty = none),
  `MATHQUEST_MATRIX_ENABLED` (default 0), `MATHQUEST_BACKUP_KEEP` (default 14),
  `MATHQUEST_BACKUP_AUTO` (default 1)

**Updates:** Docker tab → “Check for Updates” (digest comparison against
`ghcr.io`). For automatic updates use the “Docker Auto-update” plugin or the
community-apps auto-update with the same `:latest` repo. Removing the container
loses nothing as long as `/data` points at `/mnt/user/appdata/eulerquest`
(SQLite `mathquest.db` incl. accounts, points, streak).

**Migrating data** (e.g. from a test instance): stop the container first, copy
`data/mathquest.db` into the appdata folder, and set `MATHQUEST_BRIDGE_KEY` in
the Unraid variables to the same value as in the previous `.env` — the cron
bridge authenticates against the bridge API with that key.

For the chat bridge (cron job) the variable `MATHQUEST_BASE_URL` can be set in
the cron script's environment, e.g. `http://<server-ip>:8488`, so the 08:00 job
fetches tasks from a remote instance instead of `127.0.0.1`.

## Home Assistant add-on (ingress, 0.16.0)

EulerQuest ships as a Home Assistant add-on (`ha-addon/eulerquest/`), so a household that runs HA
can host it with two clicks and reach it from the sidebar panel or the HA companion app.

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fkduchrow%2FEulerQuest)

One click adds this repository to your own Home Assistant instance. Or manually:

1. **Settings → Add-ons → Add-on Store → ⋮ → Repositories** → add `https://github.com/kduchrow/EulerQuest`
2. Install **EulerQuest**, optionally set `node_name` / `node_url` / `admin_users` / `timezone`
3. Start it and open **EulerQuest** in the sidebar (or the "Open web UI" button)

- **Ingress-first:** the add-on has `ingress: true` + `ingress_port: 8488`; HA proxies the app below
  `/api/hassio_ingress/<token>/`. The web UI therefore uses **relative URLs only** and the server
  injects `<base href="<prefix>/">` when the `X-Ingress-Path` header is present (validated: only
  `/A-Za-z0-9_-/` is accepted, anything else falls back to `/`). `X-Frame-Options: SAMEORIGIN` and
  `frame-ancestors 'self'` allow HA's same-origin iframe while still blocking other sites.
- **Port 8488 stays published:** the ingress origin changes per session, so PWA install ("add to
  home screen") still needs the direct port (`http://<ha-host>:8488/`). The service worker is only
  registered outside `/api/hassio_ingress/`.
- **Options → env:** `run.sh` (plain `sh` + `python3`, no bashio; the image is Debian/python) reads
  `/data/options.json` and exports `MATHQUEST_NODE_NAME`, `MATHQUEST_NODE_URL`,
  `MATHQUEST_ADMIN_USERS`, `TZ`/`MATHQUEST_TZ`, `MATHQUEST_BRIDGE_KEY`, `WOLFRAM_APP_ID`, then execs
  `/app/run.py`. Data (SQLite + backups) stays in the add-on's `/data`.
- **Image:** the add-on `Dockerfile` is a thin wrapper: `FROM ghcr.io/kduchrow/eulerquest:latest`
  + `run.sh` as entrypoint (pin the tag if you want reproducible releases). The release workflow now builds `linux/amd64,linux/arm64` so the add-on
  runs on Raspberry Pi / HA Green / Yellow as well (`arch: [amd64, aarch64]`).
- **PWA manifest** (`start_url`, `scope`, `id`, icons, shortcuts) uses relative paths too, so the same
  file works at the root and under an ingress prefix.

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

## Decentralized XP validation (issue #2)

Goal: make XP rules transparent and recomputable by foreign servers, without a
blockchain.

- **Rules are code:** `app/xp.py` (version 1) is fully deterministic (integers,
  level clamped to 1–5, `elapsed_ms // 1000`, no randomness). Formula: base XP
  `KIND_BASE × level`, challenge correct bonus `20 × level`, time bonus
  `min(level, target − seconds)` — details in the table above.
- **Receipt per finished unit:** `POST /api/v1/ledger` data is produced
  automatically: `receipts` stores `scope` (unit), `xp`, `evidence` (every task
  with `prompt`, `expected`, `given`, `correct`, `elapsed_ms`, `kind`, `meta`,
  `level`), `evidence_hash`, `prev_hash` and `hash` =
  `sha256(prev_hash + canonical_json(receipt, evidence))`. The `receipts` form a
  hash chain.
- **Peer recomputation:** when a unit is finished the node sends the receipt to
  every registered friend server: `POST {peer}/api/v1/verify/receipt`. The peer
  checks **itself**: the answer against `check_answer` (correctness flag),
  `xp.day_xp(evidence)`, `engine_version`, and the hash. Result
  `{"valid":true,"expected_xp":30}` or `{"valid":false,"errors":[…]}`, and it
  stores an attestation on success (`GET /api/v1/verify/attested`).
- **Status:** `confirmed` (enough peers agreed, `MATHQUEST_MIN_CONFIRMATIONS`,
  default 1), `pending` (no confirmation yet / no peer), `disputed` (a peer
  rejected it). A `disputed` receipt does **not** count towards
  `confirmed_points`.
- **Highscore:** `users.points` = own credit; `confirmed_points` = sum of
  confirmed receipts. `/api/v1/me`, `/api/v1/federation/export` and
  `/api/v1/leaderboard` expose both; the web UI shows “Confirmed” as its own
  tile. `POST /api/v1/receipts/verify` retries pending receipts (e.g. when a
  peer is back online).
- **Limits (intentionally simple):** no BFT consensus; a majority of dishonest
  peers could confirm; the hash chain only protects against later modification
  as long as peers keep their attestations (`attested`). Next step would be to
  gossip attestations between peers or mirror receipts into a public log.

## Witness credits, catch-up audit & checkpoints

**Witness credits (validator leaderboard).** Every valid attestation a server issues earns one
credit. Credits are not self-claimed: `GET /api/v1/verify/attested` is a public list of the
receipts a node verified, and another server counts them (`GET /api/v1/validators` →
`source: "counted"`, falling back to `"claimed"` from the export if the peer is unreachable).
Per issuer day the count is capped at `CREDIT_DAILY_CAP` (20) so two nodes cannot farm each other
endlessly. `GET /api/v1/validators` merges the local node with all friend servers; the web UI
shows the same list as “🛡️ Server-Credits” inside the highscore card.

**New peer joins → catch-up audit.** Adding a friend (`POST /api/v1/friends`) triggers
`ledger.reverify_all_async()`: every own receipt (including the ones that were `pending` because
no peer existed back then) is sent to the peers for recomputation. Old receipts therefore become
`confirmed` retroactively as soon as a witness is available. `POST /api/v1/ledger/reverify` repeats
this manually. There is no need to “revalidate everything” from scratch: confirmation is per
receipt and simply accrues more attestations over time.

**Checkpoints (mini-blockchain without consensus).** The hash chain has a head
(`seq`, `tip_hash`, `receipt_count`, `total_xp`). A daily checkpoint pins it in the local
`checkpoints` table and is pushed to all peers (`POST /api/v1/checkpoint`), which store it in
`notarised` (`GET /api/v1/checkpoints/notarised`). Since one hash commits to the whole history, a
node that rewrites old receipts later contradicts the head a peer already notarised. Peers keep
every distinct tip they have seen for a day, so the chain of checkpoints per day is visible too.

Limits: credits are reputation only (no token, no money); sybil resistance relies on the per-day
cap; checkpoint notarisation proves “this head existed at that time at this peer”, not that the
work behind it was real — a pre-commit of tasks/time to peers would be the next step.

## Admin tools (instance maintenance)

Maintenance actions are exposed as **MCP admin tools** instead of open HTTP endpoints. They only
appear in `tools/list` and only execute when the authenticated account's username is listed in
`MATHQUEST_ADMIN_USERS` (comma separated, case-insensitive). With the variable unset, no admin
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

## Learning features & gamification (issues #7-#19)

Every task now carries a topic tag and a short practical-use line (`why`), shown in the web UI,
in the chat explanation (`Wofür du das brauchst: …`) and in `!erklärung` (#8). The daily state
contains a fourth, optional **mission** unit (`kind: mission`, generated from a real-world
scenario with an outcome text + SVG card); it never counts for day completion or the streak (#7).
Three consecutive mission days of one arc award a mission certificate (#18). Wrong answers
(end of a lesson, never the retry) land in a spaced-repetition **mistake notebook** (#9) with
Leitner boxes 2/7/30 days (`!fehler`, `GET/POST /api/v1/mistakes`). A topic **skill map** (#10)
aggregates accuracy + recency per topic (`GET /api/v1/topics`, `!skills`). **Trophies** (#11)
are awarded once per account (`achievements` table, Euler accessories in the profile), a 60 s
**Blitz** sprint has its own best score and leaderboard (`POST /api/v1/blitz/start|answer`,
`!blitz`), a weekly **duel** compares points with a friend server player
(`POST /api/v1/duels`, `/api/v1/duels/respond`), **formula cards** unlock from task answers
(`GET /api/v1/formulas`, `!formeln`) and the **history** endpoint feeds a 12-week heatmap
(`GET /api/v1/stats/history?days=84`). A conditional 18:00 reminder is served by
`POST /api/v1/bridge/reminder` (`scripts/mathquest_reminder.py`, opt-out via `!reminder off`).

Federation trust v2 (#19): confirmations are weighted by the validator's verifiable witness
credits (`CREDIT_DAILY_CAP`), receipts with `xp >= 200` need at least
`MATHQUEST_MIN_VALIDATORS_HIGH` (default 2) distinct validators, and every lesson's task set is
committed to `precommits` before the first answer — the receipt carries the `precommit` hash and
peers reject a receipt whose evidence does not match it.

### Outbound webhook (#13)

Set `MATHQUEST_WEBHOOK_URL` (and optionally `MATHQUEST_WEBHOOK_SECRET` for an HMAC-SHA256
`X-EulerQuest-Signature` header). Events: `day_completed`, `mission_completed`,
`streak_milestone` (7/30/100), `achievement`; payload `{event, username, points, streak, day,
details}`. Delivery is asynchronous with 3 retries — a dead receiver never affects answering.

Point `MATHQUEST_WEBHOOK_URL` at a Home Assistant webhook trigger
(`http://<ha-host>:8123/api/webhook/mathquest_events`). Example (`configuration.yaml`):

```yaml
automation:
  - alias: "EulerQuest day completed"
    trigger:
      - platform: webhook
        webhook_id: mathquest_events
        allowed_methods: [POST]
        local_only: true
    condition:
      - condition: template
        value_template: "{{ trigger.json.event == 'day_completed' }}"
    action:
      - action: light.turn_on
        target:
          entity_id: light.homeoffice
        data:
          color_name: green
          flash: short
      - action: tts.speak
        data:
          media_entity_id: media_player.home
          message: "Tag geschafft, {{ trigger.json.username }}! Streak {{ trigger.json.streak }}."
```

### Bonus practice, verification retry & peer cache (0.8.0)

- **Practice on demand**: `POST /api/v1/practice` (UI button "Neue Aufgabe generieren", chat `!extra`)
  creates one extra task at the player's level (weakest topic first, else warmup → equation → challenge).
  Practice lessons (`kind=practice`) never count for day completion/streak and award **no XP**; they feed
  accuracy stats and the mistake notebook. Only one practice task is open at a time.
- **Verification retry**: a background loop re-verifies pending receipts every
  `MATHQUEST_VERIFY_INTERVAL_MINUTES` (default 30, first pass ~20 s after startup).
  With ≥3 friend servers a receipt needs a **2/3 quorum** (`ceil(2·N/3)` confirmations, e.g. 3 → 2);
  below that `MATHQUEST_MIN_CONFIRMATIONS` (default 1) applies. Every attempt is counted
  (`receipts.verify_attempts`); after `MATHQUEST_MAX_VERIFY_ATTEMPTS` (default 64) the receipt is
  flagged (`verify_error`) and an audit entry `verify.max_attempts` is written. Admin endpoints:
  `GET /api/v1/admin/verify-status` (pending + stuck + required quorum) and
  `POST /api/v1/admin/verify-pending` (reset counters and push all pending receipts to all peers once).
- **Peer cache performance**: peer exports were fetched sequentially with a 60 s TTL and a 2.5 s timeout,
  so one dead peer blocked the leaderboard for 2.5 s per expiry window (3 dead peers: 7.5 s on a cold call).
  Now: 300 s TTL (`MATHQUEST_PEER_CACHE_SECONDS`), stale-while-revalidate (a stale cached export is served
  immediately and refreshed in a background thread, deduplicated per peer), 1.5 s timeout, and cold-cache
  peers are fetched in parallel (ThreadPoolExecutor).

### UI structure (0.9.0)

`index.html` is a tabbed practice app: **Üben** (one task stage at a time with flow chips, next-step button
and a touch/mouse whiteboard for equation, challenge, mission and practice tasks — stored per lesson in
localStorage), **Fortschritt** (heatmap, topic map, trophies, leaderboard, credits), **Lernen**
(mistakes, blitz, formula cards, duel) and **Konto** (API keys, password, friends list). Admin tools
(users, verification queue, friends admin, backups, federation toggle, audit log) live on their own page
`/static/admin.html`, linked only for admin accounts. Shared styles moved to `/static/app.css`.

### Whiteboard fullscreen + per-user preferences (0.10.0)

The whiteboard (equation, challenge, mission, practice) is configurable **per account** (`user_prefs`
table, `GET/POST /api/v1/prefs`, whitelisted + type-checked server-side, cached in `localStorage`
as `mq_prefs` so the first paint and offline use match the account):

- **Anzeige / mode**: `auto` (pointer: coarse or viewport < 820 px → fullscreen, else inline),
  `fullscreen`, `inline`
- **Stiftdicke / pen_width** (1–12 CSS px, UI offers 2/4/6/8), **grid** (graph paper background),
  **palm** (touch input is ignored for 1.5 s after stylus input — requires `pointerType: pen`),
  **landscape_hint** (portrait hint + a `screen.orientation.lock("landscape")` button that only works in the installed PWA)

In fullscreen mode the board opens as a `position: fixed; inset: 0` overlay covering the app, with the
open prompt in the header, the toolbar, a container-sized canvas and an answer bar at the bottom
(`Abgeben` copies the value into the task input and calls the normal `submit()`). The canvas backing
store follows `container × min(devicePixelRatio, 3)` and is resized via `ResizeObserver`/`resize`;
strokes are stored **normalized (0–1)** together with the CSS pen width, so old stroke data (pixel
coords in the former 1000×400 space) is detected on load (`abs > 1.5`) and migrated once.
Undo removes the last stroke, Clear asks for confirmation. Settings live in the Konto tab
(“✏️ Notizbrett”); the service worker cache name was bumped (`eulerquest-shell-v14`).

Known limit: `screen.orientation.lock("landscape")` is only honoured in the installed PWA/fullscreen
context; in a normal mobile browser the hint simply tells the user to rotate. There is no eraser
(undo + clear only).

## Notizbrett tools: Radierer, Stiftdruck, mehr Farben, PNG-Export, Tastatur (0.13.0, issue #45)

- **Mehr Farben**: Weiß, Rot (#ff6b81), Grün, Gelb, Blau (#7cc8ff) als Swatches im Toolbar (Overlay und inline).
- **Radierer**: Tool-Umschalter (Button „🩹 Radierer“ oder Taste `E`); Radier-Striche werden als `{erase:true,p:…}` gespeichert
  und beim Redraw mit `globalCompositeOperation="destination-out"` gezeichnet (echtes Ausradieren bis aufs Raster),
  Standardbreite `max(14, pen_width*2.8)`. Rückgängig mit Undo.
- **Stiftdruck**: Bei `pointerType === "pen"` skaliert die Strichbreite mit dem mittleren Druck (`pen_width * (0.45 + 1.15*avg_pressure)`);
  Maus/Touch bleiben konstant. Alte gespeicherte Striche bleiben kompatibel (ohne `erase`/Druck).
- **PNG-Export**: „⬇ PNG“ erzeugt ein PNG (dunkler Hintergrund + optionales Raster + Zeichnung) als Download `notizbrett-<lesson>.png`.
- **Tastatur (Overlay)**: `Esc` schließen, `Strg/Cmd+Z` Undo, `E` Radierer umschalten. Maus zeichnet nur mit linker Taste.
- Tests: `tests/test_ui_layout.py` Marker + Browser-Test (5 Swatches, Eraser-Pixel 255→0, Druck 2.72 vs 6.17 vs 4.0,
  Undo, PNG data-URL, Esc schließt).

## Geometrium — growth artifact instead of a flame (0.12.0, issue #50)

The Duolingo-style streak flame is complemented by an own visual concept: the **Geometrium**, a deterministic geometric artifact that grows with validated progress and lives forever in a gallery.

- **Seeds** are minted idempotently per `(user_id, kind, ref_id)`:
  `day` (once per completed day: warm-up + equation done, same rule as the streak),
  `receipt` (whenever a receipt becomes `confirmed` by peers; late confirmations count too),
  `freeze` (a pale splitter for the missed day when the monthly streak freeze bridges it).
  `seed = sha256("mq-growth|v1|<kind>|<ref>")` — cosmetic only, never touches XP/streak/leaderboard.
- **Runs:** the first seed opens a run (`growth_runs`, random 16-char `run_seed`, algo version);
  when the streak breaks the active run is archived (`ended_day`, `ended_reason='streak_broken'`)
  and the next day starts a fresh run from zero. `growth_seeds` stores kind/day/seq per run.
- **Migration:** on first view, users with an existing `streak` get their past `streak` days as
  day seeds backfilled into a first run (marked seen, so no popup spam).
- **Renderer:** completely client-side SVG (`growthSVG(runSeed, kinds)` in `index.html`), deterministic
  from `run_seed` + ordered seed kinds: hash → PRNG → family **crystal** (k∈{4,5,6,6,6,8},
  facet styles kite/petal/needle/diamond/leaf, core kstar/star/flower/ring, palettes 10) or
  **bloom** (phyllotaxis, golden angle). Size and detail grow with seed count: radius
  `0.34+0.66*(n/200)^0.42`, tiers `3+(n-10)/9`, milestone rings every 25 seeds, dendrites ≥60,
  sparkles ≥80, lattice+satellites ≥100, jewel tips ≥120, 3rd-order filigree ≥150.
  (The star-polygon mandala variant was dropped after review.)
- **UI:** small icon in the stats row (`Geometrium` card, click opens the modal); after a lesson
  that mints a seed (day completed / seed arrived) a large modal appears and animates from the
  previous size to the new one (`growth-start` → `growth-go`, 1.1 s transition, “+N neu” badge);
  the modal shows the current run badges (Tag / Seeds / Streak), caption and a gallery row of
  archived runs. When new seeds arrived since the last visit (e.g. peer confirmations while
  away), loading the app opens the modal with Euler's note: „Hey! Andere haben deinen Fortschritt
  zertifiziert – dein Geometrium hat sich weiterentwickelt. Lern heute weiter, damit es noch
  größer wird.“ — then `POST /api/v1/growth/seen`.
- PoC limits: client renderer is JS-only (no server-side SVG snapshots yet); gallery thumbnails
  are re-rendered from archived run metadata; deep runs (>200 seeds) keep growing the count but
  geometric detail is capped (tiers ≤28, satellites 2k).

## Geometrium uniqueness: 64-bit forms, per-user claim registry, more palettes & traits (0.14.0)

The 0.12 renderer derived a form from a 32-bit FNV-1a hash → only 2^32 parameter sets, no
uniqueness check. Two users could draw the same look. 0.14.0 makes forms genuinely personal:

- **Algo v2 (64-bit):** `algo_version = 2` on new runs uses FNV-1a 64 + splitmix64 (BigInt in the
  browser, plain ints in `app/growth_forms.py`) → a 2^64 parameter space. Existing runs keep
  `algo_version = 1` and stay pixel-identical (the v1 code path, 10-palette slice and 32-bit PRNG
  are untouched), the client picks the renderer by `run.algo_version`.
- **Claim registry (`growth_form_claims`):** the server derives the same parameters as the
  browser (`app/growth_forms.py`: `params()`, `fingerprint()`, `coarse()` — cross-checked against
  the real client function under node in `tests/test_growth_forms.py`) and claims
  `fingerprint = sha256(algo|family|palette|k|facet|core|delta|branchK|branchW|ringRot|twist)`
  (UNIQUE globally) plus `(user_id, coarse)` (UNIQUE per user, coarse = family/palette/k/facet/core).
  `_claim_seed()` retries with a fresh 128-bit `run_seed` (64 attempts) until both are free, so
  **no two runs ever share a parameter set and a user never repeats a coarse look class in a
  later streak run** (8,088 coarse classes per user before the constraint relaxes). Legacy runs are claimed
  once by `ensure_claims()`; a colliding legacy run gets a new seed (cosmetic only).
- **Palettes:** 24 curated 3-step gradients (10 old + 14 new: Koralle, Mint, Bernstein, Rosegold,
  Nachtviolett, Lagune, Sandsturm, Beere, Zitrus, Asche, Magma, Polarlicht, Kupfer, Bonbon).
  Glow, facets and sparkles reuse the same three stops.
- **More traits (v2 only):** k ∈ {3,4,5,6,7,8,10,12} (was 4/5/6/8), facet styles `blade` and `fan`
  (7 total), core styles `gem` and `halo` (6 total), and a continuous `twist` spiral drift
  (±0.6 rad from core to rim) that swirls the branch tiers off the straight axes.
- **Euler carries your Geometrium:** the header owl's belly (clip `#eubelly`) renders the current
  run's form (`renderEulerBelly()`, nested svg with `bare: true`), falling back to the parabola
  sketch when the user has no seeds yet.
- Tests: `tests/test_growth_forms.py` (14: node-vs-python param parity both algos, v1 stability,
  fingerprint uniqueness over 3k seeds, claim retry on fingerprint/coarse collisions, legacy
  backfill collision re-seed, UI markers); full suite 187 tests.

## Geometrium algo v3: alternating seeds grow a night-sky layer (0.15.0)

- **Alternating seed budget:** with `algo_version = 3` the seeds split between the two layers:
  odd seeds grow the geometry (`g = ceil(n/2)`), even seeds deepen the sky (`s = floor(n/2)`).
  Geometry parameters, fingerprint and per-user coarse class stay those of v2 (a v3 run never
  repeats a v2 geometry look, too); the sky is a separate deterministic stream (`mq-sky|<run_seed>`
  plus per-feature streams for nebulae, stars, hero stars, dust, bokeh) so adding a seed never moves
  existing stars.
- **Sky layer (`gSky`):** a tinted radial night gradient (palette-derived, centre/radius/tint from the
  seed), 1–3 nebula ellipses (fade in at 2 / 9 / 20 sky-seeds), an optional dust lane (12+), faint
  bokeh (30+), a prefix-stable star field that gets denser and brighter with exposure plus 4-point
  hero stars (one per 4 sky-seeds). No SVG filters (`feGaussianBlur`/`feTurbulence`) — radial gradients
  only, so it stays cheap on phones; icon and Euler-belly get a minimal sky (tint + a few stars).
- **Detail view:** the modal gets two toggles — `#glGeo` (Form) and `#glSky` (Himmel) — that toggle
  `layer-no-geo` / `layer-no-sky` on `#growthBig`, hiding `.g-geo` / `.g-sky` (both always rendered,
  both in the DOM). The renderer wraps its output in `<g class="g-sky">` and `<g class="g-geo">`;
  `growthSVG(..., {bare: true})` returns just those groups (used by the Euler belly and the framing).
- **Geometry pacing in v3:** because only every second seed goes to the form, v3 drives the detail
  thresholds from `det = g * 1.6` and scales the radius by 0.78 so the 200-seed maximum keeps a 9 %
  margin inside the viewBox (bbox 91–909 of 1000).
- **Docs/media:** `docs/media/geometrium-howto.{gif,mp4}`, `geometrium-{evolution,variations,layers}.png`
  (rendered from the real renderer with the fixed demo seed `howto-demo-10`; frames generated with
  `resvg_py` + ffmpeg, script in the maintainer's scratch, not part of the runtime).
- **Tests:** `tests/test_growth_forms.py` now also runs the JS↔Python parity check for algo 3, asserts
  that v3 geometry params/fingerprints equal v2, that a new run gets `algo_version = 3`, and the sky /
  toggle UI markers. Full suite: 189 tests OK. SW cache bumped (`mathquest-shell-v11`).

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
