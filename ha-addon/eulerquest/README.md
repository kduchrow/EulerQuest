# EulerQuest — Home Assistant add-on

Runs a personal EulerQuest instance (Python + SQLite, no external services) inside Home
Assistant. The web UI appears as a sidebar panel via **ingress**; the HA companion app
works out of the box (no port forwarding, no extra certificate).

## Install

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fkduchrow%2FEulerQuest)

Or manually:

1. **Settings → Add-ons → Add-on Store → ⋮ → Repositories**
2. Add `https://github.com/kduchrow/EulerQuest` and close the dialog.
3. Pick **EulerQuest** from the store (section "EulerQuest"), click **Install** and wait for
   the image pull.
4. Optional: open the **Configuration** tab and set `node_name`, `node_url` (public URL shown
   to friends), `admin_users` (comma separated usernames allowed to open the admin page) and
   `timezone`.
5. **Start** the add-on, then open **EulerQuest** in the sidebar (or the "Open web UI" button).

## Options

| Option | Meaning |
| --- | --- |
| `node_name` | Name of this server in the leaderboard / friend lists |
| `node_url` | Public URL of this server (optional, only for federation) |
| `admin_users` | Comma separated usernames that get the admin page (`/static/admin.html`) |
| `timezone` | Timezone for day rollover and streak (`Europe/Berlin` default) |
| `bridge_key` | Shared key for the chat bridge endpoints (optional) |
| `wolfram_app_id` | Wolfram\|Alpha app id for enrichment (optional) |
| `relay_url` | WebSocket URL of a relay, e.g. `ws://relay.example.org:8501` (optional, for federation without a public IP) |

## Data

Everything persistent lives in the add-on's `/data`: `mathquest.db` (SQLite WAL) and
`backups/` (daily snapshots). Deleting the add-on removes the data unless you tick
"remove add-on data" — back it up first via the admin page.

## Notes

- **Ingress vs. PWA:** the ingress URL (`/api/hassio_ingress/<token>/`) is perfect for the HA
  app and the sidebar panel, but it is not a stable origin — installing EulerQuest as a PWA
  ("Add to home screen") needs the direct port `8488` (the add-on publishes it by default):
  `http://<home-assistant-host>:8488/`. The service worker is disabled under ingress on purpose.
- **Relays / federation** work the same as in the Docker image; set a relay in the Konto tab
  (admin only) or via the admin page if you want to connect friend servers.
- The add-on only wraps the published image tag (`ghcr.io/kduchrow/eulerquest:latest`) — bump
  `config.yaml` `version` to release a new add-on version; pin the image tag if you want
  reproducible builds.
