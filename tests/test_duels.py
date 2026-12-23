"""Tests for weekly duels against a friend-server player (issue #12)."""
import os
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("MATHQUEST_DB", os.path.join(tempfile.mkdtemp(prefix="mqtest-"), "test.db"))
os.environ.setdefault("MATHQUEST_MATRIX_ENABLED", "0")

from app import auth, db, duels, engine  # noqa: E402


class DuelTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        duels.ensure_schema()
        self._seq = 0
        self.user_id = self._new_user()

    def _new_user(self):
        username = "duelist" + uuid.uuid4().hex[:10]
        return auth.register(username, "secret123")

    def _lesson(self, day, user_id=None, kind="warmup"):
        lesson_id = "l_" + uuid.uuid4().hex[:12]
        db.execute(
            "INSERT INTO lessons(id, user_id, day, kind, level, status, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (lesson_id, user_id or self.user_id, day, kind, 1, "open", db.now()),
        )
        return lesson_id

    def _task(self, lesson_id, points, correct=1):
        self._seq += 1
        db.execute(
            "INSERT INTO tasks(lesson_id, seq, prompt, answer, kind, meta, explanation, "
            "correct, answered_at, points) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (lesson_id, self._seq, "p", "a", "int", "{}", "", correct, 1, points),
        )

    def _week_points(self, day, points, user_id=None):
        lesson_id = self._lesson(day, user_id=user_id)
        self._task(lesson_id, points)

    def _duel(self, week, player="anna", url="https://peer.example", user_id=None):
        """Create a duel and pin it to a fixed ISO week."""
        row = duels.create(user_id or self.user_id, url, player)
        db.execute("UPDATE duels SET week=? WHERE id=?", (week, row["id"]))
        return db.one("SELECT * FROM duels WHERE id=?", (row["id"],))

    # ------------------------------------------------------------ ISO weeks

    def test_week_key_iso_boundaries(self):
        self.assertEqual(duels.week_key("2026-12-27"), "2026-W52")
        self.assertEqual(duels.week_key("2026-12-28"), "2026-W53")
        self.assertEqual(duels.week_key("2026-12-21"), "2026-W52")
        self.assertEqual(duels.week_key("2027-01-03"), "2026-W53")
        self.assertEqual(duels.week_key("2027-01-04"), "2027-W01")
        self.assertEqual(duels.week_key("2026-01-01"), "2026-W01")
        # default is today in the configured local timezone
        self.assertEqual(duels.week_key(), duels.week_key(engine.today()))
        with self.assertRaises(ValueError):
            duels.week_key("27.12.2026")

    def test_week_bounds(self):
        self.assertEqual(duels.week_bounds("2026-W52"), ("2026-12-21", "2026-12-27"))
        self.assertEqual(duels.week_bounds("2026-W53"), ("2026-12-28", "2027-01-03"))
        self.assertEqual(duels.week_bounds("2027-W01"), ("2027-01-04", "2027-01-10"))
        monday, sunday = duels.week_bounds("2026-W52")
        self.assertEqual(duels.week_key(monday), "2026-W52")
        self.assertEqual(duels.week_key(sunday), "2026-W52")
        for bad in ("2026-52", "2026-W60", "nope", "", None, "2026-Wxx"):
            with self.assertRaises(ValueError):
                duels.week_bounds(bad)

    # ------------------------------------------------------------ create

    def test_create_defaults_and_validation(self):
        row = duels.create(self.user_id, "https://peer.example/", "anna", now=1234)
        self.assertEqual(row["local_user_id"], self.user_id)
        self.assertEqual(row["week"], duels.week_key())
        self.assertEqual(row["peer_url"], "https://peer.example")
        self.assertEqual(row["peer_player"], "anna")
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["created_at"], 1234)
        self.assertIsNone(row["responded_at"])
        # the inserted week is listed by default
        self.assertEqual([d["id"] for d in duels.list_for_user(self.user_id)], [row["id"]])

        duels.create(self.user_id, "http://other.example", "anna")
        for peer_url, peer_player in (
            ("", "anna"),
            ("peer.example", "anna"),
            ("ftp://peer.example", "anna"),
            ("https://", "anna"),
            (None, "anna"),
            ("https://peer.example", ""),
            ("https://peer.example", "   "),
            ("https://peer.example", "x" * 81),
            ("https://peer.example", None),
            ("https://peer.example", 5),
        ):
            with self.assertRaises(ValueError):
                duels.create(self.user_id, peer_url, peer_player)

    def test_duplicate_raises(self):
        duels.create(self.user_id, "https://peer.example", "anna")
        with self.assertRaises(ValueError):
            duels.create(self.user_id, "https://peer.example", "anna")
        # trailing slash normalises to the same peer_url
        with self.assertRaises(ValueError):
            duels.create(self.user_id, "https://peer.example/", "anna")
        # same player on another server is a different duel
        duels.create(self.user_id, "https://other.example", "anna")
        # same player for another user is fine too
        other = self._new_user()
        duels.create(other, "https://peer.example", "anna")
        self.assertEqual(len(duels.list_for_user(self.user_id)), 2)
        self.assertEqual(len(duels.list_for_user(other)), 1)

    # ------------------------------------------------------------ listing

    def test_list_for_user_scoped_to_week_and_user(self):
        first = duels.create(self.user_id, "https://a.example", "anna")
        second = duels.create(self.user_id, "https://b.example", "bert")
        third = duels.create(self.user_id, "https://c.example", "carol")
        other = self._new_user()
        duels.create(other, "https://a.example", "anna")

        rows = duels.list_for_user(self.user_id)
        self.assertEqual([r["id"] for r in rows], [first["id"], second["id"], third["id"]])
        self.assertEqual(len(duels.list_for_user(other)), 1)

        # a duel pinned to another week only shows up for that week
        db.execute("UPDATE duels SET week=? WHERE id=?", ("2026-W10", second["id"]))
        self.assertEqual([r["id"] for r in duels.list_for_user(self.user_id)], [first["id"], third["id"]])
        old = duels.list_for_user(self.user_id, "2026-W10")
        self.assertEqual([r["id"] for r in old], [second["id"]])
        self.assertEqual(duels.list_for_user(self.user_id, "2026-W11"), [])

    # ------------------------------------------------------------ weekly_points

    def test_weekly_points_only_counts_tasks_inside_week(self):
        self._week_points("2026-12-20", 5)    # Sunday of W51
        self._week_points("2026-12-21", 10)   # Monday of W52
        self._week_points("2026-12-27", 7)    # Sunday of W52
        self._week_points("2026-12-28", 100)  # Monday of W53
        other = self._new_user()
        self._week_points("2026-12-22", 50, user_id=other)  # foreign user inside W52

        self.assertEqual(duels.weekly_points(self.user_id, "2026-W52"), 17)
        self.assertEqual(duels.weekly_points(self.user_id, "2026-W51"), 5)
        self.assertEqual(duels.weekly_points(self.user_id, "2026-W53"), 100)
        self.assertEqual(duels.weekly_points(self.user_id, "2026-W10"), 0)
        self.assertEqual(duels.weekly_points(other, "2026-W52"), 50)

    def test_weekly_points_defaults_to_current_week(self):
        today = engine.today()
        self._week_points(today, 12)
        self.assertEqual(duels.weekly_points(self.user_id), 12)
        self.assertEqual(duels.weekly_points(self.user_id), duels.weekly_points(self.user_id, duels.week_key(today)))

    # ------------------------------------------------------------ respond

    def test_respond_only_own_pending_duel(self):
        duel = duels.create(self.user_id, "https://peer.example", "anna")
        with self.assertRaises(ValueError):
            duels.respond(self.user_id, 999999, True)
        other = self._new_user()
        with self.assertRaises(ValueError):
            duels.respond(other, duel["id"], True, now=10)

        accepted = duels.respond(self.user_id, duel["id"], True, now=2222)
        self.assertEqual(accepted["status"], "accepted")
        self.assertEqual(accepted["responded_at"], 2222)
        # answering twice is not allowed, neither accept nor decline
        with self.assertRaises(ValueError):
            duels.respond(self.user_id, duel["id"], False, now=3000)
        row = db.one("SELECT * FROM duels WHERE id=?", (duel["id"],))
        self.assertEqual(row["status"], "accepted")
        self.assertEqual(row["responded_at"], 2222)

        second = duels.create(self.user_id, "https://peer.example", "bert")
        declined = duels.respond(self.user_id, second["id"], False, now=3333)
        self.assertEqual(declined["status"], "declined")
        self.assertEqual(declined["responded_at"], 3333)

    # ------------------------------------------------------------ comparison

    def test_comparison_verdicts(self):
        duel = self._duel("2026-W52", player="anna")
        self._week_points("2026-12-21", 30)
        self._week_points("2026-12-27", 5)
        self._week_points("2026-12-28", 100)  # next week must not count

        def export(points):
            return {
                "node": {"id": "n1", "name": "PeerNode", "url": "https://peer.example"},
                "players": [
                    {"name": "bert", "points": 999},
                    {"name": "anna", "points": points},
                ],
            }

        win = duels.comparison(self.user_id, duel["id"], export(20))
        self.assertEqual(win, {
            "week": "2026-W52",
            "me": 35,
            "them": 20,
            "peer_player": "anna",
            "peer_node": "PeerNode",
            "status": "pending",
            "verdict": "win",
        })

        loss = duels.comparison(self.user_id, duel["id"], export(36))
        self.assertEqual(loss["them"], 36)
        self.assertEqual(loss["verdict"], "loss")

        draw = duels.comparison(self.user_id, duel["id"], export(35))
        self.assertEqual(draw["verdict"], "draw")

        # the named player's points are used, not the first player in the export
        self.assertEqual(sorted(win.keys()), sorted(
            ["week", "me", "them", "peer_player", "peer_node", "status", "verdict"]
        ))

    def test_comparison_missing_or_unreachable_peer(self):
        duel = self._duel("2026-W52", player="anna")
        self._week_points("2026-12-22", 21)

        for export in (None, {}, "boom", 42, ["nope"], {"node": {}, "players": "x"}):
            res = duels.comparison(self.user_id, duel["id"], export)
            self.assertEqual(res["me"], 21)
            self.assertEqual(res["week"], "2026-W52")
            self.assertEqual(res["peer_player"], "anna")
            self.assertEqual(res["status"], "pending")
            self.assertIsNone(res["them"])
            self.assertIsNone(res["verdict"])
            self.assertEqual(res["error"], "peer_unreachable")

        missing = duels.comparison(self.user_id, duel["id"], {"node": {"name": "P"}, "players": [{"name": "bert", "points": 3}]})
        self.assertIsNone(missing["them"])
        self.assertIsNone(missing["verdict"])
        self.assertEqual(missing["error"], "player_not_found")
        self.assertEqual(missing["peer_node"], "P")

        with self.assertRaises(ValueError):
            duels.comparison(self.user_id, 999999, None)
        other = self._new_user()
        with self.assertRaises(ValueError):
            duels.comparison(other, duel["id"], None)

    def test_comparison_hostile_export_shapes_never_raise(self):
        duel = self._duel("2026-W52", player="anna")
        self._week_points("2026-12-23", 9)
        hostile = [
            {"node": "notadict", "players": [None, 3, "x", {"name": 7}, {"name": "anna", "points": "abc"}]},
            {"node": {"name": 123}, "players": [{"name": "anna", "points": float("inf")}]},
            {"node": {"name": "x" * 500}, "players": [{"name": "anna", "points": None}]},
            {"players": {"name": "anna", "points": 5}},
            {"node": {"name": ["L"]}, "players": [{"name": "anna"}]},
        ]
        for export in hostile:
            res = duels.comparison(self.user_id, duel["id"], export)
            self.assertIsInstance(res, dict)
            self.assertEqual(res["me"], 9)
            self.assertIn("verdict", res)
            self.assertIn("them", res)
        # garbage points coerce to 0 instead of crashing -> a win for 9 points
        first = duels.comparison(self.user_id, duel["id"], hostile[0])
        self.assertEqual(first["them"], 0)
        self.assertEqual(first["verdict"], "win")
        self.assertIsNone(first["peer_node"])  # a non-dict node is ignored
        self.assertEqual(duels.comparison(self.user_id, duel["id"], hostile[1])["them"], 0)

    # ------------------------------------------------------------ schema

    def test_schema_created_and_idempotent(self):
        table = db.one("SELECT name FROM sqlite_master WHERE type='table' AND name='duels'")
        self.assertIsNotNone(table)
        duels.ensure_schema()
        duels.ensure_schema()
        row = duels.create(self.user_id, "https://peer.example", "anna")
        self.assertEqual([d["id"] for d in duels.list_for_user(self.user_id)], [row["id"]])
        self.assertEqual(set(row.keys()), {
            "id", "week", "local_user_id", "peer_url", "peer_player",
            "status", "created_at", "responded_at",
        })


if __name__ == "__main__":
    unittest.main()
