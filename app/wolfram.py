"""Wolfram|Alpha enrichment.

Grading and generation stay local (exact fractions, no network dependency).
With WOLFRAM_APP_ID set, the Full Results API (v2/query) is asked for a second
opinion that is appended to the challenge explanation.
"""
import json
import os
import time
import urllib.parse
import urllib.request

SHORT_API = "https://api.wolframalpha.com/v1/result"
FULL_API = "https://api.wolframalpha.com/v2/query"

POD_PREFERENCE = (
    "Solution",
    "Solutions",
    "Result",
    "Decimal approximation",
    "Possible sequence identification",
    "Alternate forms",
)
_cache = {}


def app_id():
    return os.environ.get("WOLFRAM_APP_ID", "").strip()


def enabled():
    return bool(app_id())


def short_answer(query, timeout=8):
    """Short Answers API — tiny, fast, but limited to simple queries."""
    if not enabled() or not query:
        return None
    params = urllib.parse.urlencode({"appid": app_id(), "i": query, "units": "metric"})
    try:
        with urllib.request.urlopen(f"{SHORT_API}?{params}", timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001 - enrichment must never break a lesson
        return None


def full_results(query, timeout=15):
    """Full Results API — returns {pod_title: first_plaintext_chunk}."""
    if not enabled() or not query:
        return {}
    params = urllib.parse.urlencode({
        "appid": app_id(),
        "input": query,
        "format": "plaintext",
        "output": "json",
    })
    try:
        with urllib.request.urlopen(f"{FULL_API}?{params}", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return {}
    result = data.get("queryresult") or {}
    if not result.get("success"):
        return {}
    out = {}
    for pod in result.get("pods", []):
        title = pod.get("title", "")
        chunks = [s.get("plaintext", "").strip() for s in pod.get("subpods", []) if s.get("plaintext")]
        if title and chunks:
            out[title] = " ".join(chunks)
    return out


def _query_for(task_meta):
    """Build a Wolfram|Alpha-friendly query, or None for prose word problems."""
    prompt = task_meta["prompt"]
    kind = task_meta["kind"]
    if kind == "quadratic":
        return prompt.replace("²", "^2").replace("−", "-")
    if kind == "system":
        first = prompt.split("Gesucht")[0].strip()
        eqs = [ln.strip() for ln in first.splitlines() if ln.strip()]
        return ", ".join(eqs)
    if kind == "numeric" and "Folge" in prompt:
        seq = prompt.split(":", 1)[-1].replace("?", "").strip().strip(",")
        return "continue " + seq
    return None


def verify(task_meta):
    """Return a short Wolfram|Alpha line for the explanation, or None."""
    if not enabled():
        return None
    query = _query_for(task_meta)
    if not query:
        return None
    if query in _cache and time.time() - _cache[query][0] < 3600:
        return _cache[query][1]
    pods = full_results(query)
    line = None
    if pods:
        for title in POD_PREFERENCE:
            if title in pods:
                text = pods[title].replace("\n", " ").strip()
                if text:
                    line = f"Wolfram|Alpha: {text[:110].strip()}"
                    break
        if line is None:
            first_title = next(iter(pods))
            text = pods[first_title].replace("\n", " ").strip()[:110].strip()
            if text:
                line = f"Wolfram|Alpha ({first_title}): {text}"
    else:
        short = short_answer(query)
        if short:
            line = f"Wolfram|Alpha sagt: {short}"
    _cache[query] = (time.time(), line)
    return line
