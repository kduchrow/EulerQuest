"""Docs layout: slim README + wiki pages under docs/wiki with working relative links."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIKI = os.path.join(ROOT, "docs", "wiki")


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class DocsLayoutTests(unittest.TestCase):
    def test_readme_is_slim_and_links_out(self):
        readme = _read(os.path.join(ROOT, "README.md"))
        self.assertLess(len(readme.splitlines()), 130)
        for needle in ("docs/INSTALL.md", "docs/wiki/README.md",
                       "my.home-assistant.io/redirect/supervisor_add_addon_repository",
                       "docs/media/geometrium-howto.gif"):
            self.assertIn(needle, readme, needle)
        # deep documentation lives in the wiki, not in the README
        for moved in ("## API (v1)", "## Architecture", "## Relay cluster", "## MCP server",
                      "## Admin tools", "## Learning features"):
            self.assertNotIn(moved, readme, moved)

    def test_wiki_index_lists_every_page(self):
        index = _read(os.path.join(WIKI, "README.md"))
        pages = sorted(f for f in os.listdir(WIKI) if f.endswith(".md") and f != "README.md" and not f.startswith("_"))
        self.assertGreaterEqual(len(pages), 10)
        for page in pages:
            self.assertIn("(%s)" % page, index, page)
        self.assertIn("API (v1)", _read(os.path.join(WIKI, "api.md")))
        self.assertIn("/api/v1/", _read(os.path.join(WIKI, "api.md")))

    def test_relative_links_resolve(self):
        def check(path, base):
            text = _read(path)
            for target in re.findall(r"\]\(([^)]+)\)", text):
                if target.startswith(("http://", "https://", "#", "mailto:")):
                    continue
                rel = target.split("#", 1)[0]
                if not rel:
                    continue
                resolved = os.path.normpath(os.path.join(base, rel))
                self.assertTrue(os.path.exists(resolved), "%s -> %s" % (os.path.relpath(path, ROOT), target))

        check(os.path.join(ROOT, "README.md"), ROOT)
        check(os.path.join(ROOT, "docs", "INSTALL.md"), os.path.join(ROOT, "docs"))
        for name in os.listdir(WIKI):
            if name.endswith(".md"):
                check(os.path.join(WIKI, name), WIKI)

    def test_wiki_sync_workflow_publishes_to_github_wiki(self):
        with open(os.path.join(ROOT, ".github", "workflows", "wiki-sync.yml"), encoding="utf-8") as fh:
            wf = fh.read()
        for needle in ("repository: ${{ github.repository }}.wiki", "contents: write",
                       "docs/wiki", "mv README.md Home.md", "docs/INSTALL.md", "Installation.md",
                       "docs/media", "workflow_dispatch"):
            self.assertIn(needle, wf, needle)
        # sidebar page exists and links resolve
        sidebar = _read(os.path.join(WIKI, "_Sidebar.md"))
        self.assertIn("(README.md)", sidebar)
        self.assertIn("(../INSTALL.md)", sidebar)
        self.assertIn("(api.md)", sidebar)

    def test_wiki_keeps_the_full_api_description(self):
        api = _read(os.path.join(WIKI, "api.md"))
        for marker in ("/api/v1/me", "/api/v1/leaderboard", "Authorization", "Bearer"):
            self.assertIn(marker, api, marker)


if __name__ == "__main__":
    unittest.main()
