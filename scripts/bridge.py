#!/usr/bin/env python3
"""Tiny HTTP client for the EulerQuest bridge (cron + manual checks).

Usage:
  python3 bridge.py tasks          # Tages-Nachricht
  python3 bridge.py answer "42"    # Antwort weiterleiten
"""
import json
import sys
import urllib.request

ENV_PATH = "/opt/data/mathquest/.env"


def load_env():
    cfg = {}
    with open(ENV_PATH, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                cfg[key.strip()] = value.strip().strip('"').strip("'")
    return cfg


def post(path, payload):
    cfg = load_env()
    port = cfg.get("MATHQUEST_PORT", "8488")
    base = cfg.get("MATHQUEST_BASE_URL", "").rstrip("/") or f"http://127.0.0.1:{port}"
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "X-Bridge-Key": cfg.get("MATHQUEST_BRIDGE_KEY", "")},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tasks"
    if cmd == "tasks":
        print(post("/api/v1/bridge/tasks", {}).get("message", ""))
    elif cmd == "answer":
        text = " ".join(sys.argv[2:]).strip()
        res = post("/api/v1/bridge/answer", {"text": text})
        print("IGNORED" if res.get("ignored") else (res.get("reply") or ""))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
