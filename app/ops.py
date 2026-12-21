"""Operational helpers: audit trail + SQLite backups (stdlib only).

- ``audit``: append-only log of maintenance actions (who did what, when).
- ``create_backup``: consistent snapshot via the sqlite3 online backup API, safe
  while the live DB is in WAL mode. Files land in ``MATHQUEST_BACKUP_DIR``
  (default: ``<db dir>/backups``) and are pruned to ``MATHQUEST_BACKUP_KEEP``
  (default 14). ``start_auto_backup`` writes one snapshot per day.
"""
import datetime
import os
import sqlite3
import threading
import time
from zoneinfo import ZoneInfo

from . import db

_backup_lock = threading.Lock()
_auto_started = False


# ---------------------------------------------------------------- audit


def audit(actor, action, detail=""):
    if isinstance(actor, dict):
        who = actor.get("username") or ""
    else:
        who = actor or ""
    try:
        db.execute(
            "INSERT INTO audit(at, actor, action, detail) VALUES(?,?,?,?)",
            (db.now(), str(who)[:60], str(action)[:80], str(detail)[:500]),
        )
    except Exception as exc:  # noqa: BLE001 - auditing must never break an action
        print("[audit] error:", exc)


def audit_list(limit=100):
    return db.query("SELECT at, actor, action, detail FROM audit ORDER BY id DESC LIMIT ?", (int(limit),))


# ---------------------------------------------------------------- backups


def backup_dir():
    path = os.environ.get("MATHQUEST_BACKUP_DIR") or os.path.join(os.path.dirname(db.DB_PATH), "backups")
    os.makedirs(path, exist_ok=True)
    return path


def _name(tag=""):
    if tag:
        return f"mathquest-{tag}.db"
    return "mathquest-" + time.strftime("%Y%m%d-%H%M%S", time.localtime()) + ".db"


def _keep_count():
    try:
        return max(1, int(os.environ.get("MATHQUEST_BACKUP_KEEP", "14")))
    except ValueError:
        return 14


def _prune():
    path = backup_dir()
    keep = _keep_count()
    files = sorted((f for f in os.listdir(path) if f.startswith("mathquest-") and f.endswith(".db")), reverse=True)
    for stale in files[keep:]:
        try:
            os.remove(os.path.join(path, stale))
        except OSError:
            pass


def create_backup(tag=""):
    """Consistent snapshot of the live database (safe with WAL)."""
    path = backup_dir()
    name = _name(tag)
    target = os.path.join(path, name)
    with _backup_lock:
        if os.path.exists(target):
            os.remove(target)
        src = db.connect()
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    _prune()
    return {"name": name, "size": os.path.getsize(target), "created_at": int(os.path.getmtime(target))}


def list_backups():
    path = backup_dir()
    out = []
    for name in sorted(os.listdir(path), reverse=True):
        if name.startswith("mathquest-") and name.endswith(".db"):
            full = os.path.join(path, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            out.append({"name": name, "size": st.st_size, "created_at": int(st.st_mtime)})
    return out


def backup_path(name):
    if "/" in name or "\\" in name or ".." in name or not name.startswith("mathquest-") or not name.endswith(".db"):
        raise ValueError("ungültiger Backup-Name")
    full = os.path.join(backup_dir(), name)
    if not os.path.isfile(full):
        raise ValueError("Backup nicht gefunden")
    return full


def _auto_loop(interval=1800):
    key = "auto_backup_day"
    tz = ZoneInfo(os.environ.get("MATHQUEST_TZ", "Europe/Berlin"))
    while True:
        try:
            day = datetime.datetime.now(tz).strftime("%Y-%m-%d")
            if db.get_meta(key) != day:
                info = create_backup()
                db.set_meta(key, day)
                print(f"[backup] auto snapshot {info['name']} ({info['size']} bytes)")
        except Exception as exc:  # noqa: BLE001
            print("[backup] auto error:", exc)
        time.sleep(interval)


def start_auto_backup():
    """Daily automatic snapshot (disable with MATHQUEST_BACKUP_AUTO=0)."""
    global _auto_started
    if _auto_started or os.environ.get("MATHQUEST_BACKUP_AUTO", "1") == "0":
        return
    _auto_started = True
    threading.Thread(target=_auto_loop, daemon=True).start()
