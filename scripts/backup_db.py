#!/usr/bin/env python3
"""Create a consistent SQLite snapshot (safe while EulerQuest is running).

Usage: python3 scripts/backup_db.py [tag]
Env: MATHQUEST_DB, MATHQUEST_BACKUP_DIR, MATHQUEST_BACKUP_KEEP (default 14)
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)


def load_env():
    cfg = {}
    try:
        with open(os.path.join(BASE, ".env"), "r", encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    cfg[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return cfg


def main():
    for key, value in load_env().items():
        os.environ.setdefault(key, value)
    from app import ops

    info = ops.create_backup(sys.argv[1] if len(sys.argv) > 1 else "")
    print(f"backup ok: {info['name']} ({info['size']} bytes) in {ops.backup_dir()}")


if __name__ == "__main__":
    main()
