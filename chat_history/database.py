"""
chat_history/database.py
-------------------------
SQLite storage layer for the Chat History feature.

Schema
------
chats:
    id          INTEGER PRIMARY KEY  -- the "Chat ID"
    user_id     TEXT                 -- signed-in user's email, or "guest" if no login
    title       TEXT                 -- auto-generated from the first prompt (5-7 words)
    created_at  TEXT (ISO-8601 UTC)
    updated_at  TEXT (ISO-8601 UTC)  -- bumped on every new message, used to sort "latest first"

messages:
    id          INTEGER PRIMARY KEY
    chat_id     INTEGER              -- FK -> chats.id
    role        TEXT                 -- "user" or "assistant"
    content     TEXT
    timestamp   TEXT (ISO-8601 UTC)

Security notes:
- Every query uses parameterized "?" placeholders -- never string formatting --
  so nothing in a chat title or message content can be interpreted as SQL.
- This module is intentionally independent of the auth/ package: it only
  needs a `user_id` string (we pass the signed-in user's email in from
  app.py). That keeps chat history reusable even in projects with a
  different or no login system -- just pass a fixed user_id like "guest".
"""

import sqlite3
import os
from contextlib import contextmanager
from datetime import datetime, timezone

DB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DB_PATH = os.path.join(DB_DIR, "chat_history.db")

DEFAULT_USER_ID = "guest"  # used when the app has no login system / user isn't signed in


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
            CREATE TABLE IF NOT EXISTS chats (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     TEXT NOT NULL,
                title       TEXT NOT NULL,
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id     INTEGER NOT NULL,
                role        TEXT NOT NULL,
                content     TEXT NOT NULL,
                timestamp   TEXT NOT NULL,
                FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
            )
        """)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_chats_user ON chats(user_id, updated_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id)")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------
# create_chat / save_message
# --------------------------------------------------------------------
def create_chat(user_id: str, title: str) -> int:
    """Create a new, empty chat and return its new chat_id."""
    now = _now_iso()
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT INTO chats (user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (user_id, title.strip() or "New Chat", now, now),
        )
        return cursor.lastrowid


def save_message(chat_id: int, role: str, content: str):
    """
    Append a message to a chat and bump the chat's updated_at timestamp
    (so it sorts to the top of the "latest first" history list).
    """
    now = _now_iso()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO messages (chat_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
            (chat_id, role, content, now),
        )
        conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now, chat_id))


# --------------------------------------------------------------------
# load_chat / load_all_chats
# --------------------------------------------------------------------
def load_chat(chat_id: int):
    """
    Return the full chat: metadata + ordered list of messages, or None if
    no chat with this id exists.
    Shape: {"id", "user_id", "title", "created_at", "updated_at",
            "messages": [{"role", "content", "timestamp"}, ...]}
    """
    with get_connection() as conn:
        chat_row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if not chat_row:
            return None

        message_rows = conn.execute(
            "SELECT role, content, timestamp FROM messages WHERE chat_id = ? ORDER BY id ASC",
            (chat_id,),
        ).fetchall()

        chat = dict(chat_row)
        chat["messages"] = [dict(m) for m in message_rows]
        return chat


def load_all_chats(user_id: str) -> list:
    """
    Return this user's chats as a list of metadata dicts (no messages),
    ordered with the most recently updated chat first.
    """
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, user_id, title, created_at, updated_at FROM chats "
            "WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


# --------------------------------------------------------------------
# rename_chat / delete_chat / clear_history
# --------------------------------------------------------------------
def rename_chat(chat_id: int, new_title: str):
    new_title = (new_title or "").strip()
    if not new_title:
        return
    with get_connection() as conn:
        conn.execute("UPDATE chats SET title = ? WHERE id = ?", (new_title, chat_id))


def delete_chat(chat_id: int):
    """Delete a single chat and all of its messages."""
    with get_connection() as conn:
        conn.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
        conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))


def clear_history(user_id: str):
    """Delete every chat (and message) belonging to this user."""
    with get_connection() as conn:
        chat_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM chats WHERE user_id = ?", (user_id,)
        ).fetchall()]

        if not chat_ids:
            return

        placeholders = ",".join("?" for _ in chat_ids)
        conn.execute(f"DELETE FROM messages WHERE chat_id IN ({placeholders})", chat_ids)
        conn.execute("DELETE FROM chats WHERE user_id = ?", (user_id,))


# --------------------------------------------------------------------
# Convenience helper used by the UI layer
# --------------------------------------------------------------------
def get_or_create_active_chat(user_id: str, active_chat_id, first_prompt: str) -> int:
    """
    If active_chat_id is already set (an existing chat), just return it.
    Otherwise create a brand-new chat titled from `first_prompt` and
    return its new id. Keeps app.py's chat-sending code simple.
    """
    if active_chat_id:
        return active_chat_id

    from chat_history.title import generate_title  # local import avoids a circular import
    title = generate_title(first_prompt)
    return create_chat(user_id, title)