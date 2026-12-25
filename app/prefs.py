"""Per-user UI preferences (language, whiteboard settings, ...).

Stored as one JSON blob per user in ``user_prefs``. Every write is validated
against a whitelist: unknown sections/keys and wrong types raise ValueError
(mapped to HTTP 400 by the server) instead of being stored silently. Reads
always merge the stored values over DEFAULTS, so a new setting ships with a
sane default for existing accounts.
"""
import json

from . import db, i18n

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_prefs (
    user_id INTEGER PRIMARY KEY,
    data TEXT NOT NULL DEFAULT '{}',
    updated_at INTEGER NOT NULL
);
"""

DEFAULTS = {
    "language": "",          # "" = auto (browser language / instance default); else "de" | "en"
    "reading_level": "",     # "" = standard; else "standard" | "simple" (simple language for learners)
    "whiteboard": {
        "mode": "auto",          # auto | fullscreen | inline
        "pen_width": 4,          # CSS px, 1..12
        "grid": True,
        "palm": True,
        "landscape_hint": True,
    }
}

_WB_MODES = ("auto", "fullscreen", "inline")
_WB_BOOLS = ("grid", "palm", "landscape_hint")
_MAX_PATCH_BYTES = 2000


def ensure_schema():
    conn = db.connect()
    conn.executescript(SCHEMA)
    conn.commit()


def defaults():
    return json.loads(json.dumps(DEFAULTS))


def _validate_whiteboard(patch):
    if not isinstance(patch, dict):
        raise ValueError("whiteboard muss ein Objekt sein")
    out = {}
    for key, value in patch.items():
        if key == "mode":
            if value not in _WB_MODES:
                raise ValueError("whiteboard.mode muss auto, fullscreen oder inline sein")
            out[key] = value
        elif key == "pen_width":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("whiteboard.pen_width muss eine Zahl sein")
            ivalue = int(value)
            if ivalue != value or not 1 <= ivalue <= 12:
                raise ValueError("whiteboard.pen_width muss zwischen 1 und 12 liegen")
            out[key] = ivalue
        elif key in _WB_BOOLS:
            if not isinstance(value, bool):
                raise ValueError("whiteboard.%s muss true oder false sein" % key)
            out[key] = value
        else:
            raise ValueError("Unbekannte Einstellung: whiteboard.%s" % key)
    return out


def validate_patch(patch):
    """Validate a partial update; returns only the known, well-typed fields."""
    if not isinstance(patch, dict):
        raise ValueError("Einstellungen müssen ein Objekt sein")
    if len(json.dumps(patch)) > _MAX_PATCH_BYTES:
        raise ValueError("Einstellungen zu groß")
    out = {}
    for section, value in patch.items():
        if section == "language":
            if not isinstance(value, str) or (value != "" and not i18n.is_supported(value)):
                raise ValueError("Unbekannte Sprache: %r" % (value,))
            out[section] = value
        elif section == "reading_level":
            if value not in ("", "standard", "simple"):
                raise ValueError("Unbekanntes Leseniveau: %r" % (value,))
            out[section] = value
        elif section == "whiteboard":
            out[section] = _validate_whiteboard(value)
        else:
            raise ValueError("Unbekannter Bereich: %s" % section)
    return out


def get(user_id):
    prefs = defaults()
    row = db.one("SELECT data FROM user_prefs WHERE user_id=?", (user_id,))
    if row:
        try:
            stored = json.loads(row["data"] or "{}")
        except ValueError:
            stored = {}
        if isinstance(stored, dict):
            for section, section_defaults in prefs.items():
                val = stored.get(section)
                if isinstance(section_defaults, dict):
                    if isinstance(val, dict):
                        for key in section_defaults:
                            if key in val:
                                section_defaults[key] = val[key]
                elif section == "language" and isinstance(val, str):
                    # migrate pre-0.18 values like "de-simple" -> language + reading_level
                    if val.endswith("-simple") and i18n.is_supported(val[:-7]):
                        prefs["language"] = val[:-7]
                        if not prefs.get("reading_level"):
                            prefs["reading_level"] = "simple"
                    elif val == "" or i18n.is_supported(val):
                        prefs[section] = val
                elif section == "reading_level" and val in ("", "standard", "simple"):
                    prefs[section] = val
    return prefs


def update(user_id, patch):
    if isinstance(patch, dict):
        patch = dict(patch)
        lang = patch.get("language")
        if isinstance(lang, str) and lang.endswith("-simple") and i18n.is_supported(lang[:-7]):
            # backwards compatible with the old combined codes ("de-simple")
            patch["language"] = lang[:-7]
            patch.setdefault("reading_level", "simple")
    clean = validate_patch(patch)
    cur = get(user_id)
    for section, values in clean.items():
        if isinstance(cur.get(section), dict) and isinstance(values, dict):
            cur[section].update(values)
        else:
            cur[section] = values
    db.execute(
        "INSERT INTO user_prefs(user_id, data, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
        (user_id, json.dumps(cur, ensure_ascii=False), db.now()),
    )
    return cur
