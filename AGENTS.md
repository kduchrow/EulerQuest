# AGENTS.md — contributing to EulerQuest (humans and AI agents)

This file is the contract for everyone (human or autonomous agent) working on this
repository. It defines the branch model, the release flow, the CI image tags and the
rules an agent must follow.

## Project at a glance

- Python 3.12 standard library + SQLite, no build step. Web UI: plain HTML/CSS/JS in
  `app/static/` (single shell `index.html`, `app.css`, `sw.js` service worker).
- Backend: `app/` (`server.py` HTTP, `engine.py` lessons/answers, `generators.py`
  tasks, `hints.py` retry hints, `i18n.py` + `locales/`, …). Tests: `tests/`.
  E2E scripts and tooling: `scripts/`. Packaging: `Dockerfile`, `ha-addon/`, `unraid/`.
  Documentation: `docs/wiki/` (mirrored to the GitHub wiki by `wiki-sync.yml`).
- Checks before every PR:
  - `python3 -m unittest discover -s tests`
  - `python3 scripts/e2e_federation.py`
  - `python3 scripts/e2e_consensus.py`
  - `python3 scripts/i18n_coverage.py` (when locale packs changed)
  - `node --check` on the inline JS of `index.html`/`admin.html` and on `sw.js`
    (covered by `tests/test_ui_layout.py`)
- Never commit `.env`, `data/` (DB, backups), `logs/`, or other runtime files.

## Branch model — goals

1. **`main` is always a release.** Whatever sits on `main` is production-ready, tagged
   and deployed. Nothing unverified reaches production.
2. **`dev` integrates continuously.** Features and fixes land there in parallel via
   PRs, each verified on its own. `dev` is the default target for feature work.
3. **A version branch collects a release as one unit.** When the scope of a version is
   complete, a `version/vX.Y.Z` branch is cut from `dev`. It freezes the release,
   carries the version bump and only release-blocking fixes. The finished branch is
   pushed to `main` **as a whole** (one merge commit, not slice by slice) and tagged.
4. **`nightly` exercises the next version before release.** It is an automatically
   fast-forwarded snapshot of `dev` (only after tests pass) used for a nightly/canary
   deployment — so problems surface before the version branch is cut.
5. **Emergency path stays short.** `hotfix/*` branches go straight to `main` and are
   merged back into `dev`.

### Long-lived branches

- **`main`** — production. Only receives merges from `version/vX.Y.Z` or
  `hotfix/vX.Y.Z`. Every merge to `main` is tagged `vX.Y.Z`. No direct commits, no
  feature PRs. Default branch of the repository.
- **`dev`** — integration and default PR target. Receives `feat/*`, `fix/*`,
  `docs/*`, `chore/*` PRs (squash merge). CI must be green. Image tag `:dev`; deployed
  to the dev test instance.
- **`nightly`** — read-only snapshot of `dev`. Fast-forwarded nightly by the
  `nightly-sync` job (01:00 UTC, after tests pass). Never edited by hand, no PRs.
  Image tag `:nightly`; canary deployment. If `nightly` is broken while `dev` is
  green, the problem is the nightly deployment, not the branch.
- **`version/vX.Y.Z`** — release stabilization, cut from `dev`. Version bumps and
  release-blocking fixes only. Merged into `main` with a merge commit, then tagged.
  Deleted after the release and the back-merge into `dev`.

### Short-lived branches

Naming: `feat/<slug>`, `fix/<slug>`, `docs/<slug>`, `chore/<slug>`, `hotfix/<slug>`.

- Feature/fix/docs branches: created from `dev` (or from the active
  `version/vX.Y.Z` when the change is a release blocker), PR target `dev` (or the
  version branch).
- `hotfix/<slug>`: created from `main`, PR target `main`.

### Flow at a glance

```
feat/* ──PR (squash merge)──▶ dev ──nightly-sync (01:00 UTC)──▶ nightly
                                │
                                └── cut ──▶ version/vX.Y.Z ──PR (merge commit)──▶ main ──▶ tag vX.Y.Z
                                                  ▲                                   │
                                    release fix PR│                             merge back (--no-ff)
                                                  └──────────── dev ◀────────────────┘
```

## Day-to-day workflow

1. `git fetch origin && git checkout -b feat/<slug> origin/dev`
   (during stabilization: `origin/version/vX.Y.Z`).
2. Make the change. Do not bump the version here — version bumps happen only on the
   version branch.
3. Run the checks above. Add or update tests for behaviour changes.
4. Commit in imperative mood, one logical change per commit.
5. Push the branch and open a PR against `dev` (or the version branch). PR body:
   what changed, how it was verified (real command output), risks, `Closes #N`.
