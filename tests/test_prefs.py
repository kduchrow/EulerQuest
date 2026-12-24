"""Per-user UI preferences: validation, isolation, and the /api/v1/prefs endpoint."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, db, prefs, server  # noqa: E402


def _user(prefix="pf"):
    name = prefix + uuid.uuid4().hex[:6]
    return auth.register(name, "geheim")


class PrefsUnitTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_defaults_for_new_user(self):
        uid = _user()
        p = prefs.get(uid)
        self.assertEqual(p["whiteboard"]["mode"], "auto")
        self.assertEqual(p["whiteboard"]["pen_width"], 4)
        self.assertTrue(p["whiteboard"]["grid"])

    def test_partial_update_merges_and_persists(self):
        uid = _user()
        out = prefs.update(uid, {"whiteboard": {"mode": "fullscreen"}})
        self.assertEqual(out["whiteboard"]["mode"], "fullscreen")
        self.assertEqual(out["whiteboard"]["pen_width"], 4)  # untouched
        self.assertEqual(prefs.get(uid)["whiteboard"]["mode"], "fullscreen")
        out = prefs.update(uid, {"whiteboard": {"pen_width": 8, "grid": False}})
        self.assertEqual(out["whiteboard"]["pen_width"], 8)
        self.assertFalse(out["whiteboard"]["grid"])
        self.assertEqual(out["whiteboard"]["mode"], "fullscreen")  # earlier patch kept

    def test_prefs_are_per_user(self):
        a, b = _user(), _user()
        prefs.update(a, {"whiteboard": {"mode": "inline"}})
        self.assertEqual(prefs.get(a)["whiteboard"]["mode"], "inline")
        self.assertEqual(prefs.get(b)["whiteboard"]["mode"], "auto")

    def test_validation_rejects_bad_input(self):
        uid = _user()
        bad = [
            "nope",
            {"whiteboard": "nope"},
            {"whiteboard": {"mode": "kiosk"}},
            {"whiteboard": {"pen_width": 99}},
            {"whiteboard": {"pen_width": 0}},
            {"whiteboard": {"pen_width": True}},
            {"whiteboard": {"pen_width": "4"}},
            {"whiteboard": {"grid": "yes"}},
            {"whiteboard": {"unknown": 1}},
            {"unknown": {"mode": "auto"}},
            {"whiteboard": {"mode": "inline"}, "x": 1},
        ]
        for patch in bad:
            with self.assertRaises(ValueError, msg=repr(patch)):
                prefs.update(uid, patch)
        # nothing from the rejected writes leaked into the stored prefs
        self.assertEqual(prefs.get(uid), prefs.defaults())

    def test_oversized_patch_rejected(self):
        uid = _user()
        with self.assertRaises(ValueError):
            prefs.update(uid, {"whiteboard": {"mode": "auto" * 2000}})


class PrefsApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.username = "prefsapi" + uuid.uuid4().hex[:5]
        cls.token = auth.issue_token(auth.register(cls.username, "geheim"))

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def req(self, method, path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method)
        r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode() or "{}")

    def test_prefs_requires_auth(self):
        status, _ = self.req("GET", "/api/v1/prefs")
        self.assertEqual(status, 401)
        status, _ = self.req("POST", "/api/v1/prefs", {"whiteboard": {"mode": "inline"}})
        self.assertEqual(status, 401)

    def test_get_returns_defaults_then_post_updates(self):
        status, data = self.req("GET", "/api/v1/prefs", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(data["prefs"]["whiteboard"]["mode"], "auto")
        status, data = self.req("POST", "/api/v1/prefs", {"whiteboard": {"mode": "fullscreen", "pen_width": 6}}, token=self.token)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["prefs"]["whiteboard"]["mode"], "fullscreen")
        self.assertEqual(data["prefs"]["whiteboard"]["pen_width"], 6)
        status, data = self.req("GET", "/api/v1/prefs", token=self.token)
        self.assertEqual(data["prefs"]["whiteboard"]["pen_width"], 6)

    def test_post_rejects_invalid_values_with_400(self):
        for body in ({"whiteboard": {"mode": "kiosk"}}, {"whiteboard": {"pen_width": "dick"}},
                     {"whiteboard": {"grid": 1}}, {"whiteboard": {"foo": True}}, {"foo": {}}):
            status, data = self.req("POST", "/api/v1/prefs", body, token=self.token)
            self.assertEqual(status, 400, (body, status, data))
            self.assertIn("error", data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
