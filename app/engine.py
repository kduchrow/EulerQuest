"""Game logic: daily sets, points, streak, adaptive level, leaderboard."""
import datetime
import json
import os
import secrets
import threading
from zoneinfo import ZoneInfo

from . import db, formulas, generators, hints, ledger, xp

TZ = ZoneInfo(os.environ.get("MATHQUEST_TZ", "Europe/Berlin"))

LESSON_KINDS = ("warmup", "equation", "challenge")
POINTS = {
    "warmup": {"per_task": 2, "max": 10},
    "equation": {"per_task": 8, "max": 24},
    "challenge": {"attempt": 15, "correct": 40},
}
LESSON_LABEL = {"warmup": "Aufwärmen", "equation": "Gleichung", "challenge": "Herausforderung",
                "mission": "Mission", "practice": "Übungsaufgabe"}
PRACTICE_KIND = "practice"
_LESSON_ORDER = "CASE kind WHEN 'warmup' THEN 1 WHEN 'equation' THEN 2 WHEN 'challenge' THEN 3 ELSE 4 END"
MISSION_KIND = "mission"
_lock = threading.RLock()


def today():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%d")


def _level_col(kind):
    return {"warmup": "level_warmup", "equation": "level_equation", "challenge": "level_challenge",
            "mission": "level_warmup", "practice": "level_warmup"}[kind]


def _next_col(kind):
    return {"warmup": "next_warmup", "equation": "next_equation", "challenge": "next_challenge",
            "mission": "next_warmup", "practice": "next_warmup"}[kind]


def ensure_user_row(user_id):
    row = db.one("SELECT * FROM users WHERE id=?", (user_id,))
    if not row:
        raise ValueError("User nicht gefunden")
    return row


def _create_lesson(user_id, day, kind, lvl, seed, tasks_override=None):
    lesson_id = f"l_{secrets.token_hex(6)}"
    db.execute(
        "INSERT INTO lessons(id, user_id, day, kind, level, created_at) VALUES(?,?,?,?,?,?)",
        (lesson_id, user_id, day, kind, lvl, db.now()),
    )
    tasks = tasks_override if tasks_override is not None else generators.generate_lesson(kind, lvl, seed)
    for i, t in enumerate(tasks, start=1):
        db.execute(
            "INSERT INTO tasks(lesson_id, seq, prompt, answer, kind, meta, explanation, served_at, topic, why) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (lesson_id, i, t["prompt"], t["answer"], t["kind"], json.dumps(t.get("meta") or {}),
             t.get("explanation") or "", db.now() if i == 1 else None,
             t.get("topic"), t.get("why")),
        )
    # issue #19: commit the task set before the first answer
    try:
        ledger.precommit_lesson(lesson_id)
    except Exception:  # noqa: BLE001 - commitment is best effort
        pass
    return db.one("SELECT * FROM lessons WHERE id=?", (lesson_id,))


def ensure_day(user_id, day=None):
    """Create today's lessons for a user if missing. Returns lesson list.

    The three core lessons (warmup, equation, challenge) plus the optional daily
    mission (issue #7) — the mission never counts for day completion or streak.
    """
    day = day or today()
    with _lock:
        user = ensure_user_row(user_id)
        existing = [
            l for l in db.query(
                "SELECT * FROM lessons WHERE user_id=? AND day=? ORDER BY " + _LESSON_ORDER, (user_id, day)
            )
            if l["kind"] != PRACTICE_KIND
        ]
        if not existing:
            if not db.one("SELECT id FROM days WHERE user_id=? AND day=?", (user_id, day)):
                db.execute("INSERT INTO days(user_id, day, created_at) VALUES(?,?,?)", (user_id, day, db.now()))
            levels = {k: max(1, min(generators.MAX_LEVEL, int(user[_next_col(k)]))) for k in LESSON_KINDS}
            # challenge is deliberately a notch above the day's base level
            base = max(levels["warmup"], levels["equation"])
            levels["challenge"] = max(levels["challenge"], min(generators.MAX_LEVEL, base + 1))
            for kind in LESSON_KINDS:
                lvl = levels[kind]
                db.execute("UPDATE users SET %s=? WHERE id=?" % _next_col(kind), (lvl, user_id))
                _create_lesson(user_id, day, kind, lvl, int.from_bytes(secrets.token_bytes(8), "big"))
        mission = db.one("SELECT id FROM lessons WHERE user_id=? AND day=? AND kind='mission'", (user_id, day))
        if not mission:
            lvl = max(1, min(generators.MAX_LEVEL, max(int(user["next_warmup"]), int(user["next_equation"]))))
            _create_lesson(user_id, day, MISSION_KIND, lvl, int.from_bytes(secrets.token_bytes(8), "big"))
        return [
            l for l in db.query(
                "SELECT * FROM lessons WHERE user_id=? AND day=? ORDER BY " + _LESSON_ORDER, (user_id, day)
            )
            if l["kind"] != PRACTICE_KIND
        ]


