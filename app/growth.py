"""Growth artifact ("Geometrium") — deterministic artifact grown from validated seeds (issue #50).

Each user has a *run*: created on the first counted day (or confirmed receipt) and archived
when the streak breaks. Seeds are minted for:
  - kind="day"     once per completed day (warmup + equation done; same rule as the streak)
  - kind="receipt" once per receipt that becomes ``confirmed`` by peers
  - kind="freeze"  a pale seed for the missed day when the monthly streak freeze bridges it

Seeds are derived deterministically: sha256("mq-growth|v1|<kind>|<ref>") and are unique per
(user_id, kind, ref_id) so late confirmations are idempotent. They are purely cosmetic —
XP, streak and leaderboard logic are untouched. The client renders the artifact from
``run_seed`` + the ordered list of seed kinds using the same deterministic algorithm
version. ``seen`` tracking lets the UI show Euler's "your Geometrium evolved" hint when
new seeds (e.g. peer confirmations) arrived since the user last looked.
"""
from __future__ import annotations

import datetime
import hashlib
import os
import secrets

from . import db, growth_forms

SCHEMA = """
CREATE TABLE IF NOT EXISTS growth_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    run_seed TEXT NOT NULL,
    started_day TEXT NOT NULL,
    ended_day TEXT,
    ended_reason TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    algo_version INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_growth_runs_user ON growth_runs(user_id, status);
CREATE TABLE IF NOT EXISTS growth_seeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    seed TEXT NOT NULL,
    day TEXT,
    created_at INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, kind, ref_id)
);
CREATE INDEX IF NOT EXISTS idx_growth_seeds_run ON growth_seeds(run_id, seq);
CREATE TABLE IF NOT EXISTS growth_form_claims (
    fingerprint TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    run_id INTEGER,
    coarse TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_growth_claims_user_coarse ON growth_form_claims(user_id, coarse);
CREATE INDEX IF NOT EXISTS idx_growth_claims_run ON growth_form_claims(run_id);
"""

ALGO_VERSION = growth_forms.ALGO_V3
KINDS = ("day", "receipt", "freeze")
CLAIM_ATTEMPTS = 64
_CLAIMS_MIGRATED_KEY = "growth_claims_migrated"


def ensure_schema():
    conn = db.connect()
    conn.executescript(SCHEMA)
    conn.commit()


def seed_for(kind, ref_id):
    raw = f"mq-growth|v{ALGO_VERSION}|{kind}|{ref_id}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _today():
    import datetime as _dt
    from zoneinfo import ZoneInfo

    return _dt.datetime.now(ZoneInfo(os.environ.get("MATHQUEST_TZ", "Europe/Berlin"))).strftime("%Y-%m-%d")


def _parse_day(day):
    try:
        return datetime.datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def active_run(user_id):
    return db.one(
        "SELECT * FROM growth_runs WHERE user_id=? AND status='active' ORDER BY id DESC LIMIT 1",
        (user_id,),
    )


def _claim_seed(user_id, algo):
    """Mint a run seed whose parameter set and per-user look class are still free."""
    for _ in range(CLAIM_ATTEMPTS):
        seed = secrets.token_hex(16)  # 128 bit seed -> 64-bit FNV-1a parameter space
        fp = growth_forms.fingerprint(seed, algo)
        coarse = growth_forms.coarse(seed, algo)
        try:
            db.execute(
                "INSERT INTO growth_form_claims(fingerprint, user_id, run_id, coarse, created_at) "
                "VALUES(?,?,NULL,?,?)",
                (fp, user_id, coarse, db.now()),
            )
            return seed, fp
        except Exception:  # noqa: BLE001 - duplicate fingerprint or per-user coarse class
            continue
    raise RuntimeError("could not mint a unique Geometrium form")


