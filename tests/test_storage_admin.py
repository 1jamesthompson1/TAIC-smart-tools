"""Unit tests for admin-facing Storage queries and the error log."""

from __future__ import annotations

from unittest.mock import Mock

from backend.Storage import (
    ConversationMetadataStore,
    KnowledgeSearchMetadataStore,
)


def _conversation_entity(
    username: str,
    conversation_id: str,
    *,
    updated: str,
    deleted: bool = False,
) -> dict:
    """Build a conversation metadata row for a fake table.

    Returns:
        dict: Table entity fields.
    """
    return {
        "PartitionKey": username,
        "RowKey": conversation_id,
        "conversation_title": f"Title {conversation_id}",
        "message_count": 2,
        "created_at": updated,
        "last_updated": updated,
        "deleted": deleted,
        "deleted_at": "",
        "blob_name": f"{username}/{conversation_id}.json",
        "app_version": "1.0",
        "db_version": "1",
    }


class TestConversationAdminQueries:
    """Tests for conversation scans used by the admin console."""

    @staticmethod
    def test_list_all_conversations_sorts_and_filters_deleted():
        """Rows are newest first and deleted rows are optional."""
        table = Mock()
        table.query_entities.return_value = [
            _conversation_entity("alice", "old", updated="2026-11-01 08:00:00"),
            _conversation_entity("bob", "new", updated="2026-11-30 08:00:00"),
            _conversation_entity(
                "alice",
                "deleted",
                updated="2026-11-29 08:00:00",
                deleted=True,
            ),
        ]
        store = ConversationMetadataStore(table, Mock())

        active = store.list_all_conversations()
        assert [row["id"] for row in active] == ["new", "old"]

        all_rows = store.list_all_conversations(include_deleted=True)
        assert [row["id"] for row in all_rows] == ["new", "deleted", "old"]


class TestSearchAdminQueries:
    """Tests for search scans used by the admin console."""

    @staticmethod
    def test_list_all_search_logs_sorts_newest_first():
        """Search rows are sorted by their stored timestamp."""
        table = Mock()
        table.query_entities.return_value = [
            {
                "PartitionKey": "alice",
                "RowKey": "old",
                "query": "old",
                "search_timestamp": "2026-11-01 08:00:00",
                "has_error": False,
                "total_results": 1,
                "relevant_results": 1,
            },
            {
                "PartitionKey": "bob",
                "RowKey": "new",
                "query": "new",
                "search_timestamp": "2026-11-30 08:00:00",
                "has_error": True,
                "error_message": "boom",
                "total_results": 0,
                "relevant_results": 0,
            },
        ]
        store = KnowledgeSearchMetadataStore(table, Mock())

        rows = store.list_all_search_logs()

        assert [row["search_id"] for row in rows] == ["new", "old"]
        assert rows[0]["has_error"] is True
        assert rows[0]["error_message"] == "boom"
