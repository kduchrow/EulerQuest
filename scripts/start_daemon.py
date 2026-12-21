#!/usr/bin/env python3
"""Start MathQuest detached (survives the shell/session)."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
log = open(os.path.join(ROOT, "logs", "mathquest.log"), "ab")
env = dict(os.environ)
env.setdefault("MATHQUEST_PORT", "8488")
env.setdefault("MATHQUEST_NODE_NAME", "Kevins Server")
env.setdefault("MATHQUEST_DB", os.path.join(ROOT, "data", "mathquest.db"))
p = subprocess.Popen(
    [sys.executable, os.path.join(ROOT, "run.py")],
    cwd=ROOT,
    env=env,
    stdin=subprocess.DEVNULL,
    stdout=log,
    stderr=log,
    start_new_session=True,
)
with open(os.path.join(ROOT, "logs", "mathquest.pid"), "w") as fh:
    fh.write(str(p.pid))
print("started pid", p.pid)
