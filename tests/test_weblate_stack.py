"""Weblate self-hosting stack: compose file, environment template, docs."""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STACK = os.path.join(ROOT, "deploy", "weblate")


class WeblateStackTests(unittest.TestCase):
    def _read(self, name):
        with open(os.path.join(STACK, name), encoding="utf-8") as fh:
            return fh.read()

    def test_compose_services_images_and_port(self):
        text = self._read("docker-compose.yml")
        for needle in ("image: weblate/weblate:2026.12.2.0", "image: postgres:19-alpine",
                       "image: valkey/valkey:9.2.2", '"8090:8080"', "env_file:", "./environment",
                       "/mnt/user/appdata/weblate", "read_only: true", "depends_on:"):
            self.assertIn(needle, text, needle)
        try:
            import yaml
        except Exception:
            self.skipTest("PyYAML not installed")
        doc = yaml.safe_load(text)
        self.assertEqual(set(doc["services"]), {"cache", "database", "weblate"})
        self.assertEqual(doc["services"]["weblate"]["ports"], ["8090:8080"])

    def test_environment_template(self):
        env = self._read("environment.example")
        for needle in ("WEBLATE_SITE_DOMAIN=translate.eulerquest.de", "WEBLATE_ADMIN_EMAIL=info@eulerquest.de",
                       "WEBLATE_ADMIN_PASSWORD=", "POSTGRES_PASSWORD=", "POSTGRES_HOST=database",
                       "REDIS_HOST=cache", "WEBLATE_ALLOWED_HOSTS=translate.eulerquest.de",
                       "WEBLATE_ENABLE_HTTPS=1", "WEBLATE_IP_PROXY_HEADER=HTTP_X_FORWARDED_FOR",
                       "WEBLATE_REGISTRATION_OPEN=1"):
            self.assertIn(needle, env, needle)
        # secrets must be placeholders, never real passwords
        for line in env.splitlines():
            if line.startswith(("WEBLATE_ADMIN_PASSWORD=", "POSTGRES_PASSWORD=")):
                self.assertIn("change-me", line)

    def test_readme_guides_the_setup(self):
        readme = self._read("README.md")
        for needle in ("/boot/compose/weblate", "Compose Manager", "cp environment.example environment",
                       "translate.eulerquest.de", "172.16.10.10:8090", "app/locales/*.json",
                       "monolingual", "__simple", "fine-grained"):
            self.assertIn(needle, readme, needle)

    def test_wiki_points_to_the_stack(self):
        with open(os.path.join(ROOT, "docs", "wiki", "translations.md"), encoding="utf-8") as fh:
            wiki = fh.read()
        self.assertIn("translate.eulerquest.de", wiki)
        self.assertIn("deploy/weblate", wiki)


if __name__ == "__main__":
    unittest.main()
