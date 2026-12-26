"""Admin helpers (instance maintenance) – exposed as MCP admin tools.

Who is an admin: usernames listed in ``MATHQUEST_ADMIN_USERS`` (comma
separated, case-insensitive). No admin is configured by default, so a fresh
node exposes no maintenance tools at all.

Deleting data carefully: receipts are hash-chained (each one commits to the
previous one), so a user who already owns receipts is only *soft deleted*
(``users.deleted_at``): login/API keys stop working and the player disappears
from export/leaderboard, but the ledger stays verifiable. Users without any
receipt (e.g. an auto-created chat-bridge ghost) can be hard-deleted.
"""
import os

from . import auth, db, oidc, ops


def admin_usernames():
    raw = os.environ.get("MATHQUEST_ADMIN_USERS", "")
    return {name.strip().lower() for name in raw.split(",") if name.strip()}


def is_admin(user):
    """Admin by username list (EULERQUEST_ADMIN_USERS) or by provider role (OIDC)."""
    if not user:
        return False
    if (user.get("username") or "").lower() in admin_usernames():
        return True
    return oidc.role_admin(user.get("id"))


def _user(username):
    return db.one("SELECT * FROM users WHERE username=? COLLATE NOCASE", ((username or "").strip(),))


def list_users():
    rows = db.query(
        "SELECT id, username, points, streak, best_streak, created_at, deleted_at, matrix_user "
        "FROM users ORDER BY id"
    )
    out = []
    for row in rows:
        counts = db.one(
            "SELECT (SELECT COUNT(*) FROM lessons WHERE user_id=?) AS lessons, "
            "(SELECT COUNT(*) FROM receipts WHERE user_id=?) AS receipts, "
            "(SELECT COUNT(*) FROM api_keys WHERE user_id=? AND revoked_at IS NULL) AS keys",
            (row["id"], row["id"], row["id"]),
        )
        out.append({
            "id": row["id"],
            "username": row["username"],
            "points": row["points"],
            "streak": row["streak"],
            "created_at": row["created_at"],
            "deleted": bool(row["deleted_at"]),
            "matrix_user": row["matrix_user"],
            "lessons": counts["lessons"],
            "receipts": counts["receipts"],
            "active_api_keys": counts["keys"],
        })
    return out


def delete_user(username, confirm, actor):
    """Soft delete when receipts exist (keeps the hash chain intact), else hard delete."""
    if (username or "").strip().lower() != (confirm or "").strip().lower():
        raise ValueError("confirm must repeat the username")
    user = _user(username)
    if not user:
        raise ValueError("user not found")
    if actor and user["id"] == actor["id"]:
        raise ValueError("cannot delete your own account")
    if user["deleted_at"]:
        return {"username": user["username"], "mode": "already_deleted"}
    receipts = db.one("SELECT COUNT(*) AS c FROM receipts WHERE user_id=?", (user["id"],))["c"]
    if receipts:
        db.execute("UPDATE users SET deleted_at=? WHERE id=?", (db.now(), user["id"]))
        db.execute("UPDATE api_keys SET revoked_at=COALESCE(revoked_at, ?) WHERE user_id=?", (db.now(), user["id"]))
        db.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
        ops.audit(actor, "admin.user.soft_delete", user["username"])
        return {"username": user["username"], "mode": "soft", "kept_receipts": int(receipts),
                "note": "receipts stay in the hash chain; account is hidden and cannot log in"}
    lessons = [r["id"] for r in db.query("SELECT id FROM lessons WHERE user_id=?", (user["id"],))]
    for lesson_id in lessons:
        db.execute("DELETE FROM tasks WHERE lesson_id=?", (lesson_id,))
    db.execute("DELETE FROM lessons WHERE user_id=?", (user["id"],))
    db.execute("DELETE FROM days WHERE user_id=?", (user["id"],))
    db.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
    db.execute("DELETE FROM api_keys WHERE user_id=?", (user["id"],))
    db.execute("DELETE FROM users WHERE id=?", (user["id"],))
    ops.audit(actor, "admin.user.delete", user["username"])
    return {"username": user["username"], "mode": "hard", "lessons_removed": len(lessons)}


def restore_user(username, actor=None):
    user = _user(username)
    if not user:
        raise ValueError("user not found")
    if not user["deleted_at"]:
        return {"username": user["username"], "restored": False, "note": "not deleted"}
    db.execute("UPDATE users SET deleted_at=NULL WHERE id=?", (user["id"],))
    ops.audit(actor, "admin.user.restore", user["username"])
    return {"username": user["username"], "restored": True,
            "note": "sessions and API keys stay revoked; log in again"}


def set_password(username, password, actor=None):
    user = _user(username)
    if not user:
        raise ValueError("user not found")
    auth.set_password_admin(user["id"], password)
    ops.audit(actor, "admin.user.password", user["username"])
    return {"username": user["username"], "password_set": True}


def rename_user(username, new_username, actor=None):
    user = _user(username)
    if not user:
        raise ValueError("user not found")
    new_name = (new_username or "").strip().lower()
    if not new_name or len(new_name) < 2:
        raise ValueError("new_username too short (min 2 chars)")
    if not all(c.isalnum() or c in "-_" for c in new_name):
        raise ValueError("new_username may only contain letters, digits, - and _")
    existing = _user(new_name)
    if existing and existing["id"] != user["id"]:
        raise ValueError("new_username already taken")
    db.execute("UPDATE users SET username=? WHERE id=?", (new_name, user["id"]))
    ops.audit(actor, "admin.user.rename", f"{user['username']} -> {new_name}")
    return {"username": user["username"], "new_username": new_name,
            "note": "existing receipts keep the old username text; login uses the new name"}
