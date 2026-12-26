"""Language packs: normal + simple twins, fallback chain, lazy HTTP delivery, user prefs."""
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
SIMPLE = "__simple"


class PackTests(unittest.TestCase):
    def test_two_real_languages_and_two_levels(self):
        codes = {item["code"] for item in i18n.languages()}
        self.assertEqual(codes, {"de", "en"})
        self.assertNotIn("de-simple", codes)  # simple is a reading level, not a language
        self.assertEqual([l["code"] for l in i18n.levels()], ["standard", "simple"])
        self.assertEqual(i18n.fallback_chain("en"), ["de"])
        self.assertEqual(i18n.fallback_chain("de"), [])

    def test_every_key_has_a_simple_twin_and_no_orphans(self):
        for code in i18n.LANGUAGES:
            pack = i18n.pack(code)
            normal = {k for k in pack if not k.endswith(SIMPLE)}
            simple = {k[:-len(SIMPLE)] for k in pack if k.endswith(SIMPLE)}
            self.assertGreaterEqual(len(normal), 30, code)
            self.assertEqual(simple, normal, "%s: missing/orphan __simple keys" % code)
            for key in normal:
                for k in (key, key + SIMPLE):
                    value = pack[k]
                    self.assertIsInstance(value, str)
                    self.assertTrue(value.strip(), "%s:%s empty" % (code, k))

    def test_languages_share_the_same_key_set(self):
        de = set(i18n.base_keys("de"))
        en = set(i18n.base_keys("en"))
        self.assertEqual(de, en)

    def test_placeholder_positions_match_within_and_across_levels(self):
        def names(text):
            return sorted(PLACEHOLDER.findall(text))
        ref = {k: names(v) for k, v in i18n.pack("de").items() if not k.endswith(SIMPLE)}
        for code in i18n.LANGUAGES:
            for key, value in i18n.pack(code).items():
                base_key = key[:-len(SIMPLE)] if key.endswith(SIMPLE) else key
                self.assertEqual(names(value), ref[base_key], "%s:%s placeholders differ" % (code, key))

    def test_effective_adds_level(self):
        normal = i18n.effective("de", "standard")
        simple = i18n.effective("de", "simple")
        self.assertEqual(normal["login.title"], "Willkommen. Euler wartet.")
        self.assertEqual(simple["login.title"], "Willkommen! Euler wartet.")
        self.assertEqual(i18n.t("en", "login.submit"), "Log in")
        self.assertEqual(i18n.t("en", "login.title", level="simple"), "Welcome! Euler is waiting.")

    def test_simple_falls_back_to_own_normal_then_fallback_language(self):
        tmp = tempfile.mkdtemp(prefix="i18n-")
        old_dir = i18n._DIR
        try:
            for code, data in {
                # en has its own "a" but no simple twin -> own normal wins over German simple
                "de": {"a": "de-a", "a__simple": "de-a-simple", "b": "de-b", "b__simple": "de-b-simple"},
                "en": {"a": "en-a"},
            }.items():
                with open(os.path.join(tmp, code + ".json"), "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
            i18n._pack_cache.clear()
            i18n._effective_cache.clear()
            i18n._DIR = tmp
            self.assertEqual(i18n.effective("en", "simple")["a"], "en-a")
            # key missing in en entirely -> German simple twin for the simple level
            self.assertEqual(i18n.effective("en", "simple")["b"], "de-b-simple")
            self.assertEqual(i18n.effective("en", "standard")["b"], "de-b")
        finally:
            i18n._DIR = old_dir
            i18n._pack_cache.clear()
            i18n._effective_cache.clear()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_t_interpolates_and_returns_key_when_missing(self):
        self.assertEqual(i18n.t("de", "lang.saved"), "✓ Sprache gespeichert")
        self.assertEqual(i18n.t("de", "nope.missing"), "nope.missing")

    def test_accept_language_detection(self):
        self.assertEqual(i18n.detect("en-GB,en;q=0.9,de;q=0.5"), "en")
        self.assertEqual(i18n.detect("de-AT,de;q=0.9,en;q=0.8"), "de")
        self.assertEqual(i18n.detect("fr-FR,fr;q=0.9"), "de")
        self.assertEqual(i18n.detect(""), "de")
        self.assertEqual(i18n.detect("en;q=0, de;q=0.1"), "de")

    def test_resolve_language_and_level(self):
        self.assertEqual(i18n.resolve("en", "de-DE"), "en")
        self.assertEqual(i18n.resolve("", "en-US,en;q=0.9"), "en")
        self.assertEqual(i18n.resolve("xx", "fr"), "de")
        self.assertEqual(i18n.resolve_level("simple"), "simple")
        self.assertEqual(i18n.resolve_level("", "", ), "standard")
        self.assertEqual(i18n.resolve_level("", "de-simple"), "simple")  # legacy pref value
        self.assertEqual(i18n.resolve_level("bogus"), "standard")


class PrefLanguageTests(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def _uid(self):
        return auth.register("i18n" + os.urandom(4).hex(), "geheim")

    def test_language_and_level_roundtrip(self):
        uid = self._uid()
        defaults = prefs.get(uid)
        self.assertEqual(defaults["language"], "")
        self.assertEqual(defaults["reading_level"], "")
        out = prefs.update(uid, {"language": "en", "reading_level": "simple"})
        self.assertEqual((out["language"], out["reading_level"]), ("en", "simple"))
        stored = prefs.get(uid)
        self.assertEqual((stored["language"], stored["reading_level"]), ("en", "simple"))
        # whiteboard prefs stay independent
        out = prefs.update(uid, {"whiteboard": {"mode": "inline"}})
        self.assertEqual((out["language"], out["reading_level"]), ("en", "simple"))
        self.assertEqual(out["whiteboard"]["mode"], "inline")
        out = prefs.update(uid, {"reading_level": "standard"})
        self.assertEqual(out["reading_level"], "standard")
        self.assertEqual(out["language"], "en")

    def test_legacy_combined_code_is_migrated(self):
        uid = self._uid()
        out = prefs.update(uid, {"language": "de-simple"})
        self.assertEqual((out["language"], out["reading_level"]), ("de", "simple"))
        # raw stored legacy value (from the previous release) is also understood
        db.execute("UPDATE user_prefs SET data=? WHERE user_id=?",
                   (json.dumps({"language": "en-simple"}), uid))
        stored = prefs.get(uid)
        self.assertEqual((stored["language"], stored["reading_level"]), ("en", "simple"))

    def test_bad_values_rejected(self):
        uid = self._uid()
        for bad in ("fr", "de-DE", 1, None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                prefs.update(uid, {"language": bad})
        for bad in ("easy", "advanced", 1, None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                prefs.update(uid, {"reading_level": bad})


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

    def test_catalogue_endpoint(self):
        status, data = self._req("/api/v1/i18n", headers={"Accept-Language": "en-US,en;q=0.9"})
        self.assertEqual(status, 200)
        self.assertEqual(data["default"], "de")
        self.assertEqual(data["default_level"], "standard")
        self.assertEqual(data["detected"], "en")
        self.assertEqual((data["lang"], data["level"]), ("en", "standard"))
        self.assertEqual({l["code"] for l in data["languages"]}, {"de", "en"})
        self.assertEqual({l["code"] for l in data["levels"]}, {"standard", "simple"})

    def test_pack_endpoint_contains_both_levels(self):
        status, data = self._req("/api/v1/i18n/de")
        self.assertEqual(status, 200)
        self.assertEqual(data["lang"], "de")
        self.assertTrue(data["hash"])
        self.assertEqual(data["strings"]["login.title"], "Willkommen. Euler wartet.")
        self.assertEqual(data["simple"]["login.title"], "Willkommen! Euler wartet.")
        self.assertNotIn("app.title__simple", data["strings"])
        self.assertNotIn("app.title__simple", data["simple"])
        status, en = self._req("/api/v1/i18n/en")
        self.assertEqual(status, 200)
        self.assertEqual(en["fallback"], ["de"])
        self.assertEqual(en["simple"]["login.submit"], "Log in")

    def test_unknown_language_is_404(self):
        status, data = self._req("/api/v1/i18n/fr")
        self.assertEqual(status, 404)
        self.assertIn("error", data)
        status, _ = self._req("/api/v1/i18n/de-simple")
        self.assertEqual(status, 404)

    def test_user_prefs_win_over_header(self):
        status, reg = self._req("/api/v1/register", method="POST",
                               body={"username": "i18napi" + os.urandom(4).hex(), "password": "geheim"})
        self.assertEqual(status, 201)
        authz = {"Authorization": "Bearer " + reg["token"]}
        status, prefs_out = self._req("/api/v1/prefs", method="POST", headers=authz,
                                      body={"language": "en", "reading_level": "simple"})
        self.assertEqual(status, 200)
        self.assertEqual(prefs_out["prefs"]["reading_level"], "simple")
        status, data = self._req("/api/v1/i18n", headers={**authz, "Accept-Language": "de-DE"})
        self.assertEqual(status, 200)
        self.assertEqual((data["lang"], data["level"], data["detected"]), ("en", "simple", "de"))


class I18nUiTests(unittest.TestCase):
    def test_index_markers(self):
        with open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        for marker in ('data-i18n="login.title"', 'data-i18n-placeholder="login.username"',
                       'data-i18n="nav.practice"', 'data-i18n-title="stats.geometrium_title"',
                       'id="prefLang"', 'id="prefLevel"', 'id="langCard"',
                       'data-i18n="lang.language"', 'data-i18n="lang.level"',
                       "function t(", "function applyI18n(", "async function setLanguage(",
                       "async function setLevel(", "async function initI18n(", "initI18n().then(loadOidcProvider)",
                       "I18N_LEVEL_KEY", "/i18n/"):
            self.assertIn(marker, html, marker)
        # the old four-language model must be gone
        self.assertNotIn("de-simple", html)
        self.assertNotIn("en-simple", html)


if __name__ == "__main__":
    unittest.main()
