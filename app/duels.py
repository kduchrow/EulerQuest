"""Weekly duels against a player of a friend server — issue #12.

A duel is a challenge for the current ISO week (Mon-Sun, local TZ) against one
named player on a friend node. Points are compared via the peer's federation
export; nothing here talks to the network, the caller passes the export in.
"""
import datetime
import sqlite3

from . import db, engine

SCHEMA = """
CREATE TABLE IF NOT EXISTS duels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week TEXT NOT NULL,
    local_user_id INTEGER NOT NULL,
    peer_url TEXT NOT NULL,
    peer_player TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at INTEGER NOT NULL,
    responded_at INTEGER,
    UNIQUE(local_user_id, week, peer_url, peer_player)
);
"""

WEEK_FORMAT = "Woche muss Format YYYY-Www haben"
_POINTS_MIN = -1_000_000_000
_POINTS_MAX = 1_000_000_000


def ensure_schema():
    conn = db.connect()
    conn.executescript(SCHEMA)
    conn.commit()


# ---------------------------------------------------------------- ISO weeks


def _as_date(d=None):
    if d is None:
        return datetime.datetime.now(engine.TZ).date()
    if isinstance(d, datetime.datetime):
        return d.date()
    if isinstance(d, datetime.date):
        return d
    try:
        return datetime.date.fromisoformat(str(d).strip())
    except (TypeError, ValueError):
        raise ValueError("Datum muss im Format YYYY-MM-DD vorliegen")


def week_key(d=None):
    """ISO week key like '2026-W52' for a 'YYYY-MM-DD' string or today."""
    iso = _as_date(d).isocalendar()
    return "%04d-W%02d" % (iso[0], iso[1])


def week_bounds(week):
    """(monday, sunday) date strings of an ISO week like '2026-W52'."""
    raw = str(week or "").strip()
    parts = raw.split("-W")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError(WEEK_FORMAT)
    try:
        monday = datetime.date.fromisocalendar(int(parts[0]), int(parts[1]), 1)
    except (TypeError, ValueError):
        raise ValueError(WEEK_FORMAT)
    sunday = monday + datetime.timedelta(days=6)
    return monday.isoformat(), sunday.isoformat()


# ---------------------------------------------------------------- validation


def _clean_url(peer_url):
    if not isinstance(peer_url, str):
        raise ValueError("peer_url muss eine URL sein")
    url = peer_url.strip().rstrip("/")
    if not url:
        raise ValueError("peer_url fehlt")
    if not url.startswith("http://") and not url.startswith("https://"):
        raise ValueError("peer_url muss mit http:// oder https:// beginnen")
    return url


def _clean_player(peer_player):
    if not isinstance(peer_player, str):
        raise ValueError("peer_player muss ein Name sein")
    name = peer_player.strip()
    if not name or len(name) > 80:
        raise ValueError("peer_player: 1 bis 80 Zeichen")
    return name


def _timestamp(now=None):
    return int(now) if now is not None else db.now()


# ---------------------------------------------------------------- API


def create(user_id, peer_url, peer_player, now=None):
    """Challenge a friend-server player for the current week."""
    ensure_schema()
    url = _clean_url(peer_url)
    player = _clean_player(peer_player)
    week = week_key()
    ts = _timestamp(now)
    if db.one(
        "SELECT id FROM duels WHERE local_user_id=? AND week=? AND peer_url=? AND peer_player=?",
        (user_id, week, url, player),
    ):
        raise ValueError("Duell gegen diesen Spieler gibt es diese Woche schon")
    try:
        cur = db.execute(
            "INSERT INTO duels(week, local_user_id, peer_url, peer_player, status, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (week, user_id, url, player, "pending", ts),
        )
    except sqlite3.IntegrityError:
        raise ValueError("Duell gegen diesen Spieler gibt es diese Woche schon")
    return db.one("SELECT * FROM duels WHERE id=?", (cur.lastrowid,))


def list_for_user(user_id, week=None):
    """Duels of a user in the given ISO week (default: current week)."""
    ensure_schema()
    week = week or week_key()
    return db.query(
        "SELECT * FROM duels WHERE local_user_id=? AND week=? ORDER BY id",
        (user_id, week),
    )


def respond(user_id, duel_id, accept, now=None):
    """Accept or decline an own pending duel."""
    ensure_schema()
    duel = db.one("SELECT * FROM duels WHERE id=? AND local_user_id=?", (duel_id, user_id))
    if not duel:
        raise ValueError("Duell nicht gefunden")
    if duel["status"] != "pending":
        raise ValueError("Duell wurde schon beantwortet")
    status = "accepted" if accept else "declined"
    db.execute(
        "UPDATE duels SET status=?, responded_at=? WHERE id=?",
        (status, _timestamp(now), duel_id),
    )
    return db.one("SELECT * FROM duels WHERE id=?", (duel_id,))


def weekly_points(user_id, week=None):
    """Task points of a user inside an ISO week (Mon-Sun), 0 when idle."""
    ensure_schema()
    week = week or week_key()
    monday, sunday = week_bounds(week)
    row = db.one(
        "SELECT COALESCE(SUM(t.points),0) AS p FROM tasks t JOIN lessons l ON l.id=t.lesson_id "
        "WHERE l.user_id=? AND l.day BETWEEN ? AND ?",
        (user_id, monday, sunday),
    )
    return int(row["p"] or 0)


def _peer_points(value):
    """Coerce untrusted peer numbers defensively (bad JSON types must never raise)."""
    try:
        return max(_POINTS_MIN, min(_POINTS_MAX, int(value)))
    except (TypeError, ValueError, OverflowError):
        try:
            return max(_POINTS_MIN, min(_POINTS_MAX, int(float(value))))
        except (TypeError, ValueError, OverflowError):
            return 0


def _peer_text(value):
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    return value[:80] or None


def _find_peer_player(export, name):
    """Points of the named player in a (possibly hostile) peer export, else None."""
    players = export.get("players")
    if not isinstance(players, list):
        return None
    for p in players[:2000]:  # a hostile peer must not blow up memory or crash us
        if not isinstance(p, dict):
            continue
        if p.get("name") != name:
            continue
        return _peer_points(p.get("points"))
    return None


def comparison(user_id, duel_id, peer_export=None):
    """Compare a duel's weekly points against the peer export.

    ``peer_export`` is the parsed JSON of the friend node's federation export
    (or None when the node could not be reached). Hostile shapes never raise.
    """
    ensure_schema()
    duel = db.one("SELECT * FROM duels WHERE id=? AND local_user_id=?", (duel_id, user_id))
    if not duel:
        raise ValueError("Duell nicht gefunden")
    me = weekly_points(user_id, duel["week"])
    them = None
    peer_node = None
    error = None
    if not isinstance(peer_export, dict):
        error = "peer_unreachable"
    else:
        node = peer_export.get("node")
        if isinstance(node, dict):
            peer_node = _peer_text(node.get("name"))
        them = _find_peer_player(peer_export, duel["peer_player"])
        if them is None:
            players = peer_export.get("players")
            error = "player_not_found" if isinstance(players, list) else "peer_unreachable"
    verdict = None
    if them is not None:
        verdict = "win" if me > them else ("loss" if me < them else "draw")
    out = {
        "week": duel["week"],
        "me": me,
        "them": them,
        "peer_player": duel["peer_player"],
        "peer_node": peer_node,
        "status": duel["status"],
        "verdict": verdict,
    }
    if error:
        out["error"] = error
    return out
