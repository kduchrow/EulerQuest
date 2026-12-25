"""Outbound webhook for physical-world rewards (issue #13).

Configure with MATHQUEST_WEBHOOK_URL (+ optional MATHQUEST_WEBHOOK_SECRET for an
HMAC-SHA256 signature in X-EulerQuest-Signature, with X-MathQuest-Signature kept
for backwards compatibility). Delivery is best effort and
asynchronous, so an unreachable receiver can never slow down or break an answer.
"""
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.request

EVENTS = ("day_completed", "mission_completed", "streak_milestone", "achievement")
STREAK_MILESTONES = (7, 30, 100)


def config():
    url = os.environ.get("MATHQUEST_WEBHOOK_URL", "").strip()
    secret = os.environ.get("MATHQUEST_WEBHOOK_SECRET", "")
    return url, secret


def build_payload(event, username, points=0, streak=0, day="", details=None):
    return {
        "event": event,
        "username": username,
        "points": int(points or 0),
        "streak": int(streak or 0),
        "day": day or "",
        "details": details or {},
    }


def sign(secret, body):
    if isinstance(body, str):
        body = body.encode("utf-8")
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_signature(secret, body, header):
    if isinstance(body, str):
        body = body.encode("utf-8")
    expected = sign(secret, body)
    return hmac.compare_digest(expected, header or "")


def deliver(payload, url=None, secret=None, retries=3, base_backoff=1.0, timeout=3.0):
    """POST the payload with retries; returns True on the first 2xx, never raises."""
    url = url or config()[0]
    if not url:
        return False
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "EulerQuest-Webhook/1"}
    if secret:
        signature = sign(secret, body)
        headers["X-EulerQuest-Signature"] = signature
        headers["X-MathQuest-Signature"] = signature  # legacy receivers
    for attempt in range(max(0, int(retries)) + 1):
        try:
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if 200 <= int(resp.status) < 300:
                    return True
        except Exception:  # noqa: BLE001 - receiver down must never surface
            pass
        if attempt < retries:
            time.sleep(base_backoff * (2 ** attempt))
    return False


def fire(event, user, details=None):
    """Best-effort async fire. Returns the worker thread, or None when disabled."""
    url, secret = config()
    if not url:
        return None
    if isinstance(user, dict):
        payload = build_payload(
            event, user.get("username", ""), user.get("points", 0), user.get("streak", 0),
            user.get("day", "") or "", details,
        )
    else:
        payload = build_payload(event, str(user or ""), details=details)
    t = threading.Thread(target=deliver, args=(payload,), kwargs={"url": url, "secret": secret}, daemon=True)
    t.start()
    return t


def streak_milestone(streak):
    return streak if streak in STREAK_MILESTONES else None