def lesson_tasks(lesson_id, reveal_answers=False):
    rows = db.query("SELECT * FROM tasks WHERE lesson_id=? ORDER BY seq", (lesson_id,))
    out = []
    for r in rows:
        item = {
            "seq": r["seq"],
            "prompt": r["prompt"],
            "answered": r["correct"] is not None,
            "correct": bool(r["correct"]) if r["correct"] is not None else None,
            "user_answer": r["user_answer"],
            "topic": r.get("topic"),
            "why": r.get("why") or generators.WHY.get(r.get("topic") or "", generators.WHY_FALLBACK),
            "attempts": int(r.get("attempts") or 0),
        }
        # issue #69: an open task after a wrong first attempt carries its Stolperstein hint
        if r["correct"] is None and item["attempts"] >= 1:
            item["hint"] = hints.for_task(r)
        if r["correct"] is not None or reveal_answers:
            item["explanation"] = r["explanation"]
            item["answer"] = r["answer"] if (r["correct"] is not None and not r["correct"]) else None
        out.append(item)
    return out


def public_lesson(lesson):
    tasks = lesson_tasks(lesson["id"])
    user = ensure_user_row(lesson["user_id"])
    return {
        "id": lesson["id"],
        "kind": lesson["kind"],
        "label": LESSON_LABEL[lesson["kind"]],
        "level": lesson["level"],
        "status": lesson["status"],
        "feedback": lesson["feedback"],
        "next_level": user[_next_col(lesson["kind"])],
        "points_awarded": lesson["points_awarded"],
        "tasks": tasks,
        "done": sum(1 for t in tasks if t["answered"]),
        "total": len(tasks),
    }


def daily_state(user_id, day=None):
    day = day or today()
    lessons = ensure_day(user_id, day)
    user = ensure_user_row(user_id)
    return {
        "day": day,
        "points": user["points"],
        "streak": user["streak"],
        "best_streak": user["best_streak"],
        "lessons": [public_lesson(l) for l in lessons],
        "day_complete": bool(db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (user_id, day))["completed"]),
        "practice": _practice_state(user_id, day),
    }


def _practice_state(user_id, day=None):
    day = day or today()
    rows = db.query(
        "SELECT * FROM lessons WHERE user_id=? AND day=? AND kind=? ORDER BY created_at DESC, rowid DESC",
        (user_id, day, PRACTICE_KIND),
    )
    if not rows:
        return None
    chosen = next((r for r in rows if r["status"] == "open"), rows[0])
    return public_lesson(chosen)


# kind rotation for bonus practice tasks: weak topic first, else round-robin
_TOPIC_KIND = {
    "arithmetic": "warmup", "fractions": "warmup", "percentages": "warmup",
    "linear": "equation",
    "quadratic": "challenge", "systems": "challenge", "sequences": "challenge", "word": "challenge",
}


def practice_new(user_id):
    """Create one fresh bonus task (issue: practice on demand).

    Practice lessons never count for day completion/streak and give no XP
    (they only add learning + accuracy stats + mistake-notebook entries).
    Picks a task from the user's weakest topic if there is data, else rotates
    warmup -> equation -> challenge.
    """
    with _lock:
        user = ensure_user_row(user_id)
        day = today()
        if not db.one("SELECT id FROM days WHERE user_id=? AND day=?", (user_id, day)):
            db.execute("INSERT INTO days(user_id, day, created_at) VALUES(?,?,?)", (user_id, day, db.now()))
        # close any previous open practice lesson of the day (one active practice task at a time)
        db.execute(
            "UPDATE lessons SET status='discarded' WHERE user_id=? AND kind=? AND status='open'",
            (user_id, PRACTICE_KIND),
        )
        done_today = db.one(
            "SELECT COUNT(*) AS c FROM lessons WHERE user_id=? AND day=? AND kind=?", (user_id, day, PRACTICE_KIND)
        )["c"]
        kind = None
        try:
            from . import topics
            weak = topics.weakest(user_id, 1)
            if weak:
                kind = _TOPIC_KIND.get(weak[0])
        except Exception:  # noqa: BLE001 - topics optional
            kind = None
        if not kind:
            kind = ("warmup", "equation", "challenge")[int(done_today) % 3]
        lvl = max(1, min(generators.MAX_LEVEL, int(user[_next_col(kind)])))
        if kind == "challenge":
            lvl = max(1, min(generators.MAX_LEVEL, max(int(user["next_warmup"]), int(user["next_equation"])) + 1))
        seed = int.from_bytes(secrets.token_bytes(8), "big")
        tasks = generators.generate_lesson(kind, lvl, seed)
        task = tasks[0]
        lesson = _create_lesson(user_id, day, PRACTICE_KIND, lvl, seed, tasks_override=[task])
        return public_lesson(lesson)


def next_open_task(lesson_id):
    row = db.one(
        "SELECT * FROM tasks WHERE lesson_id=? AND correct IS NULL ORDER BY seq LIMIT 1",
        (lesson_id,),
    )
    return row