def ensure_claims():
    """Backfill the uniqueness claims for runs created before the claim table existed."""
    if db.get_meta(_CLAIMS_MIGRATED_KEY):
        return
    for run in db.query("SELECT * FROM growth_runs ORDER BY id ASC"):
        if db.one("SELECT fingerprint FROM growth_form_claims WHERE run_id=?", (run["id"],)):
            continue
        algo = int(run.get("algo_version") or 1)
        seed = run["run_seed"]
        for _ in range(CLAIM_ATTEMPTS):
            fp = growth_forms.fingerprint(seed, algo)
            coarse = growth_forms.coarse(seed, algo)
            try:
                db.execute(
                    "INSERT INTO growth_form_claims(fingerprint, user_id, run_id, coarse, created_at) "
                    "VALUES(?,?,?,?,?)",
                    (fp, run["user_id"], run["id"], coarse, db.now()),
                )
                break
            except Exception:  # noqa: BLE001 - claim taken: re-mint this run's look
                seed = secrets.token_hex(16)
                db.execute("UPDATE growth_runs SET run_seed=? WHERE id=?", (seed, run["id"]))
    db.set_meta(_CLAIMS_MIGRATED_KEY, "1")


def _new_run(user_id, day):
    ensure_claims()
    now = db.now()
    seed, fp = _claim_seed(user_id, ALGO_VERSION)
    cur = db.execute(
        "INSERT INTO growth_runs(user_id, run_seed, started_day, status, algo_version, created_at, updated_at) "
        "VALUES(?,?,?,'active',?,?,?)",
        (user_id, seed, str(day)[:10], ALGO_VERSION, now, now),
    )
    run = db.one("SELECT * FROM growth_runs WHERE id=?", (cur.lastrowid,))
    db.execute("UPDATE growth_form_claims SET run_id=? WHERE fingerprint=?", (run["id"], fp))
    return run


def add_seed(user_id, kind, ref_id, day=None):
    """Mint a seed idempotently. Returns the seed row or None if it already existed."""
    if kind not in KINDS:
        raise ValueError("unknown growth seed kind")
    ref_id = str(ref_id)
    existing = db.one(
        "SELECT * FROM growth_seeds WHERE user_id=? AND kind=? AND ref_id=?", (user_id, kind, ref_id)
    )
    if existing:
        return existing
    day = str(day)[:10] if day else (db.one("SELECT day FROM days WHERE user_id=? ORDER BY day DESC LIMIT 1", (user_id,)) or {}).get("day") or _today()
    run = active_run(user_id) or _new_run(user_id, day)
    seq = int((db.one("SELECT COALESCE(MAX(seq),0) AS m FROM growth_seeds WHERE run_id=?", (run["id"],)) or {}).get("m") or 0) + 1
    try:
        db.execute(
            "INSERT OR IGNORE INTO growth_seeds(run_id, user_id, kind, ref_id, seed, day, created_at, seq) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (run["id"], user_id, kind, ref_id, seed_for(kind, ref_id), day, db.now(), seq),
        )
        db.execute("UPDATE growth_runs SET updated_at=? WHERE id=?", (db.now(), run["id"]))
    except Exception:  # noqa: BLE001 - duplicate/constraint must never break grading
        pass
    return db.one("SELECT * FROM growth_seeds WHERE user_id=? AND kind=? AND ref_id=?", (user_id, kind, ref_id))


