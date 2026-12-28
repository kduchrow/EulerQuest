# EulerQuest 🦉

**Open-source, gamified math learning for every level — from primary school to PhD — decentralized, self-hosted and mutually verified.**

> Making mathematics fun and motivating for everyone — and inspiring people to think, wonder and grow.

Anyone can run their own instance. Friend groups connect their servers into a network,
recompute each other's XP and share a leaderboard — no central platform, no mandatory
account, and no need for a public IP (via the [relay cluster](docs/wiki/relay.md)).

![Geometrium growing from 1 to 200 seeds](docs/media/geometrium-howto.gif)

## Why EulerQuest

- **Every level:** daily units (warm-up, equations, challenge, mission, free practice) with adaptive
  difficulty — planned up to high school, university and PhD level.
- **Open source & self-hostable:** one instance per family, study group or classroom;
  Python stdlib + SQLite, no build step, no vendor.
- **Decentralized & verified:** XP are stored as hash-chained receipts and recomputed by peer
  servers; checkpoints notarise the history. No one has to blindly trust a single operator.
- **Gamified:** streak, XP, missions, duels, blitz — plus the **Geometrium**, a deterministic artwork
  that grows from validated seeds and keeps growing with practice.
- **Your data, your server:** works on a Raspberry Pi, an Unraid box, a Docker host or as a
  Home Assistant add-on (with ingress, so the HA companion app works out of the box).

## Quick start

### Home Assistant add-on

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fkduchrow%2FEulerQuest)

1. Click the button (or **Settings → Add-ons → Add-on Store → ⋮ → Repositories** →
   add `https://github.com/kduchrow/EulerQuest`).
2. Install **EulerQuest** from the store.
3. Optionally set `node_name`, `node_url`, `admin_users`, `timezone`, `relay_url`.
4. Start it and open **EulerQuest** in the sidebar (or the "Open web UI" button).

The add-on runs behind HA ingress (works in the HA companion app); port `8488` stays published for
PWA install on phones. Details: [docs/INSTALL.md](docs/INSTALL.md#home-assistant-add-on-recommended-if-you-run-home-assistant)
and [add-on internals](docs/wiki/addon.md).

### Docker Compose

```bash
git clone https://github.com/kduchrow/EulerQuest.git
cd EulerQuest
cp .env.example .env      # edit node name / URL if you like
docker compose up -d
```

Image: `ghcr.io/kduchrow/eulerquest:latest` (`linux/amd64` + `linux/arm64`). Complete guides for
Docker, Unraid (template or Compose Manager) and plain Python:
**[docs/INSTALL.md](docs/INSTALL.md)**.

## How the Geometrium grows

Every completed day and every confirmed validation mints a seed. Seeds alternate: odd seeds build
the crystal form, even seeds deepen the night sky behind it — like a longer exposure. The renderer
is deterministic and runs in the browser: the seed picks symmetry, palette, facets, spiral twist
(and every run claims a unique parameter set). Detail grows with the seed count: rings, rays,
spokes, branching, lattice, jewels and third-order filigree.

More: [Geometrium reference](docs/wiki/geometrium.md) · [variations](docs/media/geometrium-variations.png) ·
[evolution](docs/media/geometrium-evolution.png) · [how-to video](docs/media/geometrium-howto.mp4)

## Documentation

- **[Installation guide](docs/INSTALL.md)** — HA add-on, Docker Compose, Unraid, plain Python,
  first user/admin, PWA, federation, backups, troubleshooting
- **[Wiki index](docs/wiki/README.md)** — deep dives:
  - [Learning & gamification](docs/wiki/learn.md) · [API (v1)](docs/wiki/api.md) · [Architecture](docs/wiki/architecture.md)
  - [Federation, validation & checkpoints](docs/wiki/federation.md) · [Relay cluster & discovery](docs/wiki/relay.md)
  - [Matrix bot & chat delivery](docs/wiki/bot.md) · [MCP server & API keys](docs/wiki/mcp.md)
  - [Deployment & image builds](docs/wiki/deployment.md) · [Admin tools, operations & reliability](docs/wiki/operations.md)
  - [Geometrium reference](docs/wiki/geometrium.md) · [Roadmap & known limits](docs/wiki/roadmap.md)
  - [Name history: MathQuest → EulerQuest](docs/wiki/name-history.md)

## Name

The project was called **MathQuest** until 0.17.0. It is now **EulerQuest** (`eulerquest.de`); the
public surface is renamed, internals stay compatible (API paths, database file, relay protocol).
`EULERQUEST_*` env vars are preferred, the legacy `MATHQUEST_*` names still work —
details in [Name history](docs/wiki/name-history.md).

## Contributing

Branch model, release workflow and the rules for contributors and AI agents:
[AGENTS.md](AGENTS.md).

## License

MIT — see [LICENSE](LICENSE).
