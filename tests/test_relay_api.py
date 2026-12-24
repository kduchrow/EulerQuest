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

from app import auth, db, engine, relay, server  # noqa: E402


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


class RelayMaskTests(unittest.TestCase):
    def test_mask_url_hides_secret_only(self):
        self.assertEqual(relay.mask_url("relay://abc123?secret=topsecret"), "relay://abc123?secret=***")
        self.assertEqual(relay.mask_url("relay://abc123"), "relay://abc123")
        self.assertEqual(relay.mask_url("http://peer.example.org"), "http://peer.example.org")
        self.assertEqual(relay.mask_url(""), "")
        self.assertEqual(relay.mask_url(None), "")
        # server-side ledger + validators must not leak invite secrets to normal users
        self.assertNotIn("topsecret", relay.mask_url("relay://abc?secret=topsecret&x=1"))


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

    def test_secret_endpoints_and_leak_free(self):
        admin, user = self.admin, self.user
        for path, body in (("/api/v1/relay/require-secret", {"require": True}),
                           ("/api/v1/relay/secret", {"action": "rotate"})):
            self.assertEqual(self.req("POST", path, body)[0], 401)
            self.assertEqual(self.req("POST", path, body, token=user)[0], 403)
        st, data = self.req("POST", "/api/v1/relay/require-secret", {"require": "yes"}, token=admin)
        self.assertEqual(st, 400, data)
        try:
            st, data = self.req("POST", "/api/v1/relay/require-secret", {"require": True}, token=admin)
            self.assertEqual(st, 200, data)
            self.assertTrue(data["relay"]["require_secret"])
            first = data["relay"]["invite_url"]
            self.assertIn("?secret=", first)
            self.assertEqual(data["relay"]["secret"], first.split("?secret=")[1])
            st, data = self.req("POST", "/api/v1/relay/secret", {"action": "rotate"}, token=admin)
            self.assertNotEqual(data["relay"]["secret"], first.split("?secret=")[1])
            st, data = self.req("POST", "/api/v1/relay/secret", {"action": "boom"}, token=admin)
            self.assertEqual(st, 400, data)
            st, data = self.req("GET", "/api/v1/relay", token=user)
            self.assertNotIn("secret", data["relay"])
            self.assertNotIn("invite_url", data["relay"])
            self.assertTrue(data["relay"]["require_secret"])
            st, data = self.req("GET", "/api/v1/relay", token=admin)
            self.assertIn("secret", data["relay"])
            self.assertIn("invite_url", data["relay"])
        finally:
            st, data = self.req("POST", "/api/v1/relay/secret", {"action": "clear"}, token=admin)
            self.assertEqual(st, 200, data)
            self.assertFalse(data["relay"]["require_secret"])

    def test_discoverable_type_validation(self):
        status, data = self.req("POST", "/api/v1/relay/discoverable", {"discoverable": "false"}, token=self.admin)
        self.assertEqual(status, 400, data)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class RelaySecretTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        for key in ("relay_secret", "relay_require_secret"):
            db.execute("DELETE FROM meta WHERE key=?", (key,))

    def tearDown(self):
        for key in ("relay_secret", "relay_require_secret"):
            db.execute("DELETE FROM meta WHERE key=?", (key,))

    def test_secret_lifecycle_and_invite_url(self):
        sid = db.get_meta("node_id")
        self.assertFalse(relay.require_secret())
        self.assertEqual(relay.invite_url(), "relay://" + sid)
        relay.set_require_secret(True)
        secret = relay.get_secret()
        self.assertGreaterEqual(len(secret), 16)
        inv = relay.invite_url()
        self.assertIn("?secret=" + secret, inv)
        relay.rotate_secret()
        new_secret = relay.get_secret()
        self.assertNotEqual(secret, new_secret)
        self.assertIn("?secret=" + new_secret, relay.invite_url())
        self.assertTrue(relay.require_secret())
        relay.clear_secret()
        self.assertEqual(relay.get_secret(), "")
        self.assertFalse(relay.require_secret())
        self.assertEqual(relay.invite_url(), "relay://" + sid)

    def test_dispatch_requires_secret_except_ping(self):
        relay.set_require_secret(True)
        secret = relay.get_secret()
        self.assertEqual(relay._dispatch({"op": "ping", "nonce": 7}), {"pong": 7})
        for payload in ({"op": "federation/export"},
                        {"op": "federation/export", "auth": "wrong"},
                        {"op": "checkpoint", "body": {}, "auth": ""}):
            res = relay._dispatch(payload)
            self.assertTrue(res.get("auth_required"), res)
            self.assertIn("error", res)
        res = relay._dispatch({"op": "federation/export", "auth": secret})
        self.assertIsInstance(res, dict)
        self.assertNotIn("error", res)
        # without requirement the secret is not needed
        relay.set_require_secret(False)
        self.assertNotIn("error", relay._dispatch({"op": "federation/export"}))

    def test_split_relay_url_with_secret(self):
        self.assertEqual(relay.split_relay_url("relay://abcd1234"), ("abcd1234", ""))
        self.assertEqual(relay.split_relay_url("relay://abcd1234?secret=tok_123-X"),
                         ("abcd1234", "tok_123-X"))
        for bad in ("relay://", "relay://abc", "relay://abcd?secret=xy", "relay://abcd/x",
                    "relay://abcd?foo=bar", "http://abcd"):
            with self.assertRaises(ValueError, msg=bad):
                relay.split_relay_url(bad)

    def test_add_friend_accepts_secret_invite_and_rejects_junk(self):
        url = "relay://peerid123?secret=abcd1234"
        engine.add_friend("Sec Peer", url)
        rows = engine.list_friends()
        self.assertTrue(any(r["url"] == url for r in rows))
        engine.remove_friend(url)
        for bad in ("relay://peerid123?secret=x", "relay://peerid123?secret=", "relay://peerid123?x=1"):
            with self.assertRaises(ValueError, msg=bad):
                engine.add_friend("Bad", bad)

