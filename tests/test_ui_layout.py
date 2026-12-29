"""UI layout regression: tabbed practice page, separate admin page, whiteboard."""
import os
import sys
import tempfile
import threading
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import db, server  # noqa: E402

STATIC = os.path.join(ROOT, "app", "static")


class UiLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def _fetch(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")

    def test_index_is_tabbed_and_has_flow_layout(self):
        status, html = self._fetch("/")
        self.assertEqual(status, 200)
        for tab in ("tabUeben", "tabFortschritt", "tabLernen", "tabKonto"):
            self.assertIn(f'id="{tab}"', html)
        self.assertIn('id="flowChips"', html)
        self.assertIn('id="flowStage"', html)
        self.assertIn("function showTab(", html)
        self.assertIn('static/admin.html', html)
        self.assertIn('static/app.css', html)

    def test_admin_parts_moved_to_own_page(self):
        status, html = self._fetch("/static/admin.html")
        self.assertEqual(status, 200)
        for marker in ('data-act="rename"', 'data-act="delete"', "/admin/users", "/admin/verify-status",
                       "/admin/verify-pending", 'id="friendsList"', "Zurück zum Üben"):
            self.assertIn(marker, html)
        # the practice page must not contain the admin user management any more
        _, index = self._fetch("/")
        self.assertNotIn('id="adminCard"', index)
        self.assertNotIn("/admin/users", index)

    def test_whiteboard_only_for_equation_challenge_mission_practice(self):
        _, html = self._fetch("/")
        self.assertIn('const BOARD_KINDS = ["equation", "challenge", "mission", "practice"]', html)
        self.assertNotIn('"warmup"', html.split("const BOARD_KINDS")[1].split(";")[0])
        self.assertIn('id="wbCanvas"', html)
        self.assertIn("touch-action", self._fetch("/static/app.css")[1])

    def test_whiteboard_fullscreen_overlay_and_per_user_prefs_ui(self):
        _, html = self._fetch("/")
        for marker in ('id="prefWbMode"', 'id="prefWbPen"', 'id="prefWbGrid"', 'id="prefWbPalm"',
                       'id="prefWbHint"', '/prefs', "function savePrefs(", "function loadPrefs(",
                       "function openBoardOverlay(", 'ov.id = "wbOverlay"', 'id="wbCanvasFs"',
                       "id=\"wbAnswer\"", "function wbMode(", "mq_wb_", "/ 1000"):
            self.assertIn(marker, html, marker)
        _, css = self._fetch("/static/app.css")
        for marker in (".wb-overlay", ".wb-stage", ".wb-stage.inline", ".wb-stage.grid", "env(safe-area-inset-top)",
                       "body.wb-open { overflow: hidden"):
            self.assertIn(marker, css, marker)
        _, sw = self._fetch("/sw.js")
        self.assertIn("eulerquest-shell-v17", sw)

    def test_relay_mesh_ui_markers_in_admin(self):
        _, html = self._fetch("/static/admin.html")
        for marker in ('id="relayCard"', 'id="relayStatus"', 'id="relayDiscoverable"', 'id="relayUrl"',
                       'id="relayQuery"', 'id="relayDirList"', "function loadRelay(", "function renderRelayCard(",
                       "function saveRelayUrl(", "function saveRelayDiscoverable(", "function searchRelayDirectory(",
                       "function addRelayFriend(", "/relay/config", "/relay/discoverable", "/relay/directory",
                       'id="relayRequireSecret"', 'id="relayInviteUrl"', 'id="relayDirect"',
                       "function saveRelayRequireSecret(", "function rotateRelaySecret(", "function connectByRelayId(",
                       "/relay/require-secret", "/relay/secret", "function pollRelayConnected(",
                       'id="debugBundleBox"', 'id="debugBundleBtn"', "function downloadDebugBundle(",
                       "/admin/debug-bundle", "a.download ="):
            self.assertIn(marker, html, marker)
        # the user-facing page no longer carries the admin relay controls
        _, idx = self._fetch("/")
        for marker in ('id="relayCard"', 'id="relayUrl"', "/relay/config", "function saveRelayUrl("):
            self.assertNotIn(marker, idx, marker)
        _, css = self._fetch("/static/app.css")
        self.assertIn(".relay-entry", css)

    def test_geometrium_growth_ui_markers(self):
        _, html = self._fetch("/")
        for marker in ('id="growthIcon"', 'class="stat stat-growth"', "function growthSVG(",
                       "function growthParams(", "function openGrowth(", "function loadGrowth(",
                       "function markGrowthSeen(", "function growthAfterLesson(", "function gBloom(",
                       "function gCrystal(", "/growth/seen", 'api("/growth")', "Growth"):
            self.assertIn(marker, html, marker)
        _, css = self._fetch("/static/app.css")
        for marker in (".growth-overlay", ".growth-big.growth-start", ".growth-badge", ".growth-icon svg"):
            self.assertIn(marker, css, marker)

    def test_whiteboard_tools_markers(self):
        _, html = self._fetch("/")
        for marker in ('id="wbEraserBtn"', "function wbToggleEraser(", "function wbExportPng(",
                       "function wbSyncTools(", 'data-color="#ff6b81"', 'data-color="#7cc8ff"',
                       "destination-out", "WB_KEYHANDLER", "function wbBaseWidth("):
            self.assertIn(marker, html, marker)

    def test_css_is_served(self):
        status, css = self._fetch("/static/app.css")
        self.assertEqual(status, 200)
        self.assertIn(".tabpane", css)
        self.assertIn(".chip", css)
        self.assertIn(".whiteboard", css)


if __name__ == "__main__":
    unittest.main(verbosity=2)
