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
    "!me – Punkte, Streak, Level, Quote\n"
    "!weekly – Wochenrückblick\n"
    "!highscore – Bestenliste (global) · !highscore freunde · !highscore lokal"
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


def weekly_message(user):
    s = engine.weekly_summary(user["id"])
    lines = [f"🦉 Euler: Wochenrückblick {s['start']} – {s['end']}", ""]
    lines.append(f"📅 Tage geschafft: {s['days_completed']}/{s['days']} · Streak {s['streak']} 🔥 (Best {s['best_streak']})")
    acc = f"{s['accuracy']} %" if s["accuracy"] is not None else "–"
    lines.append(f"✅ Aufgaben: {s['correct']}/{s['answered']} richtig ({acc})")
    for kind, label in (("warmup", "🧠 Aufwärmen"), ("equation", "✏️ Gleichungen"), ("challenge", "🔥 Herausforderung")):
        k = s["by_kind"].get(kind)
        if k and k["answered"]:
            lines.append(f"   {label}: {k['correct']}/{k['answered']}")
    lines.append(f"⭐ Punkte diese Woche: +{s['points_earned']} · gesamt {s['points']} (bestätigt: {s['confirmed_points']})")
    lines.append(f"🛡️ Server-Credits: {s['credits']}")
    lines.append("")
    if s["days_completed"] >= 5:
        lines.append("Euler: „Starke Woche. Weiter so.“")
    elif s["days_completed"] >= 2:
        lines.append("Euler: „Solide Woche – nächste Woche packen wir mehr.“")
    else:
        lines.append("Euler: „Neue Woche, neuer Versuch. 3 Einheiten am Tag reichen.“")
    return "\n".join(lines)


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
    if res.get("retry"):
        # one more try: explain the way, keep the answer hidden
        parts.append("❌ Noch nicht ganz – versuch es gleich noch einmal.")
        parts.append("")
        parts.append("🦉 Euler erklärt:")
        parts.append(res.get("explanation") or task["explanation"] or "")
        parts.append("")
        parts.append("Nächster Versuch:")
        parts.append(task["prompt"])
        return "\n".join(parts).strip(), False

    if res["correct"]:
        parts.append(f"✅ Richtig! +{res['points']} Punkte")
    else:
        parts.append(f"❌ Nicht ganz. Richtig wäre: {res['expected']}")
        if res["points"]:
            parts.append(f"Fürs Versuchen gibt's +{res['points']} Punkte.")
        exp = res.get("explanation") or task["explanation"] or ""
        if exp:
            parts.append("")
            parts.append("🦉 Euler erklärt:")
            parts.append(exp)
        if wolfram.enabled():
            extra = wolfram.verify(task)
            if extra:
                parts.append(extra)

    if res["lesson_done"]:
        parts.append("")
        parts.append(f"🎉 {lesson['label']} geschafft ({lesson['level']} Level)!")
        parts.append(_status_footer(user["id"]))
        if res.get("freeze_used"):
            parts.append("❄️ Streak-Freeze eingesetzt – dein Streak ist gerettet (1× pro Monat).")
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
        kinds = " · ".join(
            f"{name} {s['by_kind'][k]['correct']}/{s['by_kind'][k]['answered']}"
            + (f" ({s['by_kind'][k]['accuracy']} %)" if s["by_kind"][k]["accuracy"] is not None else "")
            for k, name in (("warmup", "🧠"), ("equation", "✏️"), ("challenge", "🔥"))
            if k in s["by_kind"] and s["by_kind"][k]["answered"]
        )
        return (
            f"🦉 {s['username']}\n"
            f"Punkte: {s['points']} (bestätigt: {s['confirmed_points']})\n"
            f"Streak: {s['streak']} (Best: {s['best_streak']}) · Freeze: {'frei' if s['freeze_available'] else 'diesen Monat verbraucht'}\n"
            f"Richtig: {s['correct']}/{s['answered']} ({acc})\n"
            + (f"Nach Typ: {kinds}\n" if kinds else "")
            + f"Level: Aufwärmen {s['levels']['warmup']} · Gleichung {s['levels']['equation']} · Herausforderung {s['levels']['challenge']}"
        )

    if low.startswith("!highscore") or low.startswith("!leaderboard") or low.startswith("!lb") or low.startswith("highscore"):
        scope = "global"
        if "freund" in low:
            scope = "friends"
        elif "lokal" in low:
            scope = "local"
        rows = engine.leaderboard(user["id"], scope=scope)
        title = {"global": "🌍 Highscore (global)", "friends": "👥 Highscore (Freunde)", "local": "🏠 Highscore (lokal)"}[scope]
        out = [title]
        if not rows:
            out.append("Noch keine Einträge.")
        for i, r in enumerate(rows[:10], start=1):
            out.append(f"{i}. {r['name']} ({r['server']}) – {r['points']} P · 🔥{r['streak']}")
        return "\n".join(out)

    if low in ("!weekly", "!woche", "wochenrückblick"):
        return weekly_message(user)

    if low in ("!leicht", "!ok", "!schwer"):
        fb = {"!leicht": "easy", "!ok": "ok", "!schwer": "hard"}[low]
        last = db.get_meta(f"last_lesson:{user['id']}")
        if not last:
            return "Noch keine Einheit abgeschlossen – Feedback geht danach."
        lesson = db.one("SELECT * FROM lessons WHERE id=? AND user_id=?", (last, user["id"]))
        if not lesson:
            return "Keine letzte Einheit gefunden."
        try:
            res = engine.set_feedback(user["id"], lesson["id"], fb)
        except ValueError as exc:
            return f"Das ging nicht: {exc}"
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
