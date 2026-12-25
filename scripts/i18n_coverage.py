#!/usr/bin/env python3
"""Report translation coverage + key/placeholder parity for app/locales/*.json.

Usage: python3 scripts/i18n_coverage.py
Exit code 1 when a pack is missing keys, has extra keys, empty values or
mismatched {placeholders} compared to the reference pack (de).
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCALES = os.path.join(ROOT, "app", "locales")
REFERENCE = "de"
PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


def load(code):
    with open(os.path.join(LOCALES, code + ".json"), encoding="utf-8") as fh:
        return json.load(fh)


def main():
    codes = sorted(name[:-5] for name in os.listdir(LOCALES) if name.endswith(".json"))
    ref = load(REFERENCE)
    problems = 0
    print("%-12s %6s %6s %8s" % ("pack", "keys", "missing", "coverage"))
    for code in codes:
        pack = load(code)
        missing = sorted(set(ref) - set(pack))
        extra = sorted(set(pack) - set(ref))
        empty = sorted(k for k, v in pack.items() if not isinstance(v, str) or not v.strip())
        bad_ph = sorted(k for k in set(ref) & set(pack)
                        if sorted(PLACEHOLDER.findall(ref[k])) != sorted(PLACEHOLDER.findall(pack[k])))
        coverage = 100.0 * (len(set(ref) & set(pack)) - len(empty)) / max(1, len(ref))
        print("%-12s %6d %6d %7.0f%%" % (code, len(pack), len(missing), max(0.0, coverage)))
        for label, items in (("missing", missing), ("extra", extra), ("empty", empty), ("placeholder", bad_ph)):
            if items:
                problems += len(items)
                print("   %-11s %s" % (label + ":", ", ".join(items)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
