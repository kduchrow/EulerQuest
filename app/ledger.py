"""XP receipts, hash-chained ledger and peer verification (issue #2).

Every finished lesson produces a *receipt*: the exact evidence (tasks, given
answers, correctness, elapsed time) plus the XP the local engine computed.
Receipts are chained (hash of the previous receipt is part of the next hash)
and are offered to peer servers for independent recomputation. A receipt only
counts as `confirmed` when enough peers verified the same XP; a rejecting peer
marks it `disputed`. This is intentionally a simple, resource-light scheme:
no blockchain, just reproducible rules + signed-off receipts stored on peers.
"""
import hashlib
import re
import json
import os
import secrets
import threading
import time
import urllib.request

from . import db, generators, ops, xp

GENESIS = "0" * 64


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def min_confirmations():
    try:
        return max(1, int(os.environ.get("MATHQUEST_MIN_CONFIRMATIONS", "1")))
    except ValueError:
        return 1


def required_confirmations(peer_count=None):
    """Confirmations needed for a receipt to count as verified.

    With >= 3 friend servers a 2/3 quorum is required (3 -> 2, 4 -> 3, 6 -> 4);
    below that the configured minimum (MATHQUEST_MIN_CONFIRMATIONS, default 1).
    """
    if peer_count is None:
        peer_count = int((db.one("SELECT COUNT(*) AS c FROM peers") or {}).get("c") or 0)
    base = min_confirmations()
    if int(peer_count) >= 3:
        base = max(base, (2 * int(peer_count) + 2) // 3)  # ceil(2 * peers / 3)
    return base


def max_verify_attempts():
    try:
        return max(1, int(os.environ.get("MATHQUEST_MAX_VERIFY_ATTEMPTS", "64")))
    except ValueError:
        return 64


def receipt_body(row):
    """Fields that are committed to by the receipt hash (no evidence)."""
    return {
        "id": row["id"],
        "username": row["username"],
        "day": row["day"],
        "scope": row["scope"],
        "engine_version": row["engine_version"],
        "xp": row["xp"],
        "created_at": row["created_at"],
    }


def receipt_hash(prev_hash, body, evidence):
    return _sha256(canonical({"prev_hash": prev_hash, "receipt": body, "evidence": evidence}))


# ---------------------------------------------------------------- evidence


def _lesson_evidence(lesson):
    rows = db.query("SELECT * FROM tasks WHERE lesson_id=? ORDER BY seq", (lesson["id"],))
    tasks = []
    for t in rows:
        try:
            meta = json.loads(t["meta"] or "{}")
        except ValueError:
            meta = {}
        tasks.append({
            "seq": t["seq"],
            "lesson": lesson["kind"],
            "level": lesson["level"],
            "prompt": t["prompt"],
            "kind": t["kind"],
            "meta": meta,
            "expected": t["answer"],
            "given": t["user_answer"],
            "correct": bool(t["correct"]),
            "attempted": t["correct"] is not None,
            "elapsed_ms": t["elapsed_ms"],
        })
    evidence = {"engine_version": xp.ENGINE_VERSION, "day": lesson["day"], "tasks": tasks}
    pc = db.one("SELECT hash FROM precommits WHERE lesson_id=?", (lesson["id"],))
    if pc:
        evidence["precommit"] = pc["hash"]
    return evidence


# ---------------------------------------------------------------- precommit (#19)
# A lesson's task set is committed before the first answer: the hash over
# (seq, prompt, expected) is stored in `precommits` and referenced by every later
# receipt. Peers recompute the hash from the receipt evidence, so a receipt whose
# task set differs from the commitment is rejected.


def precommit_tasks(tasks):
    payload = [{"seq": t.get("seq"), "prompt": t.get("prompt"), "expected": t.get("expected")} for t in tasks]
    return _sha256(canonical(payload))


def precommit_lesson(lesson_id):
    lesson = db.one("SELECT * FROM lessons WHERE id=?", (lesson_id,))
    if not lesson:
        return None
    existing = db.one("SELECT hash FROM precommits WHERE lesson_id=?", (lesson_id,))
    if existing:
        return existing["hash"]
    rows = db.query("SELECT seq, prompt, answer FROM tasks WHERE lesson_id=? ORDER BY seq", (lesson_id,))
    tasks = [{"seq": r["seq"], "prompt": r["prompt"], "expected": r["answer"]} for r in rows]
    if not tasks:
        return None
    digest = _sha256(canonical(tasks))
    db.execute(
        "INSERT OR IGNORE INTO precommits(lesson_id, user_id, day, kind, hash, created_at) VALUES(?,?,?,?,?,?)",
        (lesson_id, lesson["user_id"], lesson["day"], lesson["kind"], digest, db.now()),
    )
    return digest


# ---------------------------------------------------------------- recording


def record_lesson(user_id, lesson_id):
    """Create + store the receipt for a finished lesson. Idempotent."""
    lesson = db.one("SELECT * FROM lessons WHERE id=? AND user_id=?", (lesson_id, user_id))
    if not lesson or lesson["status"] != "done":
        return None
    existing = db.one(
        "SELECT * FROM receipts WHERE user_id=? AND day=? AND engine_version=? AND scope=?",
        (user_id, lesson["day"], xp.ENGINE_VERSION, lesson["kind"]),
    )
    if existing:
        return existing
    user = db.one("SELECT * FROM users WHERE id=?", (user_id,))
    evidence = _lesson_evidence(lesson)
    if not evidence["tasks"]:
        return None
    total = xp.day_xp(evidence)
    prev = db.one("SELECT hash FROM receipts ORDER BY seq DESC LIMIT 1")
    prev_hash = prev["hash"] if prev else GENESIS
    now = db.now()
    row_stub = {
        "id": "r_" + secrets.token_hex(8),
        "username": user["username"],
        "day": lesson["day"],
        "scope": lesson["kind"],
        "engine_version": xp.ENGINE_VERSION,
        "xp": total,
        "created_at": now,
    }
    digest = receipt_hash(prev_hash, row_stub, evidence)
    db.execute(
        "INSERT INTO receipts(id, user_id, username, day, scope, engine_version, evidence, "
        "evidence_hash, xp, prev_hash, hash, status, confirmations, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            row_stub["id"], user_id, row_stub["username"], row_stub["day"], row_stub["scope"],
            row_stub["engine_version"], canonical(evidence), _sha256(canonical(evidence)),
            total, prev_hash, digest, "pending", 0, now,
        ),
    )
    return db.one("SELECT * FROM receipts WHERE id=?", (row_stub["id"],))


