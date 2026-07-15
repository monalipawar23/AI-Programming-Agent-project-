"""
auth/database.py
-----------------
SQLite storage layer for the authentication system.

Security notes:
- Every query uses parameterized placeholders ("?") -- never string
  formatting -- so user input can never be interpreted as SQL (prevents
  SQL injection).
- Passwords are never stored here in plain text; this module only ever
  sees bcrypt hashes produced by auth/security.py.
- A short-lived, hashed OTP is stored per password-reset request.
- Failed login attempts and lockouts are tracked per-account in the DB
  (not just in Streamlit session_state), so a lockout survives a page
  refresh or a new browser tab -- closer to production behavior.
"""

import sqlite3
import os
from contextlib import contextmanager
from datetime import datetime, timezone

DB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DB_PATH = os.path.join(DB_DIR, "users.db")

MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_MINUTES = 15  # how long an account stays locked after 5 failed attempts


@contextmanager
def get_connection():
    """Context-managed SQLite connection with foreign keys + row factory set."""
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    """Create tables if they don't already exist. Safe to call on every app start."""
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name     TEXT NOT NULL,
                email         TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at    TEXT NOT NULL,
                failed_attempts   INTEGER NOT NULL DEFAULT 0,
                locked_until      TEXT
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS password_reset_otps (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                email       TEXT NOT NULL,
                otp_hash    TEXT NOT NULL,
                expires_at  TEXT NOT NULL,
                used        INTEGER NOT NULL DEFAULT 0,
                created_at  TEXT NOT NULL
            )
        """)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_otp_email ON password_reset_otps(email)")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------
# User CRUD
# --------------------------------------------------------------------
def email_exists(email: str) -> bool:
    with get_connection() as conn:
        row = conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone()
        return row is not None


def create_user(full_name: str, email: str, password_hash: str):
    """
    Insert a new user. Raises sqlite3.IntegrityError if the email already
    exists (the UNIQUE constraint is the final source of truth against
    race conditions, even though callers should check email_exists() first).
    """
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO users (full_name, email, password_hash, created_at) "
            "VALUES (?, ?, ?, ?)",
            (full_name.strip(), email, password_hash, _now_iso()),
        )


def get_user_by_email(email: str):
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        return dict(row) if row else None


def update_password(email: str, new_password_hash: str):
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, failed_attempts = 0, locked_until = NULL "
            "WHERE email = ?",
            (new_password_hash, email),
        )


# --------------------------------------------------------------------
# Login attempt / lockout tracking
# --------------------------------------------------------------------
def is_locked_out(email: str):
    """Returns (locked: bool, locked_until_iso_or_None)."""
    user = get_user_by_email(email)
    if not user or not user.get("locked_until"):
        return False, None

    locked_until = datetime.fromisoformat(user["locked_until"])
    if locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=timezone.utc)

    if datetime.now(timezone.utc) < locked_until:
        return True, user["locked_until"]

    # Lock has expired -- clear it out.
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE email = ?",
            (email,),
        )
    return False, None


def record_failed_login(email: str) -> int:
    """
    Increment the failed-attempt counter for a user. If it reaches
    MAX_LOGIN_ATTEMPTS, lock the account for LOCKOUT_MINUTES.
    Returns the number of remaining attempts before lockout (0 if now locked).
    """
    with get_connection() as conn:
        user = conn.execute("SELECT failed_attempts FROM users WHERE email = ?", (email,)).fetchone()
        if not user:
            return MAX_LOGIN_ATTEMPTS  # unknown email -- caller shows a generic error

        attempts = user["failed_attempts"] + 1

        if attempts >= MAX_LOGIN_ATTEMPTS:
            from datetime import timedelta
            locked_until = (datetime.now(timezone.utc) + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
            conn.execute(
                "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE email = ?",
                (attempts, locked_until, email),
            )
            return 0

        conn.execute(
            "UPDATE users SET failed_attempts = ? WHERE email = ?",
            (attempts, email),
        )
        return MAX_LOGIN_ATTEMPTS - attempts


def reset_failed_login(email: str):
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE email = ?",
            (email,),
        )


# --------------------------------------------------------------------
# Password-reset OTPs
# --------------------------------------------------------------------
def create_otp(email: str, otp_hash: str, expires_at: str):
    with get_connection() as conn:
        # Invalidate any older, still-unused OTPs for this email first.
        conn.execute(
            "UPDATE password_reset_otps SET used = 1 WHERE email = ? AND used = 0",
            (email,),
        )
        conn.execute(
            "INSERT INTO password_reset_otps (email, otp_hash, expires_at, used, created_at) "
            "VALUES (?, ?, ?, 0, ?)",
            (email, otp_hash, expires_at, _now_iso()),
        )


def get_latest_otp(email: str):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM password_reset_otps WHERE email = ? AND used = 0 "
            "ORDER BY id DESC LIMIT 1",
            (email,),
        ).fetchone()
        return dict(row) if row else None


def mark_otp_used(otp_id: int):
    with get_connection() as conn:
        conn.execute("UPDATE password_reset_otps SET used = 1 WHERE id = ?", (otp_id,))