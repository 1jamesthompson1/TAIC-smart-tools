"""Short, cache-friendly conversation titles."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

TITLE_MAX_WORDS = 8
TITLE_MAX_CHARS = 64


def conversation_title(text: str) -> str:
    """Derive a short conversation title that fits the sidebar.

    Returns:
        str: At most eight words and 64 characters, with an ellipsis when
        the source text was shortened.
    """
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return "New conversation"
    words = cleaned.split(" ")
    title = " ".join(words[:TITLE_MAX_WORDS])
    shortened = len(words) > TITLE_MAX_WORDS
    if len(title) > TITLE_MAX_CHARS:
        title = title[: TITLE_MAX_CHARS - 1].rstrip(" ,.;:-")
        shortened = True
    if shortened:
        title = title.rstrip(" ,.;:-") + "…"
    return title or "New conversation"


def normalise_generated_title(value: str) -> str:
    """Clean a model title and enforce the display limit.

    Returns:
        str: A title no longer than the sidebar budget, or an empty string.
    """
    text = " ".join(str(value or "").split())
    text = re.sub(
        r"^(?:conversation\s+)?title\s*:\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = text.strip(" \"'`*#").split("\n", 1)[0].strip().rstrip(".,;:!?")
    if not text:
        return ""
    return conversation_title(text)


def title_request(current_title: str | None) -> str:
    """Return the extra user message used to ask for a conversation title."""
    lines = [
        "[CONVERSATION TITLE REQUEST]",
        "Write a title for this conversation.",
        "Return only the title, with no explanation, quotes, or markdown.",
        "Use 3 to 6 words. Never use more than 8 words or 64 characters.",
        "Use sentence case, no emojis, and no trailing punctuation.",
        "Do not call any tools.",
    ]
    if current_title:
        lines.extend(
            (
                f"Current title: {current_title}",
                "Return the current title unchanged if it is still accurate.",
            ),
        )
    else:
        lines.append("Base the title on the user's questions above.")
    lines.append("[END CONVERSATION TITLE REQUEST]")
    return "\n".join(lines)


def retitle_every() -> int:
    """Return the configured user-message cadence for AI retitling."""
    raw = os.getenv("CONVERSATION_RETITLE_EVERY", "3").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 3


def title_due(
    *,
    title: str | None,
    title_count: int,
    user_count: int,
    first_user_changed: bool,
    retitle_every: int,
) -> bool:
    """Return whether this run should generate a new title.

    Returns:
        bool: True when a first title or a periodic retitle is due.
    """
    if user_count <= 0:
        return False
    if not title or title_count == 0 or first_user_changed:
        return True
    return (
        retitle_every > 0
        and user_count > title_count
        and user_count % retitle_every == 0
    )


@dataclass
class TitleRegistry:
    """Carry a title from the agent wrapper to the snapshot save."""

    _pending: dict[tuple[str, str], tuple[int, str]] = field(default_factory=dict)

    def set(self, scope: str, thread_id: str, title: str, user_count: int) -> None:
        """Remember a generated title for the next snapshot save."""
        self._pending[scope, thread_id] = (user_count, title)

    def pop(self, scope: str, thread_id: str, user_count: int) -> str | None:
        """Take a generated title only when it matches the saved user count.

        Returns:
            str | None: Pending title, or None when it does not match.
        """
        entry = self._pending.get((scope, thread_id))
        if entry is None or entry[0] != user_count:
            return None
        self._pending.pop((scope, thread_id), None)
        return entry[1]
