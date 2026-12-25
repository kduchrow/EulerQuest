#!/usr/bin/env python3
"""Report translation coverage + key/placeholder parity for app/locales/*.json.

Model: one JSON file per language (flat key -> text) with a simple-language twin
per key under "<key>__simple". Run: python3 scripts/i18n_coverage.py
Exit code 1 when a pack misses keys/simple twins, has orphans, empty values or
mismatched {placeholders}.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCALES = os.path.join(ROOT, "app", "locales")
REFERENCE = "de"
SIMPLE = "__simple"
PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


def load(code):
    with open(os.path.join(LOCALES, code + ".json"), encoding="utf-8") as fh:
        return json.load(fh)


def names(text):
    return sorted(PLACEHOLDER.findall(text))


def main():
    codes = sorted(name[:-5] for name in os.listdir(LOCALES) if name.endswith(".json"))
    ref = load(REFERENCE)
    ref_base = {k for k in ref if not k.endswith(SIMPLE)}
    problems = 0
    print("%-6s %7s %7s %8s %6s %7s" % ("pack", "keys", "missing", "standard", "simple", "orphans"))
    for code in codes:
        pack = load(code)
        base = {k for k in pack if not k.endswith(SIMPLE)}
        simple = {k[:-len(SIMPLE)] for k in pack if k.endswith(SIMPLE)}
        missing = sorted(ref_base - base)
        orphans = sorted(simple - base)
        empty = sorted(k for k, v in pack.items() if not isinstance(v, str) or not v.strip())
        bad_ph = sorted(k for k in pack
                        if k.endswith(SIMPLE) and k[:-len(SIMPLE)] in pack
                        and names(pack[k]) != names(pack[k[:-len(SIMPLE)]]))
        # placeholder parity against the reference language (by base key)
        for k in base & ref_base:
            if names(pack[k]) != names(ref[k]):
                bad_ph.append(k)
        std_cov = 100.0 * (len(base & ref_base) - len([k for k in base & ref_base if not str(pack[k]).strip()])) / max(1, len(ref_base))
        simple_cov = 100.0 * (len((simple & base) & ref_base)) / max(1, len(ref_base))
        print("%-6s %7d %7d %7.0f%% %5.0f%% %7d" % (code, len(base), len(missing), max(0, std_cov), simple_cov, len(orphans)))
        for label, items in (("missing", missing), ("orphans", orphans), ("empty", empty), ("placeholder", bad_ph)):
            if items:
                problems += len(items)
                print("   %-11s %s" % (label + ":", ", ".join(items)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
