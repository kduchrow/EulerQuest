import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["MATHQUEST_DB"] = os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db")
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, chat, db, engine, generators, ledger, mcp, server, xp  # noqa: E402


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
        self.assertEqual([l["kind"] for l in state["lessons"]], ["warmup", "equation", "challenge", "mission"])

        # answer the three core lessons correctly (the mission is optional)
        for lesson in state["lessons"][:3]:
            for task in lesson["tasks"]:
                row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"]))
                res = engine.submit_answer(self.user["id"], lesson["id"], row["answer"])
                self.assertTrue(res["correct"], f"{row['prompt']} -> {row['answer']}")
        user = db.one("SELECT * FROM users WHERE id=?", (self.user["id"],))
        self.assertEqual(user["streak"], 1)
        # warmup L2: 5*(4+2)=30, equation L2: 3*(8+2)=30, challenge L3 (base+1): 30+60+3=93
        self.assertEqual(user["points"], 153)
        self.assertEqual([l["level"] for l in state["lessons"][:3]], [2, 2, 3])
        self.assertTrue(db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (self.user["id"], engine.today()))["completed"])

        # challenge: attempt gives points even when wrong
        state2 = engine.daily_state(self.user["id"])
        challenge = [l for l in state2["lessons"] if l["kind"] == "challenge"][0]
        self.assertEqual(challenge["status"], "done")

    def test_feedback_changes_next_level(self):
        state = engine.daily_state(self.user["id"])
        for lesson in state["lessons"][:2]:
            for task in lesson["tasks"]:
                row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"]))
                engine.submit_answer(self.user["id"], lesson["id"], row["answer"])
        warmup = [l for l in state["lessons"] if l["kind"] == "warmup"][0]
        equation = [l for l in state["lessons"] if l["kind"] == "equation"][0]
        before = db.one("SELECT next_warmup FROM users WHERE id=?", (self.user["id"],))["next_warmup"]
        res = engine.set_feedback(self.user["id"], warmup["id"], "easy")
        self.assertEqual(res["next_level"], min(10, before + 1))
        before_e = db.one("SELECT next_equation FROM users WHERE id=?", (self.user["id"],))["next_equation"]
        res = engine.set_feedback(self.user["id"], equation["id"], "hard")
        self.assertEqual(res["next_level"], max(1, before_e - 1))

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
        self.assertEqual(len(daily["lessons"]), 4)

        lesson = daily["lessons"][0]
        row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (lesson["id"],))
        status, res = self.req("POST", "/api/v1/answer", {"lesson_id": lesson["id"], "answer": row["answer"]}, token=token)
        self.assertEqual(status, 200, res)
        self.assertTrue(res["correct"])
        self.assertEqual(res["points"], 6)  # warmup L2: base 4 + time bonus 2

        status, res = self.req("POST", "/api/v1/feedback", {"lesson_id": lesson["id"], "feedback": "hard"}, token=token)
        self.assertEqual(status, 400)  # feedback requires a finished lesson
        for task in lesson["tasks"][1:]:
            row2 = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"]))
            self.req("POST", "/api/v1/answer", {"lesson_id": lesson["id"], "answer": row2["answer"]}, token=token)
        status, res = self.req("POST", "/api/v1/feedback", {"lesson_id": lesson["id"], "feedback": "hard"}, token=token)
        self.assertEqual(status, 200, res)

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
        self.assertIn("EulerQuest", html)
        self.assertIn("Euler", html)

    def test_security_headers_present(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=5) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertEqual(headers.get("referrer-policy"), "no-referrer")
        self.assertIn("default-src 'self'", headers.get("content-security-policy", ""))
        self.assertIn("frame-ancestors 'self'", headers.get("content-security-policy", ""))
        self.assertIn("base-uri 'self'", headers.get("content-security-policy", ""))
    def test_pwa_manifest_icons_and_service_worker(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/manifest.json", timeout=5) as resp:
            manifest = json.loads(resp.read().decode())
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"].split("?")[0], "./")
        sizes = {i["sizes"] for i in manifest["icons"]}
        self.assertIn("192x192", sizes)
        self.assertIn("512x512", sizes)
        self.assertTrue(any(i.get("purpose") == "maskable" for i in manifest["icons"]))
        for icon in manifest["icons"]:
            icon_url = urllib.parse.urljoin(f"http://127.0.0.1:{self.port}/", icon["src"])
            with urllib.request.urlopen(icon_url, timeout=5) as r:
                self.assertEqual(r.status, 200)
                self.assertGreater(len(r.read()), 100)
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/sw.js", timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertIn("addEventListener(\"fetch\"", r.read().decode())
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=5) as r:
            html = r.read().decode()
        self.assertIn("apple-touch-icon", html)
        self.assertIn("beforeinstallprompt", html)
        self.assertIn("viewport-fit=cover", html)


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["MATHQUEST_BRIDGE_KEY"] = "test-bridge-key"
        os.environ["MATHQUEST_BRIDGE_USER"] = "player"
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


