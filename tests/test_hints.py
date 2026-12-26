"""Stolperstein hints (issue #69): rule-based categories + generator sweep."""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import generators, hints  # noqa: E402

KNOWN = {
    "negative", "zero", "borrow", "carry", "addition", "subtraction",
    "multiply_split", "division_check", "percent", "percent_base", "square",
    "sqrt", "order_ops", "brackets", "fraction_common", "fraction_mul",
    "decimal", "isolate_x", "negative_x", "quadratic", "system", "sequence",
    "word", "proportional", "fallback",
}


def _task(prompt, answer, kind="int", topic=None, meta=None):
    return {"prompt": prompt, "answer": answer, "kind": kind, "topic": topic,
            "meta": meta or {}, "explanation": ""}


class HintCategoryTests(unittest.TestCase):
    def assertCategory(self, task, category):
        hint = hints.for_task(task)
        self.assertIsNotNone(hint)
        self.assertEqual(hint["category"], category, f"{task['prompt']} -> {hint}")
        self.assertTrue(hint["text"])
        self.assertEqual(hints.for_task(task), hint)  # deterministic
        self.assertIn(hint["category"], KNOWN)
        return hint

    def test_result_level_categories(self):
        self.assertCategory(_task("3 - 8", "-5"), "negative")
        self.assertCategory(_task("5 - 5", "0"), "zero")

    def test_borrow_and_carry_before_generic_ops(self):
        self.assertCategory(_task("23 - 17", "6"), "borrow")
        self.assertCategory(_task("58 - 23", "35"), "subtraction")
        self.assertCategory(_task("47 + 38", "85"), "carry")
        self.assertCategory(_task("12 + 13", "25"), "addition")

    def test_brackets_before_order_ops_before_multiply(self):
        self.assertCategory(_task("(12 + 5) × 3", "51"), "brackets")
        self.assertCategory(_task("13 × 7 + 5", "96"), "order_ops")
        self.assertCategory(_task("24 × 36", "864"), "multiply_split")
        self.assertCategory(_task("3 × 4", "12"), "multiply_split")

    def test_percent_base_before_percent(self):
        base = _task("Nach einer Erhöhung um 20 % sind es 360 €. Wie viel Euro waren es vorher?", "300", "numeric")
        self.assertCategory(base, "percent_base")
        rabatt = _task("Ein Fahrrad kostet nach 10 % Rabatt noch 180 €. Wie viel Euro kostete es vor dem Rabatt?", "200", "numeric")
        self.assertCategory(rabatt, "percent_base")
        self.assertCategory(_task("12 % von 200", "24", "rational"), "percent")

    def test_more_categories(self):
        cases = [
            (_task("13²", "169"), "square"),
            (_task("√144", "12"), "sqrt"),
            (_task("48 ÷ 6", "8"), "division_check"),
            (_task("1/2 + 1/3", "5/6", "rational"), "fraction_common"),
            (_task("1/2 × 3/4", "3/8", "rational"), "fraction_mul"),
            (_task("0,25 × 12", "3", "rational"), "decimal"),
            (_task("2x + 3 = 11", "4", "rational"), "isolate_x"),
            (_task("3x + 5 = -1", "-2", "rational"), "negative_x"),
            (_task("x² - 5x + 6 = 0", "2, 3", "quadratic"), "quadratic"),
            (_task("3x + 2y = 13\n2x - 3y = 0\n\nGesucht: x und y", "x=3, y=2", "system",
                   meta={"x": 3, "y": 2}), "system"),
            (_task("Setze die Folge fort: 2, 4, 6, 8, ?", "10", "numeric"), "sequence"),
            (_task("3 kg Äpfel kosten 9 €. Wie viel Euro kosten 5 kg?", "15", "numeric"), "proportional"),
            (_task("Anna hat drei Äpfel mehr als Ben, zusammen haben sie elf. Wie viele hat Anna?",
                   "7", "numeric", topic="word"), "word"),
            (_task("Wie heißt die Hauptstadt von Frankreich?", "Paris", "numeric"), "fallback"),
        ]
        for task, category in cases:
            with self.subTest(category=category):
                self.assertCategory(task, category)

    def test_square_beats_order_ops_and_fraction_beats_divide(self):
        self.assertCategory(_task("25² - 7", "618"), "square")
        self.assertCategory(_task("1/2 + 1/3 - 1/4", "7/12", "rational"), "fraction_common")

    def test_meta_json_string_and_missing_task(self):
        task = {"prompt": "x² - 5x + 6 = 0", "answer": "2, 3", "kind": "quadratic", "meta": "{}"}
        self.assertCategory(task, "quadratic")
        self.assertIsNone(hints.for_task(None))
        self.assertTrue(hints.category_label("carry"))
        self.assertTrue(hints.category_label("unbekannt"))

    def test_lesson_kind_hint_never_leaks_answer(self):
        task = _task("2x + 3 = 11", "4", "rational")
        hint = hints.for_task(task, lesson_kind="equation")
        self.assertEqual(hint["category"], "isolate_x")
        self.assertNotIn("4", hint["text"])


class HintSweepTests(unittest.TestCase):
    def test_every_generated_task_has_a_safe_hint(self):
        for kind in ("warmup", "equation", "challenge"):
            for level in generators.LEVELS:
                for seed in range(20):
                    for task in generators.generate_lesson(kind, level, seed * 977 + level):
                        hint = hints.for_task(task, lesson_kind=kind)
                        self.assertIsNotNone(hint, f"{kind} L{level} {task['prompt']!r}")
                        self.assertTrue(hint["text"], f"{kind} L{level} {task['prompt']!r}")
                        self.assertIn(hint["category"], KNOWN)
                        self.assertIsNone(re.search(r"\d", hint["text"]),
                                          f"hint text must not contain digits: {hint}")
                        answer = str(task["answer"])
                        self.assertNotIn(answer, hint["text"])
                        for number in generators.parse_numbers(answer):
                            self.assertNotIn(str(number), hint["text"])

    def test_all_major_categories_are_reachable_from_generated_tasks(self):
        seen = set()
        for kind in ("warmup", "equation", "challenge"):
            for level in generators.LEVELS:
                for seed in range(30):
                    for task in generators.generate_lesson(kind, level, seed * 131 + level):
                        seen.add(hints.for_task(task, lesson_kind=kind)["category"])
        for category in ("negative", "zero", "borrow", "carry", "multiply_split", "division_check",
                         "percent", "percent_base", "square", "sqrt", "order_ops", "brackets",
                         "fraction_common", "fraction_mul", "decimal", "isolate_x", "negative_x",
                         "quadratic", "system", "sequence", "proportional"):
            self.assertIn(category, seen, f"category {category} never produced by generate_lesson")


if __name__ == "__main__":
    unittest.main(verbosity=2)
