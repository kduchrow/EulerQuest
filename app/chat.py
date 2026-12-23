"""Chat command handling shared by the Matrix bot and the web UI."""
import re

from . import blitz, db, duels, engine, formulas, generators, mistakes, topics, trophies, wolfram

LESSON_NO = {"1": "warmup", "2": "equation", "3": "challenge", "4": "mission"}
NO_OF_KIND = {v: k for k, v in LESSON_NO.items()}
KIND_ICON = {"warmup": "🧠", "equation": "✏️", "challenge": "🔥", "mission": "🚀", "practice": "✏️"}
HELP = (
    "Befehle:\n"
    "!heute – heutige 3 Einheiten zeigen\n"
    "!1 <antwort> – Aufwärmen beantworten\n"
    "!2 <antwort> – Gleichung beantworten\n"
    "!3 <antwort> – Herausforderung beantworten\n"
    "!4 <antwort> – Tagesmission beantworten\n"
    "!extra – zusätzliche Übungsaufgabe (Bonus, keine Punkte)\n"
    "<antwort> – ohne Präfix: beantwortet die nächste offene Aufgabe\n"
    "!leicht / !ok / !schwer – Feedback zur letzten Einheit\n"
    "!erklärung – Rechenweg der letzten Aufgabe\n"
    "!me – Punkte, Streak, Level, Quote\n"
    "!weekly – Wochenrückblick\n"
    "!highscore – Bestenliste (global) · !highscore freunde · !highscore lokal\n"
    "!fehler [antwort] – fällige Fehler anzeigen/beantworten\n"
    "!skills – Themenkarte (was sitzt, was nicht)\n"
    "!trophäen – Abzeichen und Euler-Zubehör\n"
    "!blitz [antwort] – 60-Sekunden-Rechentraining\n"
    "!formeln – freigeschaltete Formel-Spickzettel\n"
    "!reminder on|off – Abend-Erinnerung an/aus"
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
        "Gezielt: !1 <antwort>, !2 <antwort>, !3 <antwort>, !4 <antwort> (Mission). Mehr: !hilfe",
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
        if res.get("why"):
            parts.append(f"Wofür du das brauchst: {res['why']}")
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
        if res.get("why"):
            parts.append(f"Wofür du das brauchst: {res['why']}")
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
        elif lesson["kind"] == "mission" and res.get("outcome"):
            parts.append(res["outcome"])
        elif lesson["kind"] == "practice":
            parts.append("✏️ Übungsaufgabe geschafft. Noch eine? → !extra")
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
        why = task.get("why") or generators.WHY.get(task.get("topic") or "", generators.WHY_FALLBACK)
        return (
            f"Aufgabe: {task['prompt']}\nAntwort: {task['answer']}\n\n"
            f"{task['explanation'] or 'Für diese Aufgabe gibt es keinen hinterlegten Rechenweg.'}\n"
            f"Wofür du das brauchst: {why}"
        )

    if low.startswith("!fehler") or low.startswith("!mistakes"):
        parts = text.split(None, 1)
        rest = parts[1].strip() if len(parts) > 1 else ""
        due = mistakes.due(user["id"])
        if not rest:
            if not due:
                return "📕 Keine fälligen Fehler – alles wiederholt. Stark!"
            lines = [f"📕 {len(due)} Fehler warten auf Wiederholung:"]
            for m in due[:5]:
                lines.append(f"• {m['prompt']}")
            lines.append("")
            lines.append("Antworte mit: !fehler <lösung> (für die erste fällige Aufgabe)")
            return "\n".join(lines)
        if not due:
            return "📕 Nichts fällig."
        res = mistakes.answer(user["id"], due[0]["id"], rest)
        if res["correct"]:
            return (f"✅ Richtig! Fehler-Box {res['box']}"
                    + (" – gemeistert! 🎉" if res["cleared"] else f", nächste Wiederholung in {max(1, round((res['due_at'] - db.now()) / 86400))} Tagen"))
        return f"❌ Noch nicht. Richtig wäre: {res['expected']}\n{res['explanation']}"

    if low in ("!extra", "!üben", "!ueben", "!practice", "!mehr", "!bonus"):
        prac = state.get("practice")
        if prac and prac["status"] == "open":
            t = next((x for x in prac["tasks"] if not x["answered"]), None)
            if t:
                return f"✏️ Übungsaufgabe (zähl nicht für Streak/Punkte):\n{t['prompt']}\n\nAntworte direkt – oder !extra für eine neue Aufgabe."
        prac = engine.practice_new(user["id"])
        t = prac["tasks"][0]
        return f"✏️ Neue Übungsaufgabe (zähl nicht für Streak/Punkte):\n{t['prompt']}\n\nAntworte direkt."

    if low in ("!skills", "!themen", "!topics"):
        rows = topics.chat_summary(user["id"])
        if not rows:
            return "📊 Noch keine Daten für die Themenkarte – beantworte ein paar Aufgaben."
        weak = topics.weakest(user["id"])
        out = ["📊 Deine Themenkarte:", *rows]
        if weak:
            out.append("")
            out.append("Schwächen üben: " + ", ".join(topics.LABELS.get(t, t) for t in weak))
        return "\n".join(out)

    if low in ("!trophäen", "!trophies", "!abzeichen"):
        earned = trophies.list_for_user(user["id"])
        acc = trophies.accessory_for(user["id"])
        if not earned:
            return "🏆 Noch keine Abzeichen – der erste geschaffte Tag bringt die erste Flamme."
        out = ["🏆 Abzeichen:"]
        for a in earned:
            out.append(f"• {a['title']} – {a['description']}")
        if acc:
            out.append(f"Euler-Zubehör: {acc}")
        return "\n".join(out)

    if low.startswith("!blitz"):
        parts = text.split(None, 1)
        rest = parts[1].strip() if len(parts) > 1 else ""
        active = blitz.active(user["id"])
        if not active:
            if rest:
                return "Kein laufender Blitz. Starte mit !blitz"
            rnd = blitz.start(user["id"], engine.ensure_user_row(user["id"])["level_warmup"])
            return f"⚡ Blitz! 60 Sekunden – so viele Aufgaben wie möglich.\n{rnd['task']['prompt']}\nAntworte mit: !blitz <lösung>"
        if not rest:
            return f"⚡ Blitz läuft – noch {int(active['deadline'] - db.now())} s, Punktestand {active['score']}."
        res = blitz.answer(user["id"], active["id"], rest)
        if res.get("ended"):
            best = blitz.best(user["id"])
            return f"⚡ Blitz vorbei! {res['score']} Punkte. Best: {best}"
        nxt = res.get("next")
        return f"{'✅' if res['correct'] else '❌'} {res['score']} Punkte · noch {res['remaining_seconds']} s\n{nxt['prompt'] if nxt else ''}"

    if low in ("!formeln", "!formula", "!formulas"):
        cards = formulas.unlocked_for_user(user["id"])
        if not cards:
            return "Noch keine Formel-Karten freigeschaltet – beantworte Aufgaben, dann sammeln sie sich an."
        out = ["📐 Dein Spickzettel:"]
        for c in cards:
            out.append(f"{c['title']}: {c['formula']}\n   Beispiel: {c['example']}")
        return "\n".join(out)

    if low.startswith("!reminder"):
        arg = low.split(None, 1)[1].strip() if len(low.split(None, 1)) > 1 else ""
        if arg in ("off", "aus", "0"):
            db.execute("UPDATE users SET notify_evening=0 WHERE id=?", (user["id"],))
            return "Abend-Erinnerung ausgeschaltet."
        if arg in ("on", "an", "1"):
            db.execute("UPDATE users SET notify_evening=1 WHERE id=?", (user["id"],))
            return "Abend-Erinnerung eingeschaltet."
        cur = "an" if int(user.get("notify_evening", 1) or 0) else "aus"
        return f"Abend-Erinnerung ist {cur}. Nutze: !reminder on / !reminder off"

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

    # plain answer -> an open practice task takes priority (the user asked for it via !extra)
    prac = state.get("practice")
    if prac and prac["status"] == "open" and _next_task(prac):
        reply, _ = _answer_lesson(user, prac, text)
        return reply

    # plain answer -> next open lesson in order warmup, equation, challenge
    for kind in ("warmup", "equation", "challenge"):
        lesson = _open_lesson_for_kind(state, kind)
        if lesson["status"] != "done" and _next_task(lesson):
            reply, _ = _answer_lesson(user, lesson, text)
            return reply
    prac = state.get("practice")
    if prac and prac["status"] == "open" and _next_task(prac):
        reply, _ = _answer_lesson(user, prac, text)
        return reply
    return ("Alles für heute erledigt! 🎉 Morgen gibt's neue Aufgaben. Wenn du noch üben willst: !extra\n"
            + _status_footer(user["id"]))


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
