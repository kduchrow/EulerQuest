#!/bin/sh
# Home Assistant add-on entrypoint: translate /data/options.json into MATHQUEST_* env vars
# and start the EulerQuest server from the prebuilt image.
set -eu

export MATHQUEST_PORT="${MATHQUEST_PORT:-8488}"
export MATHQUEST_DB="${MATHQUEST_DB:-/data/mathquest.db}"
export MATHQUEST_DATA_DIR="${MATHQUEST_DATA_DIR:-/data}"
export MATHQUEST_MATRIX_ENABLED="${MATHQUEST_MATRIX_ENABLED:-0}"
export PYTHONUNBUFFERED=1

if [ -f /data/options.json ]; then
  python3 - <<'PY' > /data/.mq_env
import json, shlex
try:
    opts = json.load(open("/data/options.json"))
except Exception:
    opts = {}
# option name -> environment variable(s)
MAP = {
    "node_name": ["MATHQUEST_NODE_NAME"],
    "node_url": ["MATHQUEST_NODE_URL"],
    "admin_users": ["MATHQUEST_ADMIN_USERS"],
    "timezone": ["TZ", "MATHQUEST_TZ"],
    "bridge_key": ["MATHQUEST_BRIDGE_KEY"],
    "wolfram_app_id": ["WOLFRAM_APP_ID"],
    "relay_url": ["MATHQUEST_RELAY_URL"],
}
for key, names in MAP.items():
    value = opts.get(key)
    if isinstance(value, str) and value.strip():
        for name in names:
            print("export %s=%s" % (name, shlex.quote(value.strip())))
PY
  [ -s /data/.mq_env ] && . /data/.mq_env
fi

exec python3 /app/run.py
