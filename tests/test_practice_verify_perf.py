"""Practice tasks, verification retry/quorum bookkeeping, peer cache performance."""
import os
import sys
import tempfile
import time
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, chat, db, engine, ledger  # noqa: E402


def _user(prefix="pr"):
    name = prefix + uuid.uuid4().hex[:6]
    uid = auth.register(name, "geheim")
    return uid, db.one("SELECT * FROM users WHERE id=?", (uid,))


class PracticeTaskTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_practice_new_is_optional_and_not_in_daily_lessons(self):
        uid, user = _user("prac")
        daily = engine.daily_state(uid)
        self.assertEqual([l["kind"] for l in daily["lessons"]], ["warmup", "equation", "challenge", "mission"])
        self.assertIsNone(daily["practice"])
        prac = engine.practice_new(uid)
        self.assertEqual(prac["kind"], "practice")
        self.assertEqual(len(prac["tasks"]), 1)
        task = prac["tasks"][0]
        self.assertTrue(task["prompt"])
        daily = engine.daily_state(uid)
        self.assertEqual([l["kind"] for l in daily["lessons"]], ["warmup", "equation", "challenge", "mission"])
        self.assertEqual(daily["practice"]["id"], prac["id"])

    def test_practice_answer_gives_no_points_or_streak_and_records_mistake(self):
        uid, user = _user("pran")
        prac = engine.practice_new(uid)
        # answer wrong twice (first wrong = retry, second wrong = final + mistake)
        engine.submit_answer(uid, prac["id"], "0")
        res = engine.submit_answer(uid, prac["id"], "0")
        self.assertFalse(res["correct"])
        self.assertEqual(res["points"], 0)
        self.assertEqual(db.one("SELECT points FROM users WHERE id=?", (uid,))["points"], 0)
        self.assertEqual(db.one("SELECT streak FROM users WHERE id=?", (uid,))["streak"], 0)
        self.assertIsNotNone(db.one("SELECT id FROM mistakes WHERE user_id=?", (uid,)))
        # a finished practice lesson stays done; a fresh one is the new open practice task
        self.assertEqual(db.one("SELECT status FROM lessons WHERE id=?", (prac["id"],))["status"], "done")
        prac2 = engine.practice_new(uid)
        self.assertNotEqual(prac2["id"], prac["id"])
        self.assertEqual(db.one("SELECT status FROM lessons WHERE id=?", (prac2["id"],))["status"], "open")
        # creating another one discards the still-open practice task
        prac3 = engine.practice_new(uid)
        self.assertEqual(db.one("SELECT status FROM lessons WHERE id=?", (prac2["id"],))["status"], "discarded")
        self.assertEqual(prac3["kind"], "practice")

    def test_chat_extra_and_answer_routing(self):
        uid, user = _user("pchat")
        reply = chat.handle_chat(user, "!extra")
        self.assertIn("Übungsaufgabe", reply)
        prac = engine.daily_state(uid)["practice"]
        self.assertEqual(prac["kind"], "practice")
        row = db.one("SELECT * FROM tasks WHERE lesson_id=? AND seq=1", (prac["id"],))
        # plain answer goes to the open practice task, not to the daily warmup
        reply = chat.handle_chat(user, row["answer"])
        self.assertIn("Richtig", reply)


