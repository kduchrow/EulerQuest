import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["MATHQUEST_DB"] = os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db")
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, chat, db, engine, generators, server  # noqa: E402


class GeneratorTests(unittest.TestCase):
    def test_all_levels_generate_and_check(self):
        for kind in ("warmup", "equation", "challenge"):
            for level in generators.LEVELS:
                for seed in range(30):
                    tasks = generators.generate_lesson(kind, level, seed * 977 + level)
                    self.assertTrue(tasks)
                    self.assertEqual(len(tasks), {"warmup": 5, "equation": 3, "challenge": 1}[kind])
                    for task in tasks:
                        ok, _ = generators.check_answer(task, task["answer"])
                        self.assertTrue(ok, f"{kind} L{level} antwort={task['answer']!r} prompt={task['prompt']!r}")
                        ok2, _ = generators.check_answer(task, "999999")
                        self.assertFalse(ok2, f"{kind} L{level} akzeptiert Unsinn: {task['prompt']!r}")

    def test_tolerant_input(self):
        task = {"kind": "rational", "answer": "3/2"}
        self.assertTrue(generators.check_answer(task, "1,5")[0])
        self.assertTrue(generators.check_answer(task, " 1.5 ")[0])
        self.assertTrue(generators.check_answer(task, "x = 1,5")[0])
        quad = {"kind": "quadratic", "answer": "2, 3"}
        for given in ("3 und 2", "x=2, x=3", "x1=2; x2=3", "2,3"):
            self.assertTrue(generators.check_answer(quad, given)[0], given)
        self.assertFalse(generators.check_answer(quad, "2")[0])
        sys_task = {"kind": "system", "answer": "x=3, y=1", "meta": {"x": 3, "y": 1}}
        self.assertTrue(generators.check_answer(sys_task, "x=3, y=1")[0])
        self.assertTrue(generators.check_answer(sys_task, "3, 1")[0])
        self.assertFalse(generators.check_answer(sys_task, "x=1, y=3")[0])


class GameTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        import uuid as _uuid
        self.username = "tester" + _uuid.uuid4().hex[:6]
        self.token = auth.register(self.username, "geheim")
        self.user = db.one("SELECT * FROM users WHERE username=?", (self.username,))

    def test_daily_full_flow(self):
        state = engine.daily_state(self.user["id"])
        self.assertEqual([l["kind"] for l in state["lessons"]], ["warmup", "equation", "challenge"])

        # answer everything correctly
        for lesson in state["lessons"]:
            for task in lesson["tasks"]:
                row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"]))
                res = engine.submit_answer(self.user["id"], lesson["id"], row["answer"])
                self.assertTrue(res["correct"], f"{row['prompt']} -> {row['answer']}")
        user = db.one("SELECT * FROM users WHERE id=?", (self.user["id"],))
        self.assertEqual(user["streak"], 1)
        # 10 + 24 + 40 = 74
        self.assertEqual(user["points"], 74)
        self.assertTrue(db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (self.user["id"], engine.today()))["completed"])

        # challenge: attempt gives points even when wrong
        state2 = engine.daily_state(self.user["id"])
        challenge = [l for l in state2["lessons"] if l["kind"] == "challenge"][0]
        self.assertEqual(challenge["status"], "done")

    def test_feedback_changes_next_level(self):
        state = engine.daily_state(self.user["id"])
        warmup = [l for l in state["lessons"] if l["kind"] == "warmup"][0]
        before = self.user["next_warmup"]
        res = engine.set_feedback(self.user["id"], warmup["id"], "easy")
        self.assertEqual(res["next_level"], min(5, before + 1))
        res = engine.set_feedback(self.user["id"], warmup["id"], "hard")
        self.assertEqual(res["next_level"], max(1, before))

    def test_chat_flow(self):
        reply = chat.handle_chat(self.user, "!heute")
        self.assertIn("Aufwärmen", reply)
        # plain answer -> first warmup task
        state = engine.daily_state(self.user["id"])
        warmup = [l for l in state["lessons"] if l["kind"] == "warmup"][0]
        row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (warmup["id"],))
        reply = chat.handle_chat(self.user, row["answer"])
        self.assertIn("Richtig", reply)
        self.assertIn("Nächste Aufgabe", reply)
        reply = chat.handle_chat(self.user, "!erklärung")
        self.assertTrue(reply)


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def req(self, method, path, body=None, token=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(url, data=data, method=method)
        r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode() or "{}")

    def test_register_login_daily_answer(self):
        status, data = self.req("POST", "/api/v1/register", {"username": "apiuser", "password": "test1234"})
        self.assertEqual(status, 201, data)
        token = data["token"]

        status, me = self.req("GET", "/api/v1/me", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(me["username"], "apiuser")

        status, daily = self.req("GET", "/api/v1/daily", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(len(daily["lessons"]), 3)

        lesson = daily["lessons"][0]
        row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (lesson["id"],))
        status, res = self.req("POST", "/api/v1/answer", {"lesson_id": lesson["id"], "answer": row["answer"]}, token=token)
        self.assertEqual(status, 200, res)
        self.assertTrue(res["correct"])
        self.assertEqual(res["points"], 2)

        status, res = self.req("POST", "/api/v1/feedback", {"lesson_id": lesson["id"], "feedback": "hard"}, token=token)
        self.assertEqual(status, 200)

        status, lb = self.req("GET", "/api/v1/leaderboard", token=token)
        self.assertEqual(status, 200)
        self.assertTrue(any(r["name"] == "apiuser" for r in lb["leaderboard"]))

        status, chatres = self.req("POST", "/api/v1/chat", {"text": "!me"}, token=token)
        self.assertEqual(status, 200)
        self.assertIn("apiuser", chatres["reply"])

    def test_unauthorized(self):
        status, data = self.req("GET", "/api/v1/me")
        self.assertEqual(status, 401)

    def test_export_shape(self):
        status, data = self.req("GET", "/api/v1/federation/export")
        self.assertEqual(status, 200)
        self.assertIn("node", data)
        self.assertIn("players", data)

    def test_index_html(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=5) as resp:
            html = resp.read().decode()
        self.assertIn("MathQuest", html)
        self.assertIn("Euler", html)


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["MATHQUEST_BRIDGE_KEY"] = "test-bridge-key"
        os.environ["MATHQUEST_BRIDGE_USER"] = "kevin"
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def post(self, path, body, key="test-bridge-key"):
        r = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(), method="POST"
        )
        r.add_header("Content-Type", "application/json")
        if key:
            r.add_header("X-Bridge-Key", key)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode() or "{}")

    def test_guard_rejects_chat(self):
        self.assertFalse(chat.looks_like_answer("klingt gut"))
        self.assertFalse(chat.looks_like_answer("danke dir"))
        self.assertTrue(chat.looks_like_answer("42"))
        self.assertTrue(chat.looks_like_answer("x=7, y=9"))
        self.assertTrue(chat.looks_like_answer("2 und 3"))
        self.assertTrue(chat.looks_like_answer("!heute"))
        self.assertTrue(chat.looks_like_answer("-3,5"))

    def test_bridge_requires_key(self):
        status, data = self.post("/api/v1/bridge/tasks", {}, key="wrong")
        self.assertEqual(status, 403)
        status, data = self.post("/api/v1/bridge/tasks", {}, key=None)
        self.assertEqual(status, 403)

    def test_bridge_tasks_and_answer(self):
        status, data = self.post("/api/v1/bridge/tasks", {})
        self.assertEqual(status, 200, data)
        self.assertIn("Euler", data["message"])
        self.assertGreaterEqual(data["open"], 1)

        status, data = self.post("/api/v1/bridge/answer", {"text": "klingt gut"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ignored"])

        status, data = self.post("/api/v1/bridge/answer", {"text": "!me"})
        self.assertEqual(status, 200)
        self.assertFalse(data["ignored"])
        self.assertIn("Punkte", data["reply"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
