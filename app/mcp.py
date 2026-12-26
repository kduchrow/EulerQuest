"""Model Context Protocol server for EulerQuest (issue #1).

Transport: MCP "Streamable HTTP" without streaming — a POST with a JSON-RPC
2.0 body to /mcp, answered with application/json. Works with any MCP client
that supports HTTP servers and an ``Authorization: Bearer mqk_…`` header.

Every request is authenticated by an API key and scoped to the key's user:
the tools call the same engine functions as the web UI, always with that
user_id, so no tool can read or write another player's data.
"""
import json

from . import admin, chat, db, engine, oidc

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "eulerquest", "version": "0.2.0"}

TOOLS = [
    {
        "name": "get_daily",
        "description": "Heutige 3 Einheiten mit offenen Aufgaben, Fortschritt und Punkten.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "submit_answer",
        "description": ("Antwort auf eine Aufgabe geben. Mit lesson_id + optional seq gezielt, "
                        "ohne lesson_id wie eine Chat-Antwort (nächste offene Aufgabe)."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "lesson_id": {"type": "string", "description": "ID der Einheit (aus get_daily)"},
                "seq": {"type": "integer", "description": "Aufgabennummer innerhalb der Einheit"},
                "answer": {"type": "string", "description": "Deine Lösung, z. B. '42' oder 'x=5'"},
            },
            "required": ["answer"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_feedback",
        "description": "Feedback zu einer erledigten Einheit (easy/ok/hard) – passt das Level für morgen an.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lesson_id": {"type": "string"},
                "feedback": {"type": "string", "enum": ["easy", "ok", "hard"]},
            },
            "required": ["lesson_id", "feedback"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_stats",
        "description": "Punkte (gesamt/bestätigt/ausstehend), Streak, Level und Quote des Accounts.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_leaderboard",
        "description": "Highscore: eigener Server plus eingetragene Freundeserver.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}},
            "additionalProperties": False,
        },
    },
    {
        "name": "help",
        "description": "Chat-Befehle und Kurzbeschreibung von EulerQuest.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


ADMIN_TOOLS = [
    {
        "name": "admin_list_users",
        "description": "Admin: list all accounts with points, streak, counts and deleted flag.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "admin_delete_user",
        "description": ("Admin: delete an account. Accounts without receipts are hard-deleted; accounts "
                        "with receipts are soft-deleted (hidden, cannot log in; ledger stays verifiable). "
                        "confirm must repeat the username."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "confirm": {"type": "string"},
            },
            "required": ["username", "confirm"],
            "additionalProperties": False,
        },
    },
    {
        "name": "admin_restore_user",
        "description": "Admin: restore a soft-deleted account (login must be re-established; keys stay revoked).",
        "inputSchema": {
            "type": "object",
            "properties": {"username": {"type": "string"}},
            "required": ["username"],
            "additionalProperties": False,
        },
    },
    {
        "name": "admin_rename_user",
        "description": "Admin: rename an account (old receipts keep the old username text).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "new_username": {"type": "string"},
            },
            "required": ["username", "new_username"],
            "additionalProperties": False,
        },
    },
]


def _slim_daily(user_id):
    state = engine.daily_state(user_id)
    lessons = []
    for lesson in state["lessons"]:
        open_task = next((t for t in lesson["tasks"] if not t["answered"]), None)
        lessons.append({
            "lesson_id": lesson["id"],
            "kind": lesson["kind"],
            "label": lesson["label"],
            "level": lesson["level"],
            "status": lesson["status"],
            "done": lesson["done"],
            "total": lesson["total"],
            "next_task": None if not open_task else {"seq": open_task["seq"], "prompt": open_task["prompt"],
                                                            "why": open_task.get("why"), "topic": open_task.get("topic")},
        })
    return {
        "day": state["day"],
        "points": state["points"],
        "streak": state["streak"],
        "day_complete": state["day_complete"],
        "lessons": lessons,
    }


def _call_tool(user, name, arguments):
    arguments = arguments or {}
    if name.startswith("admin_"):
        if not admin.is_admin(user):
            raise ValueError("admin access required (add the username to MATHQUEST_ADMIN_USERS)")
        if name == "admin_list_users":
            return {"users": admin.list_users(),
                    "admin_users": sorted(set(admin.admin_usernames())
                                          | set(oidc.role_admin_usernames()))}
        if name == "admin_delete_user":
            return admin.delete_user(arguments.get("username"), arguments.get("confirm"), user)
        if name == "admin_rename_user":
            return admin.rename_user(arguments.get("username"), arguments.get("new_username"), user)
        if name == "admin_restore_user":
            return admin.restore_user(arguments.get("username"), user)
        raise ValueError(f"unknown tool: {name}")
    if name == "get_daily":
        return _slim_daily(user["id"])
    if name == "submit_answer":
        answer = str(arguments.get("answer", "")).strip()
        if not answer:
            raise ValueError("answer fehlt")
        lesson_id = arguments.get("lesson_id")
        if lesson_id:
            return engine.submit_answer(user["id"], lesson_id, answer, arguments.get("seq"))
        return {"reply": chat.handle_chat(user, answer)}
    if name == "set_feedback":
        return engine.set_feedback(user["id"], arguments.get("lesson_id"), arguments.get("feedback"))
    if name == "get_stats":
        return engine.stats(user["id"])
    if name == "get_leaderboard":
        limit = int(arguments.get("limit") or 10)
        return {"leaderboard": engine.leaderboard(user["id"])[: max(1, min(100, limit))]}
    if name == "help":
        return {"help": chat.HELP}
    raise ValueError(f"unbekanntes Tool: {name}")


def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _result(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def handle(user, request):
    """Handle one JSON-RPC message for ``user``. Returns a response dict or None."""
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or "method" not in request:
        return _error(request.get("id") if isinstance(request, dict) else None, -32600, "Invalid Request")
    method = request.get("method")
    mid = request.get("id")
    if mid is None:
        return None  # notification (e.g. notifications/initialized) – no response
    params = request.get("params") or {}
    if not isinstance(params, dict):
        return _error(mid, -32602, "params muss ein Objekt sein")

    if method == "initialize":
        version = params.get("protocolVersion") or PROTOCOL_VERSION
        return _result(mid, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": ("EulerQuest: 3 Mathe-Einheiten pro Tag, Punkte/Streak. "
                             "Starte mit get_daily, dann submit_answer."),
        })
    if method == "ping":
        return _result(mid, {})
    if method == "tools/list":
        tools = list(TOOLS) + (ADMIN_TOOLS if admin.is_admin(user) else [])
        return _result(mid, {"tools": tools})
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _error(mid, -32602, "params.name fehlt")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _error(mid, -32602, "params.arguments muss ein Objekt sein")
        try:
            payload = _call_tool(user, name, arguments)
            return _result(mid, {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "isError": False,
            })
        except Exception as exc:  # noqa: BLE001 - tool failures are reported in-band per MCP
            return _result(mid, {
                "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                "isError": True,
            })
    return _error(mid, -32601, f"Method not found: {method}")