class XpTests(unittest.TestCase):
    def test_rules_are_deterministic(self):
        self.assertEqual(xp.task_xp("warmup", 2, True, True, 0), 6)          # 2*2 + min(2, 15)
        self.assertEqual(xp.task_xp("warmup", 2, True, True, 20_000), 4)     # too slow -> no bonus
        self.assertEqual(xp.task_xp("warmup", 2, False, True, 0), 0)
        self.assertEqual(xp.task_xp("equation", 3, True, True, 0), 15)       # 4*3 + 3
        self.assertEqual(xp.task_xp("challenge", 2, False, True, 0), 20)     # attempt counts
        self.assertEqual(xp.task_xp("challenge", 2, True, True, 0), 62)      # 20 + 40 + 2
        self.assertEqual(xp.task_xp("challenge", 2, True, True, 999_000), 60)
        self.assertEqual(xp.task_xp("warmup", 9, True, True, 0), 15)         # level clamped to 5 -> 2*5+5
        self.assertEqual(xp.task_xp("warmup", 5, True, True, 0), 15)
        ev = {"engine_version": 1, "tasks": [{"lesson": "warmup", "level": 2, "correct": True,
                                              "attempted": True, "elapsed_ms": 0}]}
        self.assertEqual(xp.day_xp(ev), 6)
        with self.assertRaises(ValueError):
            xp.day_xp({"engine_version": 99, "tasks": []})


class LedgerTests(unittest.TestCase):
    def test_receipt_and_tamper_detection(self):
        uname = "ledger" + uuid.uuid4().hex[:6]
        auth.register(uname, "geheim")
        user = db.one("SELECT * FROM users WHERE username=?", (uname,))
        state = engine.daily_state(user["id"])
        lesson = state["lessons"][0]  # warmup
        for task in lesson["tasks"]:
            row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"]))
            engine.submit_answer(user["id"], lesson["id"], row["answer"])
        receipt = db.one("SELECT * FROM receipts WHERE user_id=? ORDER BY seq DESC LIMIT 1", (user["id"],))
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt["scope"], "warmup")
        self.assertEqual(receipt["status"], "pending")  # no peers configured
        evidence = json.loads(receipt["evidence"])
        self.assertEqual(receipt["xp"], xp.day_xp(evidence))
        body = ledger.receipt_body(receipt)
        res = ledger.evaluate({**body, "prev_hash": receipt["prev_hash"], "hash": receipt["hash"]}, evidence)
        self.assertTrue(res["valid"], res["errors"])
        self.assertEqual(res["expected_xp"], receipt["xp"])
        # inflated claim must be rejected
        tampered = {**body, "xp": receipt["xp"] + 100, "prev_hash": receipt["prev_hash"], "hash": receipt["hash"]}
        self.assertFalse(ledger.evaluate(tampered, evidence)["valid"])
        # wrong correctness flag must be rejected
        bad_ev = json.loads(json.dumps(evidence))
        bad_ev["tasks"][0]["correct"] = not bad_ev["tasks"][0]["correct"]
        self.assertFalse(ledger.evaluate({**body, "prev_hash": receipt["prev_hash"], "hash": receipt["hash"]}, bad_ev)["valid"])
        # summary counts pending xp for the user
        self.assertGreaterEqual(ledger.summary(user["id"])["pending"], receipt["xp"])

    def test_checkpoint_and_credits(self):
        cp = ledger.maybe_checkpoint(publish=False)
        self.assertEqual(len(cp["tip_hash"]), 64)
        self.assertGreaterEqual(cp["seq"], 1)
        self.assertGreaterEqual(cp["receipt_count"], 1)
        res = ledger.accept_checkpoint({
            "checkpoint": {"day": "2026-01-02", "seq": 2, "tip_hash": "a" * 64,
                           "receipt_count": 2, "total_xp": 10},
            "node": {"id": "abc", "url": "http://peer.test"},
        })
        self.assertTrue(res["stored"])
        self.assertTrue(any(n["issuer_url"] == "http://peer.test" for n in ledger.notarised_public()))
        self.assertIn("credits", ledger.credits_summary())


class McpKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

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

    def setUp(self):
        self.uname = "mcp" + uuid.uuid4().hex[:6]
        status, data = self.req("POST", "/api/v1/register", {"username": self.uname, "password": "test1234"})
        self.assertEqual(status, 201)
        self.session = data["token"]

    def test_key_lifecycle(self):
        status, data = self.req("POST", "/api/v1/keys", {"label": "agent"}, token=self.session)
        self.assertEqual(status, 201, data)
        key = data["key"]
        self.assertTrue(key.startswith("mqk_"))
        self.assertEqual(data["meta"]["masked"], key[:12] + "…")
        self.assertNotIn("key_hash", data["meta"])
        # list: only masked metadata, never the full key
        status, listed = self.req("GET", "/api/v1/keys", token=self.session)
        self.assertEqual(status, 200)
        self.assertEqual(len(listed["keys"]), 1)
        self.assertNotIn(key, json.dumps(listed))
        # key authenticates API requests as its owner
        status, me = self.req("GET", "/api/v1/me", token=key)
        self.assertEqual(status, 200)
        self.assertEqual(me["username"], self.uname)
        # rotate: old dies, new works
        kid = data["meta"]["id"]
        status, rot = self.req("POST", f"/api/v1/keys/{kid}/rotate", {}, token=self.session)
        self.assertEqual(status, 200)
        self.assertNotEqual(rot["key"], key)
        self.assertEqual(self.req("GET", "/api/v1/me", token=key)[0], 401)
        self.assertEqual(self.req("GET", "/api/v1/me", token=rot["key"])[0], 200)
        # revoke
        kid2 = rot["meta"]["id"]
        self.assertEqual(self.req("POST", f"/api/v1/keys/{kid2}/revoke", {}, token=self.session)[0], 200)
        self.assertEqual(self.req("GET", "/api/v1/me", token=rot["key"])[0], 401)
        status, listed = self.req("GET", "/api/v1/keys", token=self.session)
        self.assertTrue(all(k["active"] is False for k in listed["keys"] if k["id"] in (kid, kid2)))

    def test_mcp_flow(self):
        status, data = self.req("POST", "/api/v1/keys", {"label": "mcp"}, token=self.session)
        key = data["key"]

        def rpc(method, params=None, token=key, mid=1):
            body = {"jsonrpc": "2.0", "id": mid, "method": method}
            if params is not None:
                body["params"] = params
            return self.req("POST", "/mcp", body, token=token)

        status, init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "test", "version": "1"}})
        self.assertEqual(status, 200, init)
        self.assertEqual(init["result"]["serverInfo"]["name"], "eulerquest")
        self.assertIn("tools", init["result"]["capabilities"])
        status, tools = rpc("tools/list")
        names = {t["name"] for t in tools["result"]["tools"]}
        self.assertTrue({"get_daily", "submit_answer", "get_stats", "set_feedback",
                         "get_leaderboard", "help"} <= names)

        status, daily = rpc("tools/call", {"name": "get_daily", "arguments": {}}, mid=2)
        payload = json.loads(daily["result"]["content"][0]["text"])
        self.assertEqual(len(payload["lessons"]), 4)
        lesson = payload["lessons"][0]
        self.assertEqual(lesson["kind"], "warmup")
        answer = db.one("SELECT answer FROM tasks WHERE lesson_id=? AND seq=1", (lesson["lesson_id"],))["answer"]
        status, sub = rpc("tools/call", {"name": "submit_answer", "arguments": {
            "lesson_id": lesson["lesson_id"], "answer": answer}}, mid=3)
        self.assertFalse(sub["result"]["isError"])
        sub_payload = json.loads(sub["result"]["content"][0]["text"])
        self.assertTrue(sub_payload["correct"])
        self.assertGreater(sub_payload["points"], 0)
        status, stats = rpc("tools/call", {"name": "get_stats", "arguments": {}}, mid=4)
        stats_payload = json.loads(stats["result"]["content"][0]["text"])
        self.assertEqual(stats_payload["username"], self.uname)
        self.assertGreater(stats_payload["points"], 0)
        # notification (no id) -> 202, no body needed
        status, _ = rpc("notifications/initialized", token=key, mid=None)
        self.assertEqual(status, 202)

    def test_mcp_requires_key_and_is_scoped(self):
        # no credential at all
        status, data = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 401)
        # a key from another account only ever sees that account
        uname2 = "mcp" + uuid.uuid4().hex[:6]
        s2 = self.req("POST", "/api/v1/register", {"username": uname2, "password": "test1234"})[1]["token"]
        k2 = self.req("POST", "/api/v1/keys", {"label": "x"}, token=s2)[1]["key"]
        status, res = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                "params": {"name": "get_stats", "arguments": {}}}, token=k2)
        payload = json.loads(res["result"]["content"][0]["text"])
        self.assertEqual(payload["username"], uname2)
        self.assertNotEqual(payload["username"], self.uname)

    def test_verify_receipt_endpoint(self):
        # a finished warmup lesson on this account
        daily = self.req("GET", "/api/v1/daily", token=self.session)[1]
        lesson = daily["lessons"][0]
        for task in lesson["tasks"]:
            answer = db.one("SELECT answer FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"]))["answer"]
            self.req("POST", "/api/v1/answer", {"lesson_id": lesson["id"], "answer": answer}, token=self.session)
        import time as _t
        _t.sleep(0.3)
        receipt = db.one("SELECT * FROM receipts WHERE scope='warmup' AND username=? ORDER BY seq DESC LIMIT 1", (self.uname,))
        self.assertIsNotNone(receipt)
        body = {**ledger.receipt_body(receipt), "prev_hash": receipt["prev_hash"], "hash": receipt["hash"]}
        status, verdict = self.req("POST", "/api/v1/verify/receipt", {
            "receipt": body, "evidence": json.loads(receipt["evidence"]),
            "node_url": "http://peer.test"})
        self.assertEqual(status, 200)
        self.assertTrue(verdict["valid"], verdict)
        self.assertEqual(verdict["expected_xp"], receipt["xp"])
        # tampered XP is refused
        bad = dict(body, xp=receipt["xp"] + 50)
        status, verdict = self.req("POST", "/api/v1/verify/receipt", {
            "receipt": bad, "evidence": json.loads(receipt["evidence"])})
        self.assertFalse(verdict["valid"])
        # our node recorded an attestation for the valid receipt
        status, att = self.req("GET", "/api/v1/verify/attested")
        self.assertTrue(any(a["receipt_id"] == receipt["id"] for a in att["attested"]))


class AdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()

    def test_delete_hard_and_soft(self):
        from app import admin

        u = auth.register("adm" + uuid.uuid4().hex[:5], "geheim")
        row = db.one("SELECT * FROM users WHERE id=?", (u,))
        res = admin.delete_user(row["username"], row["username"], None)
        self.assertEqual(res["mode"], "hard")
        self.assertIsNone(db.one("SELECT * FROM users WHERE id=?", (u,)))

        # a user with receipts can only be soft-deleted (hash chain stays intact)
        u2 = auth.register("adm2" + uuid.uuid4().hex[:5], "geheim")
        r2 = db.one("SELECT * FROM users WHERE id=?", (u2,))
        lesson = engine.daily_state(u2)["lessons"][0]
        for t in lesson["tasks"]:
            ans = db.one("SELECT answer FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], t["seq"]))["answer"]
            engine.submit_answer(u2, lesson["id"], ans)
        import time as _t
        _t.sleep(0.3)
        res = admin.delete_user(r2["username"], r2["username"], None)
        self.assertEqual(res["mode"], "soft", res)
        with self.assertRaises(ValueError):
            auth.login(r2["username"], "geheim")
        names = [p["name"] for p in engine.federation_export()["players"]]
        self.assertNotIn(r2["username"], names)
        # confirm must match
        with self.assertRaises(ValueError):
            admin.delete_user(r2["username"], "nope", None)

    def test_admin_mcp_tools_are_gated(self):
        uname = "adm" + uuid.uuid4().hex[:5]
        auth.register(uname, "geheim")
        user = db.one("SELECT * FROM users WHERE username=?", (uname,))
        # not an admin yet -> no admin tools, calls are tool errors
        os.environ["MATHQUEST_ADMIN_USERS"] = "someoneelse"
        st, tl = mcp.handle(user, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}), None
        names = [t["name"] for t in st["result"]["tools"]]
        self.assertNotIn("admin_delete_user", names)
        res = mcp.handle(user, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                "params": {"name": "admin_list_users", "arguments": {}}})
        self.assertTrue(res["result"]["isError"])
        # promote via env -> tools appear and work
        os.environ["MATHQUEST_ADMIN_USERS"] = uname
        try:
            st, tl = mcp.handle(user, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}), None
            names = [t["name"] for t in st["result"]["tools"]]
            self.assertIn("admin_delete_user", names)
            res = mcp.handle(user, {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                    "params": {"name": "admin_list_users", "arguments": {}}})
            payload = json.loads(res["result"]["content"][0]["text"])
            self.assertIn(uname, [u["username"] for u in payload["users"]])
            # hard-delete a receipt-less ghost via MCP
            ghost = "ghost" + uuid.uuid4().hex[:5]
            auth.register(ghost, "geheim")
            res = mcp.handle(user, {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                    "params": {"name": "admin_delete_user",
                                               "arguments": {"username": ghost, "confirm": ghost}}})
            payload = json.loads(res["result"]["content"][0]["text"])
            self.assertEqual(payload["mode"], "hard", payload)
        finally:
            os.environ.pop("MATHQUEST_ADMIN_USERS", None)


class AdminApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def req(self, method, path, body=None, token=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                   data=json.dumps(body).encode() if body is not None else None, method=method)
        r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode() or "{}")

    def test_admin_page_endpoints(self):
        uname = "adm" + uuid.uuid4().hex[:5]
        tok = self.req("POST", "/api/v1/register", {"username": uname, "password": "test1234"})[1]["token"]
        st, me = self.req("GET", "/api/v1/me", token=tok)
        self.assertFalse(me["user"]["is_admin"])
        self.assertEqual(self.req("GET", "/api/v1/admin/users", token=tok)[0], 403)
        os.environ["MATHQUEST_ADMIN_USERS"] = uname
        try:
            st, me = self.req("GET", "/api/v1/me", token=tok)
            self.assertTrue(me["user"]["is_admin"])
            st, data = self.req("GET", "/api/v1/admin/users", token=tok)
            self.assertEqual(st, 200)
            self.assertIn(uname, [u["username"] for u in data["users"]])
            ghost = "g" + uuid.uuid4().hex[:6]
            self.req("POST", "/api/v1/register", {"username": ghost, "password": "test1234"})
            st, r = self.req("POST", f"/api/v1/admin/users/{ghost}/rename", {"new_username": ghost + "x"}, token=tok)
            self.assertEqual(st, 200, r)
            st, r = self.req("POST", f"/api/v1/admin/users/{ghost}x/delete", {"confirm": ghost + "x"}, token=tok)
            self.assertEqual(st, 200, r)
            self.assertEqual(r["mode"], "hard")
            names = [u["username"] for u in self.req("GET", "/api/v1/admin/users", token=tok)[1]["users"]]
            self.assertNotIn(ghost + "x", names)
            other = "nonadmin" + uuid.uuid4().hex[:4]
            tok2 = self.req("POST", "/api/v1/register", {"username": other, "password": "test1234"})[1]["token"]
            self.assertEqual(self.req("POST", "/api/v1/admin/users/x/delete", {"confirm": "x"}, token=tok2)[0], 403)
        finally:
            os.environ.pop("MATHQUEST_ADMIN_USERS", None)


class ProductionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def req(self, method, path, body=None, token=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                   data=json.dumps(body).encode() if body is not None else None, method=method)
        r.add_header("Content-Type", "application/json")
        if token:
            r.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                raw = resp.read()
                try:
                    return resp.status, json.loads(raw.decode() or "{}")
                except ValueError:
                    return resp.status, raw
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode() or "{}")

    def _user(self, prefix="prod"):
        name = prefix + uuid.uuid4().hex[:5]
        st, data = self.req("POST", "/api/v1/register", {"username": name, "password": "test1234"})
        self.assertEqual(st, 201, data)
        return name, data["token"]

    def test_password_change_and_admin_reset(self):
        name, tok = self._user()
        st, _ = self.req("POST", "/api/v1/account/password",
                         {"current_password": "falsch", "new_password": "neu12345"}, token=tok)
        self.assertEqual(st, 400)
        st, res = self.req("POST", "/api/v1/account/password",
                           {"current_password": "test1234", "new_password": "neu12345"}, token=tok)
        self.assertEqual(st, 200, res)
        self.assertEqual(self.req("POST", "/api/v1/login", {"username": name, "password": "test1234"})[0], 400)
        st, data = self.req("POST", "/api/v1/login", {"username": name, "password": "neu12345"})
        self.assertEqual(st, 200)
        tok2 = data["token"]
        # old session was invalidated by the change (only the calling one survived earlier)
        os.environ["MATHQUEST_ADMIN_USERS"] = name
        try:
            admin = self._user("adm")[0]
            os.environ["MATHQUEST_ADMIN_USERS"] = admin
            adm_tok = self.req("POST", "/api/v1/login", {"username": admin, "password": "test1234"})[1]["token"]
            st, res = self.req("POST", f"/api/v1/admin/users/{name}/password", {"password": "reset999"}, token=adm_tok)
            self.assertEqual(st, 200, res)
            self.assertEqual(self.req("GET", "/api/v1/me", token=tok2)[0], 401)
            self.assertEqual(self.req("POST", "/api/v1/login", {"username": name, "password": "reset999"})[0], 200)
        finally:
            os.environ.pop("MATHQUEST_ADMIN_USERS", None)

    def test_friends_admin_only_and_backups_and_audit(self):
        name, tok = self._user()
        st, _ = self.req("POST", "/api/v1/friends", {"name": "X", "url": "http://127.0.0.1:9"}, token=tok)
        self.assertEqual(st, 403)
        os.environ["MATHQUEST_ADMIN_USERS"] = name
        try:
            st, res = self.req("POST", "/api/v1/admin/backup", {}, token=tok)
            self.assertEqual(st, 200, res)
            self.assertTrue(res["backup"]["name"].endswith(".db"))
            st, lst = self.req("GET", "/api/v1/admin/backups", token=tok)
            self.assertEqual(st, 200)
            self.assertTrue(any(b["name"] == res["backup"]["name"] for b in lst["backups"]))
            st, raw = self.req("GET", f"/api/v1/admin/backups/{res['backup']['name']}", token=tok)
            self.assertEqual(st, 200)
            self.assertTrue(raw[:6] == b"SQLite")
            st, audit = self.req("GET", "/api/v1/admin/audit", token=tok)
            self.assertTrue(any(a["action"] == "backup.create" for a in audit["audit"]))
            # federation toggle
            st, res = self.req("POST", "/api/v1/admin/federation", {"enabled": False}, token=tok)
            self.assertEqual(st, 200)
            self.assertTrue(engine.federation_export()["private"])
            self.assertEqual(engine.federation_export()["players"], [])
            self.req("POST", "/api/v1/admin/federation", {"enabled": True}, token=tok)
            self.assertFalse(engine.federation_export()["private"])
        finally:
            os.environ.pop("MATHQUEST_ADMIN_USERS", None)

    def test_leaderboard_scopes(self):
        name, tok = self._user()
        st, local = self.req("GET", "/api/v1/leaderboard?scope=local", token=tok)
        self.assertEqual(st, 200)
        self.assertEqual(local["scope"], "local")
        self.assertTrue(all(r["self"] for r in local["leaderboard"]))
        self.assertIn(name, [r["name"] for r in local["leaderboard"]])
        st, friends = self.req("GET", "/api/v1/leaderboard?scope=friends", token=tok)
        self.assertEqual(st, 200)
        self.assertEqual(friends["scope"], "friends")
        self.assertNotIn(name, [r["name"] for r in friends["leaderboard"]])
        st, glob = self.req("GET", "/api/v1/leaderboard", token=tok)
        self.assertEqual(glob["scope"], "global")
        self.assertIn(name, [r["name"] for r in glob["leaderboard"]])

    def test_friends_list_hides_peer_details_from_non_admins(self):
        name, tok = self._user("frnd")
        os.environ["MATHQUEST_ADMIN_USERS"] = name
        try:
            self.req("POST", "/api/v1/friends", {"name": "PeerX", "url": "http://127.0.0.1:9"}, token=tok)
            st, data = self.req("GET", "/api/v1/friends", token=tok)
            self.assertEqual(st, 200)
            self.assertEqual(data["friends"][0]["url"], "http://127.0.0.1:9")
            other, tok2 = self._user("frnd2")
            st, data2 = self.req("GET", "/api/v1/friends", token=tok2)
            self.assertEqual(st, 200)
            self.assertTrue(data2["friends"])
            self.assertNotIn("url", data2["friends"][0])
            self.assertEqual(data2["friends"][0]["name"], "PeerX")
            self.req("POST", "/api/v1/friends/remove", {"url": "http://127.0.0.1:9"}, token=tok)
        finally:
            os.environ.pop("MATHQUEST_ADMIN_USERS", None)

    def test_type_confusion_returns_4xx_not_500_and_no_internals(self):
        st, body = self.req("POST", "/api/v1/login", {"username": ["a"], "password": "x"})
        self.assertEqual(st, 400, body)
        st, body = self.req("POST", "/api/v1/register", {"username": 12345, "password": "abcdef"})
        self.assertEqual(st, 400, body)
        st, body = self.req("POST", "/api/v1/register", {"username": "validname", "password": 123456})
        self.assertEqual(st, 400, body)
        name, tok = self._user("tconf")
        st, body = self.req("POST", "/api/v1/answer", {"lesson_id": {"a": 1}, "answer": "1"}, token=tok)
        self.assertEqual(st, 400, body)
        st, body = self.req("POST", "/api/v1/chat", {"text": ["hi"]}, token=tok)
        self.assertEqual(st, 400, body)
        st, body = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": [1, 2]}, token=tok)
        self.assertEqual(st, 200, body)
        self.assertIn("error", body)
        # no internal exception text leaks on 4xx/5xx paths
        for st_, body_ in [(st, body)]:
            self.assertNotIn("Traceback", json.dumps(body_))
            self.assertNotIn("Serverfehler", json.dumps(body_))

    def test_retry_once_then_final(self):
        uname = "retry" + uuid.uuid4().hex[:5]
        uid = auth.register(uname, "geheim")
        state = engine.daily_state(uid)
        warmup = state["lessons"][0]
        task = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (warmup["id"],))
        wrong = "999999"
        res = engine.submit_answer(uid, warmup["id"], wrong)
        self.assertTrue(res.get("retry"), res)
        self.assertEqual(res["points"], 0)
        self.assertIsNone(db.one("SELECT correct FROM tasks WHERE id=?", (task["id"],))["correct"])
        self.assertTrue(res["explanation"])
        res = engine.submit_answer(uid, warmup["id"], wrong)
        self.assertFalse(res.get("retry"))
        self.assertFalse(res["correct"])
        self.assertEqual(res["remaining"], 2)

    def test_streak_freeze_once_per_month(self):
        uname = "freeze" + uuid.uuid4().hex[:5]
        uid = auth.register(uname, "geheim")
        today = engine.today()
        import datetime as _dt
        day_before = (_dt.datetime.strptime(today, "%Y-%m-%d") - _dt.timedelta(days=2)).strftime("%Y-%m-%d")
        db.execute("UPDATE users SET streak=5, best_streak=5, last_streak_day=?, freeze_month=NULL WHERE id=?",
                   (day_before, uid))
        state = engine.daily_state(uid)
        freeze_seen = False
        for lesson in state["lessons"][:2]:  # warmup + equation complete the day
            for t in lesson["tasks"]:
                ans = db.one("SELECT answer FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], t["seq"]))["answer"]
                res = engine.submit_answer(uid, lesson["id"], ans)
                freeze_seen = freeze_seen or bool(res.get("freeze_used"))
        self.assertTrue(freeze_seen, "freeze should have been applied")
        row = db.one("SELECT * FROM users WHERE id=?", (uid,))
        self.assertEqual(row["streak"], 6)
        self.assertEqual(row["freeze_month"], today[:7])
        stats = engine.stats(uid)
        self.assertFalse(stats["freeze_available"])
        self.assertIn("weekly", "weekly")
        summary = engine.weekly_summary(uid)
        self.assertGreaterEqual(summary["answered"], 1)
        self.assertIn("by_kind", summary)


class GeneratorL10Tests(unittest.TestCase):
    def test_all_levels_have_explanations(self):
        for kind in ("warmup", "equation", "challenge"):
            for level in generators.LEVELS:
                for task in generators.generate_lesson(kind, level, 4242 + level):
                    self.assertTrue(task["explanation"], f"{kind} L{level}: {task['prompt']}")
                    ok, _ = generators.check_answer(task, task["answer"])
                    self.assertTrue(ok, f"{kind} L{level}: {task['prompt']} -> {task['answer']}")
    def test_levels_go_to_ten(self):
        self.assertEqual(max(generators.LEVELS), 10)


class ReceiptHashTests(unittest.TestCase):
    def test_receipt_without_hash_is_invalid(self):
        db.init_db()
        receipt = {"id": "r_x", "username": "u", "day": "2026-01-01", "scope": "warmup",
                   "engine_version": 1, "xp": 15, "created_at": 1}
        evidence = {"engine_version": 1, "day": "2026-01-01", "tasks": [
            {"seq": 1, "lesson": "warmup", "level": 5, "kind": "int", "meta": {}, "expected": "27",
             "given": "27", "correct": True, "attempted": True, "elapsed_ms": 0}]}
        res = ledger.evaluate(receipt, evidence)
        self.assertFalse(res["valid"])
        self.assertTrue(any("Hash" in e for e in res["errors"]), res)

    def test_credits_cap_uses_received_local_day_not_receipt_day(self):
        db.init_db()
        before = ledger.credits_summary()["credits"]
        tag = uuid.uuid4().hex[:8]
        old_ts = db.now() - 86400 * (500 + (uuid.uuid4().int % 2000))
        for i in range(ledger.CREDIT_DAILY_CAP + 5):
            db.execute(
                "INSERT OR IGNORE INTO attested(receipt_id, node_url, username, day, xp, hash, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                ("cap-%s-%d" % (tag, i), "http://x", "u", "2020-01-01", 1, "h", old_ts),
            )
        after = ledger.credits_summary()["credits"]
        self.assertEqual(after - before, ledger.CREDIT_DAILY_CAP)
class QueryTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def test_token_in_query_string_is_not_accepted(self):
        uname = "qtok" + uuid.uuid4().hex[:5]
        uid = auth.register(uname, "geheim")
        tok = auth.issue_token(uid)
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/v1/me?token={tok}")
        try:
            urllib.request.urlopen(r, timeout=5)
            self.fail("query token was accepted")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 401)
        r2 = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/v1/me")
        r2.add_header("Authorization", "Bearer " + tok)
        with urllib.request.urlopen(r2, timeout=5) as resp:
            self.assertEqual(resp.status, 200)