class VerificationRetryTests(unittest.TestCase):
    PEER_URLS = ["http://10.255.255.91:9", "http://10.255.255.92:9", "http://10.255.255.93:9"]

    def setUp(self):
        db.init_db()
        self._orig_post = ledger._post_json

    def tearDown(self):
        ledger._post_json = self._orig_post
        for url in self.PEER_URLS:
            db.execute("DELETE FROM peers WHERE url=?", (url,))
            db.execute("DELETE FROM meta WHERE key=?", ("peer_cache:" + url,))

    def _add_peers(self, n):
        for url in self.PEER_URLS[:n]:
            if not db.one("SELECT id FROM peers WHERE url=?", (url,)):
                db.execute("INSERT INTO peers(name, url, added_at) VALUES(?,?,?)", ("dead" + url[-3:], url, db.now()))

    def test_quorum_rule_two_thirds_with_three_or_more_peers(self):
        # no peers in the shared test DB baseline is unknown, so check the pure function
        self.assertEqual(ledger.required_confirmations(0), 1)
        self.assertEqual(ledger.required_confirmations(2), 1)
        self.assertEqual(ledger.required_confirmations(3), 2)
        self.assertEqual(ledger.required_confirmations(4), 3)
        self.assertEqual(ledger.required_confirmations(6), 4)

    def test_quorum_applied_in_apply_status(self):
        uid, user = _user("quor")
        self._add_peers(3)
        rid = "r_q_" + uuid.uuid4().hex[:8]
        db.execute(
            "INSERT INTO receipts(id, user_id, username, day, scope, engine_version, evidence, evidence_hash, xp, "
            "prev_hash, hash, status, confirmations, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, uid, user["username"], "2026-12-23", "warmup", 1, "{}", "h", 10, "p", "x", "pending", 0, db.now()),
        )
        for i in range(1, 4):
            if i == 1:
                db.execute("INSERT INTO attestations(receipt_id, peer_url, verdict, created_at) VALUES(?,?,?,?)",
                           (rid, self.PEER_URLS[0], "confirmed", db.now()))
                ledger._apply_status(rid)
                self.assertEqual(db.one("SELECT status FROM receipts WHERE id=?", (rid,))["status"], "pending")
            if i == 2:
                db.execute("INSERT INTO attestations(receipt_id, peer_url, verdict, created_at) VALUES(?,?,?,?)",
                           (rid, self.PEER_URLS[1], "confirmed", db.now()))
                ledger._apply_status(rid)
                self.assertEqual(db.one("SELECT status FROM receipts WHERE id=?", (rid,))["status"], "confirmed")
        db.execute("DELETE FROM attestations WHERE receipt_id=?", (rid,))
        db.execute("DELETE FROM receipts WHERE id=?", (rid,))

    def test_attempt_cap_flags_receipt_for_admin(self):
        uid, user = _user("capp")
        self._add_peers(1)
        old_env = os.environ.get("MATHQUEST_MAX_VERIFY_ATTEMPTS")
        os.environ["MATHQUEST_MAX_VERIFY_ATTEMPTS"] = "2"
        ledger._post_json = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("peer down"))
        try:
            rid = "r_cap_" + uuid.uuid4().hex[:8]
            db.execute(
                "INSERT INTO receipts(id, user_id, username, day, scope, engine_version, evidence, evidence_hash, xp, "
                "prev_hash, hash, status, confirmations, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rid, uid, user["username"], "2026-12-23", "equation", 1, "{}", "h", 10, "p", "x", "pending", 0, db.now()),
            )
            ledger.verify_with_peers(rid)
            self.assertEqual(db.one("SELECT verify_attempts FROM receipts WHERE id=?", (rid,))["verify_attempts"], 1)
            self.assertIsNone(db.one("SELECT verify_error FROM receipts WHERE id=?", (rid,))["verify_error"])
            ledger.verify_with_peers(rid)
            row = db.one("SELECT verify_attempts, verify_error, status FROM receipts WHERE id=?", (rid,))
            self.assertEqual(row["verify_attempts"], 2)
            self.assertIn("max_attempts", row["verify_error"])
            self.assertEqual(row["status"], "pending")
            self.assertTrue(db.one("SELECT id FROM audit WHERE action='verify.max_attempts'"))
            # automatic retry skips flagged receipts, admin push resets them
            ledger.verify_pending(limit=5)
            self.assertEqual(db.one("SELECT verify_attempts FROM receipts WHERE id=?", (rid,))["verify_attempts"], 2)
            res = ledger.admin_verify_pending(limit=5)
            self.assertIn("reset", res)
            row = db.one("SELECT verify_error FROM receipts WHERE id=?", (rid,))
            self.assertIsNone(row["verify_error"])
        finally:
            if old_env is None:
                os.environ.pop("MATHQUEST_MAX_VERIFY_ATTEMPTS", None)
            else:
                os.environ["MATHQUEST_MAX_VERIFY_ATTEMPTS"] = old_env
            db.execute("DELETE FROM receipts WHERE user_id=?", (uid,))

    def test_admin_status_shape(self):
        status = ledger.admin_verify_status()
        for key in ("pending", "stuck", "max_attempts", "peers", "required_confirmations"):
            self.assertIn(key, status)


class PeerCachePerfTests(unittest.TestCase):
    URLS = ["http://10.255.255.51:9", "http://10.255.255.52:9", "http://10.255.255.53:9"]

    def setUp(self):
        db.init_db()
        for url in self.URLS:
            db.execute("DELETE FROM peers WHERE url=?", (url,))
            db.execute("DELETE FROM meta WHERE key=?", ("peer_cache:" + url,))

    def tearDown(self):
        for url in self.URLS:
            db.execute("DELETE FROM peers WHERE url=?", (url,))
            db.execute("DELETE FROM meta WHERE key=?", ("peer_cache:" + url,))

    def _peer(self, url):
        db.execute("INSERT INTO peers(name, url, added_at) VALUES(?,?,?)", ("perf", url, db.now()))
        return db.one("SELECT * FROM peers WHERE url=?", (url,))

    def test_stale_cache_returns_immediately(self):
        peer = self._peer(self.URLS[0])
        import json as _json

        db.set_meta("peer_cache:" + self.URLS[0], _json.dumps({
            "export": {"node": {"name": "p", "id": "x"}, "players": [{"name": "bob", "points": 5}]},
            "_cached_at": db.now() - 10_000,
        }))
        start = time.time()
        data = engine.fetch_peer_export(peer, cache_seconds=60)
        elapsed = time.time() - start
        self.assertLess(elapsed, 0.5, f"stale cache blocked for {elapsed:.2f}s")
        self.assertEqual(data["players"][0]["name"], "bob")

    def test_leaderboard_with_many_dead_peers_stays_fast_when_warm(self):
        import json as _json

        for url in self.URLS:
            self._peer(url)
            db.set_meta("peer_cache:" + url, _json.dumps({
                "export": {"node": {"name": "p" + url[-2:], "id": "x"}, "players": []},
                "_cached_at": db.now(),
            }))
        start = time.time()
        engine.leaderboard(1, scope="global")
        elapsed = time.time() - start
        self.assertLess(elapsed, 0.8, f"leaderboard with 3 peers took {elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main(verbosity=2)
