"""Chat command handling shared by the Matrix bot and the web UI."""
import re

from . import db, engine, generators, wolfram

LESSON_NO = {"1": "warmup", "2": "equation", "3": "challenge"}
NO_OF_KIND = {v: k for k, v in LESSON_NO.items()}
KIND_ICON = {"warmup": "🧠", "equation": "✏️", "challenge": "🔥"}
HELP = (
    "Befehle:\n"
    "!heute – heutige 3 Einheiten zeigen\n"
    "!1 <antwort> – Aufwärmen beantworten\n"
    "!2 <antwort> – Gleichung beantworten\n"
    "!3 <antwort> – Herausforderung beantworten\n"
    "<antwort> – ohne Präfix: beantwortet die nächste offene Aufgabe\n"
    "!leicht / !ok / !schwer – Feedback zur letzten Einheit\n"
    "!erklärung – Rechenweg der letzten Aufgabe\n"
    "!me – Punkte, Streak, Level\n"
    "!highscore – Bestenliste (inkl. Freundeserver)"
)


def _lesson_lines(state):
    lines = []
    for i, lesson in enumerate(state["lessons"], start=1):
        head = f"{i}) {KIND_ICON[lesson['kind']]} {lesson['label']} · Level {lesson['level']} · {lesson['done']}/{lesson['total']}"
        if lesson["status"] == "done":
            head += " ✅"
        lines.append(head)
        for t in lesson["tasks"]:
            if not t["answered"]:
                lines.append("   " + t["prompt"].replace("\n", "\n   "))
                break
    return lines


def daily_message(user):
    state = engine.daily_state(user["id"])
    lines = [
        f"🦉 Euler: Neue Aufgaben für {state['day']}!",
        "",
        *_lesson_lines(state),
        "",
        "Antworte einfach mit der Lösung – ich ordne sie der nächsten offenen Aufgabe zu.",
        "Gezielt: !1 <antwort>, !2 <antwort>, !3 <antwort>. Mehr: !hilfe",
    ]
    return "\n".join(lines)


def _status_footer(user_id):
    s = engine.stats(user_id)
    return f"Punkte: {s['points']} · Streak: {s['streak']} 🔥"


def _open_lesson_for_kind(state, kind):
    for lesson in state["lessons"]:
        if lesson["kind"] == kind:
            return lesson
    return None


def _next_task(lesson):
    row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND correct IS NULL ORDER BY seq", (lesson["id"],))
    return row


def _answer_lesson(user, lesson, answer):
    task = _next_task(lesson)
    if not task:
        return f"{lesson['label']} ist schon komplett. ✅", True
    res = engine.submit_answer(user["id"], lesson["id"], answer)
    db.set_meta(f"last_lesson:{user['id']}", lesson["id"])

    parts = []
    if res["correct"]:
        parts.append(f"✅ Richtig! +{res['points']} Punkte")
    else:
        parts.append(f"❌ Nicht ganz. Richtig wäre: {res['expected']}")
        if res["points"]:
            parts.append(f"Fürs Versuchen gibt's +{res['points']} Punkte.")

    if lesson["kind"] == "challenge":
        parts.append("")
        parts.append("🦉 Euler erklärt:")
        parts.append(task["explanation"] or res.get("explanation") or "")
        if wolfram.enabled():
            extra = wolfram.verify(task)
            if extra:
                parts.append(extra)

    if res["lesson_done"]:
        parts.append("")
        parts.append(f"🎉 {lesson['label']} geschafft ({lesson['level']} Level)!")
        parts.append(_status_footer(user["id"]))
        if lesson["kind"] in ("warmup", "equation"):
            parts.append(f"War {lesson['label']} zu leicht, genau richtig oder zu schwer? → !leicht / !ok / !schwer")
        else:
            parts.append("Diese Einheit war absichtlich über deinem Level. Respekt, dass du's probiert hast.")
        return "\n".join(parts), True

    nxt = _next_task(lesson)
    total = db.one("SELECT COUNT(*) AS c FROM tasks WHERE lesson_id=?", (lesson["id"],))["c"]
    parts.append("")
    parts.append(f"Nächste Aufgabe ({lesson['label']}, {nxt['seq']}/{total}):")
    parts.append(nxt["prompt"])
    return "\n".join(p.rstrip() for p in parts).strip(), False


