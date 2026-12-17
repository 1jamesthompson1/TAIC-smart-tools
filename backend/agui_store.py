"""Azure-backed AG-UI thread snapshot store.

Persists AG-UI thread snapshots for conversation continuity and mirrors each
thread as a normal TAIC conversation (display transcript + metadata) so the
admin console and conversation sidebar keep working.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextvars import ContextVar
from typing import Any

from agent_framework.ag_ui import AGUIThreadSnapshot

from backend.conversation import ConversationHistory
from backend.conversation_titles import TitleRegistry, conversation_title
from backend.version import logs_disabled

logger = logging.getLogger(__name__)
_THREAD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_CURRENT_SCOPE: ContextVar[str | None] = ContextVar("taic_agui_scope", default=None)


def current_agui_scope() -> str | None:
    """Return the authorized scope set by the current snapshot load."""
    return _CURRENT_SCOPE.get()


def _validate_thread_id(thread_id: str) -> None:
    """Reject thread IDs that cannot be used as conversation/blob keys.

    Raises:
        ValueError: If the thread ID is invalid.
    """
    if not _THREAD_ID_RE.fullmatch(thread_id or ""):
        msg = "Invalid AG-UI thread id"
        raise ValueError(msg)


def _field(message: Any, name: str, default: Any = None) -> Any:
    """Read a field from a dict or Pydantic model.

    Returns:
        Any: Field value, or the default.
    """
    if isinstance(message, dict):
        return message.get(name, default)
    return getattr(message, name, default)


def _content_text(content: Any) -> str:
    """Flatten AG-UI message content into text.

    Returns:
        str: Plain text content.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict):
                text = part.get("text") or part.get("content")
                if text:
                    parts.append(str(text))
            elif part is not None:
                parts.append(str(part))
        return "\n".join(parts)
    if content is None:
        return ""
    return str(content)


def agui_messages_to_history(messages: list[Any]) -> ConversationHistory:
    """Convert AG-UI message snapshots into the TAIC display history.

    Returns:
        ConversationHistory: Display history.
    """
    history = ConversationHistory([])
    for message in messages:
        role = str(_field(message, "role", "") or "")
        if role == "user":
            text = _content_text(_field(message, "content"))
            if text:
                history.add_message("user", text)
            continue
        if role == "assistant":
            tool_calls = (
                _field(message, "toolCalls") or _field(message, "tool_calls") or []
            )
            if isinstance(tool_calls, list):
                for tool_call in tool_calls:
                    function = _field(tool_call, "function", {}) or {}
                    call_id = (
                        _field(tool_call, "id")
                        or _field(tool_call, "callId")
                        or _field(tool_call, "toolCallId")
                    )
                    name = (
                        _field(function, "name") or _field(tool_call, "name") or "tool"
                    )
                    arguments = _field(function, "arguments")
                    if arguments is None:
                        arguments = _field(tool_call, "arguments", "")
                    if isinstance(arguments, dict):
                        arguments = json.dumps(arguments, default=str)
                    history.start_tool_call(
                        str(call_id or ""), str(name), str(arguments or "")
                    )
            text = _content_text(_field(message, "content"))
            if text:
                history.add_assistant_text(text)
            continue
        if role == "reasoning":
            text = _content_text(_field(message, "content"))
            if text:
                history.add_reasoning(text)
            continue
        if role == "tool":
            call_id = (
                _field(message, "toolCallId")
                or _field(message, "tool_call_id")
                or _field(message, "id")
            )
            text = _content_text(_field(message, "content"))
            history.finish_tool_call(str(call_id or ""), text)
    history.finish_turn()
    return history


