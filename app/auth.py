"""Auth: PBKDF2 passwords + opaque session tokens."""
import hashlib
import os
import re
import secrets

from . import db

ITERATIONS = 120_000
USERNAME_RE = re.compile(r"^[a-z0-9_-]{2,24}$")


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return digest, salt


def check_password(password, digest, salt):
    if not digest or not salt:
        return False
    calc, _ = hash_password(password, salt)
    return secrets.compare_digest(calc, digest)


def reserved_admin_names():
    """Usernames configured as admins must never be claimable by public registration."""
    raw = os.environ.get("MATHQUEST_ADMIN_USERS", "")
    return {name.strip().lower() for name in raw.split(",") if name.strip()}


def register(username, password, bootstrap=None):
    username = (username or "").strip().lower() if isinstance(username, str) else ""
    if not username or len(username) < 2:
        raise ValueError("Benutzername zu kurz (min. 2 Zeichen)")
    if not USERNAME_RE.match(username):
        raise ValueError("Benutzername: 2–24 Zeichen, nur a-z, 0-9, - und _")
    if not password or len(password) < 4:
        raise ValueError("Passwort zu kurz (min. 4 Zeichen)")
    if username in reserved_admin_names():
        # admin names are reserved, unless the operator hands out the bootstrap token
        expected = os.environ.get("MATHQUEST_ADMIN_BOOTSTRAP", "")
        if not expected or not bootstrap or not secrets.compare_digest(str(bootstrap), expected):
            raise ValueError("Benutzername reserviert – Bootstrap-Token nötig (MATHQUEST_ADMIN_BOOTSTRAP)")
    if db.one("SELECT id FROM users WHERE username=?", (username,)):
        raise ValueError("Benutzername schon vergeben")
    digest, salt = hash_password(password)
    cur = db.execute(
        "INSERT INTO users(username, pw_hash, pw_salt, created_at) VALUES(?,?,?,?)",
        (username, digest, salt, db.now()),
    )
    return cur.lastrowid


def login(username, password):
    username = (username or "").strip().lower()
    row = db.one("SELECT * FROM users WHERE username=? AND deleted_at IS NULL", (username,))
    if not row or not check_password(password, row["pw_hash"], row["pw_salt"]):
        raise ValueError("Benutzername oder Passwort falsch")
    return issue_token(row["id"])


def session_ttl():
    """Session lifetime in seconds (MATHQUEST_SESSION_DAYS, default 30)."""
    try:
        return max(1, int(os.environ.get("MATHQUEST_SESSION_DAYS", "30"))) * 86400
    except ValueError:
        return 30 * 86400


def issue_token(user_id):
    token = secrets.token_urlsafe(32)
    now = db.now()
    db.execute("INSERT INTO sessions(token, user_id, created_at) VALUES(?,?,?)", (token, user_id, now))
    db.execute("DELETE FROM sessions WHERE user_id=? AND created_at < ?", (user_id, now - session_ttl()))
    return token


def revoke_token(token):
    """Logout: drop one session token."""
    if token:
        db.execute("DELETE FROM sessions WHERE token=?", (token,))
    return True


def user_from_token(token):
    if not token:
        return None
    row = db.one(
        "SELECT u.*, s.created_at AS session_created_at FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token=? AND u.deleted_at IS NULL",
        (token,),
    )
    if not row:
        return None
    if int(row["session_created_at"] or 0) < db.now() - session_ttl():
        db.execute("DELETE FROM sessions WHERE token=?", (token,))
        return None
    return row


# ---------------------------------------------------------------- API keys (MCP)
# Per-user keys for MCP/AI agents (issue #1). Stored hashed; the plain key is
# shown exactly once at creation time.

API_KEY_PREFIX = "mqk_"


