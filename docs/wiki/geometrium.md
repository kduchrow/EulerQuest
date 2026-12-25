# Geometrium reference

How seeds grow the artwork: renderer, uniqueness (claim registry, 64-bit), sky layer.

## How the Geometrium grows (visual example)

Every completed day and every confirmed validation mints a **seed**. Seeds alternate: odd seeds
build the crystal form, even seeds deepen the night sky behind it — like a longer exposure. The
artwork below is the same deterministic renderer the app uses (`growthSVG` in `app/static/index.html`,
algo v3), animated from 1 to 200 seeds.

![Geometrium growing from 1 to 200 seeds](../media/geometrium-howto.gif)

- Full-quality video: [`docs/media/geometrium-howto.mp4`](../media/geometrium-howto.mp4) (1080×720, 19 s)
- The form keeps growing step by step: first rings at 31 seeds, rays at 49, spokes at 63, branching at 75,
  lattice + satellites at 125, jewels at 149, third-order filigree at 187.
- The sky deepens with its own exposure: more stars, brighter hero stars, nebulae (first at 2, then 9, then
  20 sky-seeds), dust lane at 12, bokeh at 30.
- In the detail view the two layers can be toggled on/off to look at the form or the sky on its own.

![Form and sky layers toggled](../media/geometrium-layers.png)

![Eight seeds, eight skies](../media/geometrium-variations.png)

![Evolution of one seed](../media/geometrium-evolution.png)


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


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
