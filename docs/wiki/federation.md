# Federation, validation & checkpoints

Friend servers, mutual XP verification, witness credits, audit trail and checkpoints.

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


---

[← Wiki index](README.md) · [Installation](../INSTALL.md) · [Repository README](../../README.md)
