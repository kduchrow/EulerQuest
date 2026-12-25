# Learning & gamification

Daily units, XP/streak engine, trophies, missions, duels, blitz, webhooks and the whiteboard/notepad.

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


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
