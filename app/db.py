"""SQLite layer for EulerQuest (stdlib only, per-thread connections)."""
import os
import sqlite3
import threading
import time
import uuid

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("MATHQUEST_DB", os.path.join(BASE_DIR, "data", "mathquest.db"))

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    pw_hash TEXT,
    pw_salt TEXT,
    matrix_user TEXT UNIQUE,
    matrix_room TEXT,
    points INTEGER NOT NULL DEFAULT 0,
    streak INTEGER NOT NULL DEFAULT 0,
    best_streak INTEGER NOT NULL DEFAULT 0,
    last_streak_day TEXT,
    level_warmup INTEGER NOT NULL DEFAULT 2,
    level_equation INTEGER NOT NULL DEFAULT 2,
    level_challenge INTEGER NOT NULL DEFAULT 2,
    next_warmup INTEGER NOT NULL DEFAULT 2,
    next_equation INTEGER NOT NULL DEFAULT 2,
    next_challenge INTEGER NOT NULL DEFAULT 2,
    notify_hour INTEGER NOT NULL DEFAULT 8,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, day)
);
CREATE TABLE IF NOT EXISTS lessons (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    level INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    points_awarded INTEGER NOT NULL DEFAULT 0,
    feedback TEXT,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lesson_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL,
    kind TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}',
    explanation TEXT NOT NULL DEFAULT '',
    user_answer TEXT,
    correct INTEGER,
    answered_at INTEGER,
    points INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS peers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    added_at INTEGER NOT NULL,
    last_seen INTEGER,
    last_error TEXT,
    node_id TEXT
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    label TEXT,
    prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL,
    last_used_at INTEGER,
    revoked_at INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    day TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT '',
    engine_version INTEGER NOT NULL,
    evidence TEXT NOT NULL,
    evidence_hash TEXT NOT NULL,
    xp INTEGER NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    confirmations INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    UNIQUE(user_id, day, engine_version, scope)
);
CREATE TABLE IF NOT EXISTS attestations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id TEXT NOT NULL,
    peer_url TEXT NOT NULL,
    verdict TEXT NOT NULL,
    detail TEXT,
    created_at INTEGER NOT NULL,
    UNIQUE(receipt_id, peer_url)
);
CREATE TABLE IF NOT EXISTS attested (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id TEXT NOT NULL,
    node_url TEXT NOT NULL,
    username TEXT NOT NULL,
    day TEXT NOT NULL,
    xp INTEGER NOT NULL,
    hash TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL UNIQUE,
    seq INTEGER NOT NULL,
    tip_hash TEXT NOT NULL,
    receipt_count INTEGER NOT NULL,
    total_xp INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    published_at INTEGER
);
CREATE TABLE IF NOT EXISTS notarised (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issuer_url TEXT NOT NULL,
    issuer_node_id TEXT,
    day TEXT NOT NULL,
    seq INTEGER NOT NULL,
    tip_hash TEXT NOT NULL,
    receipt_count INTEGER NOT NULL,
    total_xp INTEGER NOT NULL,
    received_at INTEGER NOT NULL,
    UNIQUE(issuer_url, day, tip_hash)
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at INTEGER NOT NULL,
    actor TEXT,
    action TEXT NOT NULL,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS precommits (
    lesson_id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    hash TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS certificates (
    user_id INTEGER NOT NULL,
    arc_id TEXT NOT NULL,
    week TEXT NOT NULL,
    day TEXT NOT NULL,
    earned_at INTEGER NOT NULL,
    UNIQUE(user_id, arc_id, week)
);
CREATE INDEX IF NOT EXISTS idx_lessons_user_day ON lessons(user_id, day);
CREATE INDEX IF NOT EXISTS idx_receipts_user_day ON receipts(user_id, day);
CREATE INDEX IF NOT EXISTS idx_tasks_lesson ON tasks(lesson_id, seq);
"""


def connect():
    conn = getattr(_local, "conn", None)
    if conn is None:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
    return conn


def init_db():
    conn = connect()
    conn.executescript(SCHEMA)
    _migrate(conn)
    conn.commit()
    _ensure_module_schemas()
    # node identity (env wins over stale meta; node_id is generated once)
    if not get_meta("node_id"):
        set_meta("node_id", uuid.uuid4().hex[:16])
    if os.environ.get("MATHQUEST_NODE_NAME"):
        set_meta("node_name", os.environ["MATHQUEST_NODE_NAME"])
    elif not get_meta("node_name"):
        set_meta("node_name", "lokal")
    if os.environ.get("MATHQUEST_NODE_URL"):
        set_meta("node_url", os.environ["MATHQUEST_NODE_URL"].strip().rstrip("/"))


def _migrate(conn):
    """Add columns that landed after the first schema version."""
    try:
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_attested_unique ON attested(receipt_id, node_url)")
    except Exception:  # noqa: BLE001 - legacy duplicates would block the index
        pass
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    if "served_at" not in cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN served_at INTEGER")
    if "elapsed_ms" not in cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN elapsed_ms INTEGER")
    ucols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "deleted_at" not in ucols:
        conn.execute("ALTER TABLE users ADD COLUMN deleted_at INTEGER")
    if "freeze_month" not in ucols:
        conn.execute("ALTER TABLE users ADD COLUMN freeze_month TEXT")
    acols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    if "attempts" not in acols:
        conn.execute("ALTER TABLE tasks ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
    # issue #8 (why/topic), #10 (skill map), #16 (formula card key)
    if "topic" not in acols:
        conn.execute("ALTER TABLE tasks ADD COLUMN topic TEXT")
    if "why" not in acols:
        conn.execute("ALTER TABLE tasks ADD COLUMN why TEXT")
    # issue #15 (evening reminder opt-out), #11 (Euler accessory), #14 (blitz best)
    if "notify_evening" not in ucols:
        conn.execute("ALTER TABLE users ADD COLUMN notify_evening INTEGER NOT NULL DEFAULT 1")
    if "euler_accessory" not in ucols:
        conn.execute("ALTER TABLE users ADD COLUMN euler_accessory TEXT")
    if "blitz_best" not in ucols:
        conn.execute("ALTER TABLE users ADD COLUMN blitz_best INTEGER NOT NULL DEFAULT 0")
    # verification retry bookkeeping (pending receipts, 30-min retry, 64-attempt cap)
    rcols = {r["name"] for r in conn.execute("PRAGMA table_info(receipts)").fetchall()}
    if "verify_attempts" not in rcols:
        conn.execute("ALTER TABLE receipts ADD COLUMN verify_attempts INTEGER NOT NULL DEFAULT 0")
    if "last_verify_at" not in rcols:
        conn.execute("ALTER TABLE receipts ADD COLUMN last_verify_at INTEGER")
    if "verify_error" not in rcols:
        conn.execute("ALTER TABLE receipts ADD COLUMN verify_error TEXT")
    # module-owned tables (mistakes, achievements, blitz, duels, formulas, ...)
    _ensure_module_schemas()
    # issue #8 backfill: existing tasks without why/topic get the default by kind
    try:
        conn.execute(
            "UPDATE tasks SET topic=COALESCE(topic, CASE kind WHEN 'quadratic' THEN 'quadratic' "
            "WHEN 'system' THEN 'systems' WHEN 'numeric' THEN 'sequences' WHEN 'int' THEN 'arithmetic' "
            "WHEN 'rational' THEN 'arithmetic' END) WHERE topic IS NULL"
        )
        conn.commit()
    except Exception:  # noqa: BLE001 - best effort on legacy DBs
        pass


MODULE_SCHEMA_MODULES = ("mistakes", "trophies", "formulas", "blitz", "duels", "arcs", "prefs", "growth", "oidc")


def _ensure_module_schemas():
    """Create tables owned by feature modules (each exposes SCHEMA + ensure_schema)."""
    import importlib

    for name in MODULE_SCHEMA_MODULES:
        try:
            mod = importlib.import_module("." + name, __name__.rsplit(".", 1)[0])
        except Exception:  # noqa: BLE001 - module not shipped in this deployment
            continue
        try:
            if hasattr(mod, "ensure_schema"):
                mod.ensure_schema()
        except Exception:  # noqa: BLE001 - a broken feature schema must not block startup
            pass


def get_meta(key, default=None):
    row = connect().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(key, value):
    conn = connect()
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    conn.commit()


def query(sql, args=()):
    return [dict(r) for r in connect().execute(sql, args).fetchall()]


def one(sql, args=()):
    row = connect().execute(sql, args).fetchone()
    return dict(row) if row else None


def execute(sql, args=()):
    conn = connect()
    cur = conn.execute(sql, args)
    conn.commit()
    return cur


def now():
    return int(time.time())
