"""Admin debug bundle: ZIP contents, auth gate, redaction, log tail, relay logging."""
import asyncio
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
import uuid
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, db, debugbundle, ops, relay, server, xp  # noqa: E402


class DebugBundleApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.admin_name = "dbgadmin" + uuid.uuid4().hex[:4]
        cls.user_name = "dbguser" + uuid.uuid4().hex[:4]
        cls.admin_token = auth.issue_token(auth.register(cls.admin_name, "test1234"))
        cls.user_token = auth.issue_token(auth.register(cls.user_name, "test1234"))
        cls.old_admins = os.environ.get("MATHQUEST_ADMIN_USERS")
        os.environ["MATHQUEST_ADMIN_USERS"] = cls.admin_name

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        if cls.old_admins is None:
            os.environ.pop("MATHQUEST_ADMIN_USERS", None)
        else:
            os.environ["MATHQUEST_ADMIN_USERS"] = cls.old_admins

    def setUp(self):
        self.old_log = os.environ.get("MATHQUEST_LOG_FILE")
        self.old_bridge = os.environ.get("MATHQUEST_BRIDGE_KEY")
        self.tmpdir = tempfile.mkdtemp(prefix="mqbundle-")
        relay.clear_secret()

    def tearDown(self):
        relay.clear_secret()
        for key, old in (("MATHQUEST_LOG_FILE", self.old_log), ("MATHQUEST_BRIDGE_KEY", self.old_bridge)):
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old

    def get(self, path, token=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def test_requires_auth_and_admin_and_returns_valid_zip(self):
        self.assertEqual(self.get("/api/v1/admin/debug-bundle")[0], 401)
        self.assertEqual(self.get("/api/v1/admin/debug-bundle", token=self.user_token)[0], 403)
        status, headers, body = self.get("/api/v1/admin/debug-bundle", token=self.admin_token)
        self.assertEqual(status, 200, body[:200])
        self.assertIn("application/zip", headers.get("Content-Type", ""))
        self.assertIn('attachment; filename="eulerquest-debug-', headers.get("Content-Disposition", ""))
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            self.assertIsNone(zf.testzip())
            self.assertEqual(sorted(zf.namelist()), ["app.log", "audit.json", "meta.json"])
            meta = json.loads(zf.read("meta.json").decode("utf-8"))
            audit = json.loads(zf.read("audit.json").decode("utf-8"))
        self.assertEqual(meta["server_version"], server.SERVER_VERSION)
        self.assertEqual(meta["engine_version"], xp.ENGINE_VERSION)
        self.assertTrue(meta["generated_at"].endswith("Z"))
        self.assertEqual(meta["node_id"], db.get_meta("node_id"))
        self.assertEqual(meta["node_name"], db.get_meta("node_name"))
        self.assertIn("node_url", meta)
        self.assertIsInstance(meta["relay"], dict)
        for key in ("relay_enabled", "relay_discoverable", "relay_require_secret"):
            self.assertIsInstance(meta[key], bool, key)
        self.assertIsInstance(meta["peer_count"], int)
        self.assertIsInstance(meta["log_size"], int)
        self.assertIsInstance(audit, list)
        self.assertNotIn("secret", meta["relay"])
        self.assertNotIn("invite_url", meta["relay"])

    def test_redacts_secrets_in_log_and_audit(self):
        relay.set_require_secret(True)
        relay_secret = relay.get_secret()
        bridge_key = "bridge-secret-" + uuid.uuid4().hex
        os.environ["MATHQUEST_BRIDGE_KEY"] = bridge_key
        pw_hash, pw_salt = auth.hash_password("hunter22")
        api_key = "mqk_" + uuid.uuid4().hex
        invite_secret = "invite-" + uuid.uuid4().hex[:10]
        log_file = os.path.join(self.tmpdir, "app.log")
        lines = [
            "boot ok",
            f"relay invite relay://peer?secret={relay_secret}",
            f"peer relay://peer?secret={invite_secret}",
            f"bridge key {bridge_key}",
            "Authorization: Bearer tok_live_1234567890",
            "password=hunter22",
            f"pw_hash={pw_hash} pw_salt={pw_salt}",
            f"cookie: session={uuid.uuid4().hex} api={api_key}",
        ]
        with open(log_file, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.environ["MATHQUEST_LOG_FILE"] = log_file
        ops.audit("tester", "debug.redaction.check",
                  f"secret={relay_secret} bridge={bridge_key} relay://peer?secret=upSecret123")

        status, _, body = self.get("/api/v1/admin/debug-bundle", token=self.admin_token)
        self.assertEqual(status, 200)
        contents = ""
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            for name in zf.namelist():
                contents += zf.read(name).decode("utf-8")
        for leaked in (relay_secret, bridge_key, pw_hash, pw_salt, api_key, "hunter22",
                       invite_secret, "tok_live_1234567890", "upSecret123"):
            self.assertNotIn(leaked, contents)
        self.assertIn("secret=***", contents)
        self.assertIn("***", contents)

    def test_log_tail_limit_and_missing_file(self):
        log_file = os.path.join(self.tmpdir, "big.log")
        with open(log_file, "w", encoding="utf-8") as fh:
            for i in range(5000):
                fh.write(f"line {i:04d}\n")
        text, info = debugbundle.read_log_tail(path=log_file)
        self.assertEqual(info["lines"], debugbundle.MAX_LOG_LINES)
        self.assertEqual(len(text.splitlines()), debugbundle.MAX_LOG_LINES)
        self.assertEqual(text.splitlines()[0], "line 3000")
        self.assertTrue(text.endswith("line 4999\n"))
        self.assertTrue(info["truncated"])
        self.assertEqual(info["size"], os.path.getsize(log_file))

        # byte cap drops the oldest bytes and any partial line
        small, small_info = debugbundle.read_log_tail(path=log_file, max_lines=10, max_bytes=30)
        self.assertLessEqual(len(small.encode("utf-8")), 30)
        self.assertTrue(small.endswith("line 4999\n"))
        self.assertTrue(small_info["truncated"])

        os.environ["MATHQUEST_LOG_FILE"] = log_file
        status, _, body = self.get("/api/v1/admin/debug-bundle", token=self.admin_token)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            app_log = zf.read("app.log").decode("utf-8")
            meta = json.loads(zf.read("meta.json").decode("utf-8"))
        self.assertEqual(len(app_log.splitlines()), debugbundle.MAX_LOG_LINES)
        self.assertEqual(meta["log_size"], os.path.getsize(log_file))

        # missing log file: still a valid bundle, empty app.log
        os.environ["MATHQUEST_LOG_FILE"] = os.path.join(self.tmpdir, "does-not-exist.log")
        status, _, body = self.get("/api/v1/admin/debug-bundle", token=self.admin_token)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            self.assertEqual(zf.read("app.log"), b"")
            self.assertEqual(json.loads(zf.read("meta.json").decode("utf-8"))["log_size"], 0)

    def test_redact_text_patterns(self):
        self.assertEqual(debugbundle.redact_text("see relay://abc?secret=xyz123&x=1"),
                         "see relay://abc?secret=***&x=1")
        self.assertNotIn("tok_123456789", debugbundle.redact_text("Authorization: Bearer tok_123456789"))
        self.assertNotIn("hunter22", debugbundle.redact_text("password=hunter22"))
        self.assertNotIn("abcdef0123456789abcdef0123456789", debugbundle.redact_text("x " + "abcdef0123456789" * 2))
        self.assertNotIn("mqk_abcdefghijkl", debugbundle.redact_text("key=mqk_abcdefghijkl"))
        self.assertEqual(debugbundle.redact_text("normal log line"), "normal log line")


class RelayLoggingTests(unittest.TestCase):
    def setUp(self):
        relay._last_log.update(key=None, at=0.0)

    def _run(self, coro):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            asyncio.run(coro)
        return out.getvalue()

    def test_task_failure_is_logged_without_payload(self):
        class FakeClient(relay._Client):
            def __init__(self):
                super().__init__("ws://127.0.0.1:1")
                self.sent = []

            async def _send(self, msg):
                self.sent.append(msg)

        msg = {"id": "t1", "from": "peer", "payload": {
            "op": "verify/receipt", "body": {"secret": "payload-secret-999"}}}
        with mock.patch.object(relay, "_dispatch", side_effect=RuntimeError("boom")):
            output = self._run(FakeClient()._handle_task(msg))
        self.assertIn("[relay] task failed op=verify/receipt: boom", output)
        self.assertNotIn("payload-secret-999", output)

    def test_connection_events_are_logged_without_url_secrets(self):
        class FakeWS:
            def __init__(self):
                self.sent = []

            async def send(self, data):
                self.sent.append(data)

            async def recv(self):
                return json.dumps({"type": "registered", "relay_id": "relay-one"})

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def __aiter__(self):
                return self

            async def __anext__(self):
                raise StopAsyncIteration

        client = relay._Client("ws://relay.example:8501/?token=urltoken123")

        async def fake_sleep(_delay):
            client._stop = True

        fake_ws = types.SimpleNamespace(connect=lambda *a, **k: FakeWS())
        with mock.patch.dict(sys.modules, {"websockets": fake_ws}), \
                mock.patch.object(relay.asyncio, "sleep", fake_sleep):
            output = self._run(client.run())
        self.assertIn("[relay] connected to relay.example", output)
        self.assertIn("relay_id=relay-one", output)
        self.assertIn("[relay] disconnected from relay", output)
        self.assertNotIn("urltoken123", output)

    def test_connection_failure_reason_is_logged(self):
        client = relay._Client("ws://relay.example:8501")

        async def fake_sleep(_delay):
            client._stop = True

        def fail(*_a, **_k):
            raise OSError("connection refused")

        fake_ws = types.SimpleNamespace(connect=fail)
        with mock.patch.dict(sys.modules, {"websockets": fake_ws}), \
                mock.patch.object(relay.asyncio, "sleep", fake_sleep):
            output = self._run(client.run())
        self.assertIn("[relay] connection error: connection refused", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
