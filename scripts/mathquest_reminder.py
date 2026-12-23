#!/usr/bin/env python3
"""Cron-Bridge: 18:00-Erinnerung, nur wenn der Tag noch offen ist (Issue #15).

Läuft ohne LLM (cron no_agent). Gibt nichts aus, wenn der Tag fertig ist,
der Nutzer inaktiv ist oder die Erinnerung abbestellt hat.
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
        return
    req = urllib.request.Request(
        f"{base}/api/v1/bridge/reminder",
        data=b"{}",
        method="POST",
        headers={"Content-Type": "application/json", "X-Bridge-Key": key},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - ein stiller Fehlschlag ist besser als Spam
        return
    message = (data.get("message") or "").rstrip()
    if message:
        print(message)


if __name__ == "__main__":
    main()
