"""Optional relay-cluster client for EulerQuest (issue #42).

If ``MATHQUEST_RELAY_URL`` is set (and ``MATHQUEST_RELAY_ENABLED`` != "0"), a
background thread keeps one outbound WebSocket to that relay and registers this
server with its opaque ``node_id`` — no public IP or port forwarding needed.

Incoming relay tasks are mapped onto the same local handlers the HTTP API uses:

    op "federation/export" -> engine.federation_export()
    op "verify/receipt"    -> ledger.accept_receipt(body)
    op "checkpoint"        -> ledger.accept_checkpoint(body)
    op "ping"              -> {"pong": <nonce>}

Outbound, peers whose URL is ``relay://<server_id>`` are reached through the
relay (``peer_request``), so the existing ledger/federation code works unchanged:
``ledger.verify_with_peers``, ``_publish_checkpoint`` and ``engine._peer_get``
switch on the URL scheme.

``websockets`` is imported lazily: the base app stays stdlib-only while no relay
is configured, and unit tests/CI don't need the dependency.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import uuid

from . import db

_state = {"thread": None, "loop": None, "client": None, "error": None}
_state_lock = threading.Lock()
_last_log = {"key": None, "at": 0.0}


def log_event(message):
    """Write a relay lifecycle line to the app log (never payload contents).

    Identical messages within a minute are throttled so a dead relay cannot
    flood the log; the first hint of every distinct error still appears.
    """
    text = " ".join(str(message).split())[:300]
    now = time.monotonic()
    if text == _last_log["key"] and now - _last_log["at"] < 60:
        return
    _last_log.update(key=text, at=now)
    print("[relay]", text, flush=True)

_PATH_OPS = {
    "/api/v1/federation/export": "federation/export",
    "/api/v1/verify/receipt": "verify/receipt",
    "/api/v1/checkpoint": "checkpoint",
}


# ------------------------------------------------------------------ config
def _flag(name, default="0"):
    return os.environ.get(name, default).strip().lower() not in ("0", "false", "no", "off", "")


def normalize_relay_url(url):
    """Validate a relay WebSocket URL; empty string disables the relay connection."""
    url = str(url if url is not None else "").strip().rstrip("/")
    if not url:
        return ""
    if len(url) > 200:
        raise ValueError("Relay-URL zu lang (max. 200 Zeichen)")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
        raise ValueError("Relay-URL muss ws://host[:port] oder wss://host[:port] sein")
    return url


def relay_url():
    """Effective relay URL: admin-configured meta wins over the env default."""
    meta = db.get_meta("relay_url")
    if meta is not None:
        return meta.strip()
    return os.environ.get("MATHQUEST_RELAY_URL", "").strip()


def url_source():
    return "config" if db.get_meta("relay_url") is not None else "env"


def enabled():
    return bool(relay_url()) and _flag("MATHQUEST_RELAY_ENABLED", "1")


def discoverable():
    meta = db.get_meta("relay_discoverable")
    if meta is not None:
        return meta == "1"
    return _flag("MATHQUEST_RELAY_DISCOVERABLE", "0")


def set_discoverable(value):
    value = bool(value)
    db.set_meta("relay_discoverable", "1" if value else "0")
    c = _state.get("client")
    loop = _state.get("loop")
    if c is not None and loop is not None and c.connected:
        try:
            asyncio.run_coroutine_threadsafe(c.call({"type": "set_discoverable", "discoverable": value}, "ok"), loop).result(6)
        except Exception as exc:  # noqa: BLE001 - stored locally, applied on next register
            _state["error"] = str(exc)[:200]
    return value


# ------------------------------------------------------------------ private access (secret)
def require_secret():
    return db.get_meta("relay_require_secret") == "1"


def get_secret():
    return db.get_meta("relay_secret") or ""


def ensure_secret():
    secret = get_secret()
    if not secret:
        secret = secrets.token_urlsafe(16)
        db.set_meta("relay_secret", secret)
    return secret


def invite_url():
    sid = db.get_meta("node_id") or ""
    if require_secret() and get_secret():
        return f"relay://{sid}?secret={get_secret()}"
    return f"relay://{sid}"


def set_require_secret(value):
    value = bool(value)
    db.set_meta("relay_require_secret", "1" if value else "0")
    if value:
        ensure_secret()
    return value


def rotate_secret():
    db.set_meta("relay_secret", secrets.token_urlsafe(16))
    db.set_meta("relay_require_secret", "1")
    return get_secret()


def clear_secret():
    db.set_meta("relay_secret", "")
    db.set_meta("relay_require_secret", "0")


def _incoming_allowed(payload):
    """Private-with-secret servers only accept tasks that carry the shared secret."""
    if not require_secret():
        return True
    expected = get_secret()
    provided = payload.get("auth")
    return bool(expected) and isinstance(provided, str) and hmac.compare_digest(provided, expected)


# ------------------------------------------------------------------ inbound dispatch
def _dispatch(payload):
    """Run one relay task locally; returns the JSON-serialisable reply."""
    from . import engine, ledger

    if not isinstance(payload, dict):
        return {"error": "payload must be an object"}
    op = payload.get("op")
    if op != "ping" and not _incoming_allowed(payload):
        return {"error": "auth required", "auth_required": True}
    body = payload.get("body")
    body = body if isinstance(body, dict) else {}
    try:
        if op == "federation/export":
            return engine.federation_export()
        if op == "verify/receipt":
            return ledger.accept_receipt(body)
        if op == "checkpoint":
            return ledger.accept_checkpoint(body)
        if op == "ping":
            return {"pong": payload.get("nonce")}
    except Exception as exc:  # noqa: BLE001 - a remote request must never kill the relay thread
        log_event(f"task error op={op or '?'}: {str(exc)[:160]}")
        return {"error": str(exc)[:200]}
    return {"error": "unknown op"}


# ------------------------------------------------------------------ client
class _Client:
    def __init__(self, url):
        self.url = url
        self.ws = None
        self.connected = False
        self.registered = None
        self.last_error = None
        self._stop = False
        self._pending = {}
        self._replies = asyncio.Queue()

    def request_stop(self):
        """Ask the run loop to close the socket and exit (used when switching relays)."""
        if not self._stop:
            log_event("stopping relay connection")
        self._stop = True
        ws = self.ws
        if ws is not None:
            try:
                asyncio.get_running_loop().create_task(ws.close())
            except RuntimeError:
                pass

    async def _send(self, msg):
        if self.ws is None:
            raise ConnectionError("relay not connected")
        await self.ws.send(json.dumps(msg))

    async def run(self):
        import websockets

        backoff = 0.5
        while not self._stop:
            try:
                async with websockets.connect(self.url, open_timeout=5, max_size=8 * 1024 * 1024) as ws:
                    self.ws = ws
                    await ws.send(json.dumps({
                        "type": "register",
                        "server_id": db.get_meta("node_id"),
                        "name": db.get_meta("node_name") or "eulerquest",
                        "caps": ["validator"],
                        "discoverable": discoverable(),
                    }))
                    first = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                    if first.get("type") != "registered":
                        raise RuntimeError(f"registration failed: {first}")
                    self.registered = first
                    self.connected = True
                    self.last_error = None
                    _state["error"] = None
                    backoff = 0.5
                    log_event(f"connected to {urllib.parse.urlparse(self.url).hostname or 'relay'}"
                              f" (relay_id={first.get('relay_id') or '?'})")
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        await self._on_message(msg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reconnect forever
                self.last_error = str(exc)[:200]
                _state["error"] = self.last_error
                log_event(f"connection error: {self.last_error}")
            finally:
                was_connected = self.connected
                self.connected = False
                self.ws = None
                if was_connected and not self._stop:
                    log_event("disconnected from relay")
                for fut in list(self._pending.values()):
                    if not fut.done():
                        fut.set_exception(ConnectionError("relay connection lost"))
                self._pending.clear()
            if self._stop:
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 10.0)

    async def _on_message(self, msg):
        t = msg.get("type")
        if t == "task":
            asyncio.create_task(self._handle_task(msg))
        elif t == "task_result":
            fut = self._pending.pop(msg.get("id"), None)
            if fut is not None and not fut.done():
                fut.set_result(msg)
        else:
            self._replies.put_nowait(msg)

    async def _handle_task(self, msg):
        payload = msg.get("payload")
        op = payload.get("op") if isinstance(payload, dict) else None
        try:
            res = await asyncio.to_thread(_dispatch, payload)
        except Exception as exc:  # noqa: BLE001
            log_event(f"task failed op={op or '?'}: {str(exc)[:160]}")
            res = {"error": str(exc)[:200]}
        try:
            await self._send({"type": "task_result", "id": msg.get("id"), "to": msg.get("from"), "payload": res})
        except Exception as exc:  # noqa: BLE001 - connection gone; caller times out
            log_event(f"task reply failed op={op or '?'}: {str(exc)[:160]}")

    async def call(self, payload, expect_type, timeout=5.0):
        await self._send(payload)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError(f"relay: no {expect_type} reply")
            msg = await asyncio.wait_for(self._replies.get(), timeout=remaining)
            if msg.get("type") == expect_type:
                return msg
            if msg.get("type") == "error":
                raise RuntimeError(msg.get("error") or "relay error")

    async def task(self, target, payload, timeout=5.0):
        mid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        try:
            await self._send({"type": "task", "id": mid, "to": target, "payload": payload})
            msg = await asyncio.wait_for(fut, timeout=timeout)
            return msg.get("payload")
        finally:
            self._pending.pop(mid, None)


# ------------------------------------------------------------------ lifecycle
def _stop_client():
    c = _state.get("client")
    loop = _state.get("loop")
    if c is not None and loop is not None:
        try:
            loop.call_soon_threadsafe(c.request_stop)
        except Exception:
            pass
        t = _state.get("thread")
        if t is not None:
            t.join(timeout=3)
    _state.update(thread=None, loop=None, client=None)


def start():
    """Start (or keep) the background relay connection if configured. Idempotent."""
    if not enabled():
        return False
    with _state_lock:
        if _state["thread"] is not None and _state["thread"].is_alive():
            return True
        try:
            import websockets  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            _state["error"] = f"websockets not installed: {exc}"[:200]
            log_event("relay unavailable: websockets not installed")
            return False
        loop = asyncio.new_event_loop()
        client = _Client(relay_url())
        _state.update(loop=loop, client=client, error=None)

        def runner():
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(client.run())
            except Exception as exc:  # noqa: BLE001
                _state["error"] = str(exc)[:200]
                log_event(f"relay loop stopped: {_state['error']}")

        t = threading.Thread(target=runner, name="mq-relay", daemon=True)
        _state["thread"] = t
        t.start()
        return True


def set_url(url):
    """Persist the main relay URL (admin UI) and reconnect to it; empty disables."""
    clean = normalize_relay_url(url)
    db.set_meta("relay_url", clean)
    with _state_lock:
        _stop_client()
    if enabled():
        start()
    return status()


def stop_for_tests():
    with _state_lock:
        _stop_client()
        _state.update(error=None)


# ------------------------------------------------------------------ outbound
def _client_or_raise():
    c = _state.get("client")
    loop = _state.get("loop")
    if c is None or loop is None or not c.connected:
        raise ConnectionError("relay not connected")
    return c, loop


def request(target, payload, timeout=5.0):
    """Send one task to another server via the relay and return its reply payload."""
    c, loop = _client_or_raise()
    fut = asyncio.run_coroutine_threadsafe(c.task(str(target), payload, timeout=timeout), loop)
    return fut.result(timeout + 2)


_RELAY_PEER_RE = re.compile(r"^relay://([A-Za-z0-9_-]{4,64})(?:\?secret=([A-Za-z0-9_-]{4,128}))?$")


def split_relay_url(peer_url):
    """relay://<server_id>[?secret=<token>] -> (server_id, secret)."""
    url = str(peer_url or "").strip()
    m = _RELAY_PEER_RE.match(url)
    if not m:
        raise ValueError("relay url must be relay://<server_id>[?secret=<token>]")
    return m.group(1), m.group(2) or ""


