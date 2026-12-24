#!/usr/bin/env python3
"""Tiny WebSocket client for the relay prototype (tests / experiments / future app transport)."""
from __future__ import annotations

import asyncio
import json
import uuid

import websockets


class RelayClient:
    def __init__(self, url: str, server_id: str, name: str = "", caps=(), discoverable: bool = False):
        self.url = url
        self.server_id = server_id
        self.name = name or server_id
        self.caps = list(caps)
        self.discoverable = bool(discoverable)
        self.ws = None
        self._replies: asyncio.Queue = asyncio.Queue()
        self._pending_results: dict[str, asyncio.Future] = {}
        self.inbox: list[dict] = []
        self.last_task: dict | None = None
        self.registered: dict = {}
        self.task_handler = None  # optional async callback(from_id, payload) -> payload

    async def connect(self):
        self.ws = await websockets.connect(self.url, max_size=8 * 1024 * 1024)
        await self.ws.send(json.dumps({
            "type": "register", "server_id": self.server_id, "name": self.name,
            "caps": self.caps, "discoverable": self.discoverable,
        }))
        first = json.loads(await asyncio.wait_for(self.ws.recv(), timeout=5))
        if first.get("type") != "registered":
            raise RuntimeError(f"registration failed: {first}")
        self.registered = first
        self._reader = asyncio.create_task(self._read_loop())
        return first

    async def close(self):
        if self.ws is not None:
            await self.ws.close()

    async def _read_loop(self):
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                t = msg.get("type")
                if t == "task":
                    self.last_task = msg
                    if self.task_handler is not None:
                        asyncio.create_task(self._answer_task(msg))
                    else:
                        self.inbox.append(msg)
                elif t == "task_result":
                    fut = self._pending_results.pop(msg.get("id"), None)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                else:
                    self._replies.put_nowait(msg)
        except Exception:
            pass

    async def _answer_task(self, msg: dict):
        payload = await self.task_handler(msg.get("from"), msg.get("payload"))
        await self.ws.send(json.dumps({
            "type": "task_result", "id": msg.get("id"), "to": msg.get("from"), "payload": payload,
        }))

    async def _request(self, payload: dict, expect_type: str, timeout: float = 3.0) -> dict:
        await self.ws.send(json.dumps(payload))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise asyncio.TimeoutError(f"no {expect_type} reply")
            msg = await asyncio.wait_for(self._replies.get(), timeout=remaining)
            if msg.get("type") == expect_type:
                return msg
            if msg.get("type") == "error":
                raise RuntimeError(msg.get("error"))

    async def relay_info(self) -> dict:
        return await self._request({"type": "relay_info"}, "relay_info")

    async def directory(self, query: str = "") -> list[dict]:
        msg = await self._request({"type": "directory", "query": query}, "directory")
        return msg.get("entries", [])

    async def set_discoverable(self, value: bool) -> dict:
        self.discoverable = bool(value)
        return await self._request({"type": "set_discoverable", "discoverable": bool(value)}, "ok")

    async def send_task(self, to: str, payload, timeout: float = 3.0) -> dict:
        mid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self._pending_results[mid] = fut
        await self.ws.send(json.dumps({"type": "task", "id": mid, "to": to, "payload": payload}))
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_results.pop(mid, None)
