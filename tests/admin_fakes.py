"""Shared in-memory fakes for admin API tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


def _recent_stamp(days_ago: int, hour: int, minute: int = 0) -> str:
    """Return a UTC timestamp relative to now, in the stored format."""
    moment = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return moment.replace(
        hour=hour,
        minute=minute,
        second=0,
        microsecond=0,
    ).strftime("%Y-%m-%d %H:%M:%S")


class FakeConversationStore:
    """In-memory stand-in for ConversationMetadataStore."""

    def __init__(self) -> None:
        """Set up fixture conversation data and action recorders."""
        self.messages = [
            {"role": "user", "content": "Hello admin", "model_items": []},
            {
                "role": "assistant",
                "content": "",
                "metadata": {
                    "title": "🛠️ Working",
                    "display_only": True,
                    "id": "activity-1",
                    "status": "done",
                },
                "model_items": [],
                "kind": "activity",
            },
            {
                "role": "assistant",
                "content": (
                    '🔧 search({"query": "safety"}) \n|\nv\n 3 relevant results'
                ),
                "metadata": {
                    "title": "🔧 search ✓",
                    "parent_id": "activity-1",
                    "status": "done",
                },
                "kind": "tool",
                "model_items": [
                    {
                        "type": "function_call",
                        "name": "search",
                        "arguments": '{"query": "safety"}',
                        "call_id": "call-1",
                    },
                    {
                        "type": "function_call_output",
                        "output": "3 relevant results",
                        "call_id": "call-1",
                    },
                ],
            },
            {
                "role": "assistant",
                "content": "I checked the reports.",
                "metadata": {
                    "title": "🧠 Reasoning",
                    "parent_id": "activity-1",
                    "status": "done",
                },
                "model_items": [],
                "kind": "reasoning",
            },
            {"role": "assistant", "content": "Hi there", "model_items": []},
        ]
        self.records = [
            {
                "username": "testuser",
                "id": "11111111-1111-1111-1111-111111111111",
                "conversation_title": "A test conversation",
                "message_count": 2,
                "user_message_count": 1,
                "created_at": _recent_stamp(1, 8),
                "last_updated": _recent_stamp(1, 8, 5),
                "deleted": False,
                "deleted_at": "",
                "environment": "test",
                "app_version": "1.0",
                "db_version": "1",
            },
            {
                "username": "admin@example.com",
                "id": "33333333-3333-3333-3333-333333333333",
                "conversation_title": "Admin test conversation",
                "message_count": 1,
                "user_message_count": 1,
                "created_at": _recent_stamp(1, 9),
                "last_updated": _recent_stamp(1, 9, 5),
                "deleted": False,
                "deleted_at": "",
                "environment": "test",
                "app_version": "1.0",
                "db_version": "1",
            },
            {
                "username": "testuser",
                "id": "22222222-2222-2222-2222-222222222222",
                "conversation_title": "Deleted conversation",
                "message_count": 4,
                "user_message_count": 2,
                "created_at": _recent_stamp(2, 8),
                "last_updated": _recent_stamp(2, 8, 5),
                "deleted": True,
                "deleted_at": _recent_stamp(2, 9),
                "environment": "test",
                "app_version": "1.0",
                "db_version": "1",
            },
            {
                "username": "smart-tools-dev@taic.org.nz",
                "id": "44444444-4444-4444-4444-444444444444",
                "conversation_title": "Dev test conversation",
                "message_count": 2,
                "user_message_count": 1,
                "created_at": _recent_stamp(0, 10),
                "last_updated": _recent_stamp(0, 10, 5),
                "deleted": False,
                "deleted_at": "",
                "environment": "local",
                "app_version": "local",
                "db_version": "1",
            },
        ]
        self.deleted: list[tuple[str, str]] = []
        self.restored: list[tuple[str, str]] = []
        self.purged: list[tuple[str, str]] = []

    def list_all_conversations(
        self,
        *,
        include_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        """Return fixture rows.

        Returns:
            list[dict[str, Any]]: Conversation metadata rows.
        """
        if include_deleted:
            return self.records
        return [row for row in self.records if not row["deleted"]]

    def load_single_conversation(
        self,
        username: str,
        conversation_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        """Return a conversation fixture.

        Returns:
            dict[str, Any] | None: Conversation with messages, or None.
        """
        for row in self.records:
            if row["id"] != conversation_id or row["username"] != username:
                continue
            if row["deleted"] and not include_deleted:
                return None
            return {**row, "messages": self.messages}
        return None

    def delete_conversation(self, username: str, conversation_id: str) -> bool:
        """Record a soft delete.

        Returns:
            bool: Always True.
        """
        self.deleted.append((username, conversation_id))
        return True

    def restore_conversation(self, username: str, conversation_id: str) -> bool:
        """Record a restore.

        Returns:
            bool: Always True.
        """
        self.restored.append((username, conversation_id))
        return True

    def purge_conversation(self, username: str, conversation_id: str) -> bool:
        """Record a purge.

        Returns:
            bool: Always True.
        """
        self.purged.append((username, conversation_id))
        return True


class FakeSearchStore:
    """In-memory stand-in for KnowledgeSearchMetadataStore."""

    @staticmethod
    def list_all_search_logs() -> list[dict[str, Any]]:
        """Return one successful and one failed search.

        Returns:
            list[dict[str, Any]]: Search metadata rows.
        """
        return [
            {
                "username": "testuser",
                "search_id": "search-1",
                "query": "safety factor",
                "search_type": "hybrid",
                "total_results": 10,
                "relevant_results": 4,
                "has_error": False,
                "error_message": "",
                "search_timestamp": _recent_stamp(1, 8, 10),
                "created_at": _recent_stamp(1, 8, 10),
                "blob_name": "testuser/search-1.json",
                "app_version": "1.0",
            },
            {
                "username": "testuser",
                "search_id": "search-2",
                "query": "engine failure",
                "search_type": "fts",
                "total_results": 0,
                "relevant_results": 0,
                "has_error": True,
                "error_message": "TimeoutError: embedding timed out",
                "search_timestamp": _recent_stamp(1, 8, 11),
                "created_at": _recent_stamp(1, 8, 11),
                "blob_name": "testuser/search-2.json",
                "app_version": "1.0",
            },
            {
                "username": "smart-tools-dev@taic.org.nz",
                "search_id": "search-dev",
                "query": "dev query",
                "search_type": "vector",
                "total_results": 1,
                "relevant_results": 1,
                "has_error": False,
                "error_message": "",
                "search_timestamp": _recent_stamp(0, 9),
                "created_at": _recent_stamp(0, 9),
                "blob_name": "smart-tools-dev@taic.org.nz/search-dev.json",
                "app_version": "local",
            },
        ]


class FakeTraceService:
    """In-memory stand-in for Application Insights trace queries."""

    trace_id = "a" * 32
    span_id = "b" * 16

    @staticmethod
    def usage_by_conversation(conversation_ids=None, *, days=90, recent_days=None):  # noqa: ARG004
        """Return trace-derived usage for the fixture conversation."""
        if (
            conversation_ids
            and "11111111-1111-1111-1111-111111111111" not in conversation_ids
        ):
            return {}
        row = {
            "input_tokens": 100_000,
            "output_tokens": 50_000,
            "cached_input_tokens": 0,
            "cache_write_tokens": 0,
            "reasoning_output_tokens": 0,
            "turns": 1,
        }
        if recent_days:
            row.update(
                {
                    "input_tokens_recent": 100_000,
                    "output_tokens_recent": 50_000,
                    "cached_input_tokens_recent": 0,
                    "cache_write_tokens_recent": 0,
                    "reasoning_output_tokens_recent": 0,
                },
            )
        return {"11111111-1111-1111-1111-111111111111": row}

    def conversation_turns(self, conversation_id, *, days=90):  # noqa: ARG002
        """Return one trace row for the fixture conversation."""
        if conversation_id != "11111111-1111-1111-1111-111111111111":
            return []
        return [
            {
                "trace_id": self.trace_id,
                "span_id": self.span_id,
                "timestamp": _recent_stamp(1, 8).replace(" ", "T") + "Z",
                "history_length": 1,
                "input_tokens": 100_000,
                "output_tokens": 50_000,
                "cached_input_tokens": 0,
                "cache_write_tokens": 0,
                "reasoning_output_tokens": 0,
            },
        ]

    @staticmethod
    def trace_query_for(trace_id):
        """Return a trace query fixture."""
        return f"trace {trace_id}"

    @staticmethod
    def conversation_query_for(conversation_id):
        """Return a conversation query fixture."""
        return f"conversation {conversation_id}"