class AzureAGUIThreadSnapshotStore:
    """AG-UI snapshot store backed by Azure Blob Storage and TAIC conversations."""

    def __init__(
        self,
        conversation_store,
        *,
        db_version: int,
        title_registry: TitleRegistry | None = None,
    ):
        """Create the store.

        Args:
            conversation_store: Existing ConversationMetadataStore.
            db_version: Vector database version for new conversation rows.
            title_registry: Titles generated by the cache-reusing agent request.
        """
        self.conversation_store = conversation_store
        self.db_version = db_version
        self.title_registry = title_registry

    async def get(self, *, scope: str, thread_id: str) -> AGUIThreadSnapshot | None:
        """Load the canonical thread snapshot.

        Deleted conversations are never hydrated, even though their snapshot is
        retained while the conversation can still be restored.

        Returns:
            AGUIThreadSnapshot | None: Snapshot when found and not deleted.
        """
        _validate_thread_id(thread_id)
        _CURRENT_SCOPE.set(scope)
        if logs_disabled():
            return None
        metadata = await asyncio.to_thread(
            self.conversation_store.get_conversation_metadata,
            scope,
            thread_id,
            include_deleted=True,
        )
        if metadata and metadata.get("deleted"):
            return None
        raw = await asyncio.to_thread(
            self.conversation_store.blob_store.retrieve_snapshot_blob,
            scope,
            thread_id,
        )
        if not isinstance(raw, dict):
            return None
        return AGUIThreadSnapshot(
            messages=list(raw.get("messages") or []),
            state=raw.get("state"),
            interrupt=raw.get("interrupt"),
            session_state=raw.get("session_state"),
        )

    async def save(
        self,
        *,
        scope: str,
        thread_id: str,
        snapshot: AGUIThreadSnapshot,
    ) -> None:
        """Persist the canonical AG-UI snapshot and conversation metadata.

        The display transcript is derived from this snapshot on read; no
        separate display blob is written.

        Raises:
            ValueError: If the thread ID is invalid or the conversation is deleted.
        """
        _validate_thread_id(thread_id)
        _CURRENT_SCOPE.set(scope)
        if logs_disabled():
            return
        existing = await asyncio.to_thread(
            self.conversation_store.get_conversation_metadata,
            scope,
            thread_id,
            include_deleted=True,
        )
        if existing and existing.get("deleted"):
            msg = "Conversation is deleted"
            raise ValueError(msg)

        payload = {
            "messages": list(snapshot.messages or []),
            "state": snapshot.state,
            "interrupt": snapshot.interrupt,
            "session_state": snapshot.session_state,
        }
        await asyncio.to_thread(
            self.conversation_store.blob_store.store_snapshot_blob,
            scope,
            thread_id,
            payload,
        )

        history = agui_messages_to_history(snapshot.messages or [])
        user_messages = [
            str(entry.content).strip()
            for entry in history.entries
            if entry.role == "user" and str(entry.content).strip()
        ]
        first_user = user_messages[0] if user_messages else ""
        user_count = len(user_messages)
        title = existing.get("conversation_title") if existing else None
        title_count = (
            int(existing.get("title_user_message_count") or 0) if existing else 0
        )
        pending_title = (
            self.title_registry.pop(scope, thread_id, user_count)
            if self.title_registry is not None
            else None
        )
        if pending_title:
            title = pending_title
            title_count = user_count
        elif not title:
            title = conversation_title(first_user) if first_user else "New conversation"
            title_count = 0
        saved = await asyncio.to_thread(
            self.conversation_store.create_or_update_conversation,
            username=scope,
            conversation_id=thread_id,
            db_version=self.db_version,
            history=history,
            conversation_title=title,
            title_user_message_count=title_count,
        )
        if not saved:
            # The conversation was deleted (or changed) after the pre-write
            # check. Remove the snapshot we just wrote so it cannot be
            # resurrected, then fail the run.
            await asyncio.to_thread(
                self.conversation_store.blob_store.delete_snapshot_blob,
                scope,
                thread_id,
            )
            msg = "Conversation is deleted or was modified concurrently"
            raise ValueError(msg)

    async def reset(self, *, scope: str, thread_id: str) -> None:
        """Clear the stored AG-UI snapshot for a fresh edited branch.

        The next run then starts from the client-supplied branch instead of
        appending to the previous turn. The next save rewrites the canonical
        snapshot; display history is derived from it.
        """
        _validate_thread_id(thread_id)
        _CURRENT_SCOPE.set(scope)
        if logs_disabled():
            return
        metadata = await asyncio.to_thread(
            self.conversation_store.get_conversation_metadata,
            scope,
            thread_id,
            include_deleted=True,
        )
        if metadata and metadata.get("deleted"):
            return
        await asyncio.to_thread(
            self.conversation_store.blob_store.store_snapshot_blob,
            scope,
            thread_id,
            {
                "messages": [],
                "state": None,
                "interrupt": None,
                "session_state": None,
            },
        )

    async def delete(self, *, scope: str, thread_id: str) -> bool:
        """Delete the AG-UI snapshot and soft-delete the conversation.

        Returns:
            bool: True when either record was removed.
        """
        _validate_thread_id(thread_id)
        deleted = await asyncio.to_thread(
            self.conversation_store.blob_store.delete_snapshot_blob,
            scope,
            thread_id,
        )
        soft_deleted = await asyncio.to_thread(
            self.conversation_store.delete_conversation,
            scope,
            thread_id,
        )
        return bool(deleted or soft_deleted)

    async def clear(self, *, scope: str | None = None) -> None:
        """Clear is not supported for the Azure-backed store."""
        logger.info("AzureAGUIThreadSnapshotStore.clear called for scope=%s", scope)


class InMemoryAGUIThreadSnapshotStore:
    """Process-local AG-UI snapshot store used when NO_LOGS is enabled.

    It keeps only the canonical AG-UI snapshot in memory. Nothing is written
    to Azure Blob or Table Storage, and the history is lost when the process
    restarts.
    """

    def __init__(self) -> None:
        """Create an empty in-memory snapshot map."""
        self._snapshots: dict[tuple[str, str], AGUIThreadSnapshot] = {}

    async def get(self, *, scope: str, thread_id: str) -> AGUIThreadSnapshot | None:
        """Return a snapshot from memory.

        Returns:
            AGUIThreadSnapshot | None: Stored snapshot, if any.
        """
        _validate_thread_id(thread_id)
        _CURRENT_SCOPE.set(scope)
        return self._snapshots.get((scope, thread_id))

    async def save(
        self,
        *,
        scope: str,
        thread_id: str,
        snapshot: AGUIThreadSnapshot,
    ) -> None:
        """Store one snapshot in memory."""
        _validate_thread_id(thread_id)
        _CURRENT_SCOPE.set(scope)
        self._snapshots[scope, thread_id] = snapshot

    async def reset(self, *, scope: str, thread_id: str) -> None:
        """Replace a thread with an empty branch in memory."""
        _validate_thread_id(thread_id)
        _CURRENT_SCOPE.set(scope)
        self._snapshots[scope, thread_id] = AGUIThreadSnapshot(
            messages=[],
            state=None,
            interrupt=None,
            session_state=None,
        )

    async def delete(self, *, scope: str, thread_id: str) -> bool:
        """Remove a snapshot from memory.

        Returns:
            bool: True when a snapshot was present.
        """
        _validate_thread_id(thread_id)
        return self._snapshots.pop((scope, thread_id), None) is not None

    async def clear(self, *, scope: str | None = None) -> None:
        """Remove snapshots for one scope, or all snapshots."""
        if scope is None:
            self._snapshots.clear()
            return
        for key in [key for key in self._snapshots if key[0] == scope]:
            self._snapshots.pop(key, None)
