#!/usr/bin/env python3
"""EulerQuest relay prototype — a cluster of WebSocket relays for NAT-free federation.

This is an experiment/prototype (see README "Relay cluster & discovery"), not yet wired
into the EulerQuest app. It shows the wire protocol and the cluster behaviour:

* Endpoint servers (EulerQuest instances behind CGNAT/DS-Lite) dial OUT to exactly one relay
  with WebSocket and register an opaque ``server_id`` (+ name, caps, discoverable flag).
  No inbound port, no public IP, no hostname.
* The relay keeps a directory. Servers with ``discoverable: true`` are listed; the admin
  (the server itself) toggles that at runtime via ``set_discoverable``.
* Relays connect to each other and gossip directory snapshots plus hop-limited tasks.
  A task addressed to a server that lives on another relay is forwarded relay-to-relay
  and dies once it has crossed ``budget = max(1, ceil(log2(cluster_size)))`` relay links
  (``hops`` counts crossed links, starting at 0 on the origin relay).
* Duplicate message ids are dropped (``seen`` cache), so flooding inside the hop budget
  cannot loop forever.

Transport: WebSocket (JSON text frames). Requires the ``websockets`` package
(``pip install websockets``) — the stdlib-only rule applies to the EulerQuest app itself;
the relay is its own service (and a candidate for the later microservice split).

Run:  python3 relay/relay.py --id r1 --port 8501 --peer ws://127.0.0.1:8502 ...
Or import RelayCluster in tests (see relay/selftest.py).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import time
import uuid

import websockets

SEEN_TTL = 30.0
# A single WebSocket message can carry a full peer export (federation/export). The
# websockets default of 1 MiB closes the connection on larger exports -> raise it.
MAX_MESSAGE_BYTES = int(os.environ.get("MATHQUEST_RELAY_MAX_BYTES", str(8 * 1024 * 1024)))
HEARTBEAT_INTERVAL = 4.0
LEASE_TTL = 15.0  # a relay/directory origin not heard of for this long is dropped
HOP_CAP = int(os.environ.get("MATHQUEST_RELAY_HOP_CAP", "6"))


def max_hops_for(cluster_size: int) -> int:
    """Hop budget for relay-to-relay forwarding: max(1, ceil(log2(N))), capped."""
    n = max(1, int(cluster_size))
    return min(max(1, int(os.environ.get("MATHQUEST_RELAY_HOP_CAP", "6"))), max(1, int(math.ceil(math.log2(n)))))


class Relay:
    def __init__(self, relay_id: str, host: str = "127.0.0.1", port: int = 0, peers: list[str] | None = None,
                 advertise: str = ""):
        self.relay_id = relay_id
        self.host = host
        self.requested_port = port
        self.peer_urls = list(peers or [])
        self.advertise = advertise.strip()
        self.port: int | None = None
        self.relay_urls: dict[str, str] = {}  # relay_id -> advertised ws:// URL (discovery for UI)

        self.servers: dict[str, object] = {}        # server_id -> ws (owned, registered here)
        self.server_meta: dict[str, dict] = {}      # server_id -> meta (owned)
        self.relays: dict[str, object] = {}         # relay_id -> ws (direct relay links)
        self.known_relays: set[str] = {relay_id}    # self + directly linked relays
        self.directory: dict[str, dict] = {}        # server_id -> {.., "relay": home relay id}
        self.seen: dict[str, float] = {}
        self._seen_relays: dict[str, float] = {}   # heartbeat lease per relay id
        self._seen_origins: dict[str, float] = {}  # directory freshness per origin relay
        self._send_locks: dict[object, asyncio.Lock] = {}
        self._server = None
        self._housekeeping: asyncio.Task | None = None
        self._dial_tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------ lifecycle
    async def start(self):
        self._seen_relays[self.relay_id] = time.time()
        self._seen_origins[self.relay_id] = time.time()
        self._server = await websockets.serve(
            self._handler, self.host, self.requested_port, max_size=MAX_MESSAGE_BYTES
        )
        self.port = self._server.sockets[0].getsockname()[1]
        if not self.advertise:
            host = self.host if self.host not in ("0.0.0.0", "::") else "127.0.0.1"
            self.advertise = f"ws://{host}:{self.port}"
        for url in self.peer_urls:
            self._dial_tasks.append(asyncio.create_task(self._dial(url)))
        self._housekeeping = asyncio.create_task(self._heartbeat_loop())
        return self

    async def stop(self):
        if self._housekeeping is not None:
            self._housekeeping.cancel()
        for t in self._dial_tasks:
            t.cancel()
        for ws in list(self.relays.values()) + list(self.servers.values()):
            try:
                await ws.close()
            except Exception:
                pass
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    def url(self) -> str:
        return f"ws://{self.host}:{self.port}"

    def cluster_size(self) -> int:
        return max(1, len(self.known_relays))

    def max_hops(self) -> int:
        return max_hops_for(self.cluster_size())

    # ------------------------------------------------------------------ helpers
    def _is_dup(self, msg_id: str | None) -> bool:
        if not msg_id:
            return False
        now = time.time()
        if len(self.seen) > 2000:
            self.seen = {k: v for k, v in self.seen.items() if now - v < SEEN_TTL}
        if msg_id in self.seen and now - self.seen[msg_id] < SEEN_TTL:
            return True
        self.seen[msg_id] = now
        return False

    def _owned_snapshot(self) -> list[dict]:
        return [
            {"server_id": sid, **{k: meta[k] for k in ("name", "caps", "discoverable")}}
            for sid, meta in self.server_meta.items()
        ]

    async def _send(self, ws, msg: dict):
        # websockets forbids concurrent send() on one connection -> serialize per socket
        lock = self._send_locks.setdefault(ws, asyncio.Lock())
        try:
            async with lock:
                await ws.send(json.dumps(msg))
        except Exception:
            pass

    def _learn_url(self, rid, url):
        if not isinstance(rid, str) or not isinstance(url, str) or rid == self.relay_id:
            return
        url = url.strip().rstrip("/")
        if len(url) <= 200 and (url.startswith("ws://") or url.startswith("wss://")):
            self.relay_urls[rid] = url

    def _touch_relay(self, rid: str):
        """Refresh the lease of a relay we hear from DIRECTLY (sender id only)."""
        if not isinstance(rid, str) or not rid or rid == self.relay_id:
            return
        now = time.time()
        self._seen_relays[rid] = now
        self.known_relays.add(rid)

    def _learn_relay(self, rid: str):
        """Remember a relay id learned indirectly (no lease refresh -> expires if silent)."""
        if not isinstance(rid, str) or not rid or rid == self.relay_id:
            return
        self._seen_relays.setdefault(rid, time.time())
        self.known_relays.add(rid)

    async def _heartbeat_loop(self):
        """Refresh presence leases and drop relays/directories that went silent."""
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            try:
                self._beats = getattr(self, "_beats", 0) + 1
                if self._beats % 3 == 0:
                    for sid in list(self.server_meta):
                        if self.directory.get(sid, {}).get("relay") != self.relay_id:
                            self._sync_directory_entry(sid)
                    await self._broadcast_directory()
                for rid, ws in list(self.relays.items()):
                    await self._send(ws, {
                        "type": "relay_heartbeat", "relay_id": self.relay_id,
                        "relays": sorted(self.known_relays),
                    })
                now = time.time()
                self._seen_relays[self.relay_id] = now
                for rid in sorted(list(self.relays)):
                    self._seen_relays[rid] = now
                changed_relays = False
                for rid in list(self.known_relays):
                    if rid == self.relay_id or rid in self.relays:
                        continue
                    if now - self._seen_relays.get(rid, 0) > LEASE_TTL:
                        self.known_relays.discard(rid)
                        self._seen_relays.pop(rid, None)
                        changed_relays = True
                # expire directory entries owned by a relay that dropped out of the cluster
                stale_origins = {e.get("relay") for e in self.directory.values()
                                 if e.get("relay") != self.relay_id and e.get("relay") not in self.known_relays}
                for origin in stale_origins:
                    for sid in [sid for sid, e in self.directory.items() if e.get("relay") == origin]:
                        self.directory.pop(sid, None)
                    await self._broadcast_directory()
                for sid in list(self.server_meta):
                    if self.directory.get(sid, {}).get("relay") != self.relay_id:
                        self._sync_directory_entry(sid)
                        await self._broadcast_directory()
                if changed_relays:
                    for rid, ws in list(self.relays.items()):
                        await self._send(ws, {
                            "type": "relay_heartbeat", "relay_id": self.relay_id,
                            "relays": sorted(self.known_relays),
                        })
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - housekeeping must never die
                pass

    async def _broadcast_directory(self, exclude: str | None = None):
        nodes = self._owned_snapshot()
        budget = self.max_hops()
        for rid, ws in list(self.relays.items()):
            if rid == exclude:
                continue
            await self._send(ws, {
                "type": "relay_directory", "origin": self.relay_id, "msg_id": uuid.uuid4().hex,
                "budget": budget, "hops": 0, "nodes": nodes, "relays": sorted(self.known_relays),
            })

    # ------------------------------------------------------------------ connections
    async def _dial(self, url: str):
        """Dial a peer relay, keep the link alive by reconnecting."""
        while True:
            try:
                ws = await websockets.connect(url, open_timeout=3, max_size=MAX_MESSAGE_BYTES)
                await self._send(ws, {
                    "type": "relay_hello", "relay_id": self.relay_id, "url": self.advertise,
                    "relays": sorted(self.known_relays), "max_hops": self.max_hops(),
                })
            except Exception:
                await asyncio.sleep(0.5)
                continue
            try:
                await self._relay_loop(ws)
            except Exception:
                pass
            finally:
                self._drop_relay_ws(ws)
            await asyncio.sleep(0.3)

    def _drop_relay_ws(self, ws):
        for rid, pws in list(self.relays.items()):
            if pws is ws:
                self.relays.pop(rid, None)

    async def _handler(self, ws):
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=10)
            first = json.loads(raw)
        except Exception:
            return
        kind = first.get("type")
        if kind == "relay_hello":
            await self._on_relay_hello(ws, first)
            try:
                await self._relay_loop(ws)
            finally:
                self._drop_relay_ws(ws)
        elif kind == "register":
            await self._on_register(ws, first)
            try:
                await self._server_loop(ws)
            finally:
                await self._on_server_gone(ws)
        else:
            await ws.close(code=1008, reason="expected register or relay_hello")

    # ------------------------------------------------------------------ relay side
    async def _on_relay_hello(self, ws, hello: dict):
        rid = str(hello.get("relay_id") or "")
        if not rid or rid == self.relay_id:
            await ws.close(code=1008, reason="bad relay id")
            return
        self.relays[rid] = ws
        print(f"[relay {self.relay_id}] link relay {rid} url={hello.get('url') or '?'}", flush=True)
        for other in hello.get("relays") or []:
            self._learn_relay(other)
        self._touch_relay(rid)
        self._learn_url(rid, hello.get("url"))
        await self._send(ws, {
            "type": "relay_hello_ack", "relay_id": self.relay_id, "url": self.advertise,
            "relays": sorted(self.known_relays), "max_hops": self.max_hops(),
        })
        # tell every linked relay (including the new one) our current relay list + nodes,
        # then send the new link the origin-tagged snapshots we already know
        await self._broadcast_directory()
        for origin in sorted({e["relay"] for e in self.directory.values()} - {self.relay_id}):
            await self._send(ws, {
                "type": "relay_directory", "origin": origin, "msg_id": uuid.uuid4().hex,
                "budget": self.max_hops(), "hops": 0,
                "nodes": [
                    {"server_id": e["server_id"], "name": e["name"], "caps": e["caps"],
                     "discoverable": e["discoverable"]}
                    for e in self.directory.values() if e["relay"] == origin
                ],
                "relays": sorted(self.known_relays),
            })

    async def _relay_loop(self, ws):
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            t = msg.get("type")
            if t == "relay_hello_ack":
                rid = msg.get("relay_id")
                if rid:
                    self.relays.setdefault(rid, ws)
                    self._touch_relay(rid)
                    self._learn_url(rid, msg.get("url"))
                    for other in msg.get("relays") or []:
                        self._learn_relay(other)
            elif t == "relay_directory":
                await self._on_relay_directory(ws, msg)
            elif t == "relay_task":
                await self._on_relay_task(ws, msg)
            elif t == "relay_result":
                await self._on_relay_result(ws, msg)
            elif t == "relay_heartbeat":
                self._touch_relay(msg.get("relay_id"))
                for other in msg.get("relays") or []:
                    self._learn_relay(other)

    async def _on_relay_directory(self, ws_from, msg: dict):
        origin = msg.get("origin")
        if not origin or origin == self.relay_id:
            return
        if self._is_dup(msg.get("msg_id")):
            return
        self._learn_relay(origin)
        for rid in msg.get("relays") or []:
            self._learn_relay(rid)
        hops = int(msg.get("hops") or 0) + 1
        budget = min(int(msg.get("budget") or 0), self.max_hops())
        if hops > budget:
            return  # hop budget exhausted — drop
        nodes = msg.get("nodes") or []
        old = {sid: e for sid, e in self.directory.items() if e["relay"] == origin}
        new = {
            str(n["server_id"]): {
                "server_id": str(n["server_id"]), "name": str(n.get("name") or ""),
                "caps": [str(c) for c in (n.get("caps") or [])],
                "discoverable": bool(n.get("discoverable")), "relay": origin,
            }
            for n in nodes if isinstance(n, dict) and n.get("server_id")
        }
        # colliding id: never let a foreign origin overwrite a live home (server on this relay
        # or on a relay still in the cluster) — identity/signing is the real fix, see issue #42
        for sid in list(new):
            cur = self.directory.get(sid)
            if sid in self.server_meta and origin != self.relay_id:
                new.pop(sid)
            elif cur and cur.get("relay") not in (origin, None) and (
                cur.get("relay") == self.relay_id or cur.get("relay") in self.known_relays
            ):
                new.pop(sid)
        seen_new = bool(new != old)
        for rid in msg.get("relays") or []:
            if isinstance(rid, str) and rid != self.relay_id and rid not in self.known_relays:
                self.known_relays.add(rid)
                seen_new = True
        if not seen_new:
            return
        for sid in list(old):
            self.directory.pop(sid, None)
        self.directory.update(new)
        if hops < budget:
            for rid, pws in list(self.relays.items()):
                if pws is ws_from:
                    continue
                await self._send(pws, {
                    "type": "relay_directory", "origin": origin, "msg_id": uuid.uuid4().hex,
                    "budget": budget, "hops": hops, "nodes": nodes, "relays": sorted(self.known_relays),
                })

    async def _on_relay_task(self, ws_from, msg: dict):
        if self._is_dup(msg.get("msg_id")):
            return
        target, src = msg.get("target"), msg.get("src")
        hops = int(msg.get("hops") or 0) + 1
        budget = min(int(msg.get("budget") or 0), self.max_hops())
        if hops > budget:
            return  # hop budget exhausted — drop
        if target in self.servers:
            await self._send(self.servers[target], {
                "type": "task", "id": msg.get("id"), "from": src, "hops": hops, "payload": msg.get("payload"),
            })
            return
        if hops >= budget:
            return
        await self._forward(ws_from, {
            "type": "relay_task", "msg_id": msg.get("msg_id"), "id": msg.get("id"), "src": src,
            "target": target, "payload": msg.get("payload"), "hops": hops, "budget": budget,
        }, target)

    async def _on_relay_result(self, ws_from, msg: dict):
        if self._is_dup("res:" + str(msg.get("msg_id"))):
            return
        target, src = msg.get("target"), msg.get("src")
        hops = int(msg.get("hops") or 0) + 1
        budget = min(int(msg.get("budget") or 0), self.max_hops())
        if hops > budget:
            return  # hop budget exhausted — drop
        if target in self.servers:
            await self._send(self.servers[target], {
                "type": "task_result", "id": msg.get("id"), "from": src, "hops": hops,
                "payload": msg.get("payload"),
            })
            return
        if hops >= budget:
            return
        await self._forward(ws_from, {
            "type": "relay_result", "msg_id": msg.get("msg_id"), "id": msg.get("id"), "src": src,
            "target": target, "payload": msg.get("payload"), "hops": hops, "budget": budget,
        }, target)

    async def _forward(self, ws_from, msg: dict, target: str):
        home = (self.directory.get(target) or {}).get("relay")
        targets = []
        if home and home in self.relays and self.relays[home] is not ws_from:
            targets = [home]
        else:
            targets = [rid for rid, ws in self.relays.items() if ws is not ws_from]
        for rid in targets:
            await self._send(self.relays[rid], msg)

    # ------------------------------------------------------------------ server side
    async def _on_register(self, ws, msg: dict):
        try:
            sid, name, caps, disc = self._validate_register(msg)
        except ValueError as exc:
            await self._send(ws, {"type": "error", "error": str(exc)})
            await ws.close(code=1008)
            return
        # one active connection per server_id: the newest registration wins
        old = self.servers.get(sid)
        if old is not None and old is not ws:
            try:
                await old.close(code=4001, reason="replaced by a new registration")
            except Exception:
                pass
        self.servers[sid] = ws
        self.server_meta[sid] = {
            "server_id": sid, "name": name, "caps": caps, "discoverable": disc,
        }
        print(f"[relay {self.relay_id}] register {sid} name={name!r} discoverable={disc} caps={','.join(caps)}", flush=True)
        ws._mq_server_id = sid
        await self._send(ws, {
            "type": "registered", "relay_id": self.relay_id, "server_id": sid,
            "max_hops": self.max_hops(), "relays": sorted(self.known_relays),
        })
        self._sync_directory_entry(sid)
        await self._broadcast_directory()

    @staticmethod
    def _validate_register(msg: dict):
        """Reject malformed registrations instead of coercing them into garbage."""
        sid = msg.get("server_id")
        if not isinstance(sid, str) or not (4 <= len(sid.strip()) <= 64) or not all(
            c.isalnum() or c in "_-" for c in sid.strip()
        ):
            raise ValueError("server_id must be 4-64 chars [A-Za-z0-9_-]")
        sid = sid.strip()
        name = msg.get("name", sid)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be a non-empty string")
        name = name.strip()[:80]
        caps = msg.get("caps", [])
        if not isinstance(caps, list) or any(not isinstance(c, str) for c in caps):
            raise ValueError("caps must be a list of strings")
        caps = [c[:32] for c in caps][:12]
        disc = msg.get("discoverable", False)
        if not isinstance(disc, bool):
            raise ValueError("discoverable must be true or false")
        return sid, name, caps, disc

    def _sync_directory_entry(self, sid: str):
        meta = self.server_meta.get(sid)
        if meta is None:
            self.directory.pop(sid, None)
            return
        self.directory[sid] = {**meta, "relay": self.relay_id}

    async def _on_server_gone(self, ws):
        sid = getattr(ws, "_mq_server_id", None)
        if not sid or self.servers.get(sid) is not ws:
            return
        self.servers.pop(sid, None)
        self.server_meta.pop(sid, None)
        print(f"[relay {self.relay_id}] disconnect {sid}", flush=True)
        self._sync_directory_entry(sid)
        await self._broadcast_directory()

    async def _server_loop(self, ws):
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            await self._handle_server_msg(ws, msg)

    async def _handle_server_msg(self, ws, msg: dict):
        t = msg.get("type")
        sid = getattr(ws, "_mq_server_id", None)
        if not sid or self.servers.get(sid) is not ws:
            await self._send(ws, {"type": "error", "error": "not registered"})
            return
        if t == "ping":
            await self._send(ws, {"type": "pong", "relay_id": self.relay_id})
        elif t == "relay_info":
            urls = {rid: url for rid, url in self.relay_urls.items() if rid in self.known_relays}
            await self._send(ws, {
                "type": "relay_info", "relay_id": self.relay_id, "port": self.port,
                "url": self.advertise, "relay_urls": urls,
                "known_relays": sorted(self.known_relays), "cluster_size": self.cluster_size(),
                "max_hops": self.max_hops(), "servers_here": sorted(self.servers),
            })
        elif t == "set_discoverable":
            value = msg.get("discoverable")
            if not isinstance(value, bool):
                await self._send(ws, {"type": "error", "error": "discoverable must be true or false"})
                return
            self.server_meta[sid]["discoverable"] = value
            self._sync_directory_entry(sid)
            await self._send(ws, {"type": "ok", "discoverable": value})
            await self._broadcast_directory()
        elif t == "directory":
            q = str(msg.get("query") or "").strip().lower()
            entries = []
            for e in self.directory.values():
                if not e.get("discoverable"):
                    continue
                hay = " ".join([e["server_id"], e["name"], *e["caps"]]).lower()
                if q and q not in hay:
                    continue
                entries.append({
                    "server_id": e["server_id"], "name": e["name"], "caps": e["caps"],
                    "relay": e["relay"],
                })
            entries.sort(key=lambda e: (e["name"].lower(), e["server_id"]))
            await self._send(ws, {"type": "directory", "entries": entries, "max_hops": self.max_hops()})
        elif t == "task":
            mid = str(msg.get("id") or uuid.uuid4().hex)
            target = str(msg.get("to") or "")
            payload = msg.get("payload")
            if target in self.servers:
                await self._send(self.servers[target], {
                    "type": "task", "id": mid, "from": sid, "hops": 0, "payload": payload,
                })
                return
            budget = self.max_hops()
            await self._forward(None, {
                "type": "relay_task", "msg_id": "task:" + uuid.uuid4().hex, "id": mid, "src": sid,
                "target": target, "payload": payload, "hops": 0, "budget": budget,
            }, target)
            await self._send(ws, {"type": "task_sent", "id": mid, "to": target, "max_hops": budget})
        elif t == "task_result":
            mid = str(msg.get("id") or "")
            target = str(msg.get("to") or "")
            payload = msg.get("payload")
            if target in self.servers:
                await self._send(self.servers[target], {
                    "type": "task_result", "id": mid, "from": sid, "hops": 0, "payload": payload,
                })
                return
            budget = self.max_hops()
            await self._forward(None, {
                "type": "relay_result", "msg_id": "res:" + uuid.uuid4().hex, "id": mid, "src": sid,
                "target": target, "payload": payload, "hops": 0, "budget": budget,
            }, target)


async def _main(args):
    relay = Relay(args.id, host=args.host, port=args.port, peers=args.peer or [], advertise=args.advertise)
    await relay.start()
    print(f"relay {relay.relay_id} listening on {relay.url()} peers={args.peer or []}", flush=True)
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await relay.stop()


def main():
    p = argparse.ArgumentParser(description="EulerQuest relay prototype")
    p.add_argument("--id", required=True, help="relay id, e.g. r1")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--peer", action="append", help="ws://host:port of another relay (repeatable)")
    p.add_argument("--advertise", default="", help="ws:// URL other nodes/UI should use to reach this relay")
    args = p.parse_args()
    try:
        asyncio.run(_main(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
