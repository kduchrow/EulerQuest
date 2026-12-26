"""Mistake notebook with spaced repetition (Leitner boxes).

A wrong task is recorded once per (user_id, prompt, answer). Correct repeats
move it through the boxes 2 -> 7 -> 30 days; after the third correct answer the
mistake is cleared. A wrong repeat resets it to box 0.
"""
import json

from . import db, generators

DAY = 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS mistakes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL,
    kind TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}',
    explanation TEXT NOT NULL DEFAULT '',
    level INTEGER NOT NULL DEFAULT 1,
    topic TEXT,
    why TEXT,
    hint_category TEXT,
    box INTEGER NOT NULL DEFAULT 0,
    first_wrong_at INTEGER NOT NULL,
    due_at INTEGER NOT NULL,
    last_attempt_at INTEGER,
    cleared INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, prompt, answer)
);
CREATE INDEX IF NOT EXISTS idx_mistakes_due ON mistakes(user_id, cleared, due_at);
"""

# days until the next review for box 0, 1, 2; reaching box 3 clears the entry
INTERVALS = (2, 7, 30)


def ensure_schema():
    conn = db.connect()
    conn.executescript(SCHEMA)
    # issue #69: additive column for old databases (PRAGMA-guarded ALTER)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(mistakes)").fetchall()}
    if "hint_category" not in cols:
        conn.execute("ALTER TABLE mistakes ADD COLUMN hint_category TEXT")
    conn.commit()


def _meta_text(meta):
    """Accept a dict or a JSON string and return canonical JSON text."""
    if isinstance(meta, str):
        try:
            json.loads(meta)
        except ValueError:
            return "{}"
        return meta
    if meta is None:
        return "{}"
    try:
        return json.dumps(meta)
    except (TypeError, ValueError):
        return "{}"


def _meta_dict(meta):
    if isinstance(meta, dict):
        return meta
    try:
        loaded = json.loads(meta or "{}")
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def record(user_id, task, level=1, topic=None, why=None, now=None, hint_category=None):
    """Remember a wrong task. Upsert by (user_id, prompt, answer) -> row id."""
    now_ts = db.now() if now is None else int(now)
    prompt = task["prompt"]
    answer = str(task["answer"])
    kind = task.get("kind") or "int"
    meta = _meta_text(task.get("meta"))
    explanation = task.get("explanation") or ""
    due_at = now_ts + INTERVALS[0] * DAY
    db.execute(
        "INSERT INTO mistakes(user_id, prompt, answer, kind, meta, explanation, level, topic, why, "
        "hint_category, box, first_wrong_at, due_at, last_attempt_at, cleared) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,0,?,?,NULL,0) "
        "ON CONFLICT(user_id, prompt, answer) DO UPDATE SET "
        "kind=excluded.kind, meta=excluded.meta, explanation=excluded.explanation, "
        "level=excluded.level, topic=excluded.topic, why=excluded.why, "
        "hint_category=excluded.hint_category, "
        "box=0, due_at=excluded.due_at, last_attempt_at=NULL, cleared=0",
        (user_id, prompt, answer, kind, meta, explanation, int(level or 1), topic, why,
         hint_category, now_ts, due_at),
    )
    row = db.one(
        "SELECT id FROM mistakes WHERE user_id=? AND prompt=? AND answer=?",
        (user_id, prompt, answer),
    )
    return int(row["id"])


def due(user_id, limit=10, now=None):
    """Entries that are due for review, oldest due first, meta decoded."""
    now_ts = db.now() if now is None else int(now)
    rows = db.query(
        "SELECT * FROM mistakes WHERE user_id=? AND cleared=0 AND due_at<=? "
        "ORDER BY due_at, id LIMIT ?",
        (user_id, now_ts, int(limit)),
    )
    for row in rows:
        row["meta"] = _meta_dict(row.get("meta"))
    return rows


def due_count(user_id, now=None):
    now_ts = db.now() if now is None else int(now)
    row = db.one(
        "SELECT COUNT(*) AS c FROM mistakes WHERE user_id=? AND cleared=0 AND due_at<=?",
        (user_id, now_ts),
    )
    return int(row["c"])


def answer(user_id, mistake_id, given, now=None):
    """Review an entry: advance or reset its box, always stamp last_attempt_at."""
    now_ts = db.now() if now is None else int(now)
    row = db.one("SELECT * FROM mistakes WHERE id=? AND user_id=?", (int(mistake_id), user_id))
    if not row:
        raise ValueError("Fehler-Eintrag nicht gefunden")
    task = {
        "prompt": row["prompt"],
        "answer": row["answer"],
        "kind": row["kind"],
        "meta": _meta_dict(row.get("meta")),
        "explanation": row["explanation"] or "",
    }
    ok, _normalized = generators.check_answer(task, given)
    if ok:
        box = int(row["box"]) + 1
        if box >= len(INTERVALS):
            cleared = 1
            due_at = None
        else:
            cleared = 0
            due_at = now_ts + INTERVALS[box] * DAY
    else:
        box = 0
        cleared = 0
        due_at = now_ts + INTERVALS[0] * DAY
    # cleared entries keep a filled due_at (column is NOT NULL); cleared=1 filters them out
    stored_due = now_ts if due_at is None else due_at
    db.execute(
        "UPDATE mistakes SET box=?, due_at=?, cleared=?, last_attempt_at=? WHERE id=? AND user_id=?",
        (box, stored_due, cleared, now_ts, int(mistake_id), user_id),
    )
    return {
        "correct": bool(ok),
        "expected": row["answer"],
        "explanation": row["explanation"] or "",
        "box": box,
        "due_at": due_at,
        "cleared": bool(cleared),
    }
