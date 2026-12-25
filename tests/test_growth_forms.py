"""Geometrium form parameters: server twin of the SVG renderer + uniqueness claims."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, db, growth, growth_forms  # noqa: E402


def _user(prefix="gf"):
    return auth.register(prefix + uuid.uuid4().hex[:6], "geheim")


def _js_params(seeds, algos=(1, 2, 3)):
    """Run the browser's own growthParams() under node and return the results."""
    with open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    js = "\n".join(re.findall(r"<script[^>]*>(.*?)</script>", html, re.S))
    core = js[js.index("function gHash(s)"):js.index("function renderGrowthIcon")]
    harness = core + (
        "\nconst seeds = %s;\nconst out = [];\n"
        "for (const algo of %s) for (const sd of seeds) { const p = growthParams(sd, algo);"
        " out.push({algo, seed: sd, family: p.family, palIdx: p.palIdx, k: p.k, delta: p.delta,"
        " branchK: p.branchK, branchW: p.branchW, facet: p.facet, core: p.core, ringRot: p.ringRot, twist: p.twist}); }\n"
        "console.log(JSON.stringify(out));\n"
    ) % (json.dumps(list(seeds)), json.dumps(list(algos)))
    path = os.path.join(tempfile.mkdtemp(prefix="mqjs-"), "core.js")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(harness)
    proc = subprocess.run(["node", path], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise AssertionError("node failed: " + proc.stderr[-800:])
    return json.loads(proc.stdout)


class GrowthFormsTests(unittest.TestCase):
    def test_python_params_match_browser_js(self):
        if not shutil.which("node"):
            self.skipTest("node not installed")
        seeds = ["9502614e05811419", "a1b2c3d4e5f60718", "deadbeefcafebabe", "0000000000000001",
                 "7f3a9c11e0b24d55", "f" * 32]
        rows = _js_params(seeds)
        for row in rows:
            py = growth_forms.params(row["seed"], row["algo"])
            for key in ("family", "k", "delta", "branchK", "branchW", "facet", "core", "ringRot", "twist"):
                self.assertEqual(py[key], row[key], f"algo {row['algo']} seed {row['seed']} key {key}")
            self.assertEqual(py["pal_idx"], row["palIdx"], f"palette mismatch algo {row['algo']}")

    def test_v1_parameters_are_stable(self):
        # algo 1 must stay byte-identical to the shipped 0.12.0 renderer (10 palettes, k in {4,5,6,8})
        for seed in ("9502614e05811419", "a1b2c3d4e5f60718"):
            p = growth_forms.params(seed, 1)
            self.assertLess(p["pal_idx"], 10)
            self.assertIn(p["k"], (4, 5, 6, 8))
            self.assertEqual(p["twist"], 0.0)
            self.assertIn(p["facet"], ["kite", "petal", "needle", "diamond", "leaf"])
        self.assertEqual(growth_forms.params("9502614e05811419", 1)["pal_idx"],
                         growth_forms.params("9502614e05811419", 1)["pal_idx"])

    def test_v2_widens_palettes_symmetry_and_traits(self):
        pals, ks, facets, cores, twists = set(), set(), set(), set(), set()
        for i in range(400):
            p = growth_forms.params("seed-%d" % i, 2)
            pals.add(p["pal_idx"])
            ks.add(p["k"])
            facets.add(p["facet"])
            cores.add(p["core"])
            twists.add(round(p["twist"], 3))
        self.assertGreater(len(pals), 18)                     # 24 palettes in play
        self.assertTrue({3, 7, 10, 12} & ks)                  # new k values appear
        self.assertTrue({"blade", "fan"} & facets)
        self.assertTrue({"gem", "halo"} & cores)
        self.assertGreater(len(twists), 100)                  # continuous spiral drift

    def test_fingerprints_are_collision_free_over_many_seeds(self):
        fps = set()
        for i in range(3000):
            fp = growth_forms.fingerprint("collision-probe-%d" % i, 2)
            fps.add(fp)
        self.assertEqual(len(fps), 3000)
        self.assertEqual(len({growth_forms.fingerprint("s%d" % i, 1) for i in range(1000)}), 1000)

    def test_fingerprint_is_deterministic_and_versioned(self):
        a = growth_forms.fingerprint("abc123", 2)
        b = growth_forms.fingerprint("abc123", 2)
        self.assertEqual(a, b)
        self.assertNotEqual(a, growth_forms.fingerprint("abc123", 1))
        self.assertNotEqual(a, growth_forms.fingerprint("abc124", 2))

    def test_new_run_claims_a_unique_form(self):
        db.init_db()
        uid = _user()
        run = growth.add_seed(uid, "day", f"{uid}:2026-05-01", day="2026-05-01") and growth.active_run(uid)
        self.assertEqual(run["algo_version"], 3)
        self.assertEqual(len(run["run_seed"]), 32)
        claim = db.one("SELECT * FROM growth_form_claims WHERE run_id=?", (run["id"],))
        self.assertIsNotNone(claim)
        self.assertEqual(claim["fingerprint"], growth_forms.fingerprint(run["run_seed"], 3))
        self.assertEqual(claim["user_id"], uid)

    def test_streak_break_runs_never_repeat_same_user_class(self):
        db.init_db()
        uid = _user()
        coarse = set()
        for i in range(6):
            growth.add_seed(uid, "day", f"{uid}:2026-06-{i + 1:02d}", day=f"2026-06-{i + 1:02d}")
            run = growth.active_run(uid)
            c = growth_forms.coarse(run["run_seed"], 2)
            self.assertNotIn(c, coarse)
            coarse.add(c)
            growth.on_streak_broken(uid, f"2026-06-{i + 1:02d}")
        self.assertEqual(len(coarse), 6)

    def test_claim_retries_when_fingerprint_taken(self):
        db.init_db()
        uid = _user()
        seeds = iter(["candidate-0", "candidate-1", "candidate-2"])
        real_fp = growth_forms.fingerprint
        dup_fp = real_fp("candidate-0", 2)
        db.execute("INSERT INTO growth_form_claims(fingerprint, user_id, run_id, coarse, created_at) "
                   "VALUES(?,?,NULL,?,?)", (dup_fp, 999999, "taken-" + uuid.uuid4().hex, db.now()))
        orig_token, orig_fp = growth.secrets.token_hex, growth_forms.fingerprint
        growth.secrets.token_hex = lambda n=16: next(seeds)
        growth_forms.fingerprint = lambda s, a=2: real_fp(s, a)
        try:
            seed, fp = growth._claim_seed(uid, 2)
        finally:
            growth.secrets.token_hex = orig_token
            growth_forms.fingerprint = orig_fp
        self.assertEqual(seed, "candidate-1")
        self.assertNotEqual(fp, dup_fp)

    def test_claim_retries_when_user_class_repeats(self):
        db.init_db()
        uid = _user()
        seeds = iter(["class-0", "class-1", "class-2"])
        real_fp, real_coarse = growth_forms.fingerprint, growth_forms.coarse
        first_coarse = real_coarse("class-0", 2)
        db.execute("INSERT INTO growth_form_claims(fingerprint, user_id, run_id, coarse, created_at) "
                   "VALUES(?,?,NULL,?,?)", (real_fp("other", 2), uid, first_coarse, db.now()))
        orig_token = growth.secrets.token_hex
        growth.secrets.token_hex = lambda n=16: next(seeds)
        growth_forms.coarse = lambda s, a=2: first_coarse if s == "class-0" else real_coarse(s, a)
        try:
            seed, fp = growth._claim_seed(uid, 2)
        finally:
            growth.secrets.token_hex = orig_token
            growth_forms.coarse = real_coarse
        self.assertEqual(seed, "class-1")

    def test_legacy_runs_are_backfilled_and_collisions_reseeded(self):
        db.init_db()
        uid1, uid2 = _user("lg"), _user("lg")
        shared = "legacy-seed-" + uuid.uuid4().hex
        ids = []
        for uid in (uid1, uid2):
            cur = db.execute(
                "INSERT INTO growth_runs(user_id, run_seed, started_day, status, algo_version, created_at, updated_at) "
                "VALUES(?,?,?,'archived',1,?,?)",
                (uid, shared, "2026-07-01", db.now(), db.now()),
            )
            ids.append(cur.lastrowid)
        db.set_meta("growth_claims_migrated", "")
        growth.ensure_claims()
        legacy1 = db.one("SELECT * FROM growth_runs WHERE id=?", (ids[0],))
        legacy2 = db.one("SELECT * FROM growth_runs WHERE id=?", (ids[1],))
        self.assertEqual(legacy1["run_seed"], shared)
        self.assertNotEqual(legacy2["run_seed"], shared)  # collision -> re-seeded
        self.assertEqual(legacy1["algo_version"], 1)
        self.assertEqual(legacy2["algo_version"], 1)
        c1 = db.one("SELECT * FROM growth_form_claims WHERE run_id=?", (ids[0],))
        c2 = db.one("SELECT * FROM growth_form_claims WHERE run_id=?", (ids[1],))
        self.assertEqual(c1["fingerprint"], growth_forms.fingerprint(shared, 1))
        self.assertEqual(c2["fingerprint"], growth_forms.fingerprint(legacy2["run_seed"], 1))
        self.assertNotEqual(c1["fingerprint"], c2["fingerprint"])
        self.assertTrue(db.get_meta("growth_claims_migrated"))

    def test_v3_geometry_matches_v2_so_claims_stay_valid(self):
        # v3 only adds the sky layer; geometry parameters (and fingerprints) are those of v2
        for seed in ("9502614e05811419", "abc123", "sky-var-3"):
            a, b = growth_forms.params(seed, 3), growth_forms.params(seed, 2)
            for key in ("family", "pal_idx", "k", "delta", "branchK", "branchW", "facet", "core", "ringRot", "twist"):
                self.assertEqual(a[key], b[key], key)
            self.assertEqual(growth_forms.fingerprint(seed, 3), growth_forms.fingerprint(seed, 2))
            self.assertEqual(growth_forms.coarse(seed, 3), growth_forms.coarse(seed, 2))

    def test_claim_table_has_unique_fingerprint(self):
        db.init_db()
        fp = growth_forms.fingerprint("unique-probe", 2)
        args = (fp, 1, None, "c" + uuid.uuid4().hex, db.now())
        db.execute("INSERT INTO growth_form_claims(fingerprint, user_id, run_id, coarse, created_at) "
                   "VALUES(?,?,?,?,?)", args)
        with self.assertRaises(Exception):
            db.execute("INSERT INTO growth_form_claims(fingerprint, user_id, run_id, coarse, created_at) "
                       "VALUES(?,?,?,?,?)", (fp, 2, None, "d" + uuid.uuid4().hex, db.now()))


class GrowthUiMarkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_algo_v2_renderer_markers(self):
        for marker in ("function gHash64", "function gRng64", "function gRngFor",
                       'gRngFor("mq-geo|", runSeed, p.algo)', 'gRngFor("mq-spark|", runSeed, p.algo)',
                       'gRngFor("mq-bloom|", runSeed, p.algo)', "twist", '"blade"', '"fan"', '"gem"', '"halo"'):
            self.assertIn(marker, self.html)
        block = self.html[self.html.index("const G_PALETTES = ["):]
        block = block[:block.index("];")]
        self.assertEqual(block.count("#"), 24 * 3)  # 24 palettes x 3 colours

    def test_algo_is_passed_from_run_to_renderer(self):
        self.assertIn("growthSVG(run.run_seed, run.kinds, { icon: true, algo: run.algo_version })", self.html)
        self.assertIn("growthSVG(run.run_seed, kinds, { algo: run.algo_version })", self.html)
        self.assertIn("{ icon: true, algo: g.algo_version }", self.html)

    def test_sky_layer_and_toggle_markers(self):
        for marker in ("function skyParams", "function gSky", 'gRngFor("mq-sky|", runSeed, 3)',
                       "function toggleGrowthLayer", 'const cls = "layer-no-" + kind',
                       '<g class="g-sky">', '<g class="g-geo">', "g = Math.ceil(n / 2), s = Math.floor(n / 2)"):
            self.assertIn(marker, self.html)
        self.assertIn("growth-layers", self.html)
        css = open(os.path.join(ROOT, "app", "static", "app.css"), encoding="utf-8").read()
        self.assertIn(".growth-big.layer-no-sky .g-sky", css)
        self.assertIn('id="glGeo"', self.html)
        self.assertIn('id="glSky"', self.html)

    def test_euler_belly_shows_current_geometrium(self):
        self.assertIn('id="eulerBelly" clip-path="url(#eubelly)"', self.html)
        self.assertIn("function renderEulerBelly()", self.html)
        self.assertIn("GROWTH && GROWTH.run", self.html)
        self.assertIn("preserveAspectRatio=\"xMidYMid meet\"", self.html)
        self.assertIn("renderEulerBelly();", self.html)


if __name__ == "__main__":
    unittest.main()
