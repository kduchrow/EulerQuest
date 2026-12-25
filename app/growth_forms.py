"""Geometrium form parameters — server-side twin of the SVG renderer in index.html.

The client derives the shape purely from ``run_seed`` + ``algo_version``.  To guarantee
that no two runs ever look the same (also across streaks of the same user) the server
derives the *same* parameters here, fingerprints them and claims them in
``growth_form_claims`` before a run is created.

Two algorithm versions exist:

* ``algo 1`` (32-bit): FNV-1a 32 -> mulberry32, 10 palettes, k in {4,5,6,8}.
  Kept bit-identical so existing runs keep their look.
* ``algo 2`` (64-bit): FNV-1a 64 -> splitmix64, 24 palettes, k in
  {3,4,5,6,7,8,10,12}, two extra facet styles, two extra core styles and a
  ``twist`` (spiral drift) parameter.

Both PRNGs and the parameter arithmetic mirror the JavaScript implementation in
``app/static/index.html`` (``gHash``/``gHash64``/``gRng``/``gRng64``/``growthParams``)
exactly — the unit test ``tests/test_growth_forms.py`` cross-checks them against node.
"""
from __future__ import annotations

import hashlib
import math

ALGO_V2 = 2
ALGO_V3 = 3

# --- palettes (index -> [light, mid, dark]); index < 10 is the v1 palette set --------
PALETTES = [
    ("#eaf4ff", "#7cc8ff", "#4a78ff"),  # Eis
    ("#f3e8ff", "#b18bff", "#6a5cff"),  # Lavendel
    ("#d6fffb", "#ff5ad6", "#6bff8e"),  # Neon
    ("#aef7e6", "#2fa9a8", "#2a4d8f"),  # Tiefsee
    ("#fff0c2", "#ffc857", "#ff7a59"),  # Gold
    ("#fff3c4", "#ff9f43", "#e03131"),  # Glut
    ("#ffe3f1", "#c78bff", "#5c7cff"),  # Flieder
    ("#c8f7ff", "#39b8d8", "#2346a8"),  # Ozean
    ("#e8ffd6", "#7ccf6a", "#1f7a5c"),  # Wald
    ("#ffffff", "#ffc4dd", "#b8b5ff"),  # Pastell
    ("#fff1ec", "#ff8a6b", "#c93b5b"),  # Koralle
    ("#eafff5", "#6ff0c4", "#1c8f7a"),  # Mint
    ("#fff7db", "#f5b942", "#8a4b12"),  # Bernstein
    ("#fff0f3", "#f0a6a6", "#a34a6e"),  # Rosegold
    ("#e8e0ff", "#7a5cff", "#2b1b6b"),  # Nachtviolett
    ("#d8fff4", "#3ee0c0", "#0f6f8f"),  # Lagune
    ("#fff4e0", "#e0b070", "#8c5a2b"),  # Sandsturm
    ("#ffe8f4", "#d05aa8", "#5a1f6b"),  # Beere
    ("#f7ffd6", "#b6e33f", "#3f7a1f"),  # Zitrus
    ("#f2f2f7", "#a9a9c4", "#4a4a66"),  # Asche
    ("#ffe6c7", "#ff6b3d", "#7a1330"),  # Magma
    ("#e6fff9", "#57ffd1", "#7a5cff"),  # Polarlicht
    ("#ffeede", "#e08a4f", "#6e2f1f"),  # Kupfer
    ("#fff6e9", "#ff9ec4", "#2a9d8f"),  # Bonbon
]

# v1 kept its original option lists; v2 widens them.
_FAMILIES = ("crystal", "bloom")
_FACETS_V1 = ["kite", "petal", "needle", "diamond", "leaf"]
_FACETS_V2 = ["kite", "petal", "needle", "diamond", "leaf", "blade", "fan"]
_CORES_V1 = ["kstar", "star", "flower", "ring"]
_CORES_V2 = ["kstar", "star", "flower", "ring", "gem", "halo"]
_KS_V1 = [4, 5, 6, 6, 6, 8]
_KS_V2 = [3, 4, 5, 6, 6, 6, 7, 8, 10, 12]

_M32 = 0xFFFFFFFF
_M64 = (1 << 64) - 1


def _s32(x):
    x &= _M32
    return x - 0x100000000 if x & 0x80000000 else x


def _imul(a, b):
    return _s32((a & _M32) * (b & _M32))


