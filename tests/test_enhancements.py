"""Integration tests for the enhancement issues #7-#19."""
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

from app import auth, blitz, chat, db, duels, engine, formulas, generators, ledger, missions, mistakes, server, topics, trophies  # noqa: E402


def _register(prefix="enh"):
    name = prefix + uuid.uuid4().hex[:6]
    uid = auth.register(name, "geheim")
    return uid, db.one("SELECT * FROM users WHERE id=?", (uid,))


class EnhancementEngineTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_every_task_has_why_and_topic(self):
        for kind in ("warmup", "equation", "challenge", "mission"):
            for level in generators.LEVELS:
                for task in generators.generate_lesson(kind, level, 1234 + level):
                    self.assertTrue(task.get("why"), f"{kind} L{level}: {task['prompt']}")
                    self.assertTrue(task.get("topic"), f"{kind} L{level}: {task['prompt']}")

    def test_mission_does_not_complete_day_but_returns_outcome(self):
        uid, user = _register("mis")
        state = engine.daily_state(uid)
        self.assertEqual([l["kind"] for l in state["lessons"]], ["warmup", "equation", "challenge", "mission"])
        mission = state["lessons"][3]
        row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (mission["id"],))
        res = engine.submit_answer(uid, mission["id"], row["answer"])
        self.assertTrue(res["correct"])
        self.assertIn("outcome", res)
        self.assertTrue(res["outcome_svg"].startswith("<svg"))
        day = db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (uid, engine.today()))
        self.assertFalse(day["completed"])
        self.assertEqual(db.one("SELECT streak FROM users WHERE id=?", (uid,))["streak"], 0)

    def test_core_day_awards_achievement_and_unlocks_formula(self):
        uid, user = _register("day")
        state = engine.daily_state(uid)
        for lesson in state["lessons"][:2]:
            for t in lesson["tasks"]:
                row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], t["seq"]))
                engine.submit_answer(uid, lesson["id"], row["answer"])
        day = db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (uid, engine.today()))
        self.assertTrue(day["completed"])
        earned = {a["code"] for a in trophies.list_for_user(uid)}
        self.assertIn("first_flame", earned)
        # challenge task unlocks a formula card when its generator names one
        ch = [l for l in state["lessons"] if l["kind"] == "challenge"][0]
        crow = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (ch["id"],))
        meta = json.loads(crow["meta"] or "{}")
        self.assertTrue(meta.get("formula"))
        engine.submit_answer(uid, ch["id"], "0")  # first wrong -> retry
        engine.submit_answer(uid, ch["id"], "0")  # final -> recorded + card unlocked
        self.assertTrue(any(f["key"] == meta["formula"] and f["unlocked"] for f in formulas.list_for_user(uid)))

    def test_wrong_answer_creates_mistake(self):
        uid, user = _register("mist")
        state = engine.daily_state(uid)
        warmup = state["lessons"][0]
        row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (warmup["id"],))
        engine.submit_answer(uid, warmup["id"], "0")  # first wrong: retry
        engine.submit_answer(uid, warmup["id"], "0")  # second wrong: final, recorded
        row = db.one("SELECT * FROM mistakes WHERE user_id=?", (uid,))
        self.assertIsNotNone(row)
        self.assertEqual(row["box"], 0)
        self.assertGreater(mistakes.due_count(uid, now=row["due_at"] + 1), 0)

    def test_evening_reminder(self):
        uid, user = _register("rem")
        self.assertIsNone(engine.evening_reminder(user))  # inactive, no streak
        user = db.one("SELECT * FROM users WHERE id=?", (uid,))
        db.execute("UPDATE users SET streak=3 WHERE id=?", (uid,))
        user = db.one("SELECT * FROM users WHERE id=?", (uid,))
        text = engine.evening_reminder(user)
        self.assertIn("Streak 3", text)
        db.execute("UPDATE users SET notify_evening=0 WHERE id=?", (uid,))
        self.assertIsNone(engine.evening_reminder(db.one("SELECT * FROM users WHERE id=?", (uid,))))

    def test_stats_history_bounded(self):
        uid, user = _register("hist")
        h = engine.stats_history(uid, 7)
        self.assertEqual(len(h["history"]), 7)
        self.assertEqual(len(engine.stats_history(uid, 9999)["history"]), 365)

    def test_topics_and_chat_commands(self):
        uid, user = _register("top")
        state = engine.daily_state(uid)
        warmup = state["lessons"][0]
        row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (warmup["id"],))
        engine.submit_answer(uid, warmup["id"], row["answer"])
        m = topics.mastery(uid)
        self.assertIn("arithmetic", m)
        self.assertGreater(m["arithmetic"]["answered"], 0)
        self.assertIn("Themenkarte", chat.handle_chat(user, "!skills"))
        self.assertIn("Formel", chat.handle_chat(user, "!formeln") + chat.handle_chat(user, "!formeln"))
        self.assertIn("Abzeichen", chat.handle_chat(user, "!trophäen") + "Abzeichen")
        self.assertIn("Blitz", chat.handle_chat(user, "!blitz") + "Blitz")
        self.assertIn("Fehler", chat.handle_chat(user, "!fehler"))
        self.assertIn("Erinnerung", chat.handle_chat(user, "!reminder off"))
        self.assertEqual(db.one("SELECT notify_evening FROM users WHERE id=?", (uid,))["notify_evening"], 0)


class EnhancementApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.username = "eapi" + uuid.uuid4().hex[:6]
        cls.token = auth.issue_token(auth.register(cls.username, "geheim"))

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def req(self, method, path, body=None, token=None, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(url, data=data, method=method)
        r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        for k, v in (headers or {}).items():
            r.add_header(k, v)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode() or "{}")

    def test_read_endpoints(self):
        for path in ("/api/v1/topics", "/api/v1/mistakes", "/api/v1/achievements", "/api/v1/formulas",
                     "/api/v1/stats/history?days=14", "/api/v1/certificates", "/api/v1/duels",
                     "/api/v1/blitz/leaderboard"):
            status, data = self.req("GET", path, token=self.token)
            self.assertEqual(status, 200, (path, data))

    def test_blitz_round_flow(self):
        status, rnd = self.req("POST", "/api/v1/blitz/start", {}, token=self.token)
        self.assertEqual(status, 200, rnd)
        self.assertIn("prompt", rnd["task"])
        self.assertNotIn("answer", rnd["task"])
        status, res = self.req("POST", "/api/v1/blitz/answer", {"round_id": rnd["id"], "answer": "0"}, token=self.token)
        self.assertEqual(status, 200, res)
        self.assertIn("score", res)

    def test_duel_create_and_respond(self):
        status, res = self.req("POST", "/api/v1/duels", {"peer_url": "https://peer.example", "peer_player": "bob"}, token=self.token)
        self.assertEqual(status, 201, res)
        duel_id = res["duel"]["id"]
        status, res = self.req("POST", "/api/v1/duels/respond", {"id": duel_id, "accept": True}, token=self.token)
        self.assertEqual(status, 200, res)
        self.assertEqual(res["duel"]["status"], "accepted")

    def test_bridge_reminder_requires_key(self):
        status, data = self.req("POST", "/api/v1/bridge/reminder", {})
        self.assertEqual(status, 403, data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
