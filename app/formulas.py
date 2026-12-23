"""Formula cheat-sheet cards (issue #16).

Cards are unlocked when a task whose generator meta names the card is answered
(correct or wrong). Unlocks are deduplicated per user.
"""
from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_formulas (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    unlocked_at INTEGER NOT NULL,
    UNIQUE(user_id, key)
);
"""


def ensure_schema():
    conn = db.connect()
    conn.executescript(SCHEMA)
    conn.commit()


# key -> card; kept in sync with generators.FORMULA_KEYS
FORMULAS = (
    {"key": "prozent", "title": "Prozentwert", "formula": "W = G · p / 100",
     "example": "15 % von 240: 240 · 15 / 100 = 36", "topic": "percentages"},
    {"key": "zins", "title": "Zinsen", "formula": "Z = K · p · t / 100",
     "example": "2000 € zu 3 % für 2 Jahre: 2000 · 3 · 2 / 100 = 120 €", "topic": "percentages"},
    {"key": "lineare", "title": "Lineare Gleichung", "formula": "a·x + b = 0  →  x = -b / a",
     "example": "3x - 12 = 0 → x = 12 / 3 = 4", "topic": "linear"},
    {"key": "quadformel", "title": "Quadratische Lösungsformel",
     "formula": "x = (-b ± √(b² - 4ac)) / (2a)",
     "example": "x² - 5x + 6 = 0 → x = (5 ± 1) / 2 → 3 und 2", "topic": "quadratic"},
    {"key": "pq", "title": "pq-Formel", "formula": "x = -p/2 ± √((p/2)² - q)",
     "example": "x² + 4x + 3 = 0 → x = -2 ± 1 → -1 und -3", "topic": "quadratic"},
    {"key": "einsetzen", "title": "Einsetzungsverfahren",
     "formula": "I: y = m1·x + b1, II: y = m2·x + b2  →  m1·x + b1 = m2·x + b2",
     "example": "y = 2x + 1 und y = x + 4 → 2x + 1 = x + 4 → x = 3, y = 7", "topic": "systems"},
    {"key": "folge", "title": "Geometrische Folge", "formula": "aₙ = a₁ · q^(n-1)",
     "example": "2, 4, 8, 16 → a₅ = 2 · 2⁴ = 32", "topic": "sequences"},
    {"key": "arithmetik", "title": "Reihenfolge (Punkt vor Strich)",
     "formula": "Klammer → Potenz → × ÷ → + -",
     "example": "3 + 4 · 5 = 23, nicht 35", "topic": "arithmetic"},
    {"key": "brueche", "title": "Brüche addieren",
     "formula": "a/b + c/d = (a·d + c·b) / (b·d)",
     "example": "1/2 + 1/3 = (3 + 2) / 6 = 5/6", "topic": "fractions"},
    {"key": "bremsweg", "title": "Bremsweg", "formula": "s = v · t_r + v² / (2 · a)",
     "example": "v = 15 m/s, t_r = 1 s, a = 6 m/s² → 15 + 225 / 12 ≈ 33,8 m", "topic": "quadratic"},
)

_BY_KEY = {f["key"]: f for f in FORMULAS}


def card(key):
    return _BY_KEY.get(key)


def unlock(user_id, keys, now=None):
    """Unlock cards for a user; returns the list of newly unlocked keys."""
    now = db.now() if now is None else now
    newly = []
    for key in keys or []:
        if key not in _BY_KEY:
            continue
        cur = db.execute(
            "INSERT OR IGNORE INTO user_formulas(user_id, key, unlocked_at) VALUES(?,?,?)",
            (user_id, key, now),
        )
        if cur.rowcount:
            newly.append(key)
    return newly


def unlock_for_task(user_id, task, now=None):
    """Unlock the card referenced by a task's generator meta, if any."""
    import json

    meta = task.get("meta")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta or "{}")
        except ValueError:
            meta = {}
    key = (meta or {}).get("formula")
    if not key:
        return []
    return unlock(user_id, [key], now=now)


def list_for_user(user_id):
    """All cards with an unlocked flag + unlock time, in catalog order."""
    rows = {r["key"]: r["unlocked_at"] for r in db.query("SELECT key, unlocked_at FROM user_formulas WHERE user_id=?", (user_id,))}
    out = []
    for card_def in FORMULAS:
        out.append({**card_def, "unlocked": card_def["key"] in rows, "unlocked_at": rows.get(card_def["key"])})
    return out


def unlocked_for_user(user_id):
    return [c for c in list_for_user(user_id) if c["unlocked"]]