def _key_hash(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def api_key_meta(row):
    return {
        "id": row["id"],
        "label": row["label"] or "",
        "prefix": row["prefix"],
        "masked": row["prefix"] + "…",
        "created_at": row["created_at"],
        "last_used_at": row["last_used_at"],
        "revoked_at": row["revoked_at"],
        "active": row["revoked_at"] is None,
    }


def create_api_key(user_id, label=""):
    key = API_KEY_PREFIX + secrets.token_urlsafe(24)
    kid = "k_" + secrets.token_hex(5)
    db.execute(
        "INSERT INTO api_keys(id, user_id, label, prefix, key_hash, created_at) VALUES(?,?,?,?,?,?)",
        (kid, user_id, (label or "").strip()[:60], key[:12], _key_hash(key), db.now()),
    )
    return key, api_key_meta(db.one("SELECT * FROM api_keys WHERE id=?", (kid,)))


def list_api_keys(user_id):
    rows = db.query("SELECT * FROM api_keys WHERE user_id=? ORDER BY created_at DESC", (user_id,))
    return [api_key_meta(r) for r in rows]


def revoke_api_key(user_id, key_id):
    row = db.one("SELECT * FROM api_keys WHERE id=? AND user_id=?", (key_id, user_id))
    if not row:
        raise ValueError("API-Key nicht gefunden")
    if row["revoked_at"] is None:
        db.execute("UPDATE api_keys SET revoked_at=? WHERE id=?", (db.now(), key_id))
    return api_key_meta(db.one("SELECT * FROM api_keys WHERE id=?", (key_id,)))


def rotate_api_key(user_id, key_id):
    row = db.one("SELECT * FROM api_keys WHERE id=? AND user_id=?", (key_id, user_id))
    if not row:
        raise ValueError("API-Key nicht gefunden")
    revoke_api_key(user_id, key_id)
    return create_api_key(user_id, row["label"] or "")


def user_from_api_key(key):
    if not key or not key.startswith(API_KEY_PREFIX):
        return None
    row = db.one(
        "SELECT k.id AS key_id, k.last_used_at, u.* FROM api_keys k JOIN users u ON u.id=k.user_id "
        "WHERE k.key_hash=? AND k.revoked_at IS NULL AND u.deleted_at IS NULL",
        (_key_hash(key),),
    )
    if not row:
        return None
    now = db.now()
    if not row["last_used_at"] or now - row["last_used_at"] > 60:
        db.execute("UPDATE api_keys SET last_used_at=? WHERE id=?", (now, row["key_id"]))
    return row


def user_from_credential(token):
    """Session token (web) or MCP API key (mqk_...). Returns a user row or None."""
    if not token:
        return None
    if token.startswith(API_KEY_PREFIX):
        return user_from_api_key(token)
    return user_from_token(token)


def change_password(user_id, current_password, new_password, keep_token=None):
    """Self-service password change; keeps only the current session alive."""
    if not new_password or len(new_password) < 4:
        raise ValueError("Passwort zu kurz (min. 4 Zeichen)")
    row = db.one("SELECT * FROM users WHERE id=?", (user_id,))
    if not row or not check_password(current_password or "", row["pw_hash"], row["pw_salt"]):
        raise ValueError("Aktuelles Passwort ist falsch")
    digest, salt = hash_password(new_password)
    db.execute("UPDATE users SET pw_hash=?, pw_salt=? WHERE id=?", (digest, salt, user_id))
    if keep_token:
        db.execute("DELETE FROM sessions WHERE user_id=? AND token<>?", (user_id, keep_token))
    else:
        db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    return True


def set_password_admin(user_id, new_password):
    """Admin reset: new password, all sessions invalidated."""
    if not new_password or len(new_password) < 4:
        raise ValueError("Passwort zu kurz (min. 4 Zeichen)")
    if not db.one("SELECT id FROM users WHERE id=?", (user_id,)):
        raise ValueError("User nicht gefunden")
    digest, salt = hash_password(new_password)
    db.execute("UPDATE users SET pw_hash=?, pw_salt=? WHERE id=?", (digest, salt, user_id))
    db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    return True


def ensure_matrix_user(matrix_user, display_name=None):
    """Get-or-create a local account for a Matrix MXID."""
    row = db.one("SELECT * FROM users WHERE matrix_user=?", (matrix_user,))
    if row:
        return row
    base = (display_name or matrix_user.split(":")[0].lstrip("@")).lower()
    base = "".join(c for c in base if c.isalnum() or c in "-_") or "spieler"
    username = base
    i = 2
    while db.one("SELECT id FROM users WHERE username=?", (username,)):
        username = f"{base}{i}"
        i += 1
    cur = db.execute(
        "INSERT INTO users(username, matrix_user, created_at) VALUES(?,?,?)",
        (username, matrix_user, db.now()),
    )
    return db.one("SELECT * FROM users WHERE id=?", (cur.lastrowid,))
