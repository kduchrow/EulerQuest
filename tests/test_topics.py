"""Tests for topic mastery (skill map aggregation, issue #10)."""
import os
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import db, topics  # noqa: E402


class TopicTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    # ------------------------------------------------------------ helpers
    def _user(self):
        name = "topic" + uuid.uuid4().hex[:10]
        db.execute(
            "INSERT INTO users(username, pw_hash, pw_salt, created_at) VALUES(?,?,?,?)",
            (name, "x", "y", db.now()),
        )
        return db.one("SELECT id FROM users WHERE username=?", (name,))["id"]

    def _lesson(self, user_id, kind="warmup"):
        lesson_id = "l_" + uuid.uuid4().hex[:10]
        db.execute(
            "INSERT INTO lessons(id, user_id, day, kind, level, status, created_at) VALUES(?,?,?,?,?,?,?)",
            (lesson_id, user_id, "2026-01-01", kind, 1, "open", db.now()),
        )
        return lesson_id

    def _task(self, lesson_id, seq, kind, correct, topic=None, answered_at=None):
        cols = ["lesson_id", "seq", "prompt", "answer", "kind", "correct", "answered_at"]
        vals = [lesson_id, seq, "p%d" % seq, "a", kind, correct,
                db.now() if (answered_at is None and correct is not None) else answered_at]
        if topic is not None:
            cols.append("topic")
            vals.append(topic)
        db.execute(
            "INSERT INTO tasks(%s) VALUES(%s)" % (", ".join(cols), ", ".join("?" for _ in cols)),
            tuple(vals),
        )

    def _ensure_topic_column(self):
        cols = {r["name"] for r in db.query("PRAGMA table_info(tasks)")}
        if "topic" in cols:
            return True
        try:
            db.execute("ALTER TABLE tasks ADD COLUMN topic TEXT")
            return True
        except Exception:  # noqa: BLE001 - schema without topic support: skip that case
            return False

    # -------------------------------------------------------------- tests
    def test_task_topic_fallback_mapping(self):
        self.assertEqual(topics.task_topic("int"), "arithmetic")
        self.assertEqual(topics.task_topic("rational"), "arithmetic")
        self.assertEqual(topics.task_topic("quadratic"), "quadratic")
        self.assertEqual(topics.task_topic("system"), "systems")
        self.assertEqual(topics.task_topic("numeric"), "sequences")
        self.assertIsNone(topics.task_topic("unbekannt"))
        self.assertIsNone(topics.task_topic(None))

    def test_topics_are_ordered_and_labelled(self):
        ids = [t[0] for t in topics.TOPICS]
        self.assertEqual(ids, ["arithmetic", "fractions", "percentages", "linear",
                               "quadratic", "systems", "sequences", "word", "applied"])
        self.assertEqual(topics.LABELS["arithmetic"], "Aufwärmen & Rechnen")
        self.assertEqual(topics.LABELS["percentages"], "Prozente & Zinsen")
        self.assertEqual(topics.ensure_schema(), None)

    def test_mastery_aggregates_with_kind_fallback(self):
        uid = self._user()
        lesson = self._lesson(uid)
        self._task(lesson, 1, "int", 1)
        self._task(lesson, 2, "int", 0)
        self._task(lesson, 3, "rational", 1)
        self._task(lesson, 4, "quadratic", 1)
        self._task(lesson, 5, "quadratic", 0)
        # unanswered task must not count
        self._task(lesson, 6, "int", None)

        stats = topics.mastery(uid)
        self.assertEqual(stats["arithmetic"]["answered"], 3)
        self.assertEqual(stats["arithmetic"]["correct"], 2)
        self.assertEqual(stats["arithmetic"]["accuracy"], 66.7)
        self.assertEqual(stats["quadratic"]["answered"], 2)
        self.assertEqual(stats["quadratic"]["correct"], 1)
        self.assertEqual(stats["quadratic"]["accuracy"], 50.0)
        self.assertEqual(stats["quadratic"]["label"], "Quadratische Gleichungen")
        self.assertEqual(stats["percentages"]["answered"], 0)
        self.assertIsNone(stats["percentages"]["accuracy"])
        self.assertEqual(stats["percentages"]["mastery"], 0)

    def test_mastery_uses_topic_column_when_present(self):
        if not self._ensure_topic_column():
            self.skipTest("tasks.topic Spalte nicht verfügbar")
        uid = self._user()
        lesson = self._lesson(uid, "challenge")
        self._task(lesson, 1, "int", 1, topic="percentages")
        self._task(lesson, 2, "int", 1, topic="percentages")
        self._task(lesson, 3, "int", 0, topic="percentages")
        self._task(lesson, 4, "int", 1, topic="percentages")
        self._task(lesson, 5, "int", 1, topic="percentages")

        stats = topics.mastery(uid)
        self.assertEqual(stats["percentages"]["answered"], 5)
        self.assertEqual(stats["percentages"]["correct"], 4)
        self.assertEqual(stats["percentages"]["accuracy"], 80.0)
        # topic column wins over the kind fallback
        self.assertEqual(stats["arithmetic"]["answered"], 0)

    def test_mastery_bounds_and_recency(self):
        fresh = self._user()
        lesson = self._lesson(fresh)
        for seq in range(1, 11):
            self._task(lesson, seq, "int", 1)
        stats = topics.mastery(fresh)
        self.assertGreaterEqual(stats["arithmetic"]["mastery"], 0)
        self.assertLessEqual(stats["arithmetic"]["mastery"], 100)
        self.assertEqual(stats["arithmetic"]["mastery"], 100)
        self.assertEqual(stats["arithmetic"]["recency_days"], 0.0)
        for row in stats.values():
            self.assertGreaterEqual(row["mastery"], 0)
            self.assertLessEqual(row["mastery"], 100)

        stale = self._user()
        lesson2 = self._lesson(stale)
        old = db.now() - int(45 * 86400)
        for seq in range(1, 11):
            self._task(lesson2, seq, "int", 1, answered_at=old)
        stats2 = topics.mastery(stale)
        self.assertAlmostEqual(stats2["arithmetic"]["recency_days"], 45.0, delta=0.5)
        # stale full accuracy decays to the 0.7 floor
        self.assertEqual(stats2["arithmetic"]["mastery"], 70)

    def test_weakest_ordering(self):
        uid = self._user()
        lesson = self._lesson(uid)
        seq = 1
        # arithmetic: 5/5 correct
        for _ in range(5):
            self._task(lesson, seq, "int", 1)
            seq += 1
        # quadratic: 2/5 correct
        for correct in (1, 1, 0, 0, 0):
            self._task(lesson, seq, "quadratic", correct)
            seq += 1
        # sequences: 3/5 correct
        for correct in (1, 1, 1, 0, 0):
            self._task(lesson, seq, "numeric", correct)
            seq += 1
        self._ensure_topic_column()
        self._task(lesson, seq, "int", 1, topic="percentages")
        seq += 1
        self._task(lesson, seq, "int", 1, topic="percentages")

        # percentages and arithmetic are both at 100 %: fewer answers (percentages) ranks weaker
        self.assertEqual(topics.weakest(uid, 3), ["quadratic", "sequences", "percentages"])
        self.assertEqual(topics.weakest(uid, 10), ["quadratic", "sequences", "percentages", "arithmetic"])
        self.assertEqual(topics.weakest(uid, 1), ["quadratic"])

    def test_weakest_tie_prefers_fewer_answers(self):
        uid = self._user()
        lesson = self._lesson(uid)
        # both 50 %, arithmetic has more answers -> quadratic (fewer) is weaker
        self._task(lesson, 1, "quadratic", 1)
        self._task(lesson, 2, "quadratic", 0)
        for i, ok in enumerate((1, 0, 1, 0), start=3):
            self._task(lesson, i, "int", ok)
        self.assertEqual(topics.weakest(uid, 2), ["quadratic", "arithmetic"])

    def test_chat_summary_format_and_order(self):
        uid = self._user()
        lesson = self._lesson(uid)
        seq = 1
        for _ in range(12):
            self._task(lesson, seq, "int", 1)
            seq += 1
        for _ in range(3):
            self._task(lesson, seq, "int", 0)
            seq += 1
        for _ in range(2):
            self._task(lesson, seq, "quadratic", 1)
            seq += 1

        lines = topics.chat_summary(uid)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], "📊 Aufwärmen & Rechnen: 80 % (12/15)")
        self.assertEqual(lines[1], "📊 Quadratische Gleichungen: 100 % (2/2)")

        empty = self._user()
        self.assertEqual(topics.chat_summary(empty), [])

    def test_user_isolation(self):
        one = self._user()
        two = self._user()
        l1 = self._lesson(one)
        l2 = self._lesson(two)
        self._task(l1, 1, "int", 1)
        self._task(l1, 2, "int", 1)
        self._task(l2, 1, "int", 0)
        self._task(l2, 2, "quadratic", 1)

        s1 = topics.mastery(one)
        self.assertEqual(s1["arithmetic"]["answered"], 2)
        self.assertEqual(s1["arithmetic"]["correct"], 2)
        self.assertEqual(s1["quadratic"]["answered"], 0)

        s2 = topics.mastery(two)
        self.assertEqual(s2["arithmetic"]["answered"], 1)
        self.assertEqual(s2["arithmetic"]["correct"], 0)
        self.assertEqual(s2["quadratic"]["answered"], 1)
        self.assertEqual(topics.weakest(one, 3), ["arithmetic"])
        self.assertEqual(topics.chat_summary(two), [
            "📊 Aufwärmen & Rechnen: 0 % (0/1)",
            "📊 Quadratische Gleichungen: 100 % (1/1)",
        ])


if __name__ == "__main__":
    unittest.main()
