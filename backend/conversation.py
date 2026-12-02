"""Conversation history data model and persistence adapters.

The history is a plain sequence of chat entries. It deliberately has no Gradio
or Agent Framework imports:

- ``to_gradio`` adapts it to Gradio's Chatbot values.
- ``to_model_items`` adapts it to the flattened Responses-style item list.
- ``to_storage`` / ``from_storage`` use the canonical entry shape in Blob
  JSON and still read legacy ``display``/``ai`` blobs.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

EntryKind = Literal["message", "reasoning", "tool", "activity"]
ENTRY_KINDS: frozenset[str] = frozenset({"message", "reasoning", "tool", "activity"})
TOOL_RESULT_MARKER = "\n|\nv\n"


@dataclass
class ChatEntry:
    """One displayed conversation entry."""

    role: str
    content: str
    metadata: dict[str, Any] | None = None
    model_items: list[dict[str, Any]] = field(default_factory=list)
    display_suffix: str | None = None
    kind: EntryKind = "message"

    def to_gradio(self) -> dict[str, Any]:
        """Convert the entry to a Gradio ChatMessage-compatible dict.

        Returns:
            dict[str, Any]: Gradio message dict.
        """
        content = self.content
        if self.display_suffix:
            content = (
                f"{content}\n\n{self.display_suffix}"
                if content
                else self.display_suffix
            )
        message: dict[str, Any] = {
            "role": self.role,
            "content": content,
        }
        if self.metadata is not None:
            message["metadata"] = self.metadata
        return message

    def to_storage(self) -> dict[str, Any]:
        """Serialise the canonical entry format.

        The same fields are used in memory and in Blob JSON. Legacy
        ``display``/``ai`` blobs are still accepted by :meth:`from_storage`.

        Returns:
            dict[str, Any]: JSON-serialisable entry.
        """
        return {
            "role": self.role,
            "content": self.content,
            "metadata": self.metadata,
            "model_items": list(self.model_items),
            "display_suffix": self.display_suffix,
            "kind": self.kind,
        }

    @classmethod
    def from_storage(cls, data: dict[str, Any]) -> ChatEntry:  # noqa: C901
        """Build an entry from current or legacy ``display``/``ai`` data.

        Pre-0.3 flat entries (role/content only) are no longer supported. A
        canonical entry must include ``model_items`` so a missing key cannot be
        mistaken for the old format.

        Args:
            data: One persisted message.

        Returns:
            ChatEntry: Parsed entry.

        Raises:
            TypeError: If the message is not a dict.
            ValueError: If required fields are missing or malformed.
        """
        if not isinstance(data, dict):
            msg = f"Conversation message must be a dict, got {type(data).__name__}"
            raise TypeError(msg)

        if "display" not in data:
            if "model_items" not in data:
                msg = (
                    "Unsupported pre-0.3 conversation entry: expected "
                    "'model_items' or legacy 'display'/'ai' fields"
                )
                raise ValueError(msg)
            role = data.get("role")
            content = data.get("content")
            if role is None or content is None:
                msg = "Conversation message must have role and content"
                raise ValueError(msg)
            model_items = data.get("model_items")
            if not isinstance(model_items, list):
                msg = "Conversation message 'model_items' must be a list"
                raise TypeError(msg)
            metadata = _normalise_metadata(data.get("metadata"))
            cleaned_items = [item for item in model_items if isinstance(item, dict)]
            return cls(
                role=str(role),
                content=str(content),
                metadata=metadata,
                model_items=cleaned_items,
                display_suffix=_optional_string(data.get("display_suffix")),
                kind=_entry_kind(
                    data.get("kind"),
                    metadata=metadata,
                    content=str(content),
                    model_items=cleaned_items,
                ),
            )

        display = data.get("display")
        if not isinstance(display, dict):
            msg = "Conversation message 'display' must be a dict"
            raise TypeError(msg)
        role = display.get("role")
        content = display.get("content")
        if role is None or content is None:
            msg = "Conversation message 'display' must have role and content"
            raise ValueError(msg)

        model_items: list[dict[str, Any]] = []
        ai = data.get("ai")
        if isinstance(ai, list):
            model_items = [item for item in ai if isinstance(item, dict)]
        elif isinstance(ai, dict):
            if ai.get("type") in {"function_call", "function_call_output"}:
                model_items = [ai]
        elif ai is not None:
            msg = "Conversation message 'ai' must be a dict or list"
            raise TypeError(msg)

        metadata = _normalise_metadata(display.get("metadata"))
        return cls(
            role=str(role),
            content=str(content),
            metadata=metadata,
            model_items=model_items,
            display_suffix=_optional_string(display.get("display_suffix")),
            kind=_entry_kind(
                display.get("kind") or data.get("kind"),
                metadata=metadata,
                content=str(content),
                model_items=model_items,
            ),
        )


def _normalise_metadata(metadata: Any) -> dict[str, Any] | None:
    """Normalise legacy string metadata to a Gradio metadata dict.

    Args:
        metadata: Stored metadata.

    Returns:
        dict[str, Any] | None: Metadata dict or None.
    """
    if metadata is None:
        return None
    if isinstance(metadata, dict):
        return metadata
    return {"title": str(metadata)}


def _optional_string(value: Any) -> str | None:
    """Return a string value or None.

    Args:
        value: Stored value.

    Returns:
        str | None: String value, or None for empty/non-string input.
    """
    return str(value) if value is not None else None


def _entry_kind(
    value: Any,
    *,
    metadata: dict[str, Any] | None,
    content: str,
    model_items: list[dict[str, Any]],
) -> EntryKind:
    """Return the canonical entry kind, inferring it for legacy data.

    Args:
        value: Stored kind, if present.
        metadata: Normalised display metadata.
        content: Display content.
        model_items: Flattened model items.

    Returns:
        EntryKind: Canonical entry kind.
    """
    if isinstance(value, str) and value in ENTRY_KINDS:
        return value  # type: ignore[return-value]

    metadata = metadata or {}
    title = str(metadata.get("title", ""))
    if metadata.get("display_only") and not content:
        return "activity"
    if title.startswith("🧠") or content.startswith("🧠"):
        return "reasoning"
    if (
        title.startswith(("🔧", "📖"))
        or content.startswith(("🔧", "📖"))
        or any(item.get("type") == "function_call" for item in model_items)
    ):
        return "tool"
    return "message"


def _is_reasoning_replacement(existing: str, incoming: str) -> bool:
    """Return whether new reasoning text is a replacement for existing text.

    Args:
        existing: Text already accumulated for the reasoning item.
        incoming: Replacement text from the provider.

    Returns:
        bool: True when the incoming text extends or rewrites the same item.
    """
    current = existing.strip()
    replacement = incoming.strip()
    if not current or not replacement:
        return True
    return replacement.startswith(current) or current.startswith(replacement)


class ConversationHistory:
    """Ordered conversation entries with display, model, and storage adapters."""

    def __init__(
        self,
        entries: list[ChatEntry] | list[dict[str, Any]] | None = None,
    ):
        """Build a history from entries or persisted messages.

        Args:
            entries: ChatEntry objects, persisted dicts, or None.

        Raises:
            TypeError: If an entry is not a ChatEntry or dict.
        """
        self.entries: list[ChatEntry] = []
        self._reasoning_entry: ChatEntry | None = None
        self._reasoning_items: dict[str, str] = {}
        self._reasoning_order: list[str] = []
        self._reasoning_seq = 0
        self._activity_id: str | None = None
        self._activity_parent: ChatEntry | None = None
        self._activity_seq = 0
        for entry in entries or []:
            if isinstance(entry, ChatEntry):
                self.entries.append(entry)
            elif isinstance(entry, dict):
                self.entries.append(ChatEntry.from_storage(entry))
            else:
                msg = (
                    "ConversationHistory entries must be ChatEntry or dict, "
                    f"got {type(entry).__name__}"
                )
                raise TypeError(msg)

    def __len__(self) -> int:
        """Return the number of entries."""
        return len(self.entries)

    def __bool__(self) -> bool:
        """Return whether the history has entries."""
        return bool(self.entries)

    def __iter__(self):
        """Iterate over entries.

        Returns:
            Iterator[ChatEntry]: Entry iterator.
        """
        return iter(self.entries)

    def __getitem__(self, index):
        """Return an entry by index or slice."""
        return self.entries[index]

    @property
    def user_message_count(self) -> int:
        """Number of user messages in the history.

        Returns:
            int: Count of user-role entries.
        """
        return sum(1 for entry in self.entries if entry.role == "user")

    def add_message(
        self,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Append a plain text message.

        Args:
            role: Message role.
            content: Message text.
            metadata: Optional display metadata.
        """
        self.entries.append(
            ChatEntry(
                role=role,
                content=content,
                metadata=metadata,
                kind="message",
            ),
        )

    def set_completion_time(self, seconds: float) -> None:
        """Add the turn duration to the final assistant message.

        Args:
            seconds: Elapsed turn time in seconds.
        """
        elapsed = max(0.0, seconds)
        for entry in reversed(self.entries):
            if (
                entry.role == "assistant"
                and entry.kind == "message"
                and entry.metadata is None
            ):
                entry.display_suffix = f"⏱️ Completed in {elapsed:.1f}s"
                return

    def begin_turn(self) -> None:
        """Reset per-turn display state before streaming a response."""
        self._reasoning_entry = None
        self._reasoning_items = {}
        self._reasoning_order = []
        self._reasoning_seq = 0
        self._activity_id = None
        self._activity_parent = None
        self._activity_seq = 0

    def add_reasoning(
        self,
        text: str,
        *,
        item_id: str | None = None,
        replace: bool = False,
    ) -> None:
        """Add one reasoning item to the current consecutive reasoning card.

        Consecutive reasoning items share a card. A tool call or final answer
        closes that card, so later reasoning starts a new one.

        Args:
            text: Reasoning text chunk.
            item_id: Provider reasoning item ID.
            replace: Replace the item's text instead of appending.
        """
        key = item_id or "__default__"
        if self._reasoning_entry is None:
            activity_id = self._ensure_activity()
            self._reasoning_entry = ChatEntry(
                role="assistant",
                content="",
                metadata={
                    "title": "🧠 Reasoning",
                    "status": "pending",
                    "id": f"{activity_id}-reasoning-{uuid.uuid4().hex[:8]}",
                    "parent_id": activity_id,
                    "display_only": True,
                },
                kind="reasoning",
            )
            self._reasoning_items = {}
            self._reasoning_order = []
            self.entries.append(self._reasoning_entry)

        if replace:
            existing = self._reasoning_items.get(key)
            if existing and not _is_reasoning_replacement(existing, text):
                # Some providers omit item IDs for separate reasoning summaries.
                # If a replace payload is unrelated to the current text, treat it
                # as a new consecutive item instead of overwriting the old one.
                self._reasoning_seq += 1
                key = f"{key}#{self._reasoning_seq}"
            if key not in self._reasoning_items:
                self._reasoning_order.append(key)
            self._reasoning_items[key] = text
        else:
            if key not in self._reasoning_items:
                self._reasoning_order.append(key)
            self._reasoning_items[key] = self._reasoning_items.get(key, "") + text

        self._reasoning_entry.content = "\n\n".join(
            self._reasoning_items[key]
            for key in self._reasoning_order
            if self._reasoning_items[key].strip()
        )

    def add_assistant_text(self, text: str, *, replace: bool = False) -> None:
        """Append or replace the current assistant answer.

        Args:
            text: Answer text.
            replace: Replace the answer instead of appending.
        """
        self._finish_activity()
        if (
            not self.entries
            or self.entries[-1].role != "assistant"
            or self.entries[-1].kind != "message"
            or self.entries[-1].metadata is not None
        ):
            self.add_message("assistant", "")

        entry = self.entries[-1]
        if replace:
            entry.content = text
        else:
            entry.content += text

    def start_tool_call(
        self,
        call_id: str | None,
        name: str,
        arguments: str,
    ) -> None:
        """Create or update a tool-call card.

        Args:
            call_id: Provider tool call ID.
            name: Tool name.
            arguments: Streamed JSON arguments.
        """
        self._close_reasoning()
        activity_id = self._ensure_activity()
        existing = self._find_tool_entry(call_id)
        if existing is not None:
            first = existing.model_items[0]
            first["arguments"] = arguments
            existing.content = f"🔧 {first.get('name', 'tool')}({arguments})"
            return

        self._activity_seq += 1
        self.entries.append(
            ChatEntry(
                role="assistant",
                content=f"🔧 {name}({arguments})",
                metadata={
                    "title": f"🔧 {name}",
                    "status": "pending",
                    "id": f"{activity_id}-tool-{call_id or self._activity_seq}",
                    "parent_id": activity_id,
                },
                model_items=[
                    {
                        "type": "function_call",
                        "name": name,
                        "arguments": arguments,
                        "call_id": call_id,
                    },
                ],
                kind="tool",
            ),
        )

    def finish_tool_call(
        self,
        call_id: str | None,
        result: str | None,
    ) -> None:
        """Attach a tool result to its card and mark it complete.

        Args:
            call_id: Provider tool call ID.
            result: Tool output.
        """
        entry = self._find_tool_entry(call_id)
        if entry is None:
            return

        first = entry.model_items[0]
        name = first.get("name", "tool")
        arguments = first.get("arguments", "")
        entry.content = (
            f"🔧 {name}({arguments}){TOOL_RESULT_MARKER} {result or '(no output)'}"
        )
        if entry.metadata is not None:
            entry.metadata["status"] = "done"
            entry.metadata["title"] = f"🔧 {name} ✓"
        if not any(
            item.get("type") == "function_call_output" for item in entry.model_items
        ):
            entry.model_items.append({
                "type": "function_call_output",
                "output": result,
                "call_id": call_id or first.get("call_id"),
            })

    def finish_turn(self) -> None:
        """Collapse the activity card and finish all child cards."""
        self._finish_activity()
        self._reasoning_items = {}
        self._reasoning_order = []

    def _find_tool_entry(self, call_id: str | None) -> ChatEntry | None:
        """Find the tool card for a call ID.

        Returns:
            ChatEntry | None: Matching tool card, or None.
        """
        if not call_id:
            return None
        for entry in reversed(self.entries):
            if not entry.model_items:
                continue
            first = entry.model_items[0]
            if first.get("type") == "function_call" and first.get("call_id") == call_id:
                return entry
        return None

    def _ensure_activity(self) -> str:
        """Create the turn's activity card on first use.

        Returns:
            str: Metadata ID used as the parent for reasoning and tool cards.
        """
        if self._activity_id is None:
            self._activity_id = f"activity-{uuid.uuid4().hex}"
            self._activity_parent = ChatEntry(
                role="assistant",
                content="",
                metadata={
                    "title": "🛠️ Working",
                    "status": "pending",
                    "id": self._activity_id,
                    "log": "Reasoning and tool calls",
                    "display_only": True,
                },
                kind="activity",
            )
            self.entries.append(self._activity_parent)
        return self._activity_id

    def _close_reasoning(self) -> None:
        """Finish the current consecutive reasoning card."""
        if self._reasoning_entry is not None and self._reasoning_entry.metadata:
            self._reasoning_entry.metadata["status"] = "done"
        self._reasoning_entry = None
        self._reasoning_items = {}
        self._reasoning_order = []

    def _finish_activity(self) -> None:
        """Collapse the activity card and finish all child cards."""
        self._close_reasoning()
        if self._activity_parent is not None and self._activity_parent.metadata:
            self._activity_parent.metadata["status"] = "done"

        if self._activity_id is None:
            return
        for entry in self.entries:
            metadata = entry.metadata
            if (
                metadata is not None
                and metadata.get("parent_id") == self._activity_id
                and metadata.get("status") == "pending"
            ):
                metadata["status"] = "done"

    def undo(self, index: int) -> str:
        """Remove all entries after a user message.

        Args:
            index: Index of the user message to revert to.

        Returns:
            str: Content of that user message.

        Raises:
            ValueError: If the index is invalid or not a user message.
        """
        if index < 0 or index >= len(self.entries):
            msg = f"Index out of range for undo: {index}"
            raise ValueError(msg)
        entry = self.entries[index]
        if entry.role != "user":
            msg = "Can only undo to user messages"
            raise ValueError(msg)
        del self.entries[index:]
        return entry.content

    def edit(self, index: int, new_content: str) -> None:
        """Edit a user message and discard later entries.

        Args:
            index: Index of the user message.
            new_content: Replacement text.

        Raises:
            ValueError: If the index is invalid or not a user message.
        """
        if index < 0 or index >= len(self.entries):
            msg = f"Index out of range for edit: {index}"
            raise ValueError(msg)
        entry = self.entries[index]
        if entry.role != "user":
            msg = "Can only edit user messages"
            raise ValueError(msg)
        entry.content = new_content
        del self.entries[index + 1 :]

    def to_gradio(self) -> list[dict[str, Any]]:
        """Convert to Gradio Chatbot messages.

        Returns:
            list[dict[str, Any]]: Gradio message dicts.
        """
        return [entry.to_gradio() for entry in self.entries]

    def to_model_items(self) -> list[dict[str, Any]]:
        """Flatten to Responses-style model input items.

        Returns:
            list[dict[str, Any]]: Flattened model items.
        """
        items: list[dict[str, Any]] = []
        for entry in self.entries:
            metadata = entry.metadata or {}
            if entry.kind in {"activity", "reasoning"}:
                continue
            if str(metadata.get("title", "")).startswith("🧠"):
                # Legacy reasoning cards did not store a kind.
                continue
            if entry.model_items:
                items.extend(entry.model_items)
            else:
                items.append({"role": entry.role, "content": entry.content})
        return items

    def to_storage(self) -> list[dict[str, Any]]:
        """Convert to the persisted Blob JSON shape.

        Returns:
            list[dict[str, Any]]: Persisted messages.
        """
        return [entry.to_storage() for entry in self.entries]

    @classmethod
    def from_storage(cls, data: list[dict[str, Any]]) -> ConversationHistory:
        """Build a history from persisted Blob JSON.

        Args:
            data: Persisted messages.

        Returns:
            ConversationHistory: Parsed history.
        """
        return cls(data)
