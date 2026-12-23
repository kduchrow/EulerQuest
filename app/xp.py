"""Deterministic XP engine (ENGINE_VERSION 1).

Pure functions, no I/O, no state: every node with the same rules must compute
the same XP for the same evidence. That is what issue #2 ("dezentrale
Validierung von Aufgaben-XP und Highscores") needs at its core.

Rules per task
--------------
1. **Grund-XP (Komplexität × Level)**
   ``KIND_BASE[kind] * level``
   * warmup   : 2 * level   – nur bei richtiger Antwort
   * equation : 4 * level   – nur bei richtiger Antwort
   * challenge: 10 * level  – schon für einen Versuch (Versuch zählt)
2. **Korrekt-Bonus (nur Challenge)**
   ``20 * level`` wenn richtig.
3. **Zeitbonus (nur bei richtiger Antwort)**
   ``min(level, max(0, TIME_TARGET_S[kind] - elapsed_s))`` mit
   ``elapsed_s = elapsed_ms // 1000``. Ohne gemessene Zeit (None) kein Bonus.

Levels are clamped to 1..5. All arithmetic is integer, so the result is
reproducible bit-for-bit (see xp.verify_day_evidence).
"""
from fractions import Fraction  # noqa: F401  (kept for symmetry with generators)

ENGINE_VERSION = 1

KIND_BASE = {"warmup": 2, "equation": 4, "challenge": 10, "mission": 10}
CHALLENGE_CORRECT_FACTOR = 20
TIME_TARGET_S = {"warmup": 15, "equation": 40, "challenge": 180, "mission": 180}
MIN_LEVEL, MAX_LEVEL = 1, 5


def _level(level):
    try:
        value = int(level)
    except (TypeError, ValueError):
        return MIN_LEVEL
    return max(MIN_LEVEL, min(MAX_LEVEL, value))


def time_bonus(kind, level, correct, elapsed_ms):
    if not correct or elapsed_ms is None:
        return 0
    try:
        elapsed_s = max(0, int(elapsed_ms)) // 1000
    except (TypeError, ValueError):
        return 0
    saved = TIME_TARGET_S.get(kind, 0) - elapsed_s
    return max(0, min(_level(level), saved))


def task_xp(kind, level, correct, attempted=True, elapsed_ms=None):
    """XP for one task. ``attempted`` means the user submitted an answer."""
    level = _level(level)
    base = KIND_BASE.get(kind, 0) * level
    if kind in ("challenge", "mission"):
        xp = base if attempted else 0
        if correct:
            xp += CHALLENGE_CORRECT_FACTOR * level
    else:
        xp = base if correct else 0
    if correct:
        xp += time_bonus(kind, level, True, elapsed_ms)
    return int(xp)


def breakdown(kind, level, correct, attempted=True, elapsed_ms=None):
    """Human-readable split for docs/tests (same numbers as task_xp)."""
    level = _level(level)
    base = KIND_BASE.get(kind, 0) * level
    xp = task_xp(kind, level, correct, attempted, elapsed_ms)
    bonus = time_bonus(kind, level, correct, elapsed_ms)
    challenge_bonus = CHALLENGE_CORRECT_FACTOR * level if (kind in ("challenge", "mission") and correct) else 0
    return {
        "kind": kind,
        "level": level,
        "base": base if (correct or kind in ("challenge", "mission")) else 0,
        "correct_bonus": challenge_bonus,
        "time_bonus": bonus,
        "xp": xp,
    }


def day_xp(evidence):
    """Sum XP over a day evidence dict: {"engine_version":1,"tasks":[...]}."""
    if int(evidence.get("engine_version", 0)) != ENGINE_VERSION:
        raise ValueError(f"engine_version {evidence.get('engine_version')} nicht unterstützt")
    total = 0
    for task in evidence.get("tasks", []):
        total += task_xp(
            task.get("lesson") or task.get("kind", ""),
            task.get("level", 1),
            bool(task.get("correct")),
            bool(task.get("attempted", True)),
            task.get("elapsed_ms"),
        )
    return total
