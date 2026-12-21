"""Auth: PBKDF2 passwords + opaque session tokens."""
import hashlib
import os
import secrets

from . import db

ITERATIONS = 120_000


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return digest, salt


def check_password(password, digest, salt):
    if not digest or not salt:
        return False
    calc, _ = hash_password(password, salt)
    return secrets.compare_digest(calc, digest)


def register(username, password):
    username = (username or "").strip().lower()
    if not username or len(username) < 2:
        raise ValueError("Benutzername zu kurz (min. 2 Zeichen)")
    if not password or len(password) < 4:
        raise ValueError("Passwort zu kurz (min. 4 Zeichen)")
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
    row = db.one("SELECT * FROM users WHERE username=?", (username,))
    if not row or not check_password(password, row["pw_hash"], row["pw_salt"]):
        raise ValueError("Benutzername oder Passwort falsch")
    return issue_token(row["id"])


def issue_token(user_id):
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions(token, user_id, created_at) VALUES(?,?,?)", (token, user_id, db.now()))
    return token


def user_from_token(token):
    if not token:
        return None
    row = db.one(
        "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?",
        (token,),
    )
    return row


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
