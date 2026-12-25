# Weblate (self-hosted on Unraid)

Community translation platform for EulerQuest. This stack runs Weblate + PostgreSQL + Valkey
(RAM requirement per upstream docs: **~3 GB**; 2 cores; ~1 GB disk) on the Unraid box and is exposed
as **https://translate.eulerquest.de** through Nginx Proxy Manager on the VPS
(`translate.eulerquest.de → http://172.16.10.10:8090`, Let's Encrypt certificate already set up).

The translation files are already in Weblate's **JSON (monolingual)** layout: one file per language
(`app/locales/de.json`, `app/locales/en.json`) with the simple-language twins as ordinary
`<key>__simple` keys — see [docs/wiki/translations.md](../../docs/wiki/translations.md).

## 1. Create the stack on Unraid

Requirements: Unraid **Compose Manager** plugin (Community Applications), ~4 GB free RAM.

```bash
mkdir -p /boot/compose/weblate
cd /boot/compose/weblate
# copy docker-compose.yml + environment.example here (from this folder or the raw GitHub URLs)
cp environment.example environment
nano environment        # set WEBLATE_ADMIN_PASSWORD, POSTGRES_PASSWORD, mail settings
```

Then **Compose Manager → Add New Stack** → name `weblate` → select this folder as the stack
directory / paste `docker-compose.yml` → **Compose Up**.

- Data is stored under `/mnt/user/appdata/weblate/` (`weblate/`, `postgres/`, `redis/`, `cache/`;
  override with `WEBLATE_DATA_DIR` when needed).
- The first start runs database migrations and takes a couple of minutes — watch
  `docker logs -f weblate` until it serves requests.
- Local check: `http://172.16.10.10:8090/` shows the Weblate login page.

## 2. Nginx Proxy Manager (already prepared)

Host `translate.eulerquest.de` → scheme `http`, forwarded to `172.16.10.10:8090`, Let's Encrypt
certificate, websockets enabled. Nothing to change unless the port changes: then update
**Edit proxy host → Forward Port**.

## 3. First-run setup in Weblate

1. Open <https://translate.eulerquest.de> and log in with `WEBLATE_ADMIN_EMAIL` /
   `WEBLATE_ADMIN_PASSWORD` from `environment`.
2. **Create project**: name `EulerQuest`, slug `eulerquest`, source language `German (de)`.
3. **Add component**: name `EulerQuest UI`, slug `eulerquest-ui`:
   - VCS: `Git`, repository `https://github.com/kduchrow/EulerQuest.git`, branch `main`
   - **File mask:** `app/locales/*.json`
   - **File format:** JSON file, **monolingual** (Weblate: *JSON file* format with the monolingual option
     — each JSON file is one language; `de.json` is the source, `en.json` a translation)
   - Save → Weblate imports 34 keys × 2 languages (34 normal + 34 `__simple`).
4. **Allow pushing translations back**:
   - Create a GitHub **fine-grained PAT** (only `kduchrow/EulerQuest`, `Contents: Read and write`).
   - Component → *Git push URL*: `https://kduchrow:<TOKEN>@github.com/kduchrow/EulerQuest.git`
   - Push to branch `weblate` (recommended: CI runs on the branch, then open a PR from it), or enable
     Weblate's own *GitHub pull request* integration later by filling
     `WEBLATE_SOCIAL_AUTH_GITHUB_KEY` / `WEBLATE_SOCIAL_AUTH_GITHUB_SECRET` in `environment`
     (GitHub OAuth app; callback `https://translate.eulerquest.de/accounts/complete/github/`).
5. Optional: add a Weblate **label** `simple` (filter `__simple`) so the easy-language wording can be
   reviewed separately.

## 4. Day-to-day

- Translators edit at translate.eulerquest.de; Weblate commits to the configured branch.
  `main` stays the source of truth: CI (`tests/test_i18n.py`, `scripts/i18n_coverage.py`) is the gate.
- Pull upstream changes manually in the component (*Repository maintenance → Pull*) or automate with
  a webhook in the GitHub repo (Weblate component → *Webhooks*).
- Backups: the Unraid appdata share (`/mnt/user/appdata/weblate/`).
- Updates: set a newer `weblate/weblate` tag in `docker-compose.yml`, then Compose Up
  (follow Weblate's upgrade notes for the current version).

## Why the VPS is not used

The Netcup VPS that runs NPM + WireGuard + relay has only 957 MB RAM in total (~380 MB free, no swap);
Weblate's Docker stack requires ~3 GB. Hence the Unraid box.