def on_day_completed(user_id, day, freeze_used=False):
    """Hook from the streak logic: day seed (+ freeze splitter for the bridged day)."""
    if freeze_used:
        try:
            missed = (_parse_day(day) - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        except Exception:  # noqa: BLE001
            missed = None
        if missed:
            add_seed(user_id, "freeze", f"{user_id}:{missed}", day=missed)
    add_seed(user_id, "day", f"{user_id}:{day}", day=day)


def on_streak_broken(user_id, last_day):
    """Archive the current run when the streak resets (called with the last counted day)."""
    run = active_run(user_id)
    if not run:
        return None
    ended = str(last_day)[:10] if last_day else (run.get("started_day") or "")
    db.execute(
        "UPDATE growth_runs SET status='archived', ended_day=?, ended_reason='streak_broken', updated_at=? WHERE id=?",
        (ended, db.now(), run["id"]),
    )
    return db.one("SELECT * FROM growth_runs WHERE id=?", (run["id"],))


def on_receipt_confirmed(user_id, receipt_id, day=None):
    """Hook from the ledger: a validated XP receipt mints a seed in the current run."""
    run = active_run(user_id)
    if run is None and day:
        return add_seed(user_id, "receipt", receipt_id, day=day)
    if run is not None and day and str(day)[:10] < str(run.get("started_day") or ""):
        return None  # late confirmation from an older (archived) run: ignore
    return add_seed(user_id, "receipt", receipt_id, day=day)


def _seeds_for_run(run_id):
    return db.query(
        "SELECT kind, day, created_at, seq FROM growth_seeds WHERE run_id=? ORDER BY seq ASC, id ASC", (run_id,)
    )


def _days_for_run(run_id):
    row = db.one("SELECT COUNT(*) AS c FROM growth_seeds WHERE run_id=? AND kind='day'", (run_id,))
    return int((row or {}).get("c") or 0)


def _seen_marker_key(user_id):
    return f"growth_seen:{user_id}"


def _seen_count(user_id, run):
    raw = db.get_meta(_seen_marker_key(user_id)) or ""
    try:
        rid, count = raw.split(":", 1)
        if run and int(rid) == int(run["id"]):
            return int(count)
    except (ValueError, AttributeError):
        pass
    return 0


def mark_seen(user_id):
    run = active_run(user_id)
    if not run:
        return 0
    count = int((db.one("SELECT COUNT(*) AS c FROM growth_seeds WHERE run_id=?", (run["id"],)) or {}).get("c") or 0)
    db.set_meta(_seen_marker_key(user_id), f"{run['id']}:{count}")
    return count


def _run_public(run, with_seeds=False):
    if not run:
        return None
    seeds = _seeds_for_run(run["id"]) if with_seeds else []
    out = {
        "id": run["id"],
        "run_seed": run["run_seed"],
        "started_day": run.get("started_day"),
        "ended_day": run.get("ended_day"),
        "ended_reason": run.get("ended_reason"),
        "status": run.get("status"),
        "algo_version": run.get("algo_version", ALGO_VERSION),
        "days": _days_for_run(run["id"]),
        "seed_count": int((db.one("SELECT COUNT(*) AS c FROM growth_seeds WHERE run_id=?", (run["id"],)) or {}).get("c") or 0),
    }
    if with_seeds:
        out["kinds"] = [s["kind"] for s in seeds]
        out["days_list"] = [s["day"] for s in seeds if s["kind"] == "day"]
    return out


def _backfill(user_id):
    """Existing streaks get their past days as seeds once, so nobody starts with an empty artifact."""
    has_any = db.one("SELECT id FROM growth_runs WHERE user_id=? LIMIT 1", (user_id,))
    if has_any:
        return
    user = db.one("SELECT streak, last_streak_day FROM users WHERE id=?", (user_id,)) or {}
    streak = int(user.get("streak") or 0)
    last = _parse_day(user.get("last_streak_day") or "")
    if streak <= 0 or last is None:
        return
    streak = min(streak, 365)
    start = last - datetime.timedelta(days=streak - 1)
    _new_run(user_id, start.strftime("%Y-%m-%d"))
    # insert oldest first so seq order matches the run
    for i in range(streak):
        d = (start + datetime.timedelta(days=i)).strftime("%Y-%m-%d")
        add_seed(user_id, "day", f"{user_id}:{d}", day=d)
    mark_seen(user_id)


def state(user_id, mark=False):
    """Return current run + gallery + how many seeds arrived since the user last looked."""
    ensure_claims()
    _backfill(user_id)
    run = active_run(user_id)
    seeds = _seeds_for_run(run["id"]) if run else []
    seen = _seen_count(user_id, run)
    new_count = max(0, len(seeds) - seen) if run else 0
    new_kinds = [s["kind"] for s in seeds[seen:]] if new_count else []
    if mark and run:
        mark_seen(user_id)
        new_count = 0
        new_kinds = []
        seen = 0
    gallery = db.query(
        "SELECT * FROM growth_runs WHERE user_id=? AND status='archived' ORDER BY ended_day DESC, id DESC LIMIT 24",
        (user_id,),
    )
    return {
        "run": _run_public(run, with_seeds=True),
        "gallery": [_run_public(g, with_seeds=True) for g in gallery],
        "new_seeds": new_count,
        "new_kinds": new_kinds,
        "seen": bool(run) and new_count == 0,
        "algo_version": ALGO_VERSION,
    }


def gallery(user_id, limit=24):
    rows = db.query(
        "SELECT * FROM growth_runs WHERE user_id=? AND status='archived' ORDER BY ended_day DESC, id DESC LIMIT ?",
        (user_id, int(limit)),
    )
    return [_run_public(r) for r in rows]
