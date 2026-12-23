"""Tests for evidence type validation (untrusted receipt payload boundary)."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import ledger  # noqa: E402


class EvidenceTypeTests(unittest.TestCase):
    def test_garbage_task_entries_do_not_crash_evaluate(self):
        res = ledger.evaluate(
            {"engine_version": 1, "xp": 1, "id": "x", "username": "u", "day": "2026-01-01",
             "scope": "warmup", "created_at": 1},
            {"engine_version": 1, "day": "2026-01-01", "tasks": ["x"]},
        )
        self.assertFalse(res["valid"])
        res2 = ledger.evaluate(
            {"engine_version": 1, "xp": 1, "id": "x", "username": "u", "day": "2026-01-01",
             "scope": "warmup", "created_at": 1},
            {"engine_version": 1, "day": "2026-01-01", "tasks": [{"kind": "int"}]},
        )
        self.assertIn("valid", res2)