def submit_answer(user_id, lesson_id, answer, seq=None):
    """Answer the next open task of a lesson (or the given seq)."""
    with _lock:
        lesson = db.one("SELECT * FROM lessons WHERE id=? AND user_id=?", (lesson_id, user_id))
        if not lesson:
            raise ValueError("Lektion nicht gefunden")
        if seq is None:
            task = next_open_task(lesson_id)
        else:
            task = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=?", (lesson_id, seq))
        if not task:
            return {"done": True, "message": "Alle Aufgaben erledigt.", "points": 0}
        if task["correct"] is not None:
            raise ValueError("Aufgabe wurde schon beantwortet")

        task_meta = dict(task)
        try:
            task_meta["meta"] = json.loads(task["meta"] or "{}")
        except ValueError:
            task_meta["meta"] = {}
        now_ts = db.now()
        elapsed_ms = None
        if task["served_at"]:
            elapsed_ms = max(0, (now_ts - int(task["served_at"])) * 1000)
        ok, normalized = generators.check_answer(task_meta, answer)
        hint = hints.for_task(task_meta, lesson_kind=lesson["kind"])
        hint_category = hint["category"] if hint else None
        # one retry: a wrong first attempt keeps the task open and explains the way
        if not ok and int(task.get("attempts") or 0) == 0:
            db.execute(
                "UPDATE tasks SET user_answer=?, attempts=1 WHERE id=?",
                (str(answer).strip()[:200], task["id"]),
            )
            return {
                "correct": False,
                "normalized": normalized,
                "points": 0,
                "explanation": task["explanation"],
                "why": task.get("why") or generators.WHY.get(task.get("topic") or "", generators.WHY_FALLBACK),
                "expected": None,
                "retry": True,
                "lesson_done": False,
                "remaining": task["seq"],
                "hint": hint,
                "hint_category": hint_category,
            }
        # XP comes from the pure engine (xp.py) so peers can recompute it.
        points = xp.task_xp(lesson["kind"], lesson["level"], ok, attempted=True, elapsed_ms=elapsed_ms)

        db.execute(
            "UPDATE tasks SET user_answer=?, correct=?, answered_at=?, points=?, elapsed_ms=?, attempts=attempts+1 WHERE id=?",
            (str(answer).strip()[:200], 1 if ok else 0, now_ts, points, elapsed_ms, task["id"]),
        )
        db.execute("UPDATE lessons SET points_awarded=points_awarded+? WHERE id=?", (points, lesson_id))
        db.execute("UPDATE users SET points=points+? WHERE id=?", (points, user_id))
        # issue #16: answering a task unlocks its formula cheat-sheet card
        formulas.unlock_for_task(user_id, task, now=now_ts)
        # issue #9: wrong answers land in the mistake notebook (missions excluded)
        if not ok and lesson["kind"] in LESSON_KINDS + (PRACTICE_KIND,):
            try:
                from . import mistakes as mistakes_mod
                mistakes_mod.record(
                    user_id, task, level=lesson["level"], topic=task.get("topic"),
                    why=task.get("why"), now=now_ts, hint_category=hint_category,
                )
            except Exception:  # noqa: BLE001 - the notebook must never break answering
                pass

        remaining = next_open_task(lesson_id)
        if remaining is not None and remaining["served_at"] is None:
            db.execute("UPDATE tasks SET served_at=? WHERE id=?", (now_ts, remaining["id"]))
        day_info = {"completed": False, "freeze_used": False}
        if remaining is None:
            db.execute("UPDATE lessons SET status='done' WHERE id=?", (lesson_id,))
            day_info = _maybe_complete_day(user_id, lesson["day"])
            # issues #11/#13/#18: trophies, webhook events, mission certificates
            day_info = _after_lesson_done(ensure_user_row(user_id), lesson, task, day_info)
            # issue #2: receipt for this lesson + ask peers to confirm the XP
            ledger.verify_lesson_async(user_id, lesson_id)

        result = {
            "correct": ok,
            "normalized": normalized,
            "points": points,
            "explanation": task["explanation"],
            "why": task.get("why") or generators.WHY.get(task.get("topic") or "", generators.WHY_FALLBACK),
            "expected": task["answer"] if not ok else None,
            "retry": False,
            "lesson_done": remaining is None,
            "remaining": None if remaining is None else remaining["seq"],
            "hint": hint,
            "hint_category": hint_category,
            "freeze_used": bool(day_info.get("freeze_used")),
            "achievements": day_info.get("achievements", []),
            "certificate": day_info.get("certificate"),
        }
        if lesson["kind"] == MISSION_KIND:
            try:
                from . import missions
                meta = {}
                try:
                    meta = json.loads(task.get("meta") or "{}")
                except ValueError:
                    meta = {}
                result["outcome"] = missions.outcome_text(meta, answer, ok)
                result["outcome_svg"] = missions.outcome_svg(meta, answer, ok)
            except Exception:  # noqa: BLE001 - outcome art is optional
                pass
        return result


