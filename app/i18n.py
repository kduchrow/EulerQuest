"""UI language packs (i18n) with a reading-level variant.

One JSON file per language under ``app/locales/<lang>.json`` (flat
``key -> text``). Every key may have a simple-language twin stored under
``<key>__simple``; the user picks language and reading level independently in
the profile (simple language / easy English for children and learners).

The frontend fetches only the chosen language via ``GET /api/v1/i18n/<lang>``;
the response contains both the standard and the simple strings (already merged
with the fallback chain), so switching the level needs no extra request.

Fallback order for a key: own language at the requested level, own language at
the standard level, then the fallback languages (``en`` -> ``de``), same rules.

Weblate note: the files are flat monolingual JSON, one file per real language
code (``de``, ``en``) with the simple variants as ordinary keys — see
docs/wiki/translations.md.
"""
from __future__ import annotations

import hashlib
import json
import os

DEFAULT = "de"
DEFAULT_LEVEL = "standard"

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")

_META = {
    "de": {"name": "Deutsch", "native_name": "Deutsch", "fallback": []},
    "en": {"name": "English", "native_name": "English", "fallback": ["de"]},
}

LANGUAGES = tuple(_META.keys())
LEVELS = ("standard", "simple")
SIMPLE_SUFFIX = "__simple"

_pack_cache = {}       # (code, mtime) -> raw dict
_effective_cache = {}  # (code, level, chain mtimes) -> dict


def is_supported(code):
    return isinstance(code, str) and code in _META


def is_level(level):
    return level in LEVELS


def fallback_chain(code):
    """Languages consulted after ``code`` itself (most specific first)."""
    if not is_supported(code):
        raise KeyError(code)
    return list(_META[code]["fallback"])


def languages():
    out = []
    for code in LANGUAGES:
        item = dict(_META[code])
        item["code"] = code
        out.append(item)
    return out


def levels():
    return [
        {"code": "standard", "name": "Standard", "native_name": "Standard"},
        {"code": "simple", "name": "Simple", "native_name": "Simple"},
    ]


def _path(code):
    if not is_supported(code):
        raise KeyError(code)
    return os.path.join(_DIR, "%s.json" % code)


def pack(code):
    """Raw pack including the ``<key>__simple`` entries."""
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


def base_keys(code):
    return sorted(k for k in pack(code) if not k.endswith(SIMPLE_SUFFIX))


def effective(code, level=DEFAULT_LEVEL):
    """Merged strings for ``code`` at ``level`` ('standard' or 'simple').

    Per language: the simple twin is used when present, otherwise the standard
    text of the same language; only if the language lacks the key entirely do
    the fallback languages apply.
    """
    _path(code)  # validate
    if level not in LEVELS:
        level = DEFAULT_LEVEL
    chain = [code] + fallback_chain(code)
    cache_key = (code, level, tuple((c, os.path.getmtime(_path(c))) for c in chain))
    cached = _effective_cache.get(cache_key)
    if cached is not None:
        return cached
    out = {}
    for lang in chain:
        data = pack(lang)
        for key, value in data.items():
            if key.endswith(SIMPLE_SUFFIX) or key in out:
                continue
            simple = data.get(key + SIMPLE_SUFFIX) if level == "simple" else None
            out[key] = simple if simple else value
    _effective_cache[cache_key] = out
    return out


def pack_hash(code):
    """Short content hash so clients can cache packs until they change."""
    with open(_path(code), "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:16]


def t(code, key, level=DEFAULT_LEVEL, **fmt):
    """Look up one key (with fallbacks) and interpolate ``{name}`` placeholders."""
    table = effective(code if is_supported(code) else DEFAULT, level)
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
    """Pick a supported base language from Accept-Language, else DEFAULT."""
    for tag, q in _parse_accept(header):
        if q <= 0:
            continue
        lang = tag.replace("_", "-").split("-")[0]
        if lang in LANGUAGES:
            return lang
    return DEFAULT


def resolve(user_lang, header):
    """Effective language: user preference, else browser header, else default."""
    if is_supported(user_lang):
        return user_lang
    return detect(header)


def resolve_level(user_level, legacy_lang=""):
    """Effective reading level; legacy preferences like ``de-simple`` count as simple."""
    if user_level in LEVELS:
        return user_level
    if isinstance(legacy_lang, str) and legacy_lang.endswith("-simple"):
        return "simple"
    return DEFAULT_LEVEL
