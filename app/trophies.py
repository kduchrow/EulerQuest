"""Achievements (trophies) and Euler accessories — issue #11.

Deterministic rules evaluated on demand, each achievement awarded exactly once.
Purely cosmetic: no points/XP changes.
"""
import datetime

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS achievements (
    user_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    earned_at INTEGER NOT NULL,
    UNIQUE(user_id, code)
);
"""

ACHIEVEMENTS = [
    {
        "code": "first_flame",
        "title": "Erste Flamme",
        "description": "Den ersten Tag abgeschlossen.",
    },
    {
        "code": "streak_7",
        "title": "7-Tage-Serie",
        "description": "7 Tage in Folge gelernt.",
    },
    {
        "code": "streak_30",
        "title": "30-Tage-Serie",
        "description": "30 Tage in Folge gelernt.",
    },
    {
        "code": "marathon",
        "title": "Marathon",
        "description": "1000 Aufgaben beantwortet.",
    },
    {
        "code": "comeback",
        "title": "Comeback",
        "description": "Nach mindestens 7 Tagen Pause zurückgekehrt.",
    },
    {
        "code": "mission_10",
        "title": "Missionsprofi",
        "description": "10 Missionen abgeschlossen.",
    },
    {
        "code": "triple_day",
        "title": "Dreifach-Tag",
        "description": "Aufwärmen, Gleichung und Herausforderung an einem Tag geschafft.",
    },
    {
        "code": "percent_pro",
        "title": "Prozent-Profi",
        "description": "20 Prozentaufgaben richtig gelöst.",
    },
]

# Euler accessories unlocked by an achievement (checked in ACHIEVEMENTS order).
ACCESSORIES = [
    {"code": "cap", "title": "Euler mit Schirmmütze", "requires": "first_flame"},
    {"code": "goggles", "title": "Euler mit Schutzbrille", "requires": "streak_7"},
    {"code": "helmet", "title": "Euler mit Helm", "requires": "streak_30"},
]

MARATHON_TASKS = 1000
MISSION_COUNT = 10
PERCENT_TASKS = 20
PERCENT_TOPIC = "percentages"


def ensure_schema():
    conn = db.connect()
    conn.executescript(SCHEMA)
    conn.commit()


def _task_columns():
    return {r["name"] for r in db.query("PRAGMA table_info(tasks)")}


def _comeback(user_id):
    """True when two consecutive completed days are at least 7 days apart."""
    rows = db.query(
        "SELECT day FROM days WHERE user_id=? AND completed=1 ORDER BY day", (user_id,)
    )
    prev = None
    for row in rows:
        try:
            cur = datetime.date.fromisoformat(str(row["day"]))
        except (TypeError, ValueError):
            continue
        if prev is not None and (cur - prev).days >= 7:
            return True
        prev = cur
    return False


def _percent_pro(user_id):
    """Percentages mastery needs tasks.topic, which may not exist yet."""
    if "topic" not in _task_columns():
        return False
    row = db.one(
        "SELECT COUNT(*) AS c FROM tasks t JOIN lessons l ON l.id=t.lesson_id "
        "WHERE l.user_id=? AND t.correct=1 AND t.topic=?",
        (user_id, PERCENT_TOPIC),
    )
    return int(row["c"] or 0) >= PERCENT_TASKS


def _earned_rules(user_id, best_streak):
    earned = set()
    if db.one("SELECT 1 AS x FROM days WHERE user_id=? AND completed=1 LIMIT 1", (user_id,)):
        earned.add("first_flame")
    if int(best_streak or 0) >= 7:
        earned.add("streak_7")
    if int(best_streak or 0) >= 30:
        earned.add("streak_30")
    answered = db.one(
        "SELECT COUNT(*) AS c FROM tasks t JOIN lessons l ON l.id=t.lesson_id "
        "WHERE l.user_id=? AND t.correct IS NOT NULL",
        (user_id,),
    )["c"]
    if int(answered or 0) >= MARATHON_TASKS:
        earned.add("marathon")
    if _comeback(user_id):
        earned.add("comeback")
    missions = db.one(
        "SELECT COUNT(*) AS c FROM lessons WHERE user_id=? AND kind='mission' AND status='done'",
        (user_id,),
    )["c"]
    if int(missions or 0) >= MISSION_COUNT:
        earned.add("mission_10")
    triple = db.one(
        "SELECT day FROM lessons WHERE user_id=? AND kind IN ('warmup','equation','challenge') "
        "AND status='done' GROUP BY day HAVING COUNT(DISTINCT kind)=3 LIMIT 1",
        (user_id,),
    )
    if triple:
        earned.add("triple_day")
    if _percent_pro(user_id):
        earned.add("percent_pro")
    return earned


def check_and_award(user_id, now=None):
    """Evaluate all rules and persist newly earned achievements. Returns new codes."""
    ensure_schema()
    ts = int(now) if now is not None else db.now()
    user = db.one("SELECT best_streak FROM users WHERE id=?", (user_id,)) or {"best_streak": 0}
    earned = _earned_rules(user_id, user.get("best_streak"))
    newly = []
    for item in ACHIEVEMENTS:
        code = item["code"]
        if code not in earned:
            continue
        cur = db.execute(
            "INSERT OR IGNORE INTO achievements(user_id, code, earned_at) VALUES(?,?,?)",
            (user_id, code, ts),
        )
        if cur.rowcount > 0:
            newly.append(code)
    return newly


def list_for_user(user_id):
    """Earned achievements ordered by when they were earned."""
    ensure_schema()
    rows = db.query(
        "SELECT code, earned_at FROM achievements WHERE user_id=? ORDER BY earned_at, rowid",
        (user_id,),
    )
    meta = {a["code"]: a for a in ACHIEVEMENTS}
    out = []
    for row in rows:
        item = meta.get(row["code"]) or {
            "code": row["code"],
            "title": row["code"],
            "description": "",
        }
        out.append(
            {
                "code": item["code"],
                "title": item["title"],
                "description": item["description"],
                "earned_at": int(row["earned_at"]),
            }
        )
    return out


def accessory_for(user_id):
    """First accessory unlocked by the user's achievements (ACHIEVEMENTS order)."""
    ensure_schema()
    earned = {r["code"] for r in db.query("SELECT code FROM achievements WHERE user_id=?", (user_id,))}
    if not earned:
        return None
    by_requires = {}
    for acc in ACCESSORIES:
        by_requires.setdefault(acc["requires"], acc["code"])
    for item in ACHIEVEMENTS:
        if item["code"] in earned and item["code"] in by_requires:
            return by_requires[item["code"]]
    return None


def unlocked_accessories(user_id):
    """All accessory codes the user has unlocked through achievements."""
    earned = {r["code"] for r in db.query("SELECT code FROM achievements WHERE user_id=?", (user_id,))}
    return [a["code"] for a in ACCESSORIES if a["requires"] in earned]


def accessory_unlocked(user_id, code):
    return code in unlocked_accessories(user_id)