def _maybe_complete_day(user_id, day):
    """Streak counts when warmup + equation of the day are done.

    One missed day per calendar month is forgiven by a streak freeze
    (``users.freeze_month`` remembers the month it was used).
    """
    rows = db.query("SELECT kind, status FROM lessons WHERE user_id=? AND day=?", (user_id, day))
    done_kinds = {r["kind"] for r in rows if r["status"] == "done"}
    if not {"warmup", "equation"}.issubset(done_kinds):
        return {"completed": False, "freeze_used": False}
    # guessing must not earn a streak: each required lesson needs at least one correct answer
    for kind in ("warmup", "equation"):
        lesson = db.one("SELECT id FROM lessons WHERE user_id=? AND day=? AND kind=?", (user_id, day, kind))
        correct = db.one(
            "SELECT COUNT(*) AS c FROM tasks WHERE lesson_id=? AND correct=1", (lesson["id"],)
        )["c"]
        if not correct:
            return {"completed": False, "freeze_used": False, "reason": "no_correct_answer"}
    day_row = db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (user_id, day))
    if day_row and day_row["completed"]:
        return {"completed": True, "freeze_used": False}
    user = ensure_user_row(user_id)
    today_date = datetime.datetime.strptime(day, "%Y-%m-%d").date()
    yesterday = (today_date - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    day_before = (today_date - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    month = day[:7]
    freeze_used = False
    broke = False
    if user["last_streak_day"] == yesterday:
        streak = user["streak"] + 1
    elif (user["last_streak_day"] == day_before and user["streak"] > 0
          and (user["freeze_month"] or "") != month):
        streak = user["streak"] + 1
        freeze_used = True
        db.execute("UPDATE users SET freeze_month=? WHERE id=?", (month, user_id))
    else:
        if user["last_streak_day"]:
            broke = True  # the previous run is finished; a new one starts today
        streak = 1
    best = max(streak, user["best_streak"])
    db.execute(
        "UPDATE users SET streak=?, best_streak=?, last_streak_day=? WHERE id=?",
        (streak, best, day, user_id),
    )
    db.execute("UPDATE days SET completed=1 WHERE user_id=? AND day=?", (user_id, day))
    # growth artifact ("Geometrium", #50): archive broken run, mint day/freeze seeds
    try:
        from . import growth as growth_mod
        if broke:
            growth_mod.on_streak_broken(user_id, user["last_streak_day"])
        growth_mod.on_day_completed(user_id, day, freeze_used=freeze_used)
    except Exception as exc:  # noqa: BLE001 - the artifact must never break grading
        print("[growth] day hook error:", exc)
    return {"completed": True, "freeze_used": freeze_used}


def set_feedback(user_id, lesson_id, feedback):
    """feedback: easy | hard | ok. Adjusts tomorrow's level."""
    if feedback not in ("easy", "hard", "ok"):
        raise ValueError("feedback muss easy, hard oder ok sein")
    with _lock:
        lesson = db.one("SELECT * FROM lessons WHERE id=? AND user_id=?", (lesson_id, user_id))
        if not lesson:
            raise ValueError("Lektion nicht gefunden")
        user = ensure_user_row(user_id)
        if lesson["status"] != "done":
            raise ValueError("Feedback erst nach Abschluss der Lektion")
        if lesson["feedback"] == feedback:
            # idempotent: repeating the same feedback never shifts the level twice
            return {"kind": lesson["kind"], "next_level": user[_next_col(lesson["kind"])], "unchanged": True}
        if lesson["feedback"]:
            raise ValueError("Feedback wurde für diese Lektion schon abgegeben")
        db.execute("UPDATE lessons SET feedback=? WHERE id=?", (feedback, lesson_id))
        cur_level = user[_next_col(lesson["kind"])]
        if feedback == "easy":
            new_level = min(generators.MAX_LEVEL, cur_level + 1)
        elif feedback == "hard":
            new_level = max(1, cur_level - 1)
        else:
            new_level = cur_level
        db.execute("UPDATE users SET %s=? WHERE id=?" % _next_col(lesson["kind"]), (new_level, user_id))
        return {"kind": lesson["kind"], "next_level": new_level}


def reset_feedback_after_day(user_id, day):
    """Called at day rollover: next_level becomes the active level."""
    pass  # level is copied on lesson creation (ensure_day)


def _maybe_award_certificate(user_id, username, day):
    """Issue #18: three consecutive mission days of one arc earn a certificate."""
    if (db.get_meta("arcs_enabled") or "1") != "1":
        return None
    from . import missions

    try:
        d = datetime.datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        return None
    arc, _idx = missions.arc_for_day(day)
    iso = d.isocalendar()
    week = f"{iso[0]}-W{iso[1]:02d}"
    days = [(d - datetime.timedelta(days=off)).strftime("%Y-%m-%d") for off in (2, 1, 0)]
    idxs = []
    for dd in days:
        row = db.one("SELECT status FROM lessons WHERE user_id=? AND day=? AND kind='mission'", (user_id, dd))
        if not row or row["status"] != "done":
            return None
        day_arc, day_idx = missions.arc_for_day(dd)
        if day_arc != arc:
            return None
        idxs.append(day_idx)
    if sorted(idxs) != [0, 1, 2]:
        return None
    cur = db.execute(
        "INSERT OR IGNORE INTO certificates(user_id, arc_id, week, day, earned_at) VALUES(?,?,?,?,?)",
        (user_id, arc, week, day, db.now()),
    )
    if not cur.rowcount:
        return None
    return {
        "arc": arc, "title": missions.ARC_TITLES.get(arc, arc), "week": week, "day": day,
        "text": missions.certificate_text(username, arc, day),
    }


def _after_lesson_done(user, lesson, task, day_info):
    """Trophies (#11), webhook events (#13) and mission certificates (#18)."""
    from . import missions, trophies as trophies_mod, webhook

    user_id = user["id"]
    day_info = dict(day_info or {})
    newly = []
    try:
        newly = trophies_mod.check_and_award(user_id)
    except Exception:  # noqa: BLE001 - cosmetics never block the answer flow
        newly = []
    row = ensure_user_row(user_id)
    payload_user = {
        "username": row["username"], "points": row["points"], "streak": row["streak"],
        "day": lesson["day"],
    }
    try:
        if lesson["kind"] == MISSION_KIND:
            meta = {}
            try:
                meta = json.loads(task.get("meta") or "{}")
            except ValueError:
                meta = {}
            webhook.fire("mission_completed", payload_user, {
                "lesson": lesson["id"], "level": lesson["level"], "mission": meta.get("mission", ""),
            })
        if day_info.get("completed"):
            webhook.fire("day_completed", payload_user, {"freeze_used": bool(day_info.get("freeze_used"))})
            milestone = webhook.streak_milestone(int(row["streak"] or 0))
            if milestone:
                webhook.fire("streak_milestone", payload_user, {"milestone": milestone})
        for code in newly:
            webhook.fire("achievement", payload_user, {"code": code})
    except Exception:  # noqa: BLE001 - webhook is best effort
        pass
    cert = _maybe_award_certificate(user_id, row["username"], lesson["day"]) if lesson["kind"] == MISSION_KIND else None
    day_info["achievements"] = newly
    if cert:
        day_info["certificate"] = cert
    return day_info


def certificates(user_id):
    """Issue #18: earned mission certificates."""
    rows = db.query("SELECT arc_id, week, day, earned_at FROM certificates WHERE user_id=? ORDER BY earned_at DESC", (user_id,))
    from . import missions
    return [{**r, "title": missions.ARC_TITLES.get(r["arc_id"], r["arc_id"])} for r in rows]


def stats(user_id):
    user = ensure_user_row(user_id)
    total_answered = db.one(
        "SELECT COUNT(*) c FROM tasks t JOIN lessons l ON l.id=t.lesson_id WHERE l.user_id=? AND t.correct IS NOT NULL",
        (user_id,),
    )["c"]
    correct = db.one(
        "SELECT COUNT(*) c FROM tasks t JOIN lessons l ON l.id=t.lesson_id WHERE l.user_id=? AND t.correct=1",
        (user_id,),
    )["c"]
    receipts = ledger.summary(user_id)
    kind_rows = db.query(
        "SELECT l.kind AS kind, COUNT(*) AS n, COALESCE(SUM(t.correct),0) AS c, "
        "COALESCE(AVG(t.elapsed_ms),0) AS ms FROM tasks t JOIN lessons l ON l.id=t.lesson_id "
        "WHERE l.user_id=? AND t.correct IS NOT NULL GROUP BY l.kind",
        (user_id,),
    )
    by_kind = {
        r["kind"]: {
            "answered": int(r["n"]),
            "correct": int(r["c"]),
            "accuracy": round(100 * r["c"] / r["n"], 1) if r["n"] else None,
            "avg_seconds": round(r["ms"] / 1000, 1) if r["ms"] else None,
        }
        for r in kind_rows
    }
    month = today()[:7]
    return {
        "username": user["username"],
        "points": user["points"],
        "confirmed_points": receipts["confirmed"],
        "pending_points": receipts["pending"],
        "disputed_points": receipts["disputed"],
        "receipts": receipts["receipts"],
        "streak": user["streak"],
        "best_streak": user["best_streak"],
        "answered": total_answered,
        "correct": correct,
        "accuracy": round(100 * correct / total_answered, 1) if total_answered else None,
        "by_kind": by_kind,
        "freeze_available": (user.get("freeze_month") or "") != month,
        "freeze_month": user.get("freeze_month"),
        "levels": {
            "warmup": user["level_warmup"],
            "equation": user["level_equation"],
            "challenge": user["level_challenge"],
        },
        "next_levels": {
            "warmup": user["next_warmup"],
            "equation": user["next_equation"],
            "challenge": user["next_challenge"],
        },
        "topics": _topics_mastery(user_id),
        "achievements": _achievements(user_id),
        "accessory": _accessory(user_id),
        "mistakes_due": _mistakes_due(user_id),
        "blitz_best": int(user.get("blitz_best") or 0),
    }


def _topics_mastery(user_id):
    try:
        from . import topics
        return topics.mastery(user_id)
    except Exception:  # noqa: BLE001
        return {}


def _achievements(user_id):
    try:
        from . import trophies
        return trophies.list_for_user(user_id)
    except Exception:  # noqa: BLE001
        return []


def _accessory(user_id):
    try:
        from . import trophies
        row = ensure_user_row(user_id)
        return row.get("euler_accessory") or trophies.accessory_for(user_id)
    except Exception:  # noqa: BLE001
        return None


def _mistakes_due(user_id):
    try:
        from . import mistakes
        return mistakes.due_count(user_id)
    except Exception:  # noqa: BLE001
        return 0


# ---------------------------------------------------------------- federation


def _peer_int(value, default=0):
    """Coerce untrusted peer numbers defensively (bad JSON types must never raise)."""
    try:
        return max(-1_000_000_000, min(1_000_000_000, int(value)))
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _peer_str(value, default=""):
    if value is None:
        return default
    if not isinstance(value, str):
        value = str(value)
    return value[:80]


def local_players():
    return db.query(
        "SELECT id, username, points, streak, best_streak, "
        "level_warmup + level_equation + level_challenge AS level_sum FROM users "
        "WHERE deleted_at IS NULL ORDER BY points DESC"
    )


def federation_private():
    """Admin toggle: hide player names/points from the public export."""
    return (db.get_meta("federation_enabled") or "1") == "0"


def federation_export():
    private = federation_private()
    players = [] if private else local_players()
    confirmed = ledger.confirmed_points_map()
    return {
        "node": {
            "id": db.get_meta("node_id"),
            "name": db.get_meta("node_name") or "lokal",
            "url": db.get_meta("node_url") or "",
        },
        "validator": ledger.credits_summary(),
        "private": private,
        "updated_at": db.now(),
        "players": [
            {
                "name": p["username"],
                "points": p["points"],
                "confirmed_points": confirmed.get(p["id"], 0),
                "streak": p["streak"],
                "best_streak": p["best_streak"],
                "level_sum": p["level_sum"],
            }
            for p in players
        ],
    }


def add_friend(name, url):
    url = (url or "").strip().rstrip("/")
    if url.startswith("relay://"):
        # peer reached through the relay cluster: relay://<server_id> (issue #42)
        import re as _re

        if not _re.fullmatch(r"relay://[A-Za-z0-9_-]{4,64}(?:\?secret=[A-Za-z0-9_-]{4,128})?", url):
            raise ValueError("Relay-URL muss relay://<server_id>[?secret=<token>] sein")
    elif not url.startswith("http://") and not url.startswith("https://"):
        raise ValueError("URL muss mit http:// oder https:// beginnen (oder relay://<server_id>)")
    if db.one("SELECT id FROM peers WHERE url=?", (url,)):
        raise ValueError("Server ist schon in der Freundesliste")
    db.execute("INSERT INTO peers(name, url, added_at) VALUES(?,?,?)", (name or url, url, db.now()))
    # catch-up audit: a new peer should also verify the receipts we already have
    ledger.reverify_all_async()
    return db.query("SELECT name, url, last_seen, last_error FROM peers")


def list_friends():
    return db.query("SELECT name, url, last_seen, last_error, node_id FROM peers ORDER BY name")


def remove_friend(url):
    url = (url or "").strip().rstrip("/")
    row = db.one("SELECT id FROM peers WHERE url=?", (url,))
    if not row:
        raise ValueError("Server ist nicht in der Freundesliste")
    db.execute("DELETE FROM peers WHERE id=?", (row["id"],))
    db.execute("DELETE FROM meta WHERE key=?", ("peer_cache:" + url,))
    return list_friends()


def leaderboard(user_id, scope="global", fetch_peers=True):
    """Leaderboards: global = own + friends, friends = friend servers only, local = own only."""
    scope = scope if scope in ("global", "friends", "local") else "global"
    rows = []
    node = {"id": db.get_meta("node_id"), "name": db.get_meta("node_name") or "lokal"}
    if scope in ("global", "local"):
        confirmed = ledger.confirmed_points_map()
        for p in local_players():
            rows.append({
                "name": p["username"],
                "points": p["points"],
                "confirmed_points": confirmed.get(p["id"], 0),
                "streak": p["streak"],
                "best_streak": p["best_streak"],
                "level_sum": p["level_sum"],
                "server": node["name"],
                "server_id": node["id"],
                "self": True,
            })
    peers = list_friends() if (fetch_peers and scope in ("global", "friends")) else []
    exports = []
    if peers:
        # peers are cached (stale-while-revalidate); fetch any cold cache in parallel
        try:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(8, len(peers))) as pool:
                exports = list(pool.map(fetch_peer_export, peers))
        except Exception:  # noqa: BLE001 - fall back to sequential
            exports = [fetch_peer_export(p) for p in peers]
    for peer, data in zip(peers, exports):
        if not data:
            continue
        node_info = data.get("node") if isinstance(data.get("node"), dict) else {}
        players = data.get("players") if isinstance(data.get("players"), list) else []
        for p in players[:2000]:  # a hostile peer must not blow up memory or crash us
            if not isinstance(p, dict):
                continue
            rows.append(
                {
                    "name": _peer_str(p.get("name"), "?"),
                    "points": _peer_int(p.get("points")),
                    "confirmed_points": _peer_int(p.get("confirmed_points")),
                    "streak": _peer_int(p.get("streak")),
                    "best_streak": _peer_int(p.get("best_streak")),
                    "level_sum": _peer_int(p.get("level_sum")),
                    "server": _peer_str(node_info.get("name"), peer["name"]),
                    "server_id": _peer_str(node_info.get("id"), ""),
                }
            )
    rows.sort(key=lambda r: (-r["points"], -r["streak"]))
    return rows


def weekly_summary(user_id, days=7):
    """Last N days of play for the weekly chat review."""
    end_date = datetime.datetime.now(TZ).date()
    start = (end_date - datetime.timedelta(days=days - 1)).strftime("%Y-%m-%d")
    end = end_date.strftime("%Y-%m-%d")
    user = ensure_user_row(user_id)
    week = db.one(
        "SELECT COUNT(*) AS answered, COALESCE(SUM(t.correct),0) AS correct, COALESCE(SUM(t.points),0) AS points "
        "FROM tasks t JOIN lessons l ON l.id=t.lesson_id WHERE l.user_id=? AND t.correct IS NOT NULL "
        "AND l.day>=? AND l.day<=?",
        (user_id, start, end),
    )
    days_done = db.one(
        "SELECT COUNT(*) AS c FROM days WHERE user_id=? AND day>=? AND day<=? AND completed=1",
        (user_id, start, end),
    )["c"]
    kind_rows = db.query(
        "SELECT l.kind AS kind, COUNT(*) AS n, COALESCE(SUM(t.correct),0) AS c FROM tasks t "
        "JOIN lessons l ON l.id=t.lesson_id WHERE l.user_id=? AND t.correct IS NOT NULL "
        "AND l.day>=? AND l.day<=? GROUP BY l.kind",
        (user_id, start, end),
    )
    receipts = ledger.summary(user_id)
    answered = int(week["answered"])
    correct = int(week["correct"])
    return {
        "start": start,
        "end": end,
        "days_completed": int(days_done),
        "days": days,
        "answered": answered,
        "correct": correct,
        "accuracy": round(100 * correct / answered, 1) if answered else None,
        "points_earned": int(week["points"]),
        "by_kind": {r["kind"]: {"answered": int(r["n"]), "correct": int(r["c"])} for r in kind_rows},
        "streak": user["streak"],
        "best_streak": user["best_streak"],
        "points": user["points"],
        "confirmed_points": receipts["confirmed"],
        "pending_points": receipts["pending"],
        "credits": ledger.credits_summary()["credits"],
    }


_peer_refresh_lock = threading.Lock()
_peer_refreshing = set()


def _peer_get(peer, timeout=1.5):
    url = str(peer.get("url") or "")
    if url.startswith("relay://"):
        from . import relay

        return relay.peer_request(url, "/api/v1/federation/export", None, timeout=timeout)
    import urllib.request

    req = urllib.request.Request(url + "/api/v1/federation/export", headers={"User-Agent": "EulerQuest/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(512 * 1024)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("peer export is not an object")
    return data


def _peer_cache_key(peer):
    return "peer_cache:" + peer["url"]


def _store_peer_export(peer, data):
    db.execute(
        "UPDATE peers SET last_seen=?, last_error=NULL, node_id=? WHERE url=?",
        (db.now(), data.get("node", {}).get("id"), peer["url"]),
    )
    db.set_meta(_peer_cache_key(peer), json.dumps({"export": data, "_cached_at": db.now()}))


def _store_peer_error(peer, exc):
    db.execute("UPDATE peers SET last_error=? WHERE url=?", (str(exc)[:200], peer["url"]))
    db.set_meta(_peer_cache_key(peer), json.dumps({"_error": True, "_cached_at": db.now()}))


def _refresh_peer_background(peer, timeout=1.5):
    """Refresh one peer's export off the request path (deduplicated per URL)."""
    key = peer["url"]
    with _peer_refresh_lock:
        if key in _peer_refreshing:
            return
        _peer_refreshing.add(key)

    def run():
        try:
            _store_peer_export(peer, _peer_get(peer, timeout=timeout))
        except Exception as exc:  # noqa: BLE001 - a dead peer stays a cache entry
            _store_peer_error(peer, exc)
        finally:
            with _peer_refresh_lock:
                _peer_refreshing.discard(key)

    threading.Thread(target=run, daemon=True, name="mq-peer-refresh").start()


def _cache_seconds(cache_seconds=None):
    if cache_seconds is not None:
        return int(cache_seconds)
    try:
        return max(30, int(os.environ.get("MATHQUEST_PEER_CACHE_SECONDS", "300")))
    except ValueError:
        return 300


def _error_cache_seconds():
    """Peer error entries are retried sooner than success caches (recover after an outage)."""
    try:
        return max(5, int(os.environ.get("MATHQUEST_PEER_ERROR_CACHE_SECONDS", "15")))
    except ValueError:
        return 15


def fetch_peer_export(peer, cache_seconds=None):
    """Return a peer's export, stale-while-revalidate.

    Fresh cache -> return it. Stale cache -> return the stale export immediately and
    refresh in the background, so one slow or dead peer never blocks a request once
    it has been fetched. No cache at all -> one blocking fetch with a short timeout.
    """
    cache_seconds = _cache_seconds(cache_seconds)
    key = _peer_cache_key(peer)
    cached = db.get_meta(key)
    if cached:
        try:
            entry = json.loads(cached)
        except ValueError:
            entry = None
        if isinstance(entry, dict):
            ttl = _error_cache_seconds() if entry.get("_error") else cache_seconds
            fresh = entry.get("_cached_at", 0) + ttl > db.now()
            if not fresh:
                _refresh_peer_background(peer)
            if entry.get("_error"):
                return None
            return entry.get("export")
    try:
        data = _peer_get(peer)
    except Exception as exc:  # noqa: BLE001 - report error, keep playing
        _store_peer_error(peer, exc)
        return None
    _store_peer_export(peer, data)
    return data


def _mask_peer_url(url):
    text = str(url or "")
    if "secret=" not in text:
        return text
    import re as _re

    return _re.sub(r"(secret=)[^&]+", r"\1***", text)


def validators(user_id=None):
    """Server leaderboard: own witness credits + verifiable credits of friend servers.

    A peer's own /api/v1/verify/attested list is self-reported: a dishonest node can
    fabricate receipts and attest them to look like a big validator. We therefore only
    count confirmations this node can verify itself — our own receipts that the peer
    confirmed (rows in ``attestations`` with verdict 'confirmed').
    """
    me = {
        "name": db.get_meta("node_name") or "lokal",
        "url": db.get_meta("node_url") or "",
        "node_id": db.get_meta("node_id"),
        "credits": ledger.credits_summary()["credits"],
        "attestations": ledger.credits_summary()["attestations"],
        "source": "local",
        "self": True,
    }
    rows = [me]
    for peer in list_friends():
        verified = db.one(
            "SELECT COUNT(DISTINCT a.receipt_id) AS c FROM attestations a "
            "JOIN receipts r ON r.id = a.receipt_id WHERE a.peer_url=? AND a.verdict='confirmed'",
            (peer["url"],),
        )["c"]
        credits = int(verified or 0)
        rows.append({
            "name": peer["name"],
            "url": _mask_peer_url(peer["url"]),
            "node_id": peer.get("node_id") or "",
            "credits": credits,
            "source": "verified" if credits else "unverified",
            "self": False,
        })
    rows.sort(key=lambda r: (-int(r.get("credits") or 0), r["name"] or ""))
    return rows


def evening_reminder(user):
    """Issue #15: short reminder text when the day is still open, else None.

    Only fires for users with an active streak or activity in the last 7 days,
    and respects the per-user opt-out (users.notify_evening).
    """
    row = ensure_user_row(user["id"])
    if not int(row.get("notify_evening", 1) or 0):
        return None
    day = today()
    day_row = db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (user["id"], day))
    if day_row and day_row["completed"]:
        return None
    rows = db.query("SELECT kind, status FROM lessons WHERE user_id=? AND day=?", (user["id"], day))
    done = {r["kind"] for r in rows if r["status"] == "done"}
    missing = [k for k in ("warmup", "equation") if k not in done]
    if not missing:
        return None
    streak = int(row["streak"] or 0)
    active_recent = False
    if streak > 0:
        active_recent = True
    else:
        week_ago = (datetime.datetime.strptime(day, "%Y-%m-%d").date() - datetime.timedelta(days=7)).strftime("%Y-%m-%d")
        active_recent = bool(db.one(
            "SELECT 1 AS x FROM days WHERE user_id=? AND day>=? AND completed=1", (user["id"], week_ago)
        )) or bool(db.one(
            "SELECT 1 AS x FROM tasks t JOIN lessons l ON l.id=t.lesson_id WHERE l.user_id=? AND l.day>=? AND t.correct IS NOT NULL",
            (user["id"], week_ago),
        ))
    if not active_recent:
        return None
    names = {"warmup": "Aufwärmen", "equation": "Gleichung"}
    text = f"🦉 Euler: {len(missing)} Einheit(en) fehlen noch ({', '.join(names[k] for k in missing)})"
    if streak > 0:
        text += f" – Streak {streak} 🔥 ist in Gefahr."
    else:
        text += " – heute zählt's für deinen Streak."
    return text


def stats_history(user_id, days=90):
    """Issue #17: per-day activity for the heatmap (bounded 7..365 days)."""
    try:
        days = max(7, min(365, int(days)))
    except (TypeError, ValueError):
        days = 90
    end_date = datetime.datetime.now(TZ).date()
    start = (end_date - datetime.timedelta(days=days - 1)).strftime("%Y-%m-%d")
    end = end_date.strftime("%Y-%m-%d")
    rows = db.query(
        "SELECT l.day AS day, COUNT(*) AS answered, COALESCE(SUM(t.correct),0) AS correct, "
        "COALESCE(SUM(t.points),0) AS points FROM tasks t JOIN lessons l ON l.id=t.lesson_id "
        "WHERE l.user_id=? AND t.correct IS NOT NULL AND l.day>=? AND l.day<=? GROUP BY l.day",
        (user_id, start, end),
    )
    by_day = {r["day"]: r for r in rows}
    kind_rows = db.query(
        "SELECT l.day AS day, l.kind AS kind, COUNT(*) AS n, COALESCE(SUM(t.correct),0) AS c "
        "FROM tasks t JOIN lessons l ON l.id=t.lesson_id WHERE l.user_id=? AND t.correct IS NOT NULL "
        "AND l.day>=? AND l.day<=? GROUP BY l.day, l.kind",
        (user_id, start, end),
    )
    kinds_by_day = {}
    for r in kind_rows:
        kinds_by_day.setdefault(r["day"], {})[r["kind"]] = {"answered": int(r["n"]), "correct": int(r["c"])}
    done_rows = db.query(
        "SELECT day FROM days WHERE user_id=? AND day>=? AND day<=? AND completed=1", (user_id, start, end)
    )
    done = {r["day"] for r in done_rows}
    out = []
    cursor = datetime.datetime.strptime(start, "%Y-%m-%d").date()
    end_d = datetime.datetime.strptime(end, "%Y-%m-%d").date()
    while cursor <= end_d:
        day = cursor.strftime("%Y-%m-%d")
        row = by_day.get(day)
        out.append({
            "day": day,
            "answered": int(row["answered"]) if row else 0,
            "correct": int(row["correct"]) if row else 0,
            "points": int(row["points"]) if row else 0,
            "completed": day in done,
            "by_kind": kinds_by_day.get(day, {}),
        })
        cursor += datetime.timedelta(days=1)
    return {"start": start, "end": end, "days": days, "history": out}
