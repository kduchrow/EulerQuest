"""Tests for blitz mode (issue #14, 60-second arithmetic sprint)."""
import json
import os
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import blitz, db  # noqa: E402


class BlitzTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        blitz.ensure_schema()
        cols = {r["name"] for r in db.query("PRAGMA table_info(users)")}
        if "blitz_best" not in cols:
            db.execute("ALTER TABLE users ADD COLUMN blitz_best INTEGER NOT NULL DEFAULT 0")
        self.user_id = self._new_user()

    def _new_user(self, username=None, blitz_best=0):
        name = username or ("blitz" + uuid.uuid4().hex[:10])
        cur = db.execute(
            "INSERT INTO users(username, blitz_best, created_at) VALUES(?,?,?)",
            (name, blitz_best, db.now()),
        )
        return cur.lastrowid

    def _pool(self, round_id):
        row = db.one("SELECT pool FROM blitz_rounds WHERE id=?", (round_id,))
        return json.loads(row["pool"])

    def test_start_hides_answer_and_fixes_deadline_and_pool(self):
        res = blitz.start(self.user_id, level=1, now=1000)
        self.assertEqual(set(res), {"id", "deadline", "seconds", "score", "task"})
        self.assertEqual(res["deadline"], 1060)
        self.assertEqual(res["seconds"], 60)
        self.assertEqual(res["score"], 0)
        self.assertEqual(set(res["task"]), {"prompt", "kind"})
        self.assertNotIn("answer", res["task"])
        self.assertNotIn("answer", res)
        self.assertNotIn("expected", res)
        self.assertNotIn("expected", res["task"])

        pool = self._pool(res["id"])
        self.assertEqual(len(pool), blitz.POOL_SIZE)
        self.assertEqual(len(pool), 60)
        for task in pool:
            self.assertIn("prompt", task)
            self.assertIn("answer", task)
            self.assertIn("kind", task)
        self.assertEqual(res["task"]["prompt"], pool[0]["prompt"])
        self.assertEqual(res["task"]["kind"], pool[0]["kind"])
        # the serialized response must not carry an answer field
        self.assertNotIn('"answer"', json.dumps(res))

        row = db.one("SELECT * FROM blitz_rounds WHERE id=?", (res["id"],))
        self.assertEqual(row["user_id"], self.user_id)
        self.assertEqual(row["started_at"], 1000)
        self.assertEqual(row["deadline"], 1060)
        self.assertIsNone(row["ended_at"])
        self.assertEqual(row["cursor_pos"], 0)
        self.assertEqual(row["score"], 0)

    def test_scoring_and_wrong_answer_advances(self):
        started = blitz.start(self.user_id, level=1, now=1000)
        round_id = started["id"]
        pool = self._pool(round_id)

        first = blitz.answer(self.user_id, round_id, " " + str(pool[0]["answer"]) + " ", now=1005)
        self.assertTrue(first["correct"])
        self.assertIsNone(first["expected"])
        self.assertEqual(first["score"], 1)
        self.assertFalse(first["ended"])
        self.assertEqual(first["remaining_seconds"], 55)

        second = blitz.answer(self.user_id, round_id, "keine zahl", now=1006)
        self.assertFalse(second["correct"])
        self.assertEqual(second["expected"], str(pool[1]["answer"]))
        self.assertEqual(second["score"], 1)
        self.assertFalse(second["ended"])
        self.assertEqual(second["remaining_seconds"], 54)

        third = blitz.answer(self.user_id, round_id, str(pool[2]["answer"]), now=1007)
        self.assertTrue(third["correct"])
        self.assertEqual(third["score"], 2)
        self.assertFalse(third["ended"])

        row = db.one("SELECT * FROM blitz_rounds WHERE id=?", (round_id,))
        self.assertEqual(row["cursor_pos"], 3)
        self.assertEqual(row["score"], 2)
        self.assertIsNone(row["ended_at"])

    def test_timeboxing_finalizes_and_updates_best(self):
        started = blitz.start(self.user_id, level=1, now=2000)
        round_id = started["id"]
        pool = self._pool(round_id)
        ok = blitz.answer(self.user_id, round_id, str(pool[0]["answer"]), now=2005)
        self.assertTrue(ok["correct"])
        self.assertEqual(blitz.best(self.user_id), 0)  # not finalized yet

        late = blitz.answer(self.user_id, round_id, str(pool[1]["answer"]), now=2060)
        self.assertFalse(late["correct"])
        self.assertIsNone(late["expected"])
        self.assertEqual(late["score"], 1)  # late answer is not scored
        self.assertTrue(late["ended"])
        self.assertEqual(late["remaining_seconds"], 0)

        row = db.one("SELECT * FROM blitz_rounds WHERE id=?", (round_id,))
        self.assertEqual(row["ended_at"], 2060)
        self.assertEqual(row["score"], 1)
        self.assertEqual(row["cursor_pos"], 1)
        self.assertEqual(blitz.best(self.user_id), 1)

        # an already-ended round stays ended and does not score again
        again = blitz.answer(self.user_id, round_id, str(pool[1]["answer"]), now=2061)
        self.assertTrue(again["ended"])
        self.assertEqual(again["score"], 1)
        self.assertIsNone(again["expected"])
        row = db.one("SELECT * FROM blitz_rounds WHERE id=?", (round_id,))
        self.assertEqual(row["ended_at"], 2060)
        self.assertEqual(row["cursor_pos"], 1)

        # a better later run raises the best score
        second = blitz.start(self.user_id, level=1, now=3000)
        pool2 = self._pool(second["id"])
        for i in range(3):
            res = blitz.answer(self.user_id, second["id"], str(pool2[i]["answer"]), now=3001)
            self.assertTrue(res["correct"])
        end = blitz.answer(self.user_id, second["id"], str(pool2[3]["answer"]), now=3060)
        self.assertTrue(end["ended"])
        self.assertEqual(end["score"], 3)
        self.assertEqual(blitz.best(self.user_id), 3)

        # a worse run never lowers the stored best
        third = blitz.start(self.user_id, level=1, now=4000)
        end3 = blitz.answer(self.user_id, third["id"], "x", now=4060)
        self.assertTrue(end3["ended"])
        self.assertEqual(blitz.best(self.user_id), 3)

    def test_pool_exhaustion_ends_round(self):
        started2 = blitz.start(self.user_id, level=1, now=6000)
        pool2 = self._pool(started2["id"])
        self.assertEqual(len(pool2), 60)

        final = None
        for i, task in enumerate(pool2):
            final = blitz.answer(self.user_id, started2["id"], str(task["answer"]), now=6000)
            self.assertTrue(final["correct"])
            if i < 59:
                self.assertFalse(final["ended"])
        self.assertIsNotNone(final)
        self.assertTrue(final["ended"])
        self.assertEqual(final["score"], 60)
        self.assertEqual(final["remaining_seconds"], 60)

        row2 = db.one("SELECT * FROM blitz_rounds WHERE id=?", (started2["id"],))
        self.assertEqual(row2["cursor_pos"], 60)
        self.assertEqual(row2["score"], 60)
        self.assertIsNotNone(row2["ended_at"])
        self.assertEqual(blitz.best(self.user_id), 60)

        extra = blitz.answer(self.user_id, started2["id"], "1", now=6001)
        self.assertTrue(extra["ended"])
        self.assertEqual(extra["score"], 60)
        self.assertIsNone(extra["expected"])
        row2 = db.one("SELECT * FROM blitz_rounds WHERE id=?", (started2["id"],))
        self.assertEqual(row2["cursor_pos"], 60)

    def test_foreign_user_and_unknown_round_raise(self):
        started = blitz.start(self.user_id, level=1, now=7000)
        other = self._new_user()
        with self.assertRaises(ValueError):
            blitz.answer(other, started["id"], "1", now=7001)
        with self.assertRaises(ValueError):
            blitz.answer(self.user_id, "b_does_not_exist", "1", now=7001)
        with self.assertRaises(ValueError):
            blitz.answer(other, "b_does_not_exist", "1", now=7001)

        # untouched: the owner can still answer their own round
        pool = self._pool(started["id"])
        res = blitz.answer(self.user_id, started["id"], str(pool[0]["answer"]), now=7002)
        self.assertTrue(res["correct"])
        self.assertEqual(res["score"], 1)

    def test_active_round(self):
        self.assertIsNone(blitz.active(self.user_id, now=10000))
        started = blitz.start(self.user_id, level=1, now=10000)
        found = blitz.active(self.user_id, now=10000)
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], started["id"])
        self.assertEqual(found["deadline"], 10060)
        self.assertEqual(found["score"], 0)
        self.assertEqual(found["task"]["prompt"], started["task"]["prompt"])
        self.assertNotIn("answer", found["task"])
        self.assertIsNotNone(blitz.active(self.user_id, now=10059))
        self.assertIsNone(blitz.active(self.user_id, now=10060))

        # most recent wins; cursor moves the active task
        pool = self._pool(started["id"])
        blitz.answer(self.user_id, started["id"], str(pool[0]["answer"]), now=10001)
        newer = blitz.start(self.user_id, level=1, now=10002)
        latest = blitz.active(self.user_id, now=10003)
        self.assertEqual(latest["id"], newer["id"])
        self.assertEqual(latest["task"]["prompt"], newer["task"]["prompt"])

        # ended rounds are never active
        blitz.answer(self.user_id, newer["id"], "x", now=10062)
        blitz.answer(self.user_id, started["id"], "x", now=10062)
        self.assertIsNone(blitz.active(self.user_id, now=10062))

        # active rounds of other users are not visible
        other = self._new_user()
        self.assertIsNone(blitz.active(other, now=10000))

    def test_leaderboard_order_and_filters(self):
        suffix = uuid.uuid4().hex[:6]
        low = self._new_user("lb_low_" + suffix, blitz_best=3)
        high_b = self._new_user("lb_b_" + suffix, blitz_best=9)
        high_a = self._new_user("lb_a_" + suffix, blitz_best=9)
        deleted = self._new_user("lb_del_" + suffix, blitz_best=50)
        zero = self._new_user("lb_zero_" + suffix, blitz_best=0)
        db.execute("UPDATE users SET deleted_at=? WHERE id=?", (db.now(), deleted))

        rows = blitz.leaderboard()
        names = [r["name"] for r in rows]
        self.assertIn("lb_a_" + suffix, names)
        self.assertIn("lb_b_" + suffix, names)
        self.assertIn("lb_low_" + suffix, names)
        self.assertNotIn("lb_del_" + suffix, names)
        self.assertNotIn("lb_zero_" + suffix, names)
        points = [r["points"] for r in rows]
        self.assertEqual(points, sorted(points, reverse=True))
        idx_a = names.index("lb_a_" + suffix)
        idx_b = names.index("lb_b_" + suffix)
        self.assertLess(idx_a, idx_b)  # tie broken by name
        self.assertLess(idx_b, names.index("lb_low_" + suffix))
        for row in rows:
            self.assertEqual(set(row), {"name", "points"})
            self.assertGreater(row["points"], 0)

        top = blitz.leaderboard(limit=2)
        self.assertEqual(len(top), 2)
        self.assertTrue(all(r["points"] == 9 for r in top))

        self.assertEqual(blitz.best(high_b), 9)
        self.assertEqual(blitz.best(zero), 0)
        self.assertEqual(blitz.best(low), 3)
        self.assertEqual(blitz.best(123456789), 0)


if __name__ == "__main__":
    unittest.main()
