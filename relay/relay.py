#!/usr/bin/env python3
"""MathQuest relay prototype — a cluster of WebSocket relays for NAT-free federation.

This is an experiment/prototype (see README "Relay cluster & discovery"), not yet wired
into the MathQuest app. It shows the wire protocol and the cluster behaviour:

* Endpoint servers (MathQuest instances behind CGNAT/DS-Lite) dial OUT to exactly one relay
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
(``pip install websockets``) — the stdlib-only rule applies to the MathQuest app itself;
the relay is its own service (and a candidate for the later microservice split).

Run:  python3 relay/relay.py --id r1 --port 8501 --peer ws://127.0.0.1:8502 ...
Or import RelayCluster in tests (see relay/selftest.py).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
import uuid

import websockets

SEEN_TTL = 30.0


def max_hops_for(cluster_size: int) -> int:
    """Hop budget for relay-to-relay forwarding: max(1, ceil(log2(N)))."""
    n = max(1, int(cluster_size))
    return max(1, int(math.ceil(math.log2(n))))


class Relay:
    def __init__(self, relay_id: str, host: str = "127.0.0.1", port: int = 0, peers: list[str] | None = None):
        self.relay_id = relay_id
        self.host = host
        self.requested_port = port
        self.peer_urls = list(peers or [])
        self.port: int | None = None

        self.servers: dict[str, object] = {}        # server_id -> ws (owned, registered here)
        self.server_meta: dict[str, dict] = {}      # server_id -> meta (owned)
        self.relays: dict[str, object] = {}         # relay_id -> ws (direct relay links)
        self.known_relays: set[str] = {relay_id}    # self + directly linked relays
        self.directory: dict[str, dict] = {}        # server_id -> {.., "relay": home relay id}
        self.seen: dict[str, float] = {}
        self._send_locks: dict[object, asyncio.Lock] = {}
        self._server = None
        self._dial_tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------ lifecycle
    async def start(self):
        self._server = await websockets.serve(self._handler, self.host, self.requested_port)
        self.port = self._server.sockets[0].getsockname()[1]
        for url in self.peer_urls:
            self._dial_tasks.append(asyncio.create_task(self._dial(url)))
        return self

    async def stop(self):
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
                ws = await websockets.connect(url, open_timeout=3)
                await self._send(ws, {
                    "type": "relay_hello", "relay_id": self.relay_id,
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
        for other in hello.get("relays") or []:
            if isinstance(other, str) and other != self.relay_id:
                self.known_relays.add(other)
        self.known_relays.add(rid)
        await self._send(ws, {
            "type": "relay_hello_ack", "relay_id": self.relay_id,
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
                    if rid != self.relay_id:
                        self.known_relays.add(rid)
                    for other in msg.get("relays") or []:
                        if isinstance(other, str) and other != self.relay_id:
                            self.known_relays.add(other)
            elif t == "relay_directory":
                await self._on_relay_directory(ws, msg)
            elif t == "relay_task":
                await self._on_relay_task(ws, msg)
            elif t == "relay_result":
                await self._on_relay_result(ws, msg)

    async def _on_relay_directory(self, ws_from, msg: dict):
        origin = msg.get("origin")
        if not origin or origin == self.relay_id:
            return
        if self._is_dup(msg.get("msg_id")):
            return
        hops = int(msg.get("hops") or 0) + 1
        budget = int(msg.get("budget") or 0)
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
        budget = int(msg.get("budget") or 0)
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
        budget = int(msg.get("budget") or 0)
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
        sid = str(msg.get("server_id") or "").strip()[:64]
        if len(sid) < 4:
            await self._send(ws, {"type": "error", "error": "server_id required (>=4 chars)"})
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
            "server_id": sid,
            "name": str(msg.get("name") or sid)[:80],
            "caps": [str(c)[:32] for c in (msg.get("caps") or [])][:12],
            "discoverable": bool(msg.get("discoverable", False)),
        }
        ws._mq_server_id = sid
        await self._send(ws, {
            "type": "registered", "relay_id": self.relay_id, "server_id": sid,
            "max_hops": self.max_hops(), "relays": sorted(self.known_relays),
        })
        self._sync_directory_entry(sid)
        await self._broadcast_directory()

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
            await self._send(ws, {
                "type": "relay_info", "relay_id": self.relay_id, "port": self.port,
                "known_relays": sorted(self.known_relays), "cluster_size": self.cluster_size(),
                "max_hops": self.max_hops(), "servers_here": sorted(self.servers),
            })
        elif t == "set_discoverable":
            self.server_meta[sid]["discoverable"] = bool(msg.get("discoverable"))
            self._sync_directory_entry(sid)
            await self._send(ws, {"type": "ok", "discoverable": self.server_meta[sid]["discoverable"]})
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
    relay = Relay(args.id, host=args.host, port=args.port, peers=args.peer or [])
    await relay.start()
    print(f"relay {relay.relay_id} listening on {relay.url()} peers={args.peer or []}", flush=True)
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        await relay.stop()


def main():
    p = argparse.ArgumentParser(description="MathQuest relay prototype")
    p.add_argument("--id", required=True, help="relay id, e.g. r1")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--peer", action="append", help="ws://host:port of another relay (repeatable)")
    args = p.parse_args()
    try:
        asyncio.run(_main(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