# ---------------------------------------------------------------- verification


def evaluate(receipt, evidence):
    """Recompute a receipt from its evidence. Pure + deterministic.

    Returns {"valid": bool, "expected_xp": int|None, "errors": [...]}.
    """
    errors = []
    if int(receipt.get("engine_version", 0)) != xp.ENGINE_VERSION:
        errors.append(f"engine_version {receipt.get('engine_version')} wird nicht unterstützt")
        return {"valid": False, "expected_xp": None, "errors": errors}
    tasks = evidence.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        return {"valid": False, "expected_xp": None, "errors": ["keine Aufgaben im Beleg"]}
    if any(not isinstance(task, dict) for task in tasks):
        # unauthenticated endpoint: garbage task entries must be a verdict, never a 500
        return {"valid": False, "expected_xp": None, "errors": ["Aufgaben müssen Objekte sein"]}
    for i, task in enumerate(tasks):
        task_dict = {
            "kind": task.get("kind", ""),
            "answer": task.get("expected", ""),
            "meta": task.get("meta") or {},
        }
        try:
            recomputed, _ = generators.check_answer(task_dict, task.get("given") or "")
        except Exception as exc:  # noqa: BLE001 - malformed evidence must not crash a verifier
            errors.append(f"Aufgabe {i}: Antwort nicht prüfbar ({exc})")
            continue
        if recomputed != bool(task.get("correct")):
            errors.append(f"Aufgabe {i}: correct={task.get('correct')} stimmt nicht mit der Antwort überein")
    expected = xp.day_xp(evidence)
    receipt_xp = int(receipt.get("xp", -1))
    if receipt_xp != expected:
        errors.append(f"XP {receipt_xp} != nachgerechnet {expected}")
    body = {k: receipt.get(k) for k in ("id", "username", "day", "scope", "engine_version", "xp", "created_at")}
    want_hash = receipt_hash(receipt.get("prev_hash", GENESIS), body, evidence)
    got_hash = str(receipt.get("hash") or "")
    if not got_hash or got_hash != want_hash:
        # an omitted hash used to skip the check entirely, which let anyone mint "valid" receipts
        errors.append("Beleg-Hash fehlt oder passt nicht zu Inhalt + Vorgänger-Hash")
    precommit = evidence.get("precommit")
    if precommit:
        want_pc = precommit_tasks(
            [{"seq": t.get("seq"), "prompt": t.get("prompt"), "expected": t.get("expected")} for t in tasks]
        )
        if str(precommit) != want_pc:
            errors.append("Precommit-Hash passt nicht zu den Aufgaben")
    return {"valid": not errors, "expected_xp": expected, "errors": errors}


