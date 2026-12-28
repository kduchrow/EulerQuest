# Deployment & image builds

Direct start, Docker, GHCR image builds, multi-arch and the Unraid template.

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

Branch and tag pushes build the image via GitHub Actions
(`.github/workflows/docker.yml`, tests first, then Buildx) and push it:

```
ghcr.io/<owner>/eulerquest:latest        # main = latest release
ghcr.io/<owner>/eulerquest:<version>     # release tag v<version>
ghcr.io/<owner>/eulerquest:dev           # current dev branch
ghcr.io/<owner>/eulerquest:nightly       # nightly snapshot of dev
ghcr.io/<owner>/eulerquest:<short-sha>   # every build, reproducible
```

Branch model and release flow: [AGENTS.md](../../AGENTS.md).

**Unraid:** either the template (`unraid/eulerquest.xml`; Docker → Add Container → load template
from URL) or the Docker Compose stack [`unraid/docker-compose.yml`](../../unraid/docker-compose.yml) for
the Compose Manager plugin (instructions in [docs/INSTALL.md](../INSTALL.md#unraid-with-docker-compose-compose-manager-plugin)).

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


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
