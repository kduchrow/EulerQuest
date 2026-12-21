"""Matrix client (client-server API, stdlib only).

Optional module: only runs when MATHQUEST_MATRIX_TOKEN (or USER+PASSWORD) is
configured. It long-polls /sync, maps MXID -> local user, and routes text
through chat.handle_chat().
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import auth, chat, db, engine

LOG_PREFIX = "[matrix]"


def cfg():
    return {
        "url": os.environ.get("MATHQUEST_MATRIX_URL", "").rstrip("/"),
        "token": os.environ.get("MATHQUEST_MATRIX_TOKEN", ""),
        "user": os.environ.get("MATHQUEST_MATRIX_USER", ""),
        "password": os.environ.get("MATHQUEST_MATRIX_PASSWORD", ""),
    }


def enabled():
    c = cfg()
    return bool(c["url"] and (c["token"] or (c["user"] and c["password"])))


class MatrixClient:
    def __init__(self):
        self.c = cfg()
        self.token = self.c["token"]
        self.user_id = self.c["user"]
        self.since = db.get_meta("matrix_since")
        self._txn = 0

    # ------------------------------------------------------------ transport
    def _call(self, method, path, body=None, params=None):
        url = self.c["url"] + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = resp.read()
        return json.loads(raw.decode("utf-8") or "{}")

    def login_if_needed(self):
        if self.token:
            if not self.user_id:
                who = self._call("GET", "/_matrix/client/v3/account/whoami")
                self.user_id = who.get("user_id")
            return
        body = {
            "type": "m.login.password",
            "identifier": {"type": "m.id.user", "user": self.c["user"]},
            "password": self.c["password"],
        }
        res = self._call("POST", "/_matrix/client/v3/login", body)
        self.token = res["access_token"]
        self.user_id = res.get("user_id", self.c["user"])
        print(f"{LOG_PREFIX} logged in as {self.user_id}")

    def send(self, room_id, text):
        self._txn += 1
        txn = f"mq{uuid.uuid4().hex[:12]}{self._txn}"
        path = (
            "/_matrix/client/v3/rooms/"
            + urllib.parse.quote(room_id, safe="")
            + "/send/m.room.message/"
            + txn
        )
        return self._call("POST", path, {"msgtype": "m.text", "body": text})

    def sync(self, timeout_ms=30000):
        params = {"timeout": str(timeout_ms)}
        if self.since:
            params["since"] = self.since
        return self._call("GET", "/_matrix/client/v3/sync", params=params)

    # ------------------------------------------------------------ handling
    def _room_of(self, user_row):
        room = user_row.get("matrix_room")
        if room:
            return room
        room = db.get_meta(f"matrix_room:{user_row['matrix_user']}")
        if room:
            db.execute("UPDATE users SET matrix_room=? WHERE id=?", (room, user_row["id"]))
        return room

    def handle_event(self, room_id, event):
        if event.get("type") != "m.room.message":
            return
        if event.get("sender") == self.user_id:
            return
        content = event.get("content") or {}
        if content.get("msgtype") != "m.text":
            return
        body = (content.get("body") or "").strip()
        if not body:
            return
        sender = event.get("sender", "")
        user = auth.ensure_matrix_user(sender)
        if user.get("matrix_room") != room_id:
            db.execute("UPDATE users SET matrix_room=? WHERE id=?", (room_id, user["id"]))
        reply = chat.handle_chat(user, body)
        if reply:
            # Matrix messages are capped; keep it safe.
            self.send(room_id, reply[:30000])

    def loop(self):
        self.login_if_needed()
        print(f"{LOG_PREFIX} sync loop started as {self.user_id}")
        while True:
            try:
                data = self.sync()
                self.since = data.get("next_batch") or self.since
                if self.since:
                    db.set_meta("matrix_since", self.since)
                rooms = (data.get("rooms") or {}).get("join") or {}
                for room_id, room in rooms.items():
                    events = (room.get("timeline") or {}).get("events") or []
                    for ev in events:
                        try:
                            self.handle_event(room_id, ev)
                        except Exception as exc:  # noqa: BLE001
                            print(f"{LOG_PREFIX} handler error: {exc}")
            except urllib.error.HTTPError as exc:
                print(f"{LOG_PREFIX} HTTP {exc.code}: {exc.read()[:200]!r}")
                time.sleep(10)
            except Exception as exc:  # noqa: BLE001
                print(f"{LOG_PREFIX} sync error: {exc}")
                time.sleep(5)


def start_background():
    if not enabled():
        print(f"{LOG_PREFIX} disabled (kein Token/Passwort konfiguriert)")
        return None
    client = MatrixClient()
    t = threading.Thread(target=client.loop, name="matrix-sync", daemon=True)
    t.start()
    return client


def announce_to_user(user_row, text):
    """Send a DM to a user's known Matrix room. Returns True if sent."""
    if not enabled():
        return False
    room = user_row.get("matrix_room") or db.get_meta(f"matrix_room:{user_row.get('matrix_user')}")
    if not room:
        return False
    client = MatrixClient()
    client.login_if_needed()
    client.send(room, text)
    return True


# ------------------------------------------------------------ scheduler


def scheduler_loop(interval=120):
    """Generates the daily set and announces it once per user/day."""
    while True:
        try:
            now = engine.datetime.datetime.now(engine.TZ)
            hour = now.hour
            day = engine.today()
            for user in db.query("SELECT * FROM users"):
                hour_key = f"announced:{user['id']}:{day}"
                if db.get_meta(hour_key):
                    continue
                if hour < (user["notify_hour"] or 8):
                    continue
                if not user.get("matrix_user") and not user.get("matrix_room"):
                    continue
                state = engine.ensure_day(user["id"], day)
                if not state:
                    continue
                msg = chat.daily_message(engine.ensure_user_row(user["id"]))
                announce_to_user(user, msg)
                db.set_meta(hour_key, "1")
                print(f"{LOG_PREFIX} daily set announced to {user['username']}")
        except Exception as exc:  # noqa: BLE001
            print(f"[scheduler] error: {exc}")
        time.sleep(interval)


def start_scheduler():
    t = threading.Thread(target=scheduler_loop, name="daily-scheduler", daemon=True)
    t.start()
    return t