def accept_receipt(payload):
    """Handle an incoming receipt to verify (peer side). Stores an attestation."""
    receipt = payload.get("receipt") if isinstance(payload.get("receipt"), dict) else {}
    evidence = payload.get("evidence") if isinstance(payload.get("evidence"), dict) else {}
    result = evaluate(receipt, evidence)
    node_url = str(payload.get("node_url") or "")[:200]
    if result["valid"]:
        # bound the stored strings: this endpoint is unauthenticated
        for field in ("id", "username", "day", "hash"):
            if len(str(receipt.get(field) or "")) > 120:
                result["valid"] = False
                result["errors"] = list(result.get("errors") or []) + ["feld zu lang"]
                break
    if result["valid"]:
        try:
            db.execute(
                "INSERT OR IGNORE INTO attested(receipt_id, node_url, username, day, xp, hash, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (str(receipt.get("id"))[:120], node_url, str(receipt.get("username"))[:120],
                 str(receipt.get("day"))[:40], int(receipt.get("xp", 0)), str(receipt.get("hash"))[:120], db.now()),
            )
        except Exception:  # noqa: BLE001 - duplicate attestation is fine
            pass
    result["engine_version"] = xp.ENGINE_VERSION
    return result


def _post_json(url, payload, timeout=5):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "EulerQuest-ledger/1")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _peer_call(url, path, payload, timeout=5):
    """POST to a peer API path either directly (http) or through a relay (relay://<id>)."""
    url = str(url or "").rstrip("/")
    if url.startswith("relay://"):
        from . import relay

        return relay.peer_request(url, path, payload, timeout=timeout)
    return _post_json(url + path, payload, timeout=timeout)


def verify_with_peers(receipt_id):
    """Ask all peer servers to recompute one receipt; update its status."""
    row = db.one("SELECT * FROM receipts WHERE id=?", (receipt_id,))
    if not row:
        return None
    db.execute(
        "UPDATE receipts SET verify_attempts=COALESCE(verify_attempts,0)+1, last_verify_at=? WHERE id=?",
        (db.now(), receipt_id),
    )
    peers = db.query("SELECT * FROM peers")
    if not peers:
        return row
    body = receipt_body(row)
    try:
        evidence = json.loads(row["evidence"])
    except ValueError:
        evidence = {"tasks": []}
    payload = {
        "receipt": {**body, "prev_hash": row["prev_hash"], "hash": row["hash"]},
        "evidence": evidence,
        "node_url": db.get_meta("node_url") or "",
    }
    for peer in peers:
        verdict, detail = "error", None
        try:
            res = _peer_call(peer["url"], "/api/v1/verify/receipt", payload, timeout=5)
            if res.get("auth_required"):
                raise RuntimeError("peer requires a secret (auth required)")
            if res.get("valid"):
                verdict, detail = "confirmed", f"xp={res.get('expected_xp')}"
            else:
                verdict, detail = "rejected", "; ".join(res.get("errors") or [])[:300]
        except Exception as exc:  # noqa: BLE001 - a dead peer must not break a lesson
            detail = str(exc)[:200]
        db.execute(
            "INSERT INTO attestations(receipt_id, peer_url, verdict, detail, created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(receipt_id, peer_url) DO UPDATE SET verdict=excluded.verdict, "
            "detail=excluded.detail, created_at=excluded.created_at",
            (receipt_id, peer["url"], verdict, detail, db.now()),
        )
    _apply_status(receipt_id)
    _flag_if_stuck(receipt_id)
    try:
        maybe_checkpoint(publish=True, throttle_s=30)
    except Exception as exc:  # noqa: BLE001 - checkpointing must never break grading
        print("[ledger] checkpoint error:", exc)
    return db.one("SELECT * FROM receipts WHERE id=?", (receipt_id,))


