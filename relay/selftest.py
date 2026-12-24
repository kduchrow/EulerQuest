#!/usr/bin/env python3
"""Self-test for the relay prototype: 4-relay mesh, star and chain scenarios.

Runs the relays in-process on localhost and exercises discovery, per-server
discoverability, multi-hop task routing and the hop budget ``max(1, ceil(log2 N))``.

    python3 relay/selftest.py
"""
from __future__ import annotations

import asyncio
import json
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import websockets  # noqa: E402

from client import RelayClient  # noqa: E402
from relay import Relay, max_hops_for  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def wait_for(pred, timeout=5.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if await pred():
                return True
        except Exception:
            pass
        await asyncio.sleep(interval)
    return False


async def make_client(url, sid, **kw):
    c = RelayClient(url, sid, **kw)
    await c.connect()
    return c


async def scenario_mesh():
    ports = [free_port() for _ in range(4)]
    urls = [f"ws://127.0.0.1:{p}" for p in ports]
    relays = []
    # complete mesh, one WS per pair: relay i dials every lower-indexed relay
    for i, p in enumerate(ports):
        peers = urls[:i]
        relays.append(await Relay(f"r{i+1}", port=p, peers=peers).start())
    out = {"scenario": "mesh4", "checks": {}}
    try:
        ok = await wait_for(lambda: _all(lambda: _cluster_ok(relays, 4)))
        out["checks"]["cluster_converged"] = ok
        out["max_hops"] = max_hops_for(len(relays))
        out["relay_max_hops"] = [r.max_hops() for r in relays]

        a = await make_client(urls[0], "srv-a", name="Alice")
        b = await make_client(urls[3], "srv-b", name="Bob", caps=["validator"], discoverable=True)
        c = await make_client(urls[1], "srv-c", name="Carol")  # discoverable=False (default)

        async def reply(_from, payload):
            return {"valid": True, "echo": payload}

        b.task_handler = reply

        ok = await wait_for(lambda: _has_entries(a, "srv-b"))
        entries = await a.directory()
        ids = sorted(e["server_id"] for e in entries)
        out["directory_ids"] = ids
        out["checks"]["bob_discoverable_across_cluster"] = ok and ids == ["srv-b"]
        out["checks"]["private_servers_hidden"] = "srv-a" not in ids and "srv-c" not in ids

        res = await a.send_task("srv-b", {"receipt": "abc", "xp": 42}, timeout=3)
        out["task_result"] = res.get("payload")
        out["task_hops_delivered"] = b.last_task.get("hops") if b.last_task else None
        out["task_result_hops"] = res.get("hops")
        out["checks"]["task_roundtrip"] = res.get("payload") == {"valid": True, "echo": {"receipt": "abc", "xp": 42}}
        out["checks"]["single_relay_hop"] = out["task_hops_delivered"] == 1 and res.get("hops") == 1

        await b.set_discoverable(False)
        ok = await wait_for(lambda: _no_entry(a, "srv-b"))
        out["checks"]["hide_after_toggle"] = ok
        await b.set_discoverable(True)
        ok = await wait_for(lambda: _has_entries(a, "srv-b"))
        out["checks"]["show_after_toggle"] = ok

        q = await a.directory("validator")
        out["query_validator_hits"] = [e["server_id"] for e in q]
        out["checks"]["directory_query_filter"] = [e["server_id"] for e in q] == ["srv-b"]
    finally:
        await a.close()
        await b.close()
        await c.close()
        for r in relays:
            await r.stop()
    return out


async def scenario_star():
    ports = [free_port() for _ in range(4)]
    urls = [f"ws://127.0.0.1:{p}" for p in ports]
    hub = await Relay("hub", port=ports[0]).start()
    spokes = []
    out = {"scenario": "star4", "checks": {}}
    # spokes dial hub (hub does not dial anyone)
    for i in range(1, 4):
        spokes.append(await Relay(f"sp{i}", port=ports[i], peers=[urls[0]]).start())
    relays = [hub, *spokes]
    a = b = None
    try:
        ok = await wait_for(lambda: _all(lambda: _cluster_ok(relays, 4)))
        out["checks"]["cluster_converged"] = ok
        out["max_hops"] = max_hops_for(len(relays))
        out["checking_relay_hops"] = [r.max_hops() for r in relays]

        a = await make_client(urls[1], "srv-a")            # on sp1
        b = await make_client(urls[3], "srv-b", caps=["validator"], discoverable=True)  # on sp3
        b.task_handler = lambda _f, p: _const({"valid": True})

        ok = await wait_for(lambda: _has_entries(a, "srv-b"))
        out["checks"]["discovery_two_hops"] = ok
        res = await a.send_task("srv-b", {"receipt": "star"}, timeout=3)
        out["task_hops_delivered"] = b.last_task.get("hops") if b.last_task else None
        out["task_result_hops"] = res.get("hops")
        out["checks"]["routed_two_relay_hops"] = out["task_hops_delivered"] == 2 and res.get("hops") == 2
        out["checks"]["result_payload"] = res.get("payload") == {"valid": True}
    finally:
        if a:
            await a.close()
        if b:
            await b.close()
        for r in relays:
            await r.stop()
    return out


async def scenario_chain():
    """4 relays in a line: relay path length 3 > max_hops 2 -> task must be dropped (TTL)."""
    ports = [free_port() for _ in range(4)]
    urls = [f"ws://127.0.0.1:{p}" for p in ports]
    relays = [await Relay("c1", port=ports[0]).start()]
    for i in range(1, 4):
        relays.append(await Relay(f"c{i+1}", port=ports[i], peers=[urls[i - 1]]).start())
    out = {"scenario": "chain4", "checks": {}}
    a = b = None
    try:
        await wait_for(lambda: _all(lambda: _cluster_ok(relays, 4)), timeout=2)
        out["cluster_sizes"] = [r.cluster_size() for r in relays]  # c1 stays below 4: gossip is hop-limited too
        out["relay_max_hops"] = [r.max_hops() for r in relays]

        a = await make_client(urls[0], "srv-a")
        b = await make_client(urls[3], "srv-b", caps=["validator"], discoverable=True)
        b.task_handler = lambda _f, p: _const({"valid": True})
        # B's directory entry needs 3 hops to reach c1 and is itself hop-limited -> expect not visible
        await asyncio.sleep(0.8)
        out["a_sees_b"] = any(e["server_id"] == "srv-b" for e in await a.directory())
        try:
            res = await a.send_task("srv-b", {"receipt": "chain"}, timeout=1.5)
            out["delivered"] = True
            out["result"] = res.get("payload")
        except asyncio.TimeoutError:
            out["delivered"] = False
        out["checks"]["ttl_drops_3_hop_chain"] = out["delivered"] is False
    finally:
        if a:
            await a.close()
        if b:
            await b.close()
        for r in relays:
            await r.stop()
    return out


async def _const(v):
    return v


async def _cluster_ok(relays, n):
    for r in relays:
        if len(r.known_relays) < n:
            return False
    return True


async def _all(pred):
    return await pred()


async def _has_entries(client, sid):
    return any(e["server_id"] == sid for e in await client.directory())


async def _no_entry(client, sid):
    return all(e["server_id"] != sid for e in await client.directory())


async def scenario_validation():
    """Schema strictness, hop cap and big-payload pass-through on one relay."""
    out = {"scenario": "validation", "checks": {}}
    out["checks"]["hop_cap_math"] = (
        [max_hops_for(n) for n in (1, 2, 4, 8, 16, 64, 1000)] == [1, 1, 2, 3, 4, 6, 6]
    )
    relay = await Relay("v1", port=free_port()).start()
    try:
        bad = [
            {"type": "register", "server_id": "x"},
            {"type": "register", "server_id": 12345678},
            {"type": "register", "server_id": "okid", "caps": "validator"},
            {"type": "register", "server_id": "okid", "discoverable": "false"},
            {"type": "register", "server_id": "okid", "name": {"x": 1}},
        ]
        rejected = True
        for msg in bad:
            ws = await websockets.connect(relay.url(), max_size=None)
            await ws.send(json.dumps(msg))
            try:
                rep = json.loads(await asyncio.wait_for(ws.recv(), timeout=3))
            except Exception:
                rep = {"type": "error"}
            if rep.get("type") != "error":
                rejected = False
            try:
                await ws.close()
            except Exception:
                pass
        out["checks"]["invalid_register_rejected"] = rejected

        a = await make_client(relay.url(), "val-a")
        b = await make_client(relay.url(), "val-b")
        b.task_handler = lambda _f, pl: _const({"size": len(pl.get("blob", ""))})
        await asyncio.sleep(0.2)
        res = await a.send_task("val-b", {"op": "ping", "blob": "a" * 1_300_000}, timeout=8)
        out["checks"]["large_payload_1_3mb"] = res.get("payload") == {"size": 1_300_000}
        await a.close()
        await b.close()
    finally:
        await relay.stop()
    return out


async def main():
    results = []
    for fn in (scenario_mesh, scenario_star, scenario_chain, scenario_validation):
        results.append(await fn())
    print(json.dumps(results, indent=2, ensure_ascii=False))
    failed = []
    for r in results:
        for name, ok in r["checks"].items():
            if not ok:
                failed.append(f"{r['scenario']}.{name}")
    print("\nFAILED:" if failed else "\nALL CHECKS PASSED", *failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