def server_id_from_url(url):
    return split_relay_url(url)[0]


def mask_url(value):
    """Hide an invite secret in URLs shown outside the admin config (ledger, validators)."""
    text = str(value or "")
    if "secret=" not in text:
        return text
    return re.sub(r"(secret=)[^&]+", r"\1***", text)


def peer_request(peer_url, path, payload=None, timeout=5.0):
    """Transport switch for peer URLs: relay://<server_id>[?secret=…] or plain HTTP."""
    sid, secret = split_relay_url(peer_url)
    op = _PATH_OPS.get(path)
    if not op:
        raise ValueError(f"unsupported relay path: {path}")
    body = payload if isinstance(payload, dict) else {}
    task = {"op": op, "body": body}
    if secret:
        task["auth"] = secret
    res = request(sid, task, timeout=max(timeout, 5.0))
    if isinstance(res, dict) and res.get("error") and not path.startswith("/api/v1/verify/"):
        raise RuntimeError(str(res.get("error"))[:200])
    return res


# ------------------------------------------------------------------ control API (sync)
def status(include_info=True, include_secret=False):
    c = _state.get("client")
    out = {
        "enabled": enabled(),
        "url": relay_url(),
        "url_source": url_source(),
        "env_url": os.environ.get("MATHQUEST_RELAY_URL", "").strip(),
        "server_id": db.get_meta("node_id"),
        "discoverable": discoverable(),
        "require_secret": require_secret(),
        "connected": bool(c and c.connected),
    }
    if include_secret:
        out["secret"] = get_secret()
        out["invite_url"] = invite_url()
    if c is not None and c.connected and c.registered:
        out["relay_id"] = c.registered.get("relay_id")
        out["max_hops"] = c.registered.get("max_hops")
        out["relays"] = c.registered.get("relays", [])
        if include_info:
            try:
                info = relay_info()
                out["relay_id"] = info.get("relay_id", out.get("relay_id"))
                out["relays"] = info.get("known_relays", out.get("relays", []))
                out["cluster_size"] = info.get("cluster_size")
                out["max_hops"] = info.get("max_hops", out.get("max_hops"))
                out["relay_urls"] = info.get("relay_urls", {})
                out["servers_here"] = info.get("servers_here", [])
            except Exception as exc:  # noqa: BLE001 - status must not fail on a slow relay
                out["info_error"] = str(exc)[:120]
    if _state.get("error"):
        out["error"] = _state["error"]
    return out


def directory(query=""):
    c, loop = _client_or_raise()
    fut = asyncio.run_coroutine_threadsafe(
        c.call({"type": "directory", "query": str(query or "")[:80]}, "directory"), loop
    )
    data = fut.result(8)
    entries = []
    me = db.get_meta("node_id")
    for e in data.get("entries", []):
        if not isinstance(e, dict) or e.get("server_id") == me:
            continue
        entries.append({
            "server_id": e.get("server_id"), "name": e.get("name"),
            "caps": e.get("caps") if isinstance(e.get("caps"), list) else [],
            "relay": e.get("relay"),
        })
    return entries


def relay_info():
    c, loop = _client_or_raise()
    fut = asyncio.run_coroutine_threadsafe(c.call({"type": "relay_info"}, "relay_info"), loop)
    return fut.result(8)