def _flag_if_stuck(receipt_id):
    """After MAX_VERIFY_ATTEMPTS without confirmation, raise an admin-visible error."""
    row = db.one("SELECT * FROM receipts WHERE id=?", (receipt_id,))
    if not row or row["status"] != "pending":
        return False
    if int(row.get("verify_attempts") or 0) >= max_verify_attempts() and not row.get("verify_error"):
        db.execute(
            "UPDATE receipts SET verify_error=? WHERE id=?",
            (f"max_attempts_reached ({max_verify_attempts()})", receipt_id),
        )
        ops.audit(None, "verify.max_attempts", f"{receipt_id} after {max_verify_attempts()} attempts")
        return True
    return False


HIGH_VALUE_XP = 200


def min_validators_high():
    """Distinct validators required for receipts at or above HIGH_VALUE_XP (#19)."""
    try:
        return max(1, int(os.environ.get("MATHQUEST_MIN_VALIDATORS_HIGH", "2")))
    except ValueError:
        return 2


def validator_weight(peer_url):
    """Credit weight of one validator (#19): its verifiable witness credits, capped.

    A peer that has confirmed nothing yet weighs 1 (one confirming voice); a peer
    with many verified confirmations counts up to CREDIT_DAILY_CAP. That keeps
    the per-day cap meaningful and makes high-credit validators count more.
    """
    row = db.one(
        "SELECT COUNT(DISTINCT a.receipt_id) AS c FROM attestations a "
        "JOIN receipts r ON r.id = a.receipt_id WHERE a.peer_url=? AND a.verdict='confirmed'",
        (peer_url,),
    )
    credits = int((row or {}).get("c") or 0)
    return max(1, min(CREDIT_DAILY_CAP, credits))


def _apply_status(receipt_id):
    rows = db.query("SELECT peer_url, verdict FROM attestations WHERE receipt_id=?", (receipt_id,))
    confirmed_peers = [r["peer_url"] for r in rows if r["verdict"] == "confirmed"]
    rejected = sum(1 for r in rows if r["verdict"] == "rejected")
    confirmed = len(confirmed_peers)
    weight = sum(validator_weight(u) for u in confirmed_peers)
    required = required_confirmations()
    receipt = db.one("SELECT xp, user_id, day, status FROM receipts WHERE id=?", (receipt_id,)) or {}
    xp_value = int(receipt.get("xp") or 0)
    old_status = receipt.get("status")
    if rejected:
        status = "disputed"
    elif confirmed >= required and weight >= required and (
        xp_value < HIGH_VALUE_XP or confirmed >= min_validators_high()
    ):
        status = "confirmed"
    else:
        status = "pending"
    db.execute(
        "UPDATE receipts SET confirmations=?, status=? WHERE id=?",
        (confirmed, status, receipt_id),
    )
    if status == "confirmed" and old_status != "confirmed":
        # growth artifact (#50): each validated receipt mints a seed (idempotent)
        try:
            from . import growth
            growth.on_receipt_confirmed(receipt.get("user_id"), receipt_id, receipt.get("day"))
        except Exception as exc:  # noqa: BLE001 - cosmetic feature must not break verification
            print("[growth] receipt hook error:", exc)


def verify_pending(user_id=None, limit=20, force=False):
    """Retry pending receipts (e.g. when a peer comes back online).

    Receipts flagged as stuck (verify_error, MAX_VERIFY_ATTEMPTS reached) are
    skipped by the automatic retry and only retried with force=True (admin).
    """
    sql = "SELECT id FROM receipts WHERE status='pending'"
    args = []
    if not force:
        sql += " AND (verify_error IS NULL OR verify_error='')"
    if user_id is not None:
        sql += " AND user_id=?"
        args.append(user_id)
    sql += " ORDER BY seq DESC LIMIT ?"
    args.append(int(limit))
    for row in db.query(sql, args):
        try:
            verify_with_peers(row["id"])
        except Exception as exc:  # noqa: BLE001
            print("[ledger] verify error:", exc)


