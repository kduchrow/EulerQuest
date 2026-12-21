#!/usr/bin/env python3
"""MathQuest entrypoint: HTTP server (+ optional Matrix bot + scheduler)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from app import db, matrix_bot, server  # noqa: E402


def main():
    db.init_db()
    if os.environ.get("MATHQUEST_MATRIX_ENABLED", "1") == "1":
        matrix_bot.start_scheduler()
        matrix_bot.start_background()
    server.serve()


if __name__ == "__main__":
    main()
