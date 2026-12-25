# Relay cluster & discovery

Relays for instances without a public IP: registration, directory, hop budget, cluster sync.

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


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
