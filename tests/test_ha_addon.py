"""Home Assistant add-on package: config.yaml, Dockerfile pin and run.sh option mapping."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import server  # noqa: E402

ADDON = os.path.join(ROOT, "ha-addon", "eulerquest")


class HaAddonTests(unittest.TestCase):
    def _read(self, name):
        with open(os.path.join(ADDON, name), encoding="utf-8") as fh:
            return fh.read()

    def test_config_yaml_is_a_valid_ingress_addon(self):
        text = self._read("config.yaml")
        for needle in ("slug: eulerquest", "ingress: true", "ingress_port: 8488",
                       "startup: application", "boot: auto", "ports:", "amd64", "aarch64",
                       "ingress_entry: /"):
            self.assertIn(needle, text)
        try:
            import yaml
        except Exception:
            self.skipTest("PyYAML not installed")
        cfg = yaml.safe_load(text)
        self.assertEqual(cfg["slug"], "eulerquest")
        self.assertTrue(cfg["ingress"])
        self.assertEqual(cfg["ingress_port"], 8488)
        self.assertEqual(sorted(cfg["arch"]), ["aarch64", "amd64"])
        self.assertEqual(cfg["version"], server.SERVER_VERSION)
        for opt in ("node_name", "node_url", "admin_users", "timezone", "bridge_key", "wolfram_app_id", "relay_url"):
            self.assertIn(opt, cfg["schema"])
        env = cfg["environment"]
        self.assertEqual(env["MATHQUEST_DB"], "/data/mathquest.db")
        self.assertEqual(env["MATHQUEST_DATA_DIR"], "/data")
        self.assertEqual(cfg["options"]["relay_url"], "wss://relay.eulerquest.de")

    def test_dockerfile_wraps_the_published_image(self):
        text = self._read("Dockerfile")
        self.assertIn("FROM ghcr.io/kduchrow/eulerquest:latest", text)
        self.assertIn('ENTRYPOINT ["/bin/sh", "/run.sh"]', text)
        self.assertIn("COPY run.sh /run.sh", text)

    def test_run_sh_is_executable_and_valid(self):
        path = os.path.join(ADDON, "run.sh")
        self.assertTrue(os.stat(path).st_mode & stat.S_IXUSR, "run.sh must be executable in git")
        proc = subprocess.run(["sh", "-n", path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_run_sh_maps_options_json_to_environment(self):
        tmp = tempfile.mkdtemp(prefix="mqaddon-")
        try:
            with open(os.path.join(tmp, "options.json"), "w", encoding="utf-8") as fh:
                json.dump({"node_name": "Papenberge", "node_url": "https://math.example.org",
                           "admin_users": "alice, bob", "timezone": "Europe/Berlin",
                           "bridge_key": "secret-key", "wolfram_app_id": "",
                           "relay_url": "ws://relay.example.org:8501", "unknown": "x"}, fh)
            stub = os.path.join(tmp, "stub.py")
            with open(stub, "w", encoding="utf-8") as fh:
                fh.write("import json, os\n"
                         "print(json.dumps({k: os.environ.get(k) for k in "
                         "['MATHQUEST_NODE_NAME','MATHQUEST_NODE_URL','MATHQUEST_ADMIN_USERS','TZ',"
                         "'MATHQUEST_TZ','MATHQUEST_BRIDGE_KEY','WOLFRAM_APP_ID','MATHQUEST_PORT',"
                         "'MATHQUEST_DB','MATHQUEST_DATA_DIR','MATHQUEST_RELAY_URL']}))\n")
            script = self._read("run.sh").replace("/data", tmp).replace("/app/run.py", stub)
            sh = os.path.join(tmp, "run_test.sh")
            with open(sh, "w", encoding="utf-8") as fh:
                fh.write(script)
            clean_env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")}
            proc = subprocess.run(["sh", sh], capture_output=True, text=True, timeout=30, env=clean_env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            env = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(env["MATHQUEST_NODE_NAME"], "Papenberge")
            self.assertEqual(env["MATHQUEST_NODE_URL"], "https://math.example.org")
            self.assertEqual(env["MATHQUEST_ADMIN_USERS"], "alice, bob")
            self.assertEqual(env["TZ"], "Europe/Berlin")
            self.assertEqual(env["MATHQUEST_TZ"], "Europe/Berlin")
            self.assertEqual(env["MATHQUEST_BRIDGE_KEY"], "secret-key")
            self.assertEqual(env["MATHQUEST_RELAY_URL"], "ws://relay.example.org:8501")
            self.assertIsNone(env["WOLFRAM_APP_ID"])  # empty option -> not exported
            self.assertEqual(env["MATHQUEST_DB"], os.path.join(tmp, "mathquest.db"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_one_click_my_home_assistant_button_and_install_docs(self):
        from urllib.parse import quote
        target = "https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=" + quote(
            "https://github.com/kduchrow/EulerQuest", safe="")
        for name in (os.path.join(ROOT, "docs", "INSTALL.md"),
                     os.path.join(ROOT, "README.md"),
                     os.path.join(ADDON, "README.md")):
            with open(name, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn(target, text, name)
            self.assertIn("my.home-assistant.io/badges/supervisor_add_addon_repository.svg", text, name)
        with open(os.path.join(ROOT, "docs", "INSTALL.md"), encoding="utf-8") as fh:
            install = fh.read()
        for needle in ("Home Assistant add-on", "Docker Compose", "Unraid", "Plain Python",
                       "Backups and updates", "Troubleshooting", "relay_url", "Add to home screen",
                       "wss://relay.eulerquest.de", "public default relay"):
            self.assertIn(needle, install)

    def test_unraid_compose_stack(self):
        with open(os.path.join(ROOT, "unraid", "docker-compose.yml"), encoding="utf-8") as fh:
            text = fh.read()
        for needle in ("image: ghcr.io/kduchrow/eulerquest:latest", "/mnt/user/appdata/eulerquest:/data",
                       '"8488:8488"', "EULERQUEST_DB: /data/mathquest.db", "EULERQUEST_RELAY_URL: \"wss://relay.eulerquest.de\"",
                       "PUID: \"99\"", "PGID: \"100\"", "healthcheck:", "restart: unless-stopped"):
            self.assertIn(needle, text, needle)
        try:
            import yaml
        except Exception:
            self.skipTest("PyYAML not installed")
        doc = yaml.safe_load(text)
        svc = doc["services"]["eulerquest"]
        self.assertEqual(svc["image"], "ghcr.io/kduchrow/eulerquest:latest")
        self.assertEqual(svc["ports"], ["8488:8488"])
        self.assertIn("EULERQUEST_ADMIN_USERS", svc["environment"])
        with open(os.path.join(ROOT, "docs", "INSTALL.md"), encoding="utf-8") as fh:
            install = fh.read()
        self.assertIn("unraid/docker-compose.yml", install)
        self.assertIn("Compose Manager", install)

    def test_ci_builds_arm64_too(self):
        with open(os.path.join(ROOT, ".github", "workflows", "docker.yml"), encoding="utf-8") as fh:
            wf = fh.read()
        self.assertIn("linux/amd64,linux/arm64", wf)
        self.assertIn("docker/setup-qemu-action", wf)


if __name__ == "__main__":
    unittest.main()
