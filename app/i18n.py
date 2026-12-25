"""UI language packs (i18n).

Every language lives in its own JSON file under ``app/locales/<code>.json``
(flat key -> string). The frontend fetches only the pack it needs via
``GET /api/v1/i18n/<code>``; the server merges the fallback chain into that
response so a missing key degrades gracefully instead of showing blanks.

Languages: every base language has a normal and a "simple" variant
(``de`` / ``de-simple``, ``en`` / ``en-simple``). Simple means easy-to-read
wording for children and learners — it is a written translation, not a
mechanical shortening.

Format note: the files are Weblate-friendly (monolingual JSON, one file per
language, identical key sets); see docs/wiki/translations.md.
"""
from __future__ import annotations

import hashlib
import json
import os

DEFAULT = "de"

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")

# code -> metadata. ``fallback`` lists the languages consulted, in order, when a
# key is missing from the pack itself (the pack is always checked first).
_META = {
    "de": {
        "name": "Deutsch",
        "native_name": "Deutsch",
        "base": "de",
        "simple": False,
        "fallback": [],
    },
    "de-simple": {
        "name": "Deutsch (Einfache Sprache)",
        "native_name": "Deutsch · Einfach",
        "base": "de",
        "simple": True,
        "fallback": ["de"],
    },
    "en": {
        "name": "English",
        "native_name": "English",
        "base": "en",
        "simple": False,
        "fallback": ["de"],
    },
    "en-simple": {
        "name": "English (Easy English)",
        "native_name": "English · Easy",
        "base": "en",
        "simple": True,
        "fallback": ["en", "de"],
    },
}

SUPPORTED = tuple(_META.keys())

_pack_cache = {}  # (code, mtime) -> dict
_strings_cache = {}  # (code, mtime of chain) -> dict


def is_supported(code):
    return isinstance(code, str) and code in _META


def base(code):
    return _META[code]["base"]


def is_simple(code):
    return bool(_META[code]["simple"])


def fallback_chain(code):
    """Languages to fall back to (excluding ``code`` itself), most specific first."""
    if not is_supported(code):
        raise KeyError(code)
    return list(_META[code]["fallback"])


def languages():
    """Public catalogue for the UI language picker."""
    out = []
    for code in SUPPORTED:
        item = dict(_META[code])
        item["code"] = code
        out.append(item)
    return out


def _path(code):
    if not is_supported(code):
        raise KeyError(code)
    return os.path.join(_DIR, "%s.json" % code)


def _mtime(code):
    return os.path.getmtime(_path(code))


def pack(code):
    """Raw strings of one pack (no fallback merge)."""
    path = _path(code)
    key = (code, os.path.getmtime(path))
    cached = _pack_cache.get(key)
    if cached is not None:
        return cached
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("locale file %s must contain a JSON object" % path)
    _pack_cache[key] = data
    return data


def _chain(code):
    """code first, then its declared fallbacks."""
    return [code] + fallback_chain(code)


def strings(code):
    """All strings for ``code`` with fallbacks merged in (code wins)."""
    _path(code)  # validates
    chain = _chain(code)
    cache_key = (code, tuple(_mtime(c) for c in chain))
    cached = _strings_cache.get(cache_key)
    if cached is not None:
        return cached
    merged = {}
    for item in reversed(chain):  # least specific first, so the code's own keys win
        merged.update(pack(item))
    _strings_cache[cache_key] = merged
    return merged


def pack_hash(code):
    """Short content hash so clients can cache packs until they change."""
    with open(_path(code), "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:16]


def t(code, key, **fmt):
    """Look up one key (with fallbacks) and interpolate ``{name}`` placeholders."""
    table = strings(code if is_supported(code) else DEFAULT)
    value = table.get(key)
    if value is None:
        return key
    if fmt:
        try:
            return value.format(**fmt)
        except (KeyError, IndexError, ValueError):
            return value
    return value


def _parse_accept(header):
    """[(tag, q), ...] sorted by quality, best first."""
    items = []
    for index, part in enumerate((header or "").split(",")):
        part = part.strip()
        if not part:
            continue
        bits = part.split(";")
        tag = bits[0].strip().lower()
        q = 1.0
        for bit in bits[1:]:
            bit = bit.strip()
            if bit.startswith("q="):
                try:
                    q = float(bit[2:])
                except ValueError:
                    q = 0.0
        items.append((tag, q, index))
    items.sort(key=lambda item: (-item[1], item[2]))
    return [(tag, q) for tag, q, _ in items]


def detect(header):
    """Pick a base language (de/en) from an Accept-Language header, else DEFAULT."""
    for tag, q in _parse_accept(header):
        if q <= 0:
            continue
        lang = tag.replace("_", "-").split("-")[0]
        if lang in ("de", "en"):
            return lang
    return DEFAULT


def resolve(user_lang, header):
    """Effective language: explicit user preference, else browser header, else default."""
    if is_supported(user_lang):
        return user_lang
    return detect(header)
