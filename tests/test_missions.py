"""Tests for mission control (applied-math missions, issue #7)."""
import datetime
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import db, generators, missions  # noqa: E402

DAY = "2026-12-23"


class MissionTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        missions.ensure_schema()

    def test_schema_is_empty_noop(self):
        self.assertEqual(missions.SCHEMA, "")
        self.assertIsNone(missions.ensure_schema())

    def test_task_shape_and_required_meta(self):
        task = missions.generate_mission(5, 0, DAY)
        for key in ("prompt", "answer", "kind", "meta", "explanation", "topic", "why"):
            self.assertIn(key, task)
        self.assertEqual(task["kind"], "numeric")
        self.assertEqual(task["topic"], "applied")
        self.assertTrue(task["why"])
        self.assertTrue(task["explanation"])
        meta = task["meta"]
        for key in ("mission", "arc", "day_index", "outcome_ok", "outcome_bad_tpl"):
            self.assertIn(key, meta)
        self.assertIn(meta["mission"], missions.TEMPLATES)
        self.assertIn(meta["arc"], missions.ARCS)
        self.assertIn(meta["day_index"], (0, 1, 2))
        self.assertIn("{given}", meta["outcome_bad_tpl"])

    def test_deterministic_from_level_seed_day(self):
        first = missions.generate_mission(7, 123456789, DAY)
        second = missions.generate_mission(7, 123456789, DAY)
        self.assertEqual(first, second)
        self.assertEqual(first["meta"], second["meta"])
        self.assertEqual(first["prompt"], second["prompt"])
        self.assertEqual(first["answer"], second["answer"])

        other = missions.generate_mission(7, 123456789, "2026-12-26")
        self.assertNotEqual(first["meta"]["arc"], other["meta"]["arc"])

    def test_every_template_level_and_seed_grades_correct(self):
        seen = set()
        for level in range(1, 11):
            for seed in (0, 1, 2, 3, 4, 5, 17, 123456789):
                task = missions.generate_mission(level, seed, DAY)
                ok, normalized = generators.check_answer(task, task["answer"])
                self.assertTrue(ok, msg=f"level={level} seed={seed} template={task['meta']['mission']}")
                self.assertTrue(normalized)
                self.assertGreaterEqual(len(generators.parse_numbers(task["answer"])), 1)
                meta = task["meta"]
                arc_id, day_index = missions.arc_for_day(DAY)
                self.assertEqual(meta["arc"], arc_id)
                self.assertEqual(meta["day_index"], day_index)
                self.assertEqual(json.loads(json.dumps(meta)), meta)
                seen.add(meta["mission"])
        self.assertEqual(seen, set(missions.TEMPLATES))

    def test_level_clamped_to_range(self):
        for level in (0, 11, 99):
            task = missions.generate_mission(level, 4, DAY)
            self.assertTrue(generators.check_answer(task, task["answer"])[0])

    def test_explanations_show_formula_and_six_families(self):
        prompts = set()
        for seed in range(6):
            task = missions.generate_mission(6, seed, DAY)
            self.assertIn("=", task["explanation"])
            self.assertIn("Wofür brauchst du das?", task["explanation"])
            self.assertIn(task["why"], task["explanation"])
            prompts.add(task["meta"]["mission"])
        self.assertEqual(len(prompts), 6)
        self.assertEqual(len({missions.generate_mission(6, s, DAY)["prompt"] for s in range(6)}), 6)

    def test_arc_for_day_three_consecutive_days_same_arc(self):
        start = datetime.date(2026, 1, 1)
        while start.toordinal() % 3 != 0:
            start += datetime.timedelta(days=1)
        arc_id, day_index = missions.arc_for_day(start)
        self.assertEqual(day_index, 0)
        self.assertEqual(arc_id, missions.ARCS[(start.toordinal() // 3) % len(missions.ARCS)])
        indexes = []
        for offset in range(3):
            day = start + datetime.timedelta(days=offset)
            day_arc, idx = missions.arc_for_day(day.strftime("%Y-%m-%d"))
            self.assertEqual(day_arc, arc_id)
            indexes.append(idx)
        self.assertEqual(indexes, [0, 1, 2])
        next_arc, next_idx = missions.arc_for_day(start + datetime.timedelta(days=3))
        self.assertNotEqual(next_arc, arc_id)
        self.assertEqual(next_idx, 0)
        # date objects and strings agree
        self.assertEqual(missions.arc_for_day(start), missions.arc_for_day(start.strftime("%Y-%m-%d")))

    def test_generate_mission_uses_arc_of_day(self):
        start = datetime.date(2026, 1, 1)
        while start.toordinal() % 3 != 0:
            start += datetime.timedelta(days=1)
        task = missions.generate_mission(6, 42, start.strftime("%Y-%m-%d"))
        self.assertEqual(task["meta"]["arc"], missions.arc_for_day(start)[0])
        self.assertEqual(task["meta"]["day_index"], 0)
        next_day = start + datetime.timedelta(days=1)
        task2 = missions.generate_mission(6, 42, next_day.isoformat())
        self.assertEqual(task2["meta"]["arc"], task["meta"]["arc"])
        self.assertEqual(task2["meta"]["day_index"], 1)

    def test_day_none_uses_local_today(self):
        task = missions.generate_mission(4, 7)
        arc_id, day_index = missions.arc_for_day(missions.today())
        self.assertEqual(task["meta"]["arc"], arc_id)
        self.assertEqual(task["meta"]["day_index"], day_index)

    def test_outcome_text_contains_numbers(self):
        for seed in range(6):
            task = missions.generate_mission(5, seed, DAY)
            meta = task["meta"]
            good = missions.outcome_text(meta, task["answer"], True)
            self.assertEqual(good, meta["outcome_ok"])
            self.assertIn(task["answer"], good)
            bad = missions.outcome_text(meta, "999", False)
            self.assertIn("999", bad)
            self.assertNotIn("{", bad)
            self.assertNotIn("}", bad)

    def test_outcome_text_safe_fallback(self):
        self.assertEqual(
            missions.outcome_text({"outcome_bad_tpl": "Zu wenig: {given}."}, "7", False),
            "Zu wenig: 7.",
        )
        self.assertIn("7", missions.outcome_text({"outcome_bad_tpl": "Leider falsch."}, "7", False))
        self.assertIn("7", missions.outcome_text({}, "7", False))
        self.assertIn("7", missions.outcome_text(None, "7", False))
        self.assertTrue(missions.outcome_text({}, "7", True))
        self.assertIn("7", missions.outcome_text({"outcome_bad_tpl": "kaputt {weil"}, "7", False))

    def test_certificate_text_mentions_arc_and_user(self):
        self.assertEqual(missions.ARC_TITLES["rakete"], "Mission Rakete")
        for arc_id in missions.ARCS:
            text = missions.certificate_text("mira", arc_id, DAY)
            self.assertTrue(text.startswith("Mission erfüllt:"))
            self.assertIn(missions.ARC_TITLES[arc_id], text)
            self.assertIn("mira", text)
        text = missions.certificate_text("mira", "rakete", datetime.date(2026, 12, 23))
        self.assertIn("Mission Rakete", text)
        self.assertIn("23.12.2026", text)
        self.assertIn("Mission erfüllt:", missions.certificate_text("mira", "unbekannt", DAY))
