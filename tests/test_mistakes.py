"""Tests for the mistake notebook (spaced repetition, issue #9)."""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import db, mistakes  # noqa: E402

DAY = 86400


def _task(prompt="7 + 8", answer="15", kind="int", meta=None, explanation="7 + 8 = 15."):
    return {
        "prompt": prompt,
        "answer": answer,
        "kind": kind,
        "meta": {} if meta is None else meta,
        "explanation": explanation,
    }


class MistakeTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        mistakes.ensure_schema()
        db.execute("DELETE FROM mistakes")

    def test_record_dedupes_same_prompt_and_answer(self):
        first = mistakes.record(1, _task(), now=1000)
        second = mistakes.record(1, _task(), now=5000)
        self.assertEqual(first, second)
        rows = db.query("SELECT * FROM mistakes WHERE user_id=1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["first_wrong_at"], 1000)
        self.assertEqual(rows[0]["due_at"], 5000 + 2 * DAY)
        self.assertEqual(rows[0]["box"], 0)
        self.assertEqual(rows[0]["cleared"], 0)
        self.assertIsNone(rows[0]["last_attempt_at"])

    def test_progression_2_7_30_and_clearing(self):
        t0 = 10000
        mid = mistakes.record(1, _task(), now=t0)
        row = db.one("SELECT * FROM mistakes WHERE id=?", (mid,))
        self.assertEqual(row["due_at"], t0 + 2 * DAY)

        first = mistakes.answer(1, mid, "15", now=t0 + 2 * DAY)
        self.assertTrue(first["correct"])
        self.assertEqual(first["box"], 1)
        self.assertEqual(first["due_at"], t0 + 2 * DAY + 7 * DAY)
        self.assertFalse(first["cleared"])

        second = mistakes.answer(1, mid, "15", now=t0 + 2 * DAY + 7 * DAY)
        self.assertEqual(second["box"], 2)
        self.assertEqual(second["due_at"], t0 + 2 * DAY + 7 * DAY + 30 * DAY)
        self.assertFalse(second["cleared"])

        third = mistakes.answer(1, mid, "15", now=t0 + 2 * DAY + 7 * DAY + 30 * DAY)
        self.assertEqual(third["box"], 3)
        self.assertTrue(third["cleared"])
        self.assertIsNone(third["due_at"])
        self.assertEqual(third["expected"], "15")
        self.assertEqual(third["explanation"], "7 + 8 = 15.")

        row = db.one("SELECT * FROM mistakes WHERE id=?", (mid,))
        self.assertEqual(row["cleared"], 1)
        self.assertEqual(row["last_attempt_at"], t0 + 2 * DAY + 7 * DAY + 30 * DAY)
        self.assertEqual(mistakes.due_count(1, now=t0 + 100 * DAY), 0)

    def test_wrong_answer_resets_box_and_due(self):
        t0 = 20000
        mid = mistakes.record(1, _task(), now=t0)
        mistakes.answer(1, mid, "15", now=t0 + 2 * DAY)
        mistakes.answer(1, mid, "15", now=t0 + 9 * DAY)
        self.assertEqual(db.one("SELECT box FROM mistakes WHERE id=?", (mid,))["box"], 2)

        wrong_at = t0 + 50 * DAY
        res = mistakes.answer(1, mid, "99", now=wrong_at)
        self.assertFalse(res["correct"])
        self.assertEqual(res["box"], 0)
        self.assertEqual(res["due_at"], wrong_at + 2 * DAY)
        self.assertFalse(res["cleared"])
        row = db.one("SELECT * FROM mistakes WHERE id=?", (mid,))
        self.assertEqual(row["box"], 0)
        self.assertEqual(row["due_at"], wrong_at + 2 * DAY)
        self.assertEqual(row["last_attempt_at"], wrong_at)

    def test_due_count_excludes_future_and_cleared(self):
        t0 = 30000
        soon = mistakes.record(1, _task(prompt="1 + 1", answer="2"), now=t0 - 5 * DAY)
        later = mistakes.record(1, _task(prompt="2 + 2", answer="4"), now=t0)
        cleared = mistakes.record(1, _task(prompt="3 + 3", answer="6"), now=t0 - 5 * DAY)
        for _ in range(3):
            mistakes.answer(1, cleared, "6", now=t0)

        self.assertEqual(mistakes.due_count(1, now=t0), 1)
        due = mistakes.due(1, now=t0)
        self.assertEqual([r["id"] for r in due], [soon])
        self.assertEqual(due[0]["prompt"], "1 + 1")

        self.assertEqual(mistakes.due_count(1, now=t0 + 2 * DAY), 2)
        ids = [r["id"] for r in mistakes.due(1, now=t0 + 2 * DAY)]
        self.assertEqual(ids, [soon, later])
        self.assertEqual(len(mistakes.due(1, limit=1, now=t0 + 2 * DAY)), 1)
        self.assertEqual(mistakes.due_count(2, now=t0 + 2 * DAY), 0)

    def test_foreign_user_raises(self):
        mid = mistakes.record(1, _task(), now=40000)
        with self.assertRaises(ValueError):
            mistakes.answer(2, mid, "15", now=40000)
        with self.assertRaises(ValueError):
            mistakes.answer(1, 999999, "15", now=40000)
        # the entry stays untouched by the rejected attempt
        row = db.one("SELECT * FROM mistakes WHERE id=?", (mid,))
        self.assertEqual(row["last_attempt_at"], None)
        self.assertEqual(row["box"], 0)

    def test_meta_json_roundtrip(self):
        task = _task(prompt="x + y = ?", answer="x=2, y=3", kind="system", meta={"x": 2, "y": 3})
        mid = mistakes.record(1, task, now=50000)
        due = mistakes.due(1, now=50000 + 3 * DAY)
        self.assertEqual(len(due), 1)
        self.assertIsInstance(due[0]["meta"], dict)
        self.assertEqual(due[0]["meta"], {"x": 2, "y": 3})

        mid2 = mistakes.record(2, _task(prompt="p", answer="q", kind="system"), now=50000)
        db.execute(
            "UPDATE mistakes SET meta=? WHERE id=?",
            (json.dumps({"x": 5, "y": -1}), mid2),
        )
        res = mistakes.answer(2, mid2, "x=5, y=-1", now=50000 + 2 * DAY)
        self.assertTrue(res["correct"])

        mid3 = mistakes.record(
            3,
            {"prompt": "frac", "answer": "1/2", "kind": "rational", "meta": '{"a": 1}', "explanation": ""},
            now=50000,
        )
        row = db.one("SELECT meta FROM mistakes WHERE id=?", (mid3,))
        self.assertEqual(json.loads(row["meta"]), {"a": 1})


if __name__ == "__main__":
    unittest.main()
