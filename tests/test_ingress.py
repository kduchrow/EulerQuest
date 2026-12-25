"""Home Assistant ingress support: <base> injection, relative URLs, framing headers."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from urllib.parse import urljoin

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import db, server  # noqa: E402


class IngressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, path, ingress=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if ingress is not None:
            req.add_header("X-Ingress-Path", ingress)
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8"), {k.lower(): v for k, v in resp.headers.items()}

    def test_base_tag_is_root_without_ingress(self):
        status, html, _ = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn('<base href="/">', html)
        self.assertEqual(html.count("<base "), 1)

    def test_base_tag_uses_ingress_prefix(self):
        status, html, _ = self.get("/", ingress="/api/hassio_ingress/AbC123_-x/")
        self.assertEqual(status, 200)
        self.assertIn('<base href="/api/hassio_ingress/AbC123_-x/">', html)
        # admin page is served from /static/ too and must get the same base
        status, html, _ = self.get("/static/admin.html", ingress="/api/hassio_ingress/AbC123_-x")
        self.assertEqual(status, 200)
        self.assertIn('<base href="/api/hassio_ingress/AbC123_-x/">', html)

    def test_hostile_ingress_header_is_ignored(self):
        for bad in ("//evil.example", "/api/../api/x", '/"><script>', "http://evil.example/", "/x//y", ""):
            _, html, _ = self.get("/", ingress=bad)
            self.assertIn('<base href="/">', html, f"bad header accepted: {bad!r}")
            self.assertNotIn("evil", html)

    def test_framing_and_base_csp_for_ha_ingress_panel(self):
        _, _, headers = self.get("/")
        self.assertEqual(headers.get("x-frame-options"), "SAMEORIGIN")
        csp = headers.get("content-security-policy", "")
        self.assertIn("frame-ancestors 'self'", csp)
        self.assertIn("base-uri 'self'", csp)
        self.assertNotIn("frame-ancestors 'none'", csp)

    def test_ui_uses_relative_urls_only(self):
        with open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        with open(os.path.join(ROOT, "app", "static", "admin.html"), encoding="utf-8") as fh:
            admin = fh.read()
        for doc in (html, admin):
            self.assertIn('const API = "api/v1";', doc)
            self.assertNotIn('location.origin + "/api/v1"', doc)
            self.assertNotIn('href="/static/', doc)
            self.assertNotIn('src="/static/', doc)
        self.assertIn('href="static/app.css"', html)
        self.assertIn('href="manifest.json"', html)
        self.assertIn('href="static/admin.html"', html)
        self.assertIn('href="static/app.css"', admin)
        self.assertIn('href="./"', admin)
        self.assertIn("MQ_INGRESS", html)

    def test_manifest_paths_are_relative(self):
        status, raw, _ = self.get("/manifest.json")
        self.assertEqual(status, 200)
        manifest = json.loads(raw)
        self.assertEqual(manifest["start_url"], "./")
        self.assertEqual(manifest["scope"], "./")
        self.assertEqual(manifest["id"], "./")
        for icon in manifest["icons"]:
            self.assertFalse(icon["src"].startswith("/"), icon["src"])
            url = urljoin(f"http://127.0.0.1:{self.port}/", icon["src"])
            with urllib.request.urlopen(url, timeout=10) as resp:
                self.assertEqual(resp.status, 200)
        for shortcut in manifest.get("shortcuts", []):
            self.assertFalse(shortcut["url"].startswith("/"), shortcut["url"])


if __name__ == "__main__":
    unittest.main()
