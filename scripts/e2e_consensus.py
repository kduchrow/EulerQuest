#!/usr/bin/env python3
"""E2E for issue #2: two nodes, receipt creation + peer confirmation."""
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


def wait(base):
    for _ in range(50):
        try:
            req(base + "/api/v1/health")
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("node not up: " + base)


def main():
    tmp = tempfile.mkdtemp(prefix="mqcons-")
    procs = []
    for name, port in (("a", 8492), ("b", 8493)):
        env = dict(os.environ)
        env.update({
            "MATHQUEST_DB": os.path.join(tmp, f"{name}.db"),
            "MATHQUEST_PORT": str(port),
            "MATHQUEST_NODE_NAME": f"node-{name}",
            "MATHQUEST_MATRIX_ENABLED": "0",
        })
        log = open(os.path.join(tmp, f"{name}.log"), "w")
        procs.append((subprocess.Popen([PY, os.path.join(ROOT, "run.py")], env=env, stdout=log, stderr=log), log))
    try:
        a, b = "http://127.0.0.1:8492", "http://127.0.0.1:8493"
        wait(a)
        wait(b)
        tok = req(a + "/api/v1/register", "POST", {"username": "kevin", "password": "test1234"})["token"]
        h = {"Authorization": "Bearer " + tok}
        req(a + "/api/v1/friends", "POST", {"name": "Node B", "url": b}, headers=h)

        daily = req(a + "/api/v1/daily", headers=h)
        import sqlite3

        con = sqlite3.connect(os.path.join(tmp, "a.db"))
        for lesson in daily["lessons"]:
            for task in lesson["tasks"]:
                answer = con.execute(
                    "SELECT answer FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"])
                ).fetchone()[0]
                res = req(a + "/api/v1/answer", "POST", {"lesson_id": lesson["id"], "answer": answer}, headers=h)
                assert res["correct"], (lesson["kind"], task["prompt"], res)
        con.close()

        # wait until every lesson receipt has been confirmed by node B
        ledger = {"receipts": []}
        for _ in range(60):
            ledger = req(a + "/api/v1/ledger", headers=h)
            if len(ledger["receipts"]) >= 3 and all(r["status"] == "confirmed" for r in ledger["receipts"]):
                break
            time.sleep(0.25)
        me = req(a + "/api/v1/me", headers=h)
        print("points:", me["points"], "confirmed:", me.get("confirmed_points"), "pending:", me.get("pending_points"), "receipts:", me.get("receipts"))
        assert me["points"] > 0 and me.get("confirmed_points", 0) == me["points"], me
        print("ledger receipts:", [(r["scope"], r["xp"], r["status"], r["confirmations"]) for r in ledger["receipts"]])
        print("attestations:", ledger["attestations"])
        assert all(r["status"] == "confirmed" for r in ledger["receipts"])
        assert all(r["confirmations"] >= 1 for r in ledger["receipts"])
        att = req(b + "/api/v1/verify/attested")
        print("node B attested:", len(att["attested"]))
        assert len(att["attested"]) >= len(ledger["receipts"])

        # Tampered XP must be refused by the peer
        r0 = ledger["receipts"][0]
        # rebuild evidence from A's DB (evidence is not public; use direct sqlite read for the test)
        import sqlite3 as sq
        con = sq.connect(os.path.join(tmp, "a.db"))
        ev = json.loads(con.execute("SELECT evidence FROM receipts WHERE id=?", (r0["id"],)).fetchone()[0])
        con.close()
        body = {"receipt": {"id": r0["id"], "username": r0["username"], "day": r0["day"], "scope": r0["scope"],
                            "engine_version": r0["engine_version"], "xp": r0["xp"] + 100, "created_at": r0["created_at"],
                            "prev_hash": r0["prev_hash"], "hash": r0["hash"]}, "evidence": ev}
        verdict = req(b + "/api/v1/verify/receipt", "POST", body)
        print("tampered verdict:", verdict["valid"], verdict["errors"][:1])
        assert verdict["valid"] is False

        print("CONSENSUS E2E OK")
    finally:
        for p, log in procs:
            p.terminate()
            log.close()


if __name__ == "__main__":
    main()
