import os
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, db, formulas  # noqa: E402


class FormulaCardTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_every_generator_formula_key_has_a_card(self):
        from app import generators

        for key in set(generators.FORMULA_KEYS.values()):
            self.assertIsNotNone(formulas.card(key), key)

    def test_unlock_is_deduplicated(self):
        uid = auth.register("frm" + uuid.uuid4().hex[:5], "geheim")
        self.assertEqual(formulas.unlock(uid, ["prozent", "quadformel"]), ["prozent", "quadformel"])
        self.assertEqual(formulas.unlock(uid, ["prozent"]), [])
        self.assertEqual(formulas.unlock(uid, ["unknown-key"]), [])
        self.assertTrue(any(c["key"] == "prozent" and c["unlocked"] for c in formulas.list_for_user(uid)))
        self.assertEqual(len(formulas.unlocked_for_user(uid)), 2)

    def test_unlock_for_task_reads_meta_json(self):
        uid = auth.register("frt" + uuid.uuid4().hex[:5], "geheim")
        newly = formulas.unlock_for_task(uid, {"meta": '{"formula": "folge"}'})
        self.assertEqual(newly, ["folge"])
        self.assertEqual(formulas.unlock_for_task(uid, {"meta": "{}"}), [])
