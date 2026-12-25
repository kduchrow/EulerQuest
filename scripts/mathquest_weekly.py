#!/usr/bin/env python3
"""Cron-Bridge: holt den Wochenrückblick aus EulerQuest und gibt ihn als Text aus.

Läuft ohne LLM (cron no_agent) und wird von Hermes in den Chat geliefert.
"""
import json
import urllib.request

ENV_PATH = "/opt/data/mathquest/.env"


def load_env():
    cfg = {}
    try:
        with open(ENV_PATH, "r", encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    cfg[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return cfg


def main():
    cfg = load_env()
    port = cfg.get("MATHQUEST_PORT", "8488")
    base = cfg.get("MATHQUEST_BASE_URL", "").rstrip("/") or f"http://127.0.0.1:{port}"
    key = cfg.get("MATHQUEST_BRIDGE_KEY", "")
    if not key:
        print("🦉 Euler: MATHQUEST_BRIDGE_KEY fehlt in /opt/data/mathquest/.env")
        return
    req = urllib.request.Request(
        f"{base}/api/v1/bridge/weekly",
        data=b"{}",
        method="POST",
        headers={"Content-Type": "application/json", "X-Bridge-Key": key},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"🦉 Euler: EulerQuest antwortet gerade nicht ({exc}).")
        return
    print(data.get("message", "").rstrip())


if __name__ == "__main__":
    main()
