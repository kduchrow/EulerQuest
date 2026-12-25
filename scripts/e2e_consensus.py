#!/usr/bin/env python3
"""E2E for issue #2 + validator credits + catch-up audit + checkpoint notarisation."""
import json
import os
import sqlite3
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


def wait_for(fn, what, timeout=15.0):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(0.25)
    raise AssertionError(f"timeout waiting for {what}; last={last!r}")


def main():
    tmp = tempfile.mkdtemp(prefix="mqcons-")
    procs = []
    for name, port in (("a", 8492), ("b", 8493)):
        env = dict(os.environ)
        env.update({
            "MATHQUEST_DB": os.path.join(tmp, f"{name}.db"),
            "MATHQUEST_PORT": str(port),
            "MATHQUEST_NODE_NAME": f"node-{name}",
            "MATHQUEST_NODE_URL": f"http://127.0.0.1:{port}",
            "MATHQUEST_ADMIN_USERS": "alice,bob",
            "MATHQUEST_ADMIN_BOOTSTRAP": "e2e-bootstrap",
            "MATHQUEST_MATRIX_ENABLED": "0",
        })
        log = open(os.path.join(tmp, f"{name}.log"), "w")
        procs.append((subprocess.Popen([PY, os.path.join(ROOT, "run.py")], env=env, stdout=log, stderr=log), log))
    try:
        a, b = "http://127.0.0.1:8492", "http://127.0.0.1:8493"
        wait(a)
        wait(b)
        tok = req(a + "/api/v1/register", "POST", {"username": "alice", "password": "test1234", "bootstrap": "e2e-bootstrap"})["token"]
        h = {"Authorization": "Bearer " + tok}
        tok_b = req(b + "/api/v1/register", "POST", {"username": "bob", "password": "test1234", "bootstrap": "e2e-bootstrap"})["token"]
        hb = {"Authorization": "Bearer " + tok_b}
        daily = req(a + "/api/v1/daily", headers=h)

        con = sqlite3.connect(os.path.join(tmp, "a.db"))
        answer_of = {}
        for lesson in daily["lessons"]:
            for task in lesson["tasks"]:
                answer_of[(lesson["id"], task["seq"])] = con.execute(
                    "SELECT answer FROM tasks WHERE lesson_id=? AND seq=?", (lesson["id"], task["seq"])
                ).fetchone()[0]
        con.close()

        def finish(lesson):
            for task in lesson["tasks"]:
                res = req(a + "/api/v1/answer", "POST",
                          {"lesson_id": lesson["id"], "answer": answer_of[(lesson["id"], task["seq"])]}, headers=h)
                assert res["correct"], (lesson["kind"], task["prompt"], res)

        # 1) finish warm-up BEFORE any peer exists -> receipt stays pending
        finish(daily["lessons"][0])
        ledger = wait_for(lambda: (lambda d: d if d["receipts"] else None)(req(a + "/api/v1/ledger", headers=h)),
                          "warmup receipt")
        assert ledger["receipts"][0]["status"] == "pending", ledger["receipts"]
        print("pending before peer:", ledger["receipts"][0]["scope"], ledger["receipts"][0]["xp"])

        # 2) add node B as friend -> catch-up audit must confirm the old receipt
        req(a + "/api/v1/friends", "POST", {"name": "Node B", "url": b}, headers=h)
        ledger = wait_for(
            lambda: (lambda d: d if d["receipts"] and d["receipts"][0]["status"] == "confirmed" else None)(
                req(a + "/api/v1/ledger", headers=h)),
            "catch-up confirmation of warmup receipt",
        )
        print("catch-up confirmed:", ledger["receipts"][0]["scope"], ledger["receipts"][0]["status"])

        # 3) finish the rest -> confirmed by B as they happen
        for lesson in daily["lessons"][1:]:
            finish(lesson)
        ledger = wait_for(
            lambda: (lambda d: d if len(d["receipts"]) >= 3 and all(r["status"] == "confirmed" for r in d["receipts"]) else None)(
                req(a + "/api/v1/ledger", headers=h)),
            "all receipts confirmed",
        )
        me = req(a + "/api/v1/me", headers=h)
        print("points:", me["points"], "confirmed:", me.get("confirmed_points"), "receipts:", me.get("receipts"))
        assert me["points"] == me.get("confirmed_points") > 0, me

        # 4) witness credits on B (it attested A's receipts)
        vals = req(b + "/api/v1/validators", headers=hb)
        print("validators on B:", [(v["name"], v["credits"], v["source"]) for v in vals["validators"]])
        assert vals["validators"][0]["credits"] >= 3, vals

        # A sees B's credits only from confirmations A can verify itself (no self-reported lists)
        vals_a = req(a + "/api/v1/validators", headers=h)
        b_row = [v for v in vals_a["validators"] if not v["self"]][0]
        print("peer B as seen from A:", b_row["credits"], b_row["source"])
        assert b_row["credits"] >= 3 and b_row["source"] == "verified", b_row

        # 5) checkpoint + notarisation by peer
        cp = req(a + "/api/v1/checkpoints", "POST", {}, headers=h)["checkpoint"]
        assert cp["seq"] > 0 and len(cp["tip_hash"]) == 64, cp
        notarised = req(b + "/api/v1/checkpoints/notarised")["notarised"]
        mine = [n for n in notarised if n["issuer_url"] == a]
        print("B notarised checkpoints from A:", [(n["day"], n["seq"], n["total_xp"]) for n in mine])
        # notarised checkpoints are returned newest-first, but checkpoints received in the
        # same second can tie on received_at — match by tip hash instead of position.
        assert mine and cp["tip_hash"] in {n["tip_hash"] for n in mine}, (mine, cp)

        # 6) tampered XP is still refused
        r0 = ledger["receipts"][0]
        con = sqlite3.connect(os.path.join(tmp, "a.db"))
        ev = json.loads(con.execute("SELECT evidence FROM receipts WHERE id=?", (r0["id"],)).fetchone()[0])
        con.close()
        body = {"receipt": {"id": r0["id"], "username": r0["username"], "day": r0["day"], "scope": r0["scope"],
                            "engine_version": r0["engine_version"], "xp": r0["xp"] + 100,
                            "created_at": r0["created_at"], "prev_hash": r0["prev_hash"], "hash": r0["hash"]},
                "evidence": ev}
        verdict = req(b + "/api/v1/verify/receipt", "POST", body)
        assert verdict["valid"] is False
        print("tampered verdict:", verdict["valid"], verdict["errors"][:1])

        print("CONSENSUS + CREDITS E2E OK")
    finally:
        for p, log in procs:
            p.terminate()
            log.close()


if __name__ == "__main__":
    main()
