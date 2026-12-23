#!/usr/bin/env python3
"""End-to-end check: two independent nodes + friendship + merged highscore."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable


def req(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    with urllib.request.urlopen(r, timeout=10) as resp:
        return json.loads(resp.read().decode())


def wait_healthy(base):
    for _ in range(50):
        try:
            req(base + "/api/v1/health")
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("node did not come up: " + base)


def play(base, db_path, username):
    import sqlite3

    tok = req(base + "/api/v1/register", "POST", {"username": username, "password": "test1234", "bootstrap": "e2e-bootstrap"})["token"]
    h = {"Authorization": "Bearer " + tok}
    daily = req(base + "/api/v1/daily", headers=h)
    con = sqlite3.connect(db_path)
    for lesson in daily["lessons"]:
        for task in lesson["tasks"]:
            answer = con.execute(
                "SELECT answer FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"])
            ).fetchone()[0]
            res = req(base + "/api/v1/answer", "POST", {"lesson_id": lesson["id"], "answer": answer}, headers=h)
            assert res["correct"], (lesson["kind"], task["prompt"], answer, res)
    con.close()
    return tok, req(base + "/api/v1/me", headers=h)


def main():
    tmp = tempfile.mkdtemp(prefix="mqfede-")
    port_a, port_b = 8490, 8491
    procs = []
    for name, port, node in (("a", port_a, "alice-node"), ("b", port_b, "bob-node")):
        env = dict(os.environ)
        env.update({
            "MATHQUEST_DB": os.path.join(tmp, f"{name}.db"),
            "MATHQUEST_PORT": str(port),
            "MATHQUEST_NODE_NAME": node,
            "MATHQUEST_ADMIN_USERS": "alice,bob",
            "MATHQUEST_ADMIN_BOOTSTRAP": "e2e-bootstrap",
            "MATHQUEST_MATRIX_ENABLED": "0",
        })
        log = open(os.path.join(tmp, f"{name}.log"), "w")
        procs.append((subprocess.Popen([PY, os.path.join(ROOT, "run.py")], env=env, stdout=log, stderr=log), log))
    try:
        base_a = f"http://127.0.0.1:{port_a}"
        base_b = f"http://127.0.0.1:{port_b}"
        wait_healthy(base_a)
        wait_healthy(base_b)

        tok_a, me_a = play(base_a, os.path.join(tmp, "a.db"), "alice")
        tok_b, me_b = play(base_b, os.path.join(tmp, "b.db"), "bob")
        print("node A player:", me_a["username"], me_a["points"], "pts")
        print("node B player:", me_b["username"], me_b["points"], "pts")

        # A adds B as friend
        h = {"Authorization": "Bearer " + tok_a}
        req(base_a + "/api/v1/friends", "POST", {"name": "Bob's server", "url": base_b}, headers=h)
        lb = req(base_a + "/api/v1/leaderboard", headers=h)["leaderboard"]
        print("leaderboard on A:")
        for row in lb:
            print(f"  - {row['name']} ({row['server']}) {row['points']} P, streak {row['streak']}")
        names = {r["name"] for r in lb}
        servers = {r["server"] for r in lb}
        assert {"alice", "bob"} <= names, names
        assert {"alice-node", "bob-node"} <= servers, servers

        # B's own leaderboard does not know A (no friendship yet) -> proves independence
        hb = {"Authorization": "Bearer " + tok_b}
        lb_b = req(base_b + "/api/v1/leaderboard", headers=hb)["leaderboard"]
        assert {r["name"] for r in lb_b} == {"bob"}, lb_b
        print("independence check ok (B sees only itself)")

        # leaderboard scopes: friends = only the peer's players, local = only own server
        fr = req(base_a + "/api/v1/leaderboard?scope=friends", headers=h)
        assert fr["scope"] == "friends" and {r["name"] for r in fr["leaderboard"]} == {"bob"}, fr
        lo = req(base_a + "/api/v1/leaderboard?scope=local", headers=h)
        assert lo["scope"] == "local" and {r["name"] for r in lo["leaderboard"]} == {"alice"}, lo
        print("scopes ok: friends={bob}, local={alice}")
        print("FEDERATION OK")
    finally:
        for p, log in procs:
            p.terminate()
            log.close()


if __name__ == "__main__":
    main()
