# Home Assistant add-on internals

Ingress mechanics, options to env mapping, image wrapper and PWA notes.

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


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