6. Wait for green CI and maintainer approval. **Agents never merge into `main` and
   never tag a release unless explicitly instructed.**

Merge policy:

- Feature/fix/docs PR into `dev`: **squash merge**.
- `version/vX.Y.Z` → `main`, `hotfix/*` → `main`, `main` → `dev`: **merge commit**
  (no squash, no rebase) so the release stays one traceable unit.

## Release workflow

1. Cut the version branch from `dev`:
   `git checkout -b version/vX.Y.Z origin/dev`
2. Bump the version everywhere in **one commit** (checklist below).
3. Stabilize: only release-blocking fixes via PR into `version/vX.Y.Z`. `dev`
   continues with the next version.
4. When CI is green and the branch is approved: open PR `version/vX.Y.Z` → `main`
   and merge it with a merge commit.
5. Tag on `main`: `git tag -a vX.Y.Z -m "EulerQuest X.Y.Z" && git push origin vX.Y.Z`.
   The tag push builds the release images (`X.Y.Z`, `latest`, `sha-<short>`).
6. Merge `main` back into `dev`:
   `git checkout dev && git merge --no-ff main && git push origin dev`
   (fast-forward is fine when `dev` has no own commits since the version branch
   was cut). This keeps the version bump and release commit in `dev`.
7. Delete `version/vX.Y.Z` after the back-merge.
8. Deploy: production instances pull the new image tag; the Home Assistant add-on
   picks up the bumped `ha-addon/eulerquest/config.yaml`.

## Hotfix workflow

1. `git checkout -b hotfix/<slug> origin/main`
2. Minimal fix + test.
3. PR into `main`, merge commit, tag `vX.Y.PATCH`, push tag.
4. Merge `main` back into `dev` (`--no-ff`), delete the branch.

## Version bump checklist

All in the same commit on the version branch:

- `app/server.py` — `SERVER_VERSION`
- `app/__init__.py` — `__version__`
- `docker-compose.yml` — image tag
- `ha-addon/eulerquest/config.yaml` — `version`
- `app/static/sw.js` — `CACHE` (`eulerquest-shell-vN`) whenever anything in
  `app/static/` changed (separate from the version bump, same PR)
- Find stragglers: `grep -rn "<old-version>" --exclude-dir=.git --exclude-dir=data .`

## CI and container images

`.github/workflows/docker.yml`:

- **`tests`** runs on every PR and push (unit tests + both E2E scripts).
- **`docker`** builds `linux/amd64` + `linux/arm64` and pushes on branch/tag pushes
  (never on PRs):

  ```
  ghcr.io/<owner>/eulerquest:latest        # main
  ghcr.io/<owner>/eulerquest:X.Y.Z         # tag vX.Y.Z
  ghcr.io/<owner>/eulerquest:dev           # dev
  ghcr.io/<owner>/eulerquest:nightly       # nightly
  ghcr.io/<owner>/eulerquest:sha-<short>   # every build, reproducible
  ```

- **`nightly-sync`** (schedule 01:00 UTC / `workflow_dispatch`): fast-forwards
  `nightly` to `dev` only after `tests` passed. A non-fast-forward is an error and
  fails the job visibly.
- **`wiki-sync.yml`** publishes `docs/wiki/` to the GitHub wiki. Edit docs there,
  never directly in the wiki.

## Rules for AI agents

- **Never push directly** to `main`, `dev`, `nightly` or `version/*`. Always create a
  branch and open a PR.
- Never rewrite history on shared branches (no force-push), never delete branches you
  did not create.
- **Merging into `main`, tagging, and releasing happen only on explicit maintainer
  instruction.** Opening a PR is the hand-off point.
- Report real evidence: commands run, their output, files changed, PR URL. Never claim
  success without tool output.
- Do not piggyback unrelated refactors on a fix; keep one PR = one topic.
- If CI fails, fix it on the same branch and push again. Never bypass checks.
- No secrets, tokens, personal domains or real names in code, tests, docs or example
  output — use placeholders. Documentation in English.
- Do not commit runtime data (`data/`, `logs/`, `.env`).
- Respect existing UI conventions: plain HTML/CSS/JS, no build step, no external CDN.
- If a spec and the code disagree, follow the code and report the discrepancy.

## Definition of done

- CI green; the local checks were actually run and their output is quoted.
- Tests added/updated for behaviour changes; `i18n_coverage.py` green if locale packs
  were touched; `sw.js` cache bumped if `app/static/` changed.
- Version bump only on the version branch (`version/vX.Y.Z`).
- PR body: summary, verification, risks, `Closes #N`.
