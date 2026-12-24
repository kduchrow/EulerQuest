"""Growth artifact ("Geometrium", issue #50): seeds, runs, streak-break archive, API."""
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

from app import auth, db, engine, growth, server  # noqa: E402


def _user(prefix="gr"):
    name = prefix + uuid.uuid4().hex[:6]
    return auth.register(name, "geheim")


class GrowthUnitTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_seed_is_deterministic_and_idempotent(self):
        uid = _user()
        a = growth.add_seed(uid, "day", f"{uid}:2026-01-01", day="2026-01-01")
        b = growth.add_seed(uid, "day", f"{uid}:2026-01-01", day="2026-01-01")
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(a["seed"], growth.seed_for("day", f"{uid}:2026-01-01"))
        count = db.one("SELECT COUNT(*) AS c FROM growth_seeds WHERE user_id=?", (uid,))["c"]
        self.assertEqual(count, 1)
        self.assertEqual(len(a["seed"]), 64)
        with self.assertRaises(ValueError):
            growth.add_seed(uid, "bogus", "x")

    def test_streak_break_archives_and_new_run_starts(self):
        uid = _user()
        growth.add_seed(uid, "day", f"{uid}:2026-01-01", day="2026-01-01")
        growth.add_seed(uid, "day", f"{uid}:2026-01-02", day="2026-01-02")
        run1 = growth.active_run(uid)
        growth.on_streak_broken(uid, "2026-01-02")
        self.assertIsNone(growth.active_run(uid))
        archived = db.one("SELECT * FROM growth_runs WHERE id=?", (run1["id"],))
        self.assertEqual(archived["status"], "archived")
        self.assertEqual(archived["ended_day"], "2026-01-02")
        self.assertEqual(archived["ended_reason"], "streak_broken")
        growth.add_seed(uid, "day", f"{uid}:2026-01-05", day="2026-01-05")
        run2 = growth.active_run(uid)
        self.assertNotEqual(run2["id"], run1["id"])
        self.assertNotEqual(run2["run_seed"], run1["run_seed"])
        gallery = growth.gallery(uid)
        self.assertEqual([g["id"] for g in gallery], [run1["id"]])
        self.assertEqual(gallery[0]["days"], 2)

    def test_freeze_mints_pale_seed_for_missed_day(self):
        uid = _user()
        growth.on_day_completed(uid, "2026-02-10", freeze_used=True)
        kinds = [r["kind"] for r in db.query("SELECT kind FROM growth_seeds WHERE user_id=? ORDER BY seq", (uid,))]
        self.assertEqual(kinds, ["freeze", "day"])
        f = db.one("SELECT day FROM growth_seeds WHERE user_id=? AND kind='freeze'", (uid,))
        self.assertEqual(f["day"], "2026-02-09")

    def test_receipt_confirmation_hook_is_idempotent_and_ignores_old_days(self):
        uid = _user()
        growth.add_seed(uid, "day", f"{uid}:2026-03-10", day="2026-03-10")
        r1 = growth.on_receipt_confirmed(uid, "rcpt-1", day="2026-03-10")
        r2 = growth.on_receipt_confirmed(uid, "rcpt-1", day="2026-03-10")
        self.assertEqual(r1["id"], r2["id"])
        # a confirmation for an old day (before the active run) is ignored
        self.assertIsNone(growth.on_receipt_confirmed(uid, "rcpt-old", day="2026-02-01"))
        st = growth.state(uid)
        self.assertEqual(st["run"]["seed_count"], 2)
        self.assertEqual(st["run"]["kinds"], ["day", "receipt"])

    def test_seen_tracking_for_euler_hint(self):
        uid = _user()
        growth.add_seed(uid, "day", f"{uid}:2026-04-01", day="2026-04-01")
        st = growth.state(uid)
        self.assertEqual(st["new_seeds"], 1)
        self.assertEqual(st["new_kinds"], ["day"])
        self.assertFalse(st["seen"])
        growth.mark_seen(uid)
        st = growth.state(uid)
        self.assertEqual(st["new_seeds"], 0)
        self.assertTrue(st["seen"])
        growth.on_receipt_confirmed(uid, "rcpt-late", day="2026-04-01")
        st = growth.state(uid)
        self.assertEqual(st["new_seeds"], 1)
        self.assertEqual(st["new_kinds"], ["receipt"])
        st = growth.state(uid, mark=True)
        self.assertEqual(st["new_seeds"], 0)

    def test_backfill_gives_existing_streaks_a_start_artifact(self):
        uid = _user()
        buy = db.one("SELECT streak, last_streak_day FROM users WHERE id=?", (uid,))
        self.assertIsNotNone(buy)
        db.execute(
            "UPDATE users SET streak=3, best_streak=3, last_streak_day=? WHERE id=?",
            (engine.today(), uid),
        )
        st = growth.state(uid)
        self.assertIsNotNone(st["run"])
        self.assertEqual(st["run"]["days"], 3)
        self.assertEqual(st["run"]["seed_count"], 3)
        self.assertEqual(len(st["run"]["kinds"]), 3)
        self.assertEqual(set(st["run"]["kinds"]), {"day"})
        self.assertEqual(st["new_seeds"], 0)  # backfilled seeds are not "news"
        self.assertTrue(st["seen"])

    def test_day_completion_engine_hook_mints_day_seed(self):
        uid = _user()
        daily = engine.daily_state(uid)
        lessons = {l["kind"]: l for l in daily["lessons"]}
        for kind in ("warmup", "equation"):
            lesson = lessons[kind]
            rows = db.query("SELECT seq, answer FROM tasks WHERE lesson_id=? ORDER BY seq", (lesson["id"],))
            for row in rows:
                engine.submit_answer(uid, lesson["id"], row["answer"], row["seq"])
        st = growth.state(uid)
        self.assertIsNotNone(st["run"], st)
        self.assertGreaterEqual(st["run"]["days"], 1)
        self.assertIn("day", st["run"]["kinds"])


class GrowthApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.username = "growth" + uuid.uuid4().hex[:5]
        cls.uid = auth.register(cls.username, "geheim")
        cls.token = auth.issue_token(cls.uid)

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

    def test_auth_required(self):
        self.assertEqual(self.req("GET", "/api/v1/growth")[0], 401)
        self.assertEqual(self.req("POST", "/api/v1/growth/seen", {})[0], 401)

    def test_state_flow_and_seen_endpoint(self):
        status, data = self.req("GET", "/api/v1/growth", token=self.token)
        self.assertEqual(status, 200, data)
        g = data["growth"]
        for key in ("run", "gallery", "new_seeds", "new_kinds", "seen", "algo_version"):
            self.assertIn(key, g)
        # mint a seed directly, then the API must report it as news until marked seen
        growth.add_seed(self.uid, "day", f"{self.uid}:2025-12-01", day="2025-12-01")
        status, data = self.req("GET", "/api/v1/growth", token=self.token)
        g = data["growth"]
        self.assertIsNotNone(g["run"])
        self.assertEqual(g["run"]["seed_count"], 1)
        self.assertEqual(g["new_seeds"], 1)
        status, data = self.req("POST", "/api/v1/growth/seen", {}, token=self.token)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["growth"]["new_seeds"], 0)
        status, data = self.req("GET", "/api/v1/growth", token=self.token)
        self.assertEqual(data["growth"]["new_seeds"], 0)
        self.assertTrue(data["growth"]["seen"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