def handle_chat(user, text):
    """Process one chat message for a local user. Returns reply text."""
    text = (text or "").strip()
    if not text:
        return HELP
    low = text.lower()
    state = engine.daily_state(user["id"])

    if low in ("!hilfe", "!help", "hilfe", "help", "?"):
        return HELP

    if low in ("!start", "start"):
        return daily_message(user)

    if low in ("!heute", "!daily", "heute", "!aufgaben"):
        return "\n".join([f"📅 {state['day']} · {state['points']} Punkte · Streak {state['streak']} 🔥", "", *_lesson_lines(state)])

    if low in ("!me", "!stats", "me"):
        s = engine.stats(user["id"])
        acc = f"{s['accuracy']} %" if s["accuracy"] is not None else "–"
        return (
            f"🦉 {s['username']}\n"
            f"Punkte: {s['points']}\nStreak: {s['streak']} (Best: {s['best_streak']})\n"
            f"Richtig: {s['correct']}/{s['answered']} ({acc})\n"
            f"Level: Aufwärmen {s['levels']['warmup']} · Gleichung {s['levels']['equation']} · Herausforderung {s['levels']['challenge']}"
        )

    if low in ("!highscore", "!lb", "highscore", "!leaderboard"):
        rows = engine.leaderboard(user["id"])
        out = ["🏆 Highscore"]
        for i, r in enumerate(rows[:10], start=1):
            out.append(f"{i}. {r['name']} ({r['server']}) – {r['points']} P · 🔥{r['streak']}")
        return "\n".join(out)

    if low in ("!leicht", "!ok", "!schwer"):
        fb = {"!leicht": "easy", "!ok": "ok", "!schwer": "hard"}[low]
        last = db.get_meta(f"last_lesson:{user['id']}")
        if not last:
            return "Noch keine Einheit abgeschlossen – Feedback geht danach."
        lesson = db.one("SELECT * FROM lessons WHERE id=? AND user_id=?", (last, user["id"]))
        if not lesson:
            return "Keine letzte Einheit gefunden."
        res = engine.set_feedback(user["id"], lesson["id"], fb)
        label = {"easy": "zu leicht", "ok": "genau richtig", "hard": "zu schwer"}[fb]
        return f"Notiert: {lesson['kind']} war {label}. Morgen: Level {res['next_level']}."

    if low == "!erklärung" or low == "!erklaerung":
        last = db.get_meta(f"last_lesson:{user['id']}")
        if not last:
            return "Noch keine Aufgabe gelöst."
        task = db.one(
            "SELECT * FROM tasks WHERE lesson_id=? AND correct IS NOT NULL ORDER BY answered_at DESC, id DESC LIMIT 1",
            (last,),
        )
        if not task:
            return "Noch keine Aufgabe gelöst."
        return f"Aufgabe: {task['prompt']}\nAntwort: {task['answer']}\n\n{task['explanation'] or 'Für diese Aufgabe gibt es keinen hinterlegten Rechenweg.'}"

    # explicit lesson number: "!1 42"
    if text.startswith("!") and text[1:2] in LESSON_NO:
        rest = text[2:].strip()
        kind = LESSON_NO[text[1:2]]
        lesson = _open_lesson_for_kind(state, kind)
        if not rest:
            task = _next_task(lesson)
            return task["prompt"] if task else f"{lesson['label']} ist komplett."
        if lesson["status"] == "done":
            return f"{lesson['label']} ist für heute komplett. ✅"
        reply, _ = _answer_lesson(user, lesson, rest)
        return reply

    # plain answer -> next open lesson in order warmup, equation, challenge
    for kind in ("warmup", "equation", "challenge"):
        lesson = _open_lesson_for_kind(state, kind)
        if lesson["status"] != "done" and _next_task(lesson):
            reply, _ = _answer_lesson(user, lesson, text)
            return reply
    return "Alles für heute erledigt! 🎉 Morgen gibt's neue Aufgaben.\n" + _status_footer(user["id"])


_ANSWER_CHARS = re.compile(r"^[0-9\s,.;:=+\-*/()\[\]²³√πxy]*$")
_FILLER_WORDS = re.compile(r"\b(und|oder|ist|gleich|undzwar)\b")


def looks_like_answer(text):
    """True if a chat message is plausibly a math answer/command (bridge guard).

    Keeps normal small talk ("klingt gut", "danke") out of the grading path.
    """
    t = (text or "").strip()
    if t.startswith("!"):
        return True
    if not t or len(t) > 48 or not re.search(r"\d", t):
        return False
    core = _FILLER_WORDS.sub("", t.lower())
    return bool(_ANSWER_CHARS.match(core))


def handle_bridge(user, text):
    """Entry point for the Hermes cron/webhook bridge.

    Returns {"ignored": True} for messages that are not answers/commands, so a
    chat relay can fall back to normal conversation.
    """
    if not looks_like_answer(text):
        return {"ignored": True, "reply": None}
    return {"ignored": False, "reply": handle_chat(user, text)}
