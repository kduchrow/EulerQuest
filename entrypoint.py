#!/usr/bin/env python3
"""Container entrypoint: optional privilege drop after fixing /data ownership.

Unraid appdata is usually owned by nobody:users (99:100) while the image's
default user is mq (1000). When started as root with PUID/PGID set, we chown
the data directory (and its files) and then drop to that uid/gid before exec.

    PUID=99 PGID=100 python3 entrypoint.py

If PUID/PGID are unset the process keeps the image's user (mq / 1000).
"""
import os
import sys

DATA_DIR = os.environ.get("MATHQUEST_DATA_DIR", "/data")
APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run.py")


def _chown_tree(path, uid, gid):
    try:
        os.chown(path, uid, gid)
    except (PermissionError, FileNotFoundError):
        return
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            try:
                os.chown(os.path.join(root, name), uid, gid)
            except (PermissionError, FileNotFoundError):
                pass


def main():
    uid_env, gid_env = os.environ.get("PUID", ""), os.environ.get("PGID", "")
    if os.geteuid() == 0 and (uid_env or gid_env):
        uid = int(uid_env or 1000)
        gid = int(gid_env or 1000)
        os.makedirs(DATA_DIR, exist_ok=True)
        _chown_tree(DATA_DIR, uid, gid)
        db_path = os.environ.get("MATHQUEST_DB", "")
        if db_path and os.path.dirname(db_path):
            os.makedirs(os.path.dirname(db_path), exist_ok=True)
            _chown_tree(os.path.dirname(db_path), uid, gid)
        try:
            os.initgroups(str(uid), gid)
        except (PermissionError, AttributeError):
            pass
        os.setgid(gid)
        os.setuid(uid)
    os.execv(sys.executable, [sys.executable, APP] + sys.argv[1:])


if __name__ == "__main__":
    main()
