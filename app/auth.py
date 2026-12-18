"""Session cookie authentication and per-client authorization helpers."""

import sqlite3
from fastapi import HTTPException, Request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import APP_SECRET_KEY
from app.db import verify_password

SESSION_COOKIE = "gst_inbox_session"
SESSION_MAX_AGE = 60 * 60 * 12  # 12 hours


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(APP_SECRET_KEY, salt="gst-inbox-auth")


def create_session_token(user_id: int) -> str:
    return _serializer().dumps({"uid": user_id})


def decode_session_token(token: str) -> int | None:
    try:
        data = _serializer().loads(token, max_age=SESSION_MAX_AGE)
        return int(data["uid"])
    except (BadSignature, SignatureExpired, KeyError, ValueError):
        return None


def authenticate_user(conn: sqlite3.Connection, username: str, password: str) -> sqlite3.Row | None:
    """Verify username and password, returning the user row or None."""
    user = conn.execute(
        "SELECT id, username, password_hash, full_name, role FROM users WHERE username = ?",
        (username.strip(),),
    ).fetchone()
    if not user or not verify_password(password, user["password_hash"]):
        return None
    return user


def get_current_user(request: Request, conn: sqlite3.Connection) -> sqlite3.Row | None:
    """Return the logged-in user row from the signed session cookie, or None."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    uid = decode_session_token(token)
    if uid is None:
        return None
    return conn.execute(
        "SELECT id, username, full_name, role FROM users WHERE id = ?",
        (uid,),
    ).fetchone()


def get_allowed_clients(conn: sqlite3.Connection, user: sqlite3.Row) -> list[sqlite3.Row]:
    """Return all clients visible to the given user."""
    if user["role"] == "admin":
        return conn.execute("SELECT id, name, gstin, state_code FROM clients ORDER BY id").fetchall()
    return conn.execute(
        """
        SELECT c.id, c.name, c.gstin, c.state_code
        FROM clients c
        JOIN user_clients uc ON uc.client_id = c.id
        WHERE uc.user_id = ?
        ORDER BY c.id
        """,
        (user["id"],),
    ).fetchall()


def ensure_client_access(conn: sqlite3.Connection, user: sqlite3.Row, client_id: int) -> None:
    """Raise 403 Forbidden if a staff user is not assigned to client_id."""
    if user["role"] == "admin":
        return
    row = conn.execute(
        "SELECT 1 FROM user_clients WHERE user_id = ? AND client_id = ?",
        (user["id"], client_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=403, detail="You do not have access to this client's data.")
