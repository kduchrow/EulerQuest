#!/usr/bin/env python3
"""EulerQuest entrypoint: HTTP server (+ optional Matrix bot + scheduler)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load_env(path=None):
    """Minimal .env loader (KEY=VALUE lines, no interpolation)."""
    path = path or os.path.join(HERE, ".env")
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()

from app import db, matrix_bot, relay, server  # noqa: E402


def main():
    db.init_db()
    relay.start()
    if os.environ.get("MATHQUEST_MATRIX_ENABLED", "1") == "1":
        matrix_bot.start_scheduler()
        matrix_bot.start_background()
    server.serve()


if __name__ == "__main__":
    main()