def admin_verify_status():
    """Admin view: pending receipts, stuck ones (64 attempts exhausted), peers + quorum."""
    pending = db.one("SELECT COUNT(*) AS c FROM receipts WHERE status='pending'")["c"]
    stuck = db.query(
        "SELECT seq, id, username, day, scope, xp, verify_attempts, last_verify_at, verify_error "
        "FROM receipts WHERE status='pending' AND verify_error IS NOT NULL AND verify_error != '' "
        "ORDER BY seq DESC LIMIT 100"
    )
    peers = db.one("SELECT COUNT(*) AS c FROM peers")["c"]
    return {
        "pending": int(pending),
        "stuck": stuck,
        "max_attempts": max_verify_attempts(),
        "peers": int(peers),
        "required_confirmations": required_confirmations(peers),
    }


def admin_verify_pending(limit=500):
    """Admin: reset the attempt counters of all pending receipts and push them to all peers once."""
    now = db.now()
    cur = db.execute(
        "UPDATE receipts SET verify_attempts=0, verify_error=NULL, last_verify_at=NULL "
        "WHERE status='pending'"
    )
    reset = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0
    verify_pending(limit=limit, force=True)
    remaining = db.one("SELECT COUNT(*) AS c FROM receipts WHERE status='pending'")["c"]
    confirmed = db.one("SELECT COUNT(*) AS c FROM receipts WHERE status='confirmed'")["c"]
    ops.audit(None, "verify.manual_push", f"reset={reset} pending_left={remaining}")
    return {"reset": reset, "pending_left": int(remaining), "confirmed_total": int(confirmed),
            "peers": db.one("SELECT COUNT(*) AS c FROM peers")["c"], "at": now}


_retry_started = False


def start_retry_loop(interval_s=None):
    """Background retry: every ~30 min (MATHQUEST_VERIFY_INTERVAL_MINUTES) re-verify pending receipts."""
    global _retry_started
    if _retry_started:
        return None
    if interval_s is None:
        try:
            interval_s = max(30, int(float(os.environ.get("MATHQUEST_VERIFY_INTERVAL_MINUTES", "30")) * 60))
        except ValueError:
            interval_s = 1800
    _retry_started = True

    def _loop():
        time.sleep(min(20, interval_s))  # catch up quickly after a server restart
        while True:
            try:
                verify_pending(limit=200)
            except Exception as exc:  # noqa: BLE001 - the loop must never die
                print("[ledger] verify retry error:", exc)
            time.sleep(interval_s)

    t = threading.Thread(target=_loop, daemon=True, name="mq-verify-retry")
    t.start()
    return t


def verify_lesson_async(user_id, lesson_id):
    """Called when a lesson finishes: record the receipt, verify off-thread."""
    try:
        receipt = record_lesson(user_id, lesson_id)
    except Exception as exc:  # noqa: BLE001
        print("[ledger] record error:", exc)
        return
    if not receipt:
        return

    def _run(rid):
        try:
            verify_with_peers(rid)
        except Exception as exc:  # noqa: BLE001
            print("[ledger] verify error:", exc)

    threading.Thread(target=_run, args=(receipt["id"],), daemon=True).start()


# ---------------------------------------------------------------- views


def ledger_public(user_id=None):
    sql = "SELECT seq, id, username, day, scope, engine_version, evidence_hash, xp, prev_hash, hash, status, confirmations, created_at FROM receipts"
    args = []
    if user_id is not None:
        sql += " WHERE user_id=?"
        args.append(user_id)
    sql += " ORDER BY seq"
    return db.query(sql, args)


def attested_public(limit=100):
    return db.query(
        "SELECT receipt_id, node_url, username, day, xp, hash, created_at FROM attested ORDER BY id DESC LIMIT ?",
        (int(limit),),
    )


