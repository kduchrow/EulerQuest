"""Language packs: parity, fallback chain, lazy HTTP delivery and user preference."""
import json
import os
import re
import shutil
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

from app import auth, db, i18n, prefs, server  # noqa: E402

PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


class PackTests(unittest.TestCase):
    def test_catalogue_has_normal_and_simple_variants_for_every_base(self):
        langs = {item["code"]: item for item in i18n.languages()}
        self.assertTrue(set(langs) >= {"de", "de-simple", "en", "en-simple"})
        for base in ("de", "en"):
            self.assertIn(base, langs)
            self.assertIn(base + "-simple", langs)
            self.assertEqual(langs[base]["base"], base)
            self.assertFalse(langs[base]["simple"])
            self.assertEqual(langs[base + "-simple"]["base"], base)
            self.assertTrue(langs[base + "-simple"]["simple"])
            self.assertEqual(i18n.fallback_chain(base + "-simple")[0], base)

    def test_all_packs_have_the_same_keys_and_no_empty_values(self):
        reference = set(i18n.pack("de"))
        self.assertGreaterEqual(len(reference), 25)
        for code in i18n.SUPPORTED:
            pack = i18n.pack(code)
            self.assertEqual(set(pack), reference, code)
            for key, value in pack.items():
                self.assertIsInstance(value, str, "%s:%s" % (code, key))
                self.assertTrue(value.strip(), "%s:%s is empty" % (code, key))

    def test_placeholder_positions_match_across_languages(self):
        def names(text):
            return sorted(PLACEHOLDER.findall(text))
        ref = {k: names(v) for k, v in i18n.pack("de").items()}
        for code in i18n.SUPPORTED:
            for key, value in i18n.pack(code).items():
                self.assertEqual(names(value), ref[key], "%s:%s placeholders differ" % (code, key))

    def test_strings_merge_fallback_chain(self):
        # Synthetic packs: de has base+extra, en-simple is missing one key which must
        # fall through en -> de.
        tmp = tempfile.mkdtemp(prefix="i18n-")
        old_dir = i18n._DIR
        try:
            for code, data in {
                "de": {"a": "de-a", "b": "de-b", "c": "de-c"},
                "de-simple": {"a": "de-simple-a", "b": "de-b", "c": "de-c"},
                "en": {"a": "en-a", "b": "en-b", "c": "en-c"},
                "en-simple": {"a": "en-simple-a", "b": "en-b", "c": "en-c"},
            }.items():
                with open(os.path.join(tmp, code + ".json"), "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
            i18n._pack_cache.clear()
            i18n._strings_cache.clear()
            i18n._DIR = tmp
            self.assertEqual(i18n.strings("en-simple")["a"], "en-simple-a")  # own pack wins
            self.assertEqual(i18n.strings("en-simple")["c"], "en-c")          # fallback to en
            self.assertEqual(i18n.strings("de-simple")["a"], "de-simple-a")
        finally:
            i18n._DIR = old_dir
            i18n._pack_cache.clear()
            i18n._strings_cache.clear()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_t_interpolates(self):
        self.assertEqual(i18n.t("de", "lang.saved"), "✓ Sprache gespeichert")
        self.assertEqual(i18n.t("de", "nope.missing"), "nope.missing")

    def test_accept_language_detection(self):
        self.assertEqual(i18n.detect("en-GB,en;q=0.9,de;q=0.5"), "en")
        self.assertEqual(i18n.detect("de-AT,de;q=0.9,en;q=0.8"), "de")
        self.assertEqual(i18n.detect("fr-FR,fr;q=0.9"), "de")  # unsupported -> default
        self.assertEqual(i18n.detect(""), "de")
        self.assertEqual(i18n.detect("en;q=0, de;q=0.1"), "de")  # q=0 is ignored

    def test_resolve_prefers_explicit_supported_pref(self):
        self.assertEqual(i18n.resolve("en-simple", "de-DE"), "en-simple")
        self.assertEqual(i18n.resolve("", "en-US,en;q=0.9"), "en")
        self.assertEqual(i18n.resolve("xx", "fr"), "de")


class PrefLanguageTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def _uid(self):
        return auth.register("i18n" + os.urandom(4).hex(), "geheim")

    def test_language_pref_roundtrip(self):
        uid = self._uid()
        self.assertEqual(prefs.get(uid)["language"], "")
        out = prefs.update(uid, {"language": "en-simple"})
        self.assertEqual(out["language"], "en-simple")
        self.assertEqual(prefs.get(uid)["language"], "en-simple")
        # whiteboard prefs remain untouched by a language patch and vice versa
        out = prefs.update(uid, {"whiteboard": {"mode": "inline"}})
        self.assertEqual(out["language"], "en-simple")
        self.assertEqual(out["whiteboard"]["mode"], "inline")
        out = prefs.update(uid, {"language": ""})
        self.assertEqual(out["language"], "")

    def test_unknown_language_rejected(self):
        uid = self._uid()
        for bad in ("fr", "de-DE", 1, None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                prefs.update(uid, {"language": bad})


class I18nApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def _req(self, path, method="GET", body=None, headers=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_languages_endpoint(self):
        status, data = self._req("/api/v1/i18n", headers={"Accept-Language": "en-US,en;q=0.9"})
        self.assertEqual(status, 200)
        self.assertEqual(data["default"], "de")
        self.assertEqual(data["detected"], "en")
        self.assertEqual(data["lang"], "en")
        codes = {item["code"] for item in data["languages"]}
        self.assertEqual(codes, {"de", "de-simple", "en", "en-simple"})

    def test_pack_endpoint_returns_merged_strings_and_metadata(self):
        status, data = self._req("/api/v1/i18n/en")
        self.assertEqual(status, 200)
        self.assertEqual(data["lang"], "en")
        self.assertEqual(data["base"], "en")
        self.assertFalse(data["simple"])
        self.assertEqual(data["fallback"], ["de"])
        self.assertTrue(data["hash"])
        self.assertEqual(data["strings"]["login.submit"], "Log in")
        status, simple = self._req("/api/v1/i18n/de-simple")
        self.assertEqual(status, 200)
        self.assertTrue(simple["simple"])
        self.assertEqual(simple["strings"]["login.submit"], "Einloggen")

    def test_unknown_pack_is_404(self):
        status, data = self._req("/api/v1/i18n/fr")
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_user_preference_wins_over_header(self):
        status, reg = self._req("/api/v1/register", method="POST",
                                body={"username": "i18napi" + os.urandom(4).hex(), "password": "geheim"})
        self.assertEqual(status, 201)
        token = reg["token"]
        authz = {"Authorization": "Bearer " + token}
        status, _ = self._req("/api/v1/prefs", method="POST", headers=authz, body={"language": "en-simple"})
        self.assertEqual(status, 200)
        status, data = self._req("/api/v1/i18n", headers={**authz, "Accept-Language": "de-DE"})
        self.assertEqual(status, 200)
        self.assertEqual(data["lang"], "en-simple")
        self.assertEqual(data["detected"], "de")


class I18nUiTests(unittest.TestCase):
    def test_index_ships_shell_markers_and_switcher(self):
        with open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        for marker in ('data-i18n="login.title"', 'data-i18n-placeholder="login.username"',
                       'data-i18n="nav.practice"', 'data-i18n-title="stats.geometrium_title"',
                       'id="prefLang"', 'id="langCard"', "function t(", "function applyI18n(",
                       "async function setLanguage(", "async function initI18n(", "initI18n();",
                       "/i18n/", "data-i18n=\"footer.text\""):
            self.assertIn(marker, html, marker)


if __name__ == "__main__":
    unittest.main()
