"""Optional Wolfram|Alpha enrichment (Short Answers API).

The PoC works fully offline: answers are computed locally. If WOLFRAM_APP_ID
is set, the challenge explanation gets an extra cross-check line.
"""
import json
import os
import urllib.parse
import urllib.request

API = "https://api.wolframalpha.com/v1/result"


def app_id():
    return os.environ.get("WOLFRAM_APP_ID", "").strip()


def enabled():
    return bool(app_id())


def short_answer(query, timeout=8):
    """Return Wolfram|Alpha's short answer string, or None on any failure."""
    if not enabled() or not query:
        return None
    params = urllib.parse.urlencode({"appid": app_id(), "i": query, "units": "metric"})
    try:
        with urllib.request.urlopen(f"{API}?{params}", timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001 - enrichment must never break a lesson
        return None


def verify(task_meta):
    """Ask Wolfram|Alpha for the task and return a short confidence line."""
    if not enabled():
        return None
    want = "solve " + task_meta["prompt"].replace("×", "*").replace("÷", "/").replace("²", "^2")
    got = short_answer(want)
    if not got:
        return None
    return f"Wolfram|Alpha sagt: {got}"
