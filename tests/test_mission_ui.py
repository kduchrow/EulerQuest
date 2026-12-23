"""Regression: mission lesson must render with icon/label/hint, and HTML is not cached stale."""
import os
import sys
import tempfile
import threading
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import db, server  # noqa: E402


class MissionUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def test_index_knows_the_mission_kind_and_is_revalidated(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=10) as resp:
            html = resp.read().decode("utf-8")
            cache_control = resp.headers.get("Cache-Control", "")
        self.assertIn('mission: "🚀"', html)
        self.assertIn("Tagesmission", html)
        self.assertIn('icons[lesson.kind] ||', html)  # no "undefined" text for unknown kinds
        self.assertIn('hints[lesson.kind] || ""', html)
        self.assertEqual(cache_control, "no-cache")


if __name__ == "__main__":
    unittest.main(verbosity=2)
