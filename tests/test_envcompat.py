"""EulerQuest env compatibility: EULERQUEST_* and legacy MATHQUEST_* alias each other."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import envcompat  # noqa: E402


class EnvCompatTests(unittest.TestCase):
    def test_new_prefix_is_mirrored_to_legacy(self):
        env = {"EULERQUEST_PORT": "8488", "PATH": "/bin"}
        envcompat.apply_aliases(env)
        self.assertEqual(env["MATHQUEST_PORT"], "8488")
        self.assertEqual(env["EULERQUEST_PORT"], "8488")

    def test_legacy_prefix_is_mirrored_to_new(self):
        env = {"MATHQUEST_ADMIN_USERS": "alice,bob"}
        envcompat.apply_aliases(env)
        self.assertEqual(env["EULERQUEST_ADMIN_USERS"], "alice,bob")

    def test_explicit_value_wins_over_mirror(self):
        env = {"EULERQUEST_PORT": "9000", "MATHQUEST_PORT": "8488"}
        envcompat.apply_aliases(env)
        self.assertEqual(env["EULERQUEST_PORT"], "9000")
        self.assertEqual(env["MATHQUEST_PORT"], "8488")

    def test_unrelated_vars_untouched(self):
        env = {"FOO": "1", "EULERQUESTX": "2"}
        envcompat.apply_aliases(env)
        self.assertEqual(env, {"FOO": "1", "EULERQUESTX": "2"})

    def test_server_reads_new_prefix_in_a_fresh_process(self):
        code = (
            "import os; os.environ['EULERQUEST_ADMIN_USERS']='carol'; "
            "os.environ['EULERQUEST_RELAY_URL']='wss://relay.example.org'; "
            "from app import admin, db, relay; db.init_db(); "
            "print('carol' in admin.admin_usernames(), relay.relay_url())"
        )
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "MATHQUEST_DB": "/tmp/envcompat-test.db"}
        proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("True wss://relay.example.org", proc.stdout)


if __name__ == "__main__":
    unittest.main()
