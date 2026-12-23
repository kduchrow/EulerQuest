"""Topic mastery (issue #10): per-topic accuracy and recency-weighted skill score.

Aggregates completed answers (``tasks.correct IS NOT NULL``) over a user's
lessons. A task belongs to a topic if the ``tasks.topic`` column carries one;
otherwise the task's ``kind`` is mapped onto the closest skill-map topic.
"""
from . import db

SCHEMA = ""

# Ordered skill map: (topic id, German label). Order is the display order.
TOPICS = (
    ("arithmetic", "Aufwärmen & Rechnen"),
    ("fractions", "Brüche & Dezimal"),
    ("percentages", "Prozente & Zinsen"),
    ("linear", "Lineare Gleichungen"),
    ("quadratic", "Quadratische Gleichungen"),
    ("systems", "Gleichungssysteme"),
    ("sequences", "Folgen"),
    ("word", "Sachaufgaben"),
    ("applied", "Anwendungen"),
)

LABELS = {topic_id: label for topic_id, label in TOPICS}
_ORDER = {topic_id: i for i, (topic_id, _label) in enumerate(TOPICS)}

# Task kinds that exist today, mapped onto a skill-map topic.
_KIND_TOPIC = {
    "int": "arithmetic",
    "rational": "arithmetic",
    "quadratic": "quadratic",
    "system": "systems",
    "numeric": "sequences",
}

RECENCY_WINDOW_DAYS = 30.0


def ensure_schema():
    """Nothing to create: topics live on existing tasks columns."""
    return None


def task_topic(task_kind):
    """Fallback topic for a task kind (None when the kind has no topic)."""
    if not task_kind:
        return None
    return _KIND_TOPIC.get(str(task_kind))


def _has_topic_column():
    """True when the tasks table already carries the optional ``topic`` column."""
    cols = {row["name"] for row in db.query("PRAGMA table_info(tasks)")}
    return "topic" in cols


def _recency_factor(recency_days):
    if recency_days is None:
        return 0.0
    return max(0.0, min(1.0, 1.0 - (recency_days / RECENCY_WINDOW_DAYS)))


def mastery(user_id):
    """Topic id -> stats for one user, in TOPICS order."""
    use_topic = _has_topic_column()
    select_topic = "t.topic AS topic, " if use_topic else "NULL AS topic, "
    group_by = "t.topic, t.kind" if use_topic else "t.kind"
    rows = db.query(
        "SELECT " + select_topic +
        "t.kind AS kind, COUNT(*) AS n, COALESCE(SUM(t.correct), 0) AS c, "
        "MAX(t.answered_at) AS last_at "
        "FROM tasks t JOIN lessons l ON l.id = t.lesson_id "
        "WHERE l.user_id=? AND t.correct IS NOT NULL "
        "GROUP BY " + group_by,
        (user_id,),
    )

    agg = {}
    for row in rows:
        topic = (row.get("topic") or "").strip() if use_topic else ""
        if not topic:
            topic = task_topic(row["kind"])
        if not topic or topic not in LABELS:
            continue
        bucket = agg.setdefault(topic, {"answered": 0, "correct": 0, "last_at": None})
        bucket["answered"] += int(row["n"] or 0)
        bucket["correct"] += int(row["c"] or 0)
        last_at = row.get("last_at")
        if last_at is not None and (bucket["last_at"] is None or last_at > bucket["last_at"]):
            bucket["last_at"] = int(last_at)

    now = db.now()
    out = {}
    for topic_id, _label in TOPICS:
        bucket = agg.get(topic_id)
        answered = bucket["answered"] if bucket else 0
        correct = bucket["correct"] if bucket else 0
        accuracy = round(100.0 * correct / answered, 1) if answered else None
        recency_days = None
        if bucket and bucket["last_at"] is not None:
            recency_days = round(max(0.0, (now - bucket["last_at"]) / 86400.0), 1)
        if accuracy is None:
            score = 0
        else:
            score = round(accuracy * (0.7 + 0.3 * _recency_factor(recency_days)))
            score = max(0, min(100, score))
        out[topic_id] = {
            "label": LABELS[topic_id],
            "answered": answered,
            "correct": correct,
            "accuracy": accuracy,
            "mastery": score,
            "recency_days": recency_days,
        }
    return out


def weakest(user_id, n=3):
    """Topic ids with answers, weakest mastery first (ties: fewer answers first)."""
    stats = mastery(user_id)
    ranked = [
        topic_id
        for topic_id, row in stats.items()
        if row["answered"] > 0
    ]
    ranked.sort(key=lambda topic_id: (
        stats[topic_id]["mastery"],
        stats[topic_id]["answered"],
        _ORDER.get(topic_id, 999),
    ))
    if n is None:
        return ranked
    return ranked[:max(0, int(n))]


def _fmt_pct(value):
    if value is None:
        return "–"
    return "%g" % value


def chat_summary(user_id):
    """German chat lines per topic with data, in TOPICS order."""
    stats = mastery(user_id)
    lines = []
    for topic_id, _label in TOPICS:
        row = stats[topic_id]
        if not row["answered"]:
            continue
        lines.append(
            "📊 %s: %s %% (%d/%d)"
            % (row["label"], _fmt_pct(row["accuracy"]), row["correct"], row["answered"])
        )
    return lines