def summary(user_id, day=None):
    """Confirmed/pending/disputed XP of a user (optionally for one day)."""
    sql = "SELECT status, COALESCE(SUM(xp),0) AS xp, COUNT(*) AS n FROM receipts WHERE user_id=?"
    args = [user_id]
    if day:
        sql += " AND day=?"
        args.append(day)
    sql += " GROUP BY status"
    out = {"confirmed": 0, "pending": 0, "disputed": 0, "receipts": 0}
    for row in db.query(sql, args):
        out[row["status"]] = int(row["xp"])
        out["receipts"] += int(row["n"])
    return out


def confirmed_points_map():
    rows = db.query(
        "SELECT user_id, COALESCE(SUM(xp),0) AS xp FROM receipts WHERE status='confirmed' GROUP BY user_id"
    )
    return {r["user_id"]: int(r["xp"]) for r in rows}


# ---------------------------------------------------------------- credits
# Witness credits: every receipt this node successfully attested counts once.
# Capped per issuer day so two nodes cannot farm each other endlessly.

CREDIT_DAILY_CAP = 20


def credits_summary():
    """Witness credits per local day (capped).

    Group by the local date the attestation was *received*, not by the receipt's
    ``day`` field: that field is chosen by whoever posts the receipt.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(os.environ.get("MATHQUEST_TZ", "Europe/Berlin"))
    rows = db.query("SELECT receipt_id, created_at FROM attested")
    per_day = {}
    for r in rows:
        local_day = _dt.datetime.fromtimestamp(int(r["created_at"] or 0), tz).strftime("%Y-%m-%d")
        per_day.setdefault(local_day, set()).add(r["receipt_id"])
    credits = sum(min(len(ids), CREDIT_DAILY_CAP) for ids in per_day.values())
    total = db.one("SELECT COUNT(*) AS n FROM attested")["n"]
    last = db.one("SELECT MAX(created_at) AS t FROM attested")["t"]
    day_ago = db.now() - 86400
    recent = db.one("SELECT COUNT(DISTINCT receipt_id) AS c FROM attested WHERE created_at >= ?", (day_ago,))["c"]
    return {"credits": int(credits), "attestations": int(total), "credits_24h": int(recent), "last_at": last}


# ---------------------------------------------------------------- checkpoints
# The tip of the hash chain is the ledger head. A daily checkpoint pins that
# head (seq, hash, counts) and peers store it -> later rewrites of history
# contradict the head a peer notarised.


def _today():
    import datetime as _dt
    from zoneinfo import ZoneInfo

    return _dt.datetime.now(ZoneInfo(os.environ.get("MATHQUEST_TZ", "Europe/Berlin"))).strftime("%Y-%m-%d")


def _chain_state():
    last = db.one("SELECT seq, hash FROM receipts ORDER BY seq DESC LIMIT 1")
    agg = db.one("SELECT COUNT(*) AS n, COALESCE(SUM(xp), 0) AS xp FROM receipts")
    return {
        "seq": int(last["seq"]) if last else 0,
        "tip_hash": last["hash"] if last else GENESIS,
        "receipt_count": int(agg["n"]),
        "total_xp": int(agg["xp"]),
    }


def local_checkpoints():
    return db.query(
        "SELECT day, seq, tip_hash, receipt_count, total_xp, created_at, published_at "
        "FROM checkpoints ORDER BY day DESC"
    )


def maybe_checkpoint(publish=False, throttle_s=0):
    """Upsert today's ledger head; optionally hand it to peers (notarisation)."""
    state = _chain_state()
    day = _today()
    now = db.now()
    # atomic upsert: several threads (receipt verification, manual publish) may race
    db.execute(
        "INSERT INTO checkpoints(day, seq, tip_hash, receipt_count, total_xp, created_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(day) DO UPDATE SET seq=excluded.seq, tip_hash=excluded.tip_hash, "
        "receipt_count=excluded.receipt_count, total_xp=excluded.total_xp, created_at=excluded.created_at",
        (day, state["seq"], state["tip_hash"], state["receipt_count"], state["total_xp"], now),
    )
    cp = db.one("SELECT * FROM checkpoints WHERE day=?", (day,))
    if publish:
        _publish_checkpoint(cp, throttle_s=throttle_s)
    return cp


