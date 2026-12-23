"""Blitz mode: 60-second arithmetic sprint (issue #14).

A round fixes a pool of POOL_SIZE easy arithmetic tasks at start time, then
walks the cursor task by task until the pool is exhausted or the deadline
passes. The best score per user is kept in users.blitz_best.
"""
import json
import secrets
import uuid

from . import db, generators

SECONDS = 60
POOL_SIZE = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS blitz_rounds (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    level INTEGER NOT NULL,
    started_at INTEGER NOT NULL,
    deadline INTEGER NOT NULL,
    ended_at INTEGER,
    score INTEGER NOT NULL DEFAULT 0,
    pool TEXT NOT NULL,
    cursor_pos INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
"""


def ensure_schema():
    conn = db.connect()
    conn.executescript(SCHEMA)
    conn.commit()


# ---------------------------------------------------------------- helpers


def _ts(now):
    return int(now) if now is not None else db.now()


def _build_pool(level):
    """POOL_SIZE warmup tasks from one random base seed (deterministic per round)."""
    base_seed = secrets.randbelow(2 ** 31 - 1) + 1
    tasks = []
    offset = 0
    while len(tasks) < POOL_SIZE:
        tasks.extend(generators.generate_lesson("warmup", level, base_seed + offset))
        offset += 1
    return tasks[:POOL_SIZE]


def _public_task(task):
    return {"prompt": task["prompt"], "kind": task["kind"]}


def _finalize(round_id, user_id, score, cursor_pos, ended_at):
    """Close a round and persist the user's best score. Idempotent."""
    row = db.one("SELECT ended_at FROM blitz_rounds WHERE id=?", (round_id,))
    if row is None:
        return ended_at
    final_at = row["ended_at"] if row["ended_at"] is not None else ended_at
    db.execute(
        "UPDATE blitz_rounds SET ended_at=?, score=?, cursor_pos=? WHERE id=?",
        (final_at, score, cursor_pos, round_id),
    )
    db.execute(
        "UPDATE users SET blitz_best=MAX(COALESCE(blitz_best, 0), ?) WHERE id=?",
        (score, user_id),
    )
    return final_at


# ---------------------------------------------------------------- API


def start(user_id, level=1, now=None):
    """Open a new blitz round. Never returns the expected answer."""
    ensure_schema()
    ts = _ts(now)
    level = int(level)
    pool = _build_pool(level)
    round_id = "b_" + uuid.uuid4().hex[:16]
    deadline = ts + SECONDS
    db.execute(
        "INSERT INTO blitz_rounds(id, user_id, level, started_at, deadline, ended_at, score, "
        "pool, cursor_pos, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (round_id, user_id, level, ts, deadline, None, 0, json.dumps(pool), 0, ts),
    )
    return {
        "id": round_id,
        "deadline": deadline,
        "seconds": SECONDS,
        "score": 0,
        "task": _public_task(pool[0]),
    }


def answer(user_id, round_id, given, now=None):
    """Score one answer, advancing the pool cursor; finalize on timeout/exhaustion."""
    ensure_schema()
    row = db.one("SELECT * FROM blitz_rounds WHERE id=? AND user_id=?", (round_id, user_id))
    if row is None:
        raise ValueError("Blitz-Runde nicht gefunden")

    ts = _ts(now)
    deadline = int(row["deadline"])
    score = int(row["score"] or 0)
    cursor = int(row["cursor_pos"] or 0)
    remaining = max(0, deadline - ts)

    # already over, or the clock has run out: close without scoring this answer
    if row["ended_at"] is not None or ts >= deadline:
        _finalize(round_id, user_id, score, cursor, ts)
        return {
            "correct": False,
            "expected": None,
            "score": score,
            "ended": True,
            "remaining_seconds": remaining,
        }

    pool = json.loads(row["pool"])
    if cursor >= len(pool):
        _finalize(round_id, user_id, score, cursor, ts)
        return {
            "correct": False,
            "expected": None,
            "score": score,
            "ended": True,
            "remaining_seconds": remaining,
        }

    task = pool[cursor]
    correct, _normalized = generators.check_answer(task, given)
    expected = None if correct else task["answer"]
    cursor += 1
    if correct:
        score += 1

    ended = cursor >= len(pool) or ts >= deadline
    if ended:
        _finalize(round_id, user_id, score, cursor, ts)
    else:
        db.execute(
            "UPDATE blitz_rounds SET score=?, cursor_pos=? WHERE id=?",
            (score, cursor, round_id),
        )

    return {
        "correct": bool(correct),
        "expected": expected,
        "score": score,
        "ended": bool(ended),
        "remaining_seconds": remaining,
    }


def active(user_id, now=None):
    """Most recent still-open, not-yet-expired round of the user, or None."""
    ensure_schema()
    ts = _ts(now)
    row = db.one(
        "SELECT * FROM blitz_rounds WHERE user_id=? AND ended_at IS NULL AND deadline>? "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (user_id, ts),
    )
    if row is None:
        return None
    pool = json.loads(row["pool"])
    cursor = int(row["cursor_pos"] or 0)
    task = _public_task(pool[cursor]) if cursor < len(pool) else None
    return {
        "id": row["id"],
        "level": int(row["level"]),
        "deadline": int(row["deadline"]),
        "seconds": SECONDS,
        "score": int(row["score"] or 0),
        "task": task,
    }


def best(user_id):
    """Best blitz score stored on the user row (0 when never played)."""
    row = db.one("SELECT blitz_best FROM users WHERE id=?", (user_id,))
    if not row:
        return 0
    return int(row["blitz_best"] or 0)


def leaderboard(limit=20):
    """Top blitz players: active (not deleted) users with a score, descending."""
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 20
    rows = db.query(
        "SELECT username AS name, blitz_best AS points FROM users "
        "WHERE deleted_at IS NULL AND blitz_best>0 "
        "ORDER BY blitz_best DESC, username ASC LIMIT ?",
        (limit,),
    )
    return [{"name": r["name"], "points": int(r["points"] or 0)} for r in rows]
