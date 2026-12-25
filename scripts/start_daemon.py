#!/usr/bin/env python3
"""Start EulerQuest detached (survives the shell/session)."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
log = open(os.path.join(ROOT, "logs", "mathquest.log"), "ab")
env = dict(os.environ)
# .env (loaded by run.py) is the source of truth; don't pre-set app keys here.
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