def _publish_checkpoint(cp, throttle_s=0):
    peers = db.query("SELECT * FROM peers")
    if not peers:
        return 0
    now = db.now()
    key = "checkpoint_published:" + cp["day"]
    if throttle_s:
        last = db.get_meta(key)
        last_hash = db.get_meta(key + ":hash")
        if last and int(last) + throttle_s > now and last_hash == cp["tip_hash"]:
            return 0
    payload = {
        "checkpoint": {
            "day": cp["day"],
            "seq": cp["seq"],
            "tip_hash": cp["tip_hash"],
            "receipt_count": cp["receipt_count"],
            "total_xp": cp["total_xp"],
            "created_at": cp["created_at"],
        },
        "node": {"id": db.get_meta("node_id"), "name": db.get_meta("node_name"), "url": db.get_meta("node_url") or ""},
    }
    sent = 0
    for peer in peers:
        try:
            _peer_call(peer["url"], "/api/v1/checkpoint", payload, timeout=4)
            sent += 1
        except Exception:  # noqa: BLE001 - a dead peer must not block a checkpoint
            pass
    if sent:
        db.execute("UPDATE checkpoints SET published_at=? WHERE day=?", (now, cp["day"]))
        db.set_meta(key, str(now))
        db.set_meta(key + ":hash", cp["tip_hash"])
    return sent


MAX_NOTARISED_PER_ISSUER_DAY = 200


def accept_checkpoint(payload):
    """Peer side: store a checkpoint another node sent us (notarisation)."""
    cp = payload.get("checkpoint") if isinstance(payload.get("checkpoint"), dict) else {}
    node = payload.get("node") if isinstance(payload.get("node"), dict) else {}
    try:
        day = str(cp["day"])
        seq = int(cp["seq"])
        tip = str(cp["tip_hash"])
        count = int(cp["receipt_count"])
        total = int(cp["total_xp"])
    except (KeyError, TypeError, ValueError):
        return {"stored": False, "error": "incomplete checkpoint"}
    # reject malformed shapes early: this endpoint is unauthenticated
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
        return {"stored": False, "error": "invalid day"}
    if not re.match(r"^[0-9a-f]{64}$", tip):
        return {"stored": False, "error": "invalid tip_hash"}
    if not (0 <= seq <= 10_000_000 and 0 <= count <= 10_000_000 and 0 <= total <= 10_000_000_000):
        return {"stored": False, "error": "invalid numbers"}
    issuer = str(node.get("url") or node.get("id") or "")[:200]
    node_id = str(node.get("id") or "")[:64]
    if not issuer:
        return {"stored": False, "error": "issuer missing"}
    used = db.one(
        "SELECT COUNT(*) AS c FROM notarised WHERE issuer_url=? AND day=?", (issuer, day)
    )["c"]
    if used >= MAX_NOTARISED_PER_ISSUER_DAY:
        return {"stored": False, "error": "limit reached for this issuer/day"}
    db.execute(
        "INSERT OR IGNORE INTO notarised(issuer_url, issuer_node_id, day, seq, tip_hash, receipt_count, total_xp, received_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (issuer, node_id, day, seq, tip, count, total, db.now()),
    )
    return {"stored": True}


def notarised_public(limit=100):
    return db.query(
        "SELECT issuer_url, issuer_node_id, day, seq, tip_hash, receipt_count, total_xp, received_at "
        "FROM notarised ORDER BY id DESC LIMIT ?",
        (int(limit),),
    )


def reverify_all():
    """Catch-up audit: send every own receipt to the peers (e.g. a newly added friend)."""
    rows = db.query("SELECT id FROM receipts ORDER BY seq")
    for row in rows:
        try:
            verify_with_peers(row["id"])
        except Exception as exc:  # noqa: BLE001
            print("[ledger] reverify error:", exc)
    try:
        maybe_checkpoint(publish=True)
    except Exception as exc:  # noqa: BLE001
        print("[ledger] checkpoint error:", exc)
    return len(rows)


def reverify_all_async():
    threading.Thread(target=reverify_all, daemon=True).start()