class AdminNameTests(unittest.TestCase):
    def test_registration_cannot_claim_configured_admin_name(self):
        db.init_db()
        os.environ["MATHQUEST_ADMIN_USERS"] = "admin, boss"
        os.environ["MATHQUEST_ADMIN_BOOTSTRAP"] = "boot-secret"
        try:
            with self.assertRaises(ValueError):
                auth.register("admin", "geheim")
            with self.assertRaises(ValueError):
                auth.register("Boss", "geheim")
            with self.assertRaises(ValueError):
                auth.register("admin", "geheim", bootstrap="wrong")
            # the operator can create the admin account with the bootstrap token
            self.assertTrue(auth.register("admin", "geheim", bootstrap="boot-secret"))
            # a regular name still works without any token
            self.assertTrue(auth.register("normal" + uuid.uuid4().hex[:4], "geheim"))
        finally:
            os.environ.pop("MATHQUEST_ADMIN_USERS", None)
            os.environ.pop("MATHQUEST_ADMIN_BOOTSTRAP", None)


class StreakCheatTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def _insert_lessons(self, uid):
        state = engine.daily_state(uid)
        return [l for l in state["lessons"] if l["kind"] in ("warmup", "equation")]

    def test_all_wrong_answers_do_not_complete_the_day(self):
        uid = auth.register("wrng" + uuid.uuid4().hex[:5], "geheim")
        for lesson in self._insert_lessons(uid):
            for t in lesson["tasks"]:
                engine.submit_answer(uid, lesson["id"], "0")
                engine.submit_answer(uid, lesson["id"], "0")
        day = db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (uid, engine.today()))
        self.assertFalse(day["completed"])
        self.assertEqual(db.one("SELECT streak FROM users WHERE id=?", (uid,))["streak"], 0)

    def test_one_correct_answer_is_enough(self):
        uid = auth.register("crct" + uuid.uuid4().hex[:5], "geheim")
        for lesson in self._insert_lessons(uid):
            for i, t in enumerate(lesson["tasks"]):
                if i == 0:
                    ans = db.one("SELECT answer FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], t["seq"]))["answer"]
                    engine.submit_answer(uid, lesson["id"], ans)
                else:
                    engine.submit_answer(uid, lesson["id"], "0")
                    engine.submit_answer(uid, lesson["id"], "0")
        day = db.one("SELECT completed FROM days WHERE user_id=? AND day=?", (uid, engine.today()))
        self.assertTrue(day["completed"])
        self.assertEqual(db.one("SELECT streak FROM users WHERE id=?", (uid,))["streak"], 1)

class FeedbackAbuseTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_feedback_only_once_and_only_after_done(self):
        uname = "fb" + uuid.uuid4().hex[:5]
        uid = auth.register(uname, "geheim")
        state = engine.daily_state(uid)
        warmup = state["lessons"][0]
        before = db.one("SELECT next_warmup FROM users WHERE id=?", (uid,))["next_warmup"]
        with self.assertRaises(ValueError):
            engine.set_feedback(uid, warmup["id"], "easy")  # not done yet
        for t in warmup["tasks"]:
            ans = db.one("SELECT answer FROM tasks WHERE lesson_id=? AND seq=?", (warmup["id"], t["seq"]))["answer"]
            engine.submit_answer(uid, warmup["id"], ans)
        res = engine.set_feedback(uid, warmup["id"], "easy")
        self.assertEqual(res["next_level"], min(10, before + 1))
        # repeating the same feedback is idempotent, a different one is rejected
        res2 = engine.set_feedback(uid, warmup["id"], "easy")
        self.assertTrue(res2.get("unchanged"))
        self.assertEqual(db.one("SELECT next_warmup FROM users WHERE id=?", (uid,))["next_warmup"], min(10, before + 1))
        with self.assertRaises(ValueError):
            engine.set_feedback(uid, warmup["id"], "hard")

class PeerCacheTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_dead_peer_is_negatively_cached(self):
        from app import engine
        peer = {"name": "dead", "url": "http://127.0.0.1:9"}
        calls = {"n": 0}
        orig = engine._peer_get

        def fake(_peer):
            calls["n"] += 1
            raise OSError("boom")

        engine._peer_get = fake
        try:
            self.assertIsNone(engine.fetch_peer_export(peer))
            self.assertIsNone(engine.fetch_peer_export(peer))
            self.assertEqual(calls["n"], 1)
        finally:
            engine._peer_get = orig


class PeerDataTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        db.execute("DELETE FROM peers")

    def tearDown(self):
        db.execute("DELETE FROM peers")

    def test_malformed_peer_export_does_not_crash_leaderboard(self):
        from app import engine
        engine.add_friend("hostile", "http://127.0.0.1:9")
        hostile = {"node": {"name": "evil", "id": "x"}, "players": [
            {"name": "<b>evil</b>", "points": "abc", "streak": None, "level_sum": "1e9"},
            "not-a-dict",
            {"name": ["list"], "points": {"a": 1}},
        ]}
        orig = engine.fetch_peer_export
        engine.fetch_peer_export = lambda peer: hostile
        try:
            lb = engine.leaderboard(1, scope="global")
            self.assertTrue(any(r["server"] == "evil" for r in lb), lb)
            self.assertTrue(all(isinstance(r["points"], int) for r in lb))
            self.assertTrue(any(r["name"] == "<b>evil</b>" for r in lb))
        finally:
            engine.fetch_peer_export = orig

    def test_non_dict_export_is_rejected(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from app import engine

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                body = b'["not", "a", "dict"]'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        peer = {"name": "bad", "url": f"http://127.0.0.1:{srv.server_address[1]}"}
        try:
            self.assertIsNone(engine.fetch_peer_export(peer))
        finally:
            srv.shutdown()

class SessionTests(unittest.TestCase):
    def test_session_ttl_and_logout(self):
        db.init_db()
        uname = "sess" + uuid.uuid4().hex[:5]
        uid = auth.register(uname, "geheim")
        tok = auth.issue_token(uid)
        self.assertIsNotNone(auth.user_from_token(tok))
        db.execute("UPDATE sessions SET created_at=? WHERE token=?", (db.now() - 40 * 86400, tok))
        self.assertIsNone(auth.user_from_token(tok))
        tok2 = auth.issue_token(uid)
        self.assertIsNotNone(auth.user_from_token(tok2))
        auth.revoke_token(tok2)
        self.assertIsNone(auth.user_from_token(tok2))

class PublicEndpointTests(unittest.TestCase):
    def test_checkpoint_validation_and_cap(self):
        from app import ledger as _ledger
        bad = _ledger.accept_checkpoint({"checkpoint": {"day": "not-a-day", "seq": 1, "tip_hash": "a" * 64,
                                                         "receipt_count": 1, "total_xp": 1}, "node": {"url": "http://x"}})
        self.assertFalse(bad["stored"])
        bad = _ledger.accept_checkpoint({"checkpoint": {"day": "2026-01-01", "seq": 1, "tip_hash": "zz",
                                                         "receipt_count": 1, "total_xp": 1}, "node": {"url": "http://x"}})
        self.assertFalse(bad["stored"])
        bad = _ledger.accept_checkpoint({"checkpoint": {"day": "2026-01-01", "seq": -1, "tip_hash": "a" * 64,
                                                         "receipt_count": 1, "total_xp": 1}, "node": {"url": "http://x"}})
        self.assertFalse(bad["stored"])
        # issuer cap per day
        issuer = "http://spam" + uuid.uuid4().hex[:8] + ".example"
        stored = 0
        for i in range(_ledger.MAX_NOTARISED_PER_ISSUER_DAY + 5):
            res = _ledger.accept_checkpoint({"checkpoint": {"day": "2026-02-02", "seq": i,
                                                             "tip_hash": "%064x" % i, "receipt_count": 1,
                                                             "total_xp": 1}, "node": {"url": issuer}})
            stored += 1 if res.get("stored") else 0
        self.assertEqual(stored, _ledger.MAX_NOTARISED_PER_ISSUER_DAY)

    def test_rate_limiter_blocks(self):
        rl = server._RateLimiter()
        self.assertTrue(rl.allow("k", 2, 60))
        self.assertTrue(rl.allow("k", 2, 60))
        self.assertFalse(rl.allow("k", 2, 60))
        self.assertTrue(rl.allow("other", 2, 60))
class HardeningTests(unittest.TestCase):
    def test_register_rejects_unsafe_usernames(self):
        for bad in ["<img src=x onerror=alert(1)>", "bob');alert(1)//", "a" * 25, "has space", "emoji😀", "UPPER-Bad!", ""]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                auth.register(bad, "geheim")
        uid = auth.register("Anna-1_x", "geheim")
        self.assertTrue(uid)
        with self.assertRaises(ValueError):
            auth.register("anna-1_x", "geheim")

    def test_admin_ui_uses_data_attributes_not_inline_user_strings(self):
        static = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "static")
        html = open(os.path.join(static, "index.html")).read() + open(os.path.join(static, "admin.html")).read()
        self.assertNotIn("onclick=\"adminRename('", html)
        self.assertNotIn("onclick=\"adminDelete('", html)
        self.assertNotIn("onclick=\"adminSetPassword('", html)
        self.assertNotIn("onclick=\"adminRestore('", html)
        self.assertNotIn("onclick=\"removeFriend('", html)
        self.assertIn('data-act="rename"', html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