def fnv1a32(text):
    h = 2166136261
    for ch in text:
        h ^= ord(ch)
        h = (h * 16777619) & _M32
    return h


def fnv1a64(text):
    h = 0xCBF29CE484222325
    for ch in text:
        h ^= ord(ch)
        h = (h * 0x100000001B3) & _M64
    return h


def mulberry32(seed):
    a = seed & _M32

    def nxt():
        nonlocal a
        a = _s32(a + 0x6D2B79F5)
        t = _imul(a ^ ((a & _M32) >> 15), 1 | a)
        t = _s32(t + _imul(t ^ ((t & _M32) >> 7), 61 | t)) ^ t
        t = _s32(t)
        return ((t ^ ((t & _M32) >> 14)) & _M32) / 4294967296

    return nxt


def splitmix64(seed):
    s = seed & _M64

    def nxt():
        nonlocal s
        s = (s + 0x9E3779B97F4A7C15) & _M64
        z = s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M64
        z ^= z >> 31
        return (z >> 11) / 9007199254740992.0

    return nxt


def _stream(domain, run_seed, algo):
    """PRNG for a domain string ("mq-growth|", "mq-geo|", "mq-spark|", "mq-bloom|")."""
    key = domain + str(run_seed)
    if int(algo or 1) >= 2:
        return splitmix64(fnv1a64(key))
    return mulberry32(fnv1a32(key))


def params(run_seed, algo=ALGO_V2):
    """Derive the full parameter set exactly like the browser's growthParams()."""
    algo = int(algo or 1)
    v2 = algo >= 2
    r = _stream("mq-growth|", run_seed, algo)

    def nxt():
        return r()

    family = "bloom" if nxt() < 0.22 else "crystal"
    pal_count = len(PALETTES) if v2 else 10
    pal_idx = int(math.floor(nxt() * pal_count))
    ks = _KS_V2 if v2 else _KS_V1
    k = ks[int(math.floor(nxt() * len(ks)))]
    if v2:
        delta = (math.pi / k) * (1.30 + nxt() * 0.45)
        branch_k = 0.34 + nxt() * 0.18
        branch_w = 0.028 + nxt() * 0.022
    else:
        delta = (math.pi / k) * (1.35 + nxt() * 0.35)
        branch_k = 0.36 + nxt() * 0.14
        branch_w = 0.030 + nxt() * 0.018
    facets = _FACETS_V2 if v2 else _FACETS_V1
    facet = facets[int(math.floor(nxt() * len(facets)))]
    cores = _CORES_V2 if v2 else _CORES_V1
    core = cores[int(math.floor(nxt() * len(cores)))]
    ring_rot = nxt() * math.pi / k
    twist = (nxt() - 0.5) * 1.2 if v2 else 0.0
    return {
        "algo": algo,
        "family": family,
        "pal_idx": pal_idx,
        "k": k,
        "delta": delta,
        "branchK": branch_k,
        "branchW": branch_w,
        "facet": facet,
        "core": core,
        "ringRot": ring_rot,
        "twist": twist,
        "bloom_hash": fnv1a64("mq-bloom|" + str(run_seed)) if v2 else fnv1a32("mq-bloom|" + str(run_seed)),
    }


def fingerprint(run_seed, algo=ALGO_V2):
    """Exact-parameter fingerprint: two runs with the same value render identically."""
    p = params(run_seed, algo)
    gver = 2 if p["algo"] >= 2 else 1  # v3 only adds the sky layer; geometry claims are shared with v2
    if p["family"] == "bloom":
        # bloom geometry = palette + per-petal jitter from this hash
        raw = f"{gver}|bloom|{p['pal_idx']}|{p['bloom_hash']}"
    else:
        raw = "|".join(str(x) for x in (
            gver, "crystal", p["pal_idx"], p["k"], p["facet"], p["core"],
            repr(p["delta"]), repr(p["branchK"]), repr(p["branchW"]),
            repr(p["ringRot"]), repr(p["twist"]),
        ))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def coarse(run_seed, algo=ALGO_V2):
    """Coarse look class (what a human notices first) — unique per user across runs."""
    p = params(run_seed, algo)
    gver = 2 if p["algo"] >= 2 else 1
    if p["family"] == "bloom":
        return f"{gver}|bloom|{p['pal_idx']}"
    return f"{gver}|crystal|{p['pal_idx']}|{p['k']}|{p['facet']}|{p['core']}"
