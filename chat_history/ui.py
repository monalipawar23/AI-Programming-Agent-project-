"""
chat_history/ui.py
-------------------
Renders the ChatGPT-style "Chat History" sidebar panel and the small
set of session_state helpers app.py's AI Chat page needs to load,
switch, and persist conversations.

Public functions used by app.py:
    render_chat_history_sidebar(user_id)  -- draws the sidebar panel
    load_active_chat_messages()            -- returns the message list to render
    handle_new_message(user_id, prompt, response)
                                            -- persists a user+assistant turn
"""

from datetime import datetime, timezone

import streamlit as st

from chat_history import database as db

SIDEBAR_HEADER = "🗂️ Chat History"


# ======================================================================
# Formatting helpers
# ======================================================================
def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _format_timestamp(ts: str) -> str:
    """'Jul 16, 2026 · 10:32 AM' -- shown under each chat's title."""
    dt = _parse_iso(ts).astimezone()  # convert to local time for display
    return dt.strftime("%b %d, %Y \u00b7 %I:%M %p").replace(" 0", " ")


def _date_group_label(ts: str) -> str:
    """Groups chats the way ChatGPT does: Today / Yesterday / Previous 7 Days / Older."""
    dt = _parse_iso(ts).astimezone()
    today = datetime.now().astimezone().date()
    delta_days = (today - dt.date()).days

    if delta_days == 0:
        return "Today"
    if delta_days == 1:
        return "Yesterday"
    if delta_days <= 7:
        return "Previous 7 Days"
    return "Older"


_GROUP_ORDER = ["Today", "Yesterday", "Previous 7 Days", "Older"]


# ======================================================================
# Session-state helpers
# ======================================================================
def _init_state():
    defaults = {
        "active_chat_id": None,     # None => a fresh, not-yet-saved "New Chat"
        "messages": [],              # currently displayed conversation
        "renaming_chat_id": None,    # chat_id currently showing a rename box
        "confirm_delete_id": None,   # chat_id currently showing a delete confirmation
        "confirm_clear_all": False,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def start_new_chat():
    """Requirement 12: doesn't delete anything -- just clears the active view."""
    st.session_state.active_chat_id = None
    st.session_state.messages = []
    st.session_state.renaming_chat_id = None
    st.session_state.confirm_delete_id = None


def select_chat(chat_id: int):
    chat = db.load_chat(chat_id)
    if chat is None:
        return
    st.session_state.active_chat_id = chat_id
    st.session_state.messages = [
        {"role": m["role"], "content": m["content"]} for m in chat["messages"]
    ]
    st.session_state.renaming_chat_id = None
    st.session_state.confirm_delete_id = None


def load_active_chat_messages() -> list:
    """What app.py should loop over to render the conversation."""
    _init_state()
    return st.session_state.messages


def handle_new_message(user_id: str, prompt: str, response: str):
    """
    Persist one user+assistant turn to the currently active chat,
    creating that chat (with an auto-generated title) if this is the
    first message of a brand-new conversation.
    """
    _init_state()

    chat_id = db.get_or_create_active_chat(user_id, st.session_state.active_chat_id, prompt)
    st.session_state.active_chat_id = chat_id

    db.save_message(chat_id, "user", prompt)
    db.save_message(chat_id, "assistant", response)

    st.session_state.messages.append({"role": "user", "content": prompt})
    st.session_state.messages.append({"role": "assistant", "content": response})


# ======================================================================
# Sidebar rendering
# ======================================================================
def render_chat_history_sidebar(user_id: str):
    """
    Draws the full Chat History panel: New Chat button, grouped list of
    past chats (rename / delete inline), and a Clear All button.
    Call this from inside a `with st.sidebar:` block.
    """
    _init_state()

    st.markdown("---")
    st.markdown(f"**{SIDEBAR_HEADER}**")

    if st.button("➕ New Chat", use_container_width=True, type="primary", key="new_chat_btn"):
        start_new_chat()
        st.rerun()

    chats = db.load_all_chats(user_id)

    if not chats:
        st.caption("No conversations yet. Start typing below to create one.")
        return

    # Group chats the way ChatGPT does, preserving latest-first order within each group.
    grouped = {label: [] for label in _GROUP_ORDER}
    for chat in chats:
        grouped[_date_group_label(chat["updated_at"])].append(chat)

    for group_label in _GROUP_ORDER:
        group_chats = grouped[group_label]
        if not group_chats:
            continue

        st.caption(group_label)

        for chat in group_chats:
            _render_chat_row(chat)

    st.markdown("---")
    _render_clear_all_control(user_id)


def _render_chat_row(chat: dict):
    chat_id = chat["id"]
    is_active = st.session_state.active_chat_id == chat_id

    # --- Rename mode for this row ---
    if st.session_state.renaming_chat_id == chat_id:
        new_title = st.text_input(
            "Rename chat",
            value=chat["title"],
            key=f"rename_input_{chat_id}",
            label_visibility="collapsed",
        )
        col_save, col_cancel = st.columns(2)
        with col_save:
            if st.button("Save", key=f"rename_save_{chat_id}", use_container_width=True):
                db.rename_chat(chat_id, new_title)
                st.session_state.renaming_chat_id = None
                st.rerun()
        with col_cancel:
            if st.button("Cancel", key=f"rename_cancel_{chat_id}", use_container_width=True):
                st.session_state.renaming_chat_id = None
                st.rerun()
        return

    # --- Delete confirmation for this row ---
    if st.session_state.confirm_delete_id == chat_id:
        st.warning(f"Delete “{chat['title']}”? This can't be undone.")
        col_yes, col_no = st.columns(2)
        with col_yes:
            if st.button("Delete", key=f"delete_yes_{chat_id}", use_container_width=True):
                db.delete_chat(chat_id)
                if is_active:
                    start_new_chat()
                st.session_state.confirm_delete_id = None
                st.rerun()
        with col_no:
            if st.button("Cancel", key=f"delete_no_{chat_id}", use_container_width=True):
                st.session_state.confirm_delete_id = None
                st.rerun()
        return

    # --- Normal row: title button + rename/delete icon buttons ---
    col_title, col_rename, col_delete = st.columns([6, 1, 1])

    with col_title:
        button_label = f"**{chat['title']}**" if is_active else chat["title"]
        if st.button(
            button_label,
            key=f"select_chat_{chat_id}",
            use_container_width=True,
            help=_format_timestamp(chat["updated_at"]),
        ):
            select_chat(chat_id)
            st.rerun()

    with col_rename:
        if st.button("✏️", key=f"rename_btn_{chat_id}", help="Rename"):
            st.session_state.renaming_chat_id = chat_id
            st.rerun()

    with col_delete:
        if st.button("🗑️", key=f"delete_btn_{chat_id}", help="Delete"):
            st.session_state.confirm_delete_id = chat_id
            st.rerun()

    st.caption(_format_timestamp(chat["updated_at"]))


def _render_clear_all_control(user_id: str):
    if st.session_state.confirm_clear_all:
        st.warning("Clear ALL chat history? This can't be undone.")
        col_yes, col_no = st.columns(2)
        with col_yes:
            if st.button("Clear All", key="clear_all_yes", use_container_width=True):
                db.clear_history(user_id)
                start_new_chat()
                st.session_state.confirm_clear_all = False
                st.rerun()
        with col_no:
            if st.button("Cancel", key="clear_all_no", use_container_width=True):
                st.session_state.confirm_clear_all = False
                st.rerun()
    else:
        if st.button("🗑️ Clear All History", key="clear_all_btn", use_container_width=True):
            st.session_state.confirm_clear_all = True
            st.rerun()