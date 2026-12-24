"""Relay config API: URL validation, admin-only endpoints, disabled state."""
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
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, db, relay, server  # noqa: E402


class RelayUrlTests(unittest.TestCase):
    def test_normalize_accepts_ws_and_wss(self):
        self.assertEqual(relay.normalize_relay_url("ws://127.0.0.1:8501/"), "ws://127.0.0.1:8501")
        self.assertEqual(relay.normalize_relay_url("  wss://relay.example.org  "), "wss://relay.example.org")
        self.assertEqual(relay.normalize_relay_url(""), "")
        self.assertEqual(relay.normalize_relay_url(None), "")

    def test_normalize_rejects_other_schemes_and_junk(self):
        for bad in ("http://x", "https://x", "ftp://x", "relay://abc", "ws://", "not a url",
                    "ws://" + "a" * 300):
            with self.assertRaises(ValueError, msg=bad):
                relay.normalize_relay_url(bad)


class RelayApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop("MATHQUEST_RELAY_URL", None)
        os.environ.pop("MATHQUEST_RELAY_CONFIG", None)
        os.environ["MATHQUEST_ADMIN_USERS"] = "relayadmin"
        os.environ["MATHQUEST_ADMIN_BOOTSTRAP"] = "relayboot"
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.admin = auth.issue_token(auth.register("relayadmin", "geheim", bootstrap="relayboot"))
        cls.user = auth.issue_token(auth.register("relayuser" + os.urandom(2).hex(), "geheim"))

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        os.environ.pop("MATHQUEST_ADMIN_USERS", None)
        os.environ.pop("MATHQUEST_ADMIN_BOOTSTRAP", None)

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

    def test_requires_auth_and_admin(self):
        self.assertEqual(self.req("GET", "/api/v1/relay")[0], 401)
        self.assertEqual(self.req("GET", "/api/v1/relay/directory")[0], 401)
        for path, body in (("/api/v1/relay/config", {"url": ""}),
                           ("/api/v1/relay/discoverable", {"discoverable": False})):
            self.assertEqual(self.req("POST", path, body)[0], 401)
            self.assertEqual(self.req("POST", path, body, token=self.user)[0], 403)
            self.assertEqual(self.req("POST", path, body, token=self.admin)[0], 200)

    def test_status_shape_and_disabled_directory(self):
        status, data = self.req("GET", "/api/v1/relay", token=self.user)
        self.assertEqual(status, 200)
        rel = data["relay"]
        for key in ("enabled", "url", "server_id", "discoverable", "connected"):
            self.assertIn(key, rel)
        self.assertFalse(rel["connected"])
        self.assertIn("url_source", rel)
        status, data = self.req("GET", "/api/v1/relay/directory", token=self.user)
        self.assertEqual(status, 503)
        self.assertIn("error", data)

    def test_config_validation_and_disable(self):
        status, data = self.req("POST", "/api/v1/relay/config", {"url": 123}, token=self.admin)
        self.assertEqual(status, 400, data)
        for bad in ("http://example.org", "relay://abc", "ws://"):
            status, data = self.req("POST", "/api/v1/relay/config", {"url": bad}, token=self.admin)
            self.assertEqual(status, 400, (bad, data))
        status, data = self.req("POST", "/api/v1/relay/config", {"url": ""}, token=self.admin)
        self.assertEqual(status, 200, data)
        self.assertFalse(data["relay"]["enabled"])
        self.assertEqual(data["relay"]["url_source"], "config")

    def test_discoverable_type_validation(self):
        status, data = self.req("POST", "/api/v1/relay/discoverable", {"discoverable": "false"}, token=self.admin)
        self.assertEqual(status, 400, data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
