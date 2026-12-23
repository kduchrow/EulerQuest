"""Tests for achievements + Euler accessories (issue #11)."""
import os
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import db, trophies  # noqa: E402


class TrophyTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        trophies.ensure_schema()
        self.user_id = self._new_user()

    def _new_user(self, best_streak=0):
        username = "trophy" + uuid.uuid4().hex[:10]
        cur = db.execute(
            "INSERT INTO users(username, best_streak, created_at) VALUES(?,?,?)",
            (username, best_streak, db.now()),
        )
        return cur.lastrowid

    def _day(self, day, completed=1, user_id=None):
        db.execute(
            "INSERT OR REPLACE INTO days(user_id, day, completed, created_at) VALUES(?,?,?,?)",
            (user_id or self.user_id, day, completed, db.now()),
        )

    def _lesson(self, kind, day="2026-01-01", status="done", level=1, user_id=None):
        lesson_id = "l_" + uuid.uuid4().hex[:12]
        db.execute(
            "INSERT INTO lessons(id, user_id, day, kind, level, status, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (lesson_id, user_id or self.user_id, day, kind, level, status, db.now()),
        )
        return lesson_id

    def _task(self, lesson_id, seq=1, correct=1):
        db.execute(
            "INSERT INTO tasks(lesson_id, seq, prompt, answer, kind, meta, explanation, "
            "correct, answered_at, points) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (lesson_id, seq, "p", "a", "int", "{}", "", correct, 1, 0),
        )

    def test_fresh_user_has_nothing(self):
        self.assertEqual(trophies.check_and_award(self.user_id), [])
        self.assertEqual(trophies.list_for_user(self.user_id), [])
        self.assertIsNone(trophies.accessory_for(self.user_id))
        # an unfinished day does not count either
        self._day("2026-01-01", completed=0)
        self.assertEqual(trophies.check_and_award(self.user_id), [])
        self.assertEqual(trophies.list_for_user(self.user_id), [])

    def test_first_flame_awarded_exactly_once(self):
        self._day("2026-01-01")
        self.assertEqual(trophies.check_and_award(self.user_id), ["first_flame"])
        self.assertEqual(trophies.check_and_award(self.user_id), [])
        rows = db.query("SELECT * FROM achievements WHERE user_id=?", (self.user_id,))
        self.assertEqual([r["code"] for r in rows], ["first_flame"])

    def test_streak_thresholds(self):
        db.execute("UPDATE users SET best_streak=6 WHERE id=?", (self.user_id,))
        self.assertNotIn("streak_7", trophies.check_and_award(self.user_id))
        db.execute("UPDATE users SET best_streak=7 WHERE id=?", (self.user_id,))
        self.assertEqual(trophies.check_and_award(self.user_id), ["streak_7"])
        db.execute("UPDATE users SET best_streak=29 WHERE id=?", (self.user_id,))
        self.assertEqual(trophies.check_and_award(self.user_id), [])
        db.execute("UPDATE users SET best_streak=30 WHERE id=?", (self.user_id,))
        self.assertEqual(trophies.check_and_award(self.user_id), ["streak_30"])

    def test_mission_threshold(self):
        for _ in range(9):
            self._lesson("mission", day="2026-01-01")
        self._lesson("mission", day="2026-01-01", status="open")
        self.assertEqual(trophies.check_and_award(self.user_id), [])
        self._lesson("mission", day="2026-01-01")
        self.assertEqual(trophies.check_and_award(self.user_id), ["mission_10"])

    def test_triple_day(self):
        self._lesson("warmup", day="2026-01-02")
        self._lesson("equation", day="2026-01-02")
        self._lesson("challenge", day="2026-01-02", status="open")
        self.assertEqual(trophies.check_and_award(self.user_id), [])
        self._lesson("challenge", day="2026-01-02")
        self.assertEqual(trophies.check_and_award(self.user_id), ["triple_day"])

    def test_comeback_gap(self):
        self._day("2026-01-01")
        self._day("2026-01-07")  # 6 day gap: no comeback
        new = trophies.check_and_award(self.user_id)
        self.assertEqual(new, ["first_flame"])

        other = self._new_user()
        self._day("2026-01-01", user_id=other)
        self._day("2026-01-08", user_id=other)  # 7 day gap: comeback
        new2 = trophies.check_and_award(other)
        self.assertIn("comeback", new2)

    def test_marathon_threshold(self):
        lesson_id = self._lesson("warmup", day="2026-02-01", status="open")
        conn = db.connect()
        sql = (
            "INSERT INTO tasks(lesson_id, seq, prompt, answer, kind, meta, explanation, "
            "correct, answered_at, points) VALUES(?,?,?,?,?,?,?,?,?,?)"
        )
        conn.executemany(
            sql,
            [(lesson_id, i, "p", "a", "int", "{}", "", 1, 1, 0) for i in range(1, 1000)],
        )
        conn.commit()
        self.assertNotIn("marathon", trophies.check_and_award(self.user_id))
        self._task(lesson_id, seq=1000, correct=1)
        self.assertIn("marathon", trophies.check_and_award(self.user_id))

    def test_list_for_user_only_earned_and_ordered(self):
        self._day("2026-01-01")
        self.assertEqual(trophies.check_and_award(self.user_id, now=100), ["first_flame"])
        db.execute("UPDATE users SET best_streak=7 WHERE id=?", (self.user_id,))
        self.assertEqual(trophies.check_and_award(self.user_id, now=200), ["streak_7"])
        items = trophies.list_for_user(self.user_id)
        self.assertEqual([i["code"] for i in items], ["first_flame", "streak_7"])
        self.assertEqual([i["earned_at"] for i in items], [100, 200])
        for item in items:
            self.assertEqual(set(item), {"code", "title", "description", "earned_at"})
            self.assertTrue(item["title"])
            self.assertTrue(item["description"])
        self.assertEqual(trophies.list_for_user(other_user := self._new_user()), [])
        self.assertIsInstance(other_user, int)

    def test_percent_pro_rule_and_missing_column(self):
        lesson_id = self._lesson("warmup", day="2026-03-01", status="open")
        # without a topic column the rule is skipped gracefully
        for i in range(1, 26):
            self._task(lesson_id, seq=i, correct=1)
        self.assertNotIn("percent_pro", trophies.check_and_award(self.user_id))

        cols = {r["name"] for r in db.query("PRAGMA table_info(tasks)")}
        if "topic" not in cols:
            db.execute("ALTER TABLE tasks ADD COLUMN topic TEXT")
        self.assertNotIn("percent_pro", trophies.check_and_award(self.user_id))  # NULL topics

        seq = 100
        for _ in range(5):  # wrong percentage tasks must not count
            seq += 1
            self._task(lesson_id, seq=seq, correct=0)
            db.execute("UPDATE tasks SET topic='percentages' WHERE lesson_id=? AND seq=?", (lesson_id, seq))
        for _ in range(10):  # other topic must not count
            seq += 1
            self._task(lesson_id, seq=seq, correct=1)
            db.execute("UPDATE tasks SET topic='fractions' WHERE lesson_id=? AND seq=?", (lesson_id, seq))
        for _ in range(19):
            seq += 1
            self._task(lesson_id, seq=seq, correct=1)
            db.execute("UPDATE tasks SET topic='percentages' WHERE lesson_id=? AND seq=?", (lesson_id, seq))
        self.assertNotIn("percent_pro", trophies.check_and_award(self.user_id))
        seq += 1
        self._task(lesson_id, seq=seq, correct=1)
        db.execute("UPDATE tasks SET topic='percentages' WHERE lesson_id=? AND seq=?", (lesson_id, seq))
        self.assertEqual(trophies.check_and_award(self.user_id), ["percent_pro"])

    def test_schema_and_award_idempotent(self):
        trophies.ensure_schema()
        self._day("2026-01-01")
        self.assertEqual(trophies.check_and_award(self.user_id), ["first_flame"])
        trophies.ensure_schema()
        self.assertEqual(trophies.check_and_award(self.user_id), [])
        rows = db.query("SELECT code FROM achievements WHERE user_id=?", (self.user_id,))
        self.assertEqual([r["code"] for r in rows], ["first_flame"])
        self.assertEqual(len(trophies.list_for_user(self.user_id)), 1)

    def test_accessories(self):
        self.assertGreaterEqual(len(trophies.ACCESSORIES), 3)
        codes = {a["code"] for a in trophies.ACHIEVEMENTS}
        acc_codes = [a["code"] for a in trophies.ACCESSORIES]
        self.assertEqual(len(acc_codes), len(set(acc_codes)))
        for acc in trophies.ACCESSORIES:
            self.assertEqual(set(acc), {"code", "title", "requires"})
            self.assertIn(acc["requires"], codes)
        # streak_7 alone unlocks goggles
        streak_user = self._new_user(best_streak=7)
        self.assertEqual(trophies.check_and_award(streak_user), ["streak_7"])
        self.assertEqual(trophies.accessory_for(streak_user), "goggles")
        # a first flame (earlier in ACHIEVEMENTS order) takes precedence
        self._day("2026-01-01", user_id=streak_user)
        self.assertIn("first_flame", trophies.check_and_award(streak_user))
        self.assertEqual(trophies.accessory_for(streak_user), "cap")

        self._day("2026-01-01")
        trophies.check_and_award(self.user_id)
        self.assertEqual(trophies.accessory_for(self.user_id), "cap")


if __name__ == "__main__":
    unittest.main()
