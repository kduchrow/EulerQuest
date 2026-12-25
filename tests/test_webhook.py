import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import webhook  # noqa: E402


class _Recorder(BaseHTTPRequestHandler):
    received = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        _Recorder.received.append({
            "body": body,
            "signature": self.headers.get("X-EulerQuest-Signature", ""),
            "path": self.path,
        })
        self.send_response(204)
        self.end_headers()

    def log_message(self, fmt, *args):  # noqa: A003
        return


class WebhookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.port}/hook"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        _Recorder.received.clear()

    def test_deliver_posts_payload_with_signature(self):
        payload = webhook.build_payload("day_completed", "alice", points=42, streak=3, day="2026-01-02", details={"k": 1})
        ok = webhook.deliver(payload, url=self.url, secret="s3cret", retries=0)
        self.assertTrue(ok)
        self.assertEqual(len(_Recorder.received), 1)
        got = _Recorder.received[0]
        self.assertEqual(json.loads(got["body"].decode()), payload)
        self.assertTrue(webhook.verify_signature("s3cret", got["body"], got["signature"]))
        self.assertFalse(webhook.verify_signature("wrong", got["body"], got["signature"]))

    def test_dead_receiver_returns_false_without_raising(self):
        ok = webhook.deliver({"event": "x"}, url="http://127.0.0.1:9/nope", retries=1, base_backoff=0.01, timeout=0.5)
        self.assertFalse(ok)

    def test_fire_is_noop_without_url(self):
        old = os.environ.pop("MATHQUEST_WEBHOOK_URL", None)
        try:
            self.assertIsNone(webhook.fire("day_completed", {"username": "a"}))
        finally:
            if old is not None:
                os.environ["MATHQUEST_WEBHOOK_URL"] = old

    def test_fire_async_reaches_receiver(self):
        os.environ["MATHQUEST_WEBHOOK_URL"] = self.url
        os.environ["MATHQUEST_WEBHOOK_SECRET"] = "topsecret"
        try:
            t = webhook.fire("streak_milestone", {"username": "bob", "points": 5, "streak": 7, "day": "2026-01-03"})
            self.assertIsNotNone(t)
            t.join(timeout=5)
            self.assertEqual(len(_Recorder.received), 1)
            body = json.loads(_Recorder.received[0]["body"].decode())
            self.assertEqual(body["event"], "streak_milestone")
            self.assertEqual(body["details"], {})
        finally:
            os.environ.pop("MATHQUEST_WEBHOOK_URL", None)
            os.environ.pop("MATHQUEST_WEBHOOK_SECRET", None)

    def test_streak_milestone_helper(self):
        self.assertEqual(webhook.streak_milestone(7), 7)
        self.assertEqual(webhook.streak_milestone(30), 30)
        self.assertIsNone(webhook.streak_milestone(8))
