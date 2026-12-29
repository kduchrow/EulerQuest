"""Admin debug bundle: one ZIP with metadata, log tail and recent audit entries.

The bundle is meant for support/debugging, so every piece of it is passed
through :func:`redact_text` before it is zipped: relay secrets, bridge keys,
tokens, cookies, password hashes and ``secret=...`` URL parameters never leave
the instance. Only the last lines of the app log (default 2000 lines / 2 MB)
and the newest audit entries (default 200) are included, so the download stays
small and cannot exhaust memory on a long-running instance.

Log file resolution: ``MATHQUEST_LOG_FILE`` (or its ``EULERQUEST_LOG_FILE``
alias) when set, otherwise ``<repo>/logs/mathquest.log`` — the path written by
``scripts/start_daemon.py``. A missing or empty log file is not an error.
"""
from __future__ import annotations

import datetime
import io
import json
import os
import re
import zipfile

from . import db, ops, relay, xp

MAX_LOG_LINES = 2000
MAX_LOG_BYTES = 2 * 1024 * 1024
AUDIT_LIMIT = 200

_ENV_SECRET_NAMES = (
    "MATHQUEST_BRIDGE_KEY",
    "MATHQUEST_ADMIN_BOOTSTRAP",
    "MATHQUEST_RELAY_SECRET",
    "EULERQUEST_BRIDGE_KEY",
    "EULERQUEST_ADMIN_BOOTSTRAP",
    "EULERQUEST_RELAY_SECRET",
)

_REDACTIONS = (
    # invite/download URLs: relay://<id>?secret=<token>
    (re.compile(r"(?i)(secret=)[^&\s\"'<>]+"), r"\1***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{6,}"), r"\1***"),
    # key=value / key: value pairs for credentials and session data
    (re.compile(
        r"(?i)(\b(?:token|cookie|set-cookie|authorization|password|passwd|pw_hash|pw_salt|"
        r"api[_-]?key|bridge[_-]?key|relay[_-]?secret|secret|session(?:id)?)[\"']?\s*[:=]\s*[\"']?)"
        r"[^\s\"',;&}]+"
    ), r"\1***"),
    # API keys (mqk_...) and long hex strings (PBKDF2 hashes, salts, key hashes)
    (re.compile(r"\bmqk_[A-Za-z0-9_-]{8,}"), "***"),
    (re.compile(r"\b[0-9a-fA-F]{32,}\b"), "***"),
)


def log_path():
    """Effective app log path (env override, else the daemon's default)."""
    configured = (os.environ.get("MATHQUEST_LOG_FILE") or os.environ.get("EULERQUEST_LOG_FILE") or "").strip()
    if configured:
        return configured
    return os.path.join(db.BASE_DIR, "logs", "mathquest.log")


def _literal_secrets(extra=None):
    values = set()
    for name in _ENV_SECRET_NAMES:
        value = os.environ.get(name, "").strip()
        if value:
            values.add(value)
    try:
        secret = relay.get_secret()
        if secret:
            values.add(secret)
    except Exception:  # noqa: BLE001 - DB may not be initialised in unit tests
        pass
    for value in (extra or ()):
        if value:
            values.add(str(value))
    return sorted(values, key=len, reverse=True)


def redact_text(text, extra_secrets=None):
    """Remove credentials from arbitrary text before it goes into the bundle."""
    out = str(text if text is not None else "")
    for secret in _literal_secrets(extra_secrets):
        if len(secret) >= 4:
            out = out.replace(secret, "***")
    for pattern, repl in _REDACTIONS:
        out = pattern.sub(repl, out)
    return out


def read_log_tail(path=None, max_lines=MAX_LOG_LINES, max_bytes=MAX_LOG_BYTES):
    """Return ``(text, info)`` for the last lines/bytes of the log.

    Missing or empty files yield an empty string. The first partial line after
    seeking is dropped, so the tail never starts in the middle of a line.
    """
    path = path or log_path()
    try:
        size = os.path.getsize(path)
    except OSError:
        return "", {"size": 0, "lines": 0, "truncated": False}
    if size <= 0:
        return "", {"size": 0, "lines": 0, "truncated": False}
    read_bytes = min(size, max(1, int(max_bytes)))
    with open(path, "rb") as fh:
        if size > read_bytes:
            fh.seek(size - read_bytes)
        raw = fh.read(read_bytes)
    truncated = size > read_bytes
    if size > read_bytes and b"\n" in raw:
        raw = raw.split(b"\n", 1)[1]
    lines = raw.decode("utf-8", errors="replace").splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
        truncated = True
    text = "\n".join(lines)
    if lines:
        text += "\n"
    return text, {"size": size, "lines": len(lines), "truncated": truncated}


def _peer_count():
    try:
        row = db.one("SELECT COUNT(*) AS c FROM peers")
        return int(row["c"]) if row else 0
    except Exception:  # noqa: BLE001
        return 0


def build_meta(log_info=None):
    """Metadata + relay snapshot without secrets."""
    log_info = log_info or {"size": 0, "lines": 0, "truncated": False}
    try:
        rel = relay.status(include_secret=False)
    except Exception as exc:  # noqa: BLE001 - status must not break the bundle
        rel = {"enabled": False, "error": str(exc)[:160]}
    meta = {
        "server_version": _server_version(),
        "engine_version": xp.ENGINE_VERSION,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "node_id": db.get_meta("node_id"),
        "node_name": db.get_meta("node_name"),
        "node_url": db.get_meta("node_url") or "",
        "relay": rel,
        "relay_enabled": bool(rel.get("enabled")),
        "relay_discoverable": bool(rel.get("discoverable", relay.discoverable())),
        "relay_require_secret": bool(rel.get("require_secret", relay.require_secret())),
        "peer_count": _peer_count(),
        "log_size": int(log_info.get("size") or 0),
        "log_lines": int(log_info.get("lines") or 0),
        "log_truncated": bool(log_info.get("truncated")),
    }
    return meta


def _server_version():
    # Imported lazily: server imports this module, so a top-level import would cycle.
    from . import server
    return server.SERVER_VERSION


def build_bundle():
    """Build the ZIP in memory and return its bytes."""
    log_text, log_info = read_log_tail()
    meta = build_meta(log_info)
    audit = ops.audit_list(AUDIT_LIMIT)
    files = {
        "meta.json": json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        "app.log": log_text,
        "audit.json": json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, redact_text(content))
    return buf.getvalue()
