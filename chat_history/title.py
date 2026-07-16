"""
chat_history/title.py
----------------------
Generates a short (5-7 word) chat title from the user's first prompt.

Kept as a pure, dependency-free function (no LLM call) so a new chat gets
an instant title with no extra latency or failure mode -- ChatGPT-style
title generation via the model is a nice-to-have, not required here.
"""

import re

MAX_TITLE_WORDS = 7
MAX_TITLE_CHARS = 60


def generate_title(prompt: str) -> str:
    """
    Turn a user's first message into a short title:
    - collapse whitespace
    - drop a few filler lead-in words ("please", "can you", etc.)
    - take the first MAX_TITLE_WORDS words
    - cap total length and add an ellipsis if truncated
    """
    text = (prompt or "").strip()
    if not text:
        return "New Chat"

    # Collapse newlines/extra whitespace so multi-line prompts still
    # produce a clean single-line title.
    text = re.sub(r"\s+", " ", text)

    # Strip a few common conversational lead-ins so the title gets to the point.
    lead_ins = [
        r"^please\s+", r"^can you\s+", r"^could you\s+", r"^i want (to|you to)\s+",
        r"^i need (to|you to)\s+", r"^help me\s+", r"^hey,?\s+", r"^hi,?\s+",
    ]
    for pattern in lead_ins:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE)

    words = text.split(" ")
    truncated = len(words) > MAX_TITLE_WORDS
    title = " ".join(words[:MAX_TITLE_WORDS]).strip(" .,:;!?")

    if len(title) > MAX_TITLE_CHARS:
        title = title[:MAX_TITLE_CHARS].rstrip()
        truncated = True

    if not title:
        return "New Chat"

    return title + "…" if truncated else title