"""Unit tests for admin-facing Storage queries and the error log."""

from __future__ import annotations

from unittest.mock import Mock

from backend.storage import (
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

    @staticmethod
    def test_get_user_conversations_metadata_parameterises_username():
        """User names are passed as OData parameters, not interpolated."""
        table = Mock()
        table.query_entities.return_value = []
        store = ConversationMetadataStore(table, Mock())
        username = "alice@example.com' or PartitionKey ne ''"

        store.get_user_conversations_metadata(username)

        table.query_entities.assert_called_once_with(
            query_filter="PartitionKey eq @username and deleted ne true",
            parameters={"username": username},
        )

    @staticmethod
    def test_admin_scan_is_cached_and_returned_as_copies():
        """Admin list pages reuse one scan without exposing cached dicts."""
        table = Mock()
        table.query_entities.return_value = [
            _conversation_entity("alice", "one", updated="2026-11-01 08:00:00"),
        ]
        store = ConversationMetadataStore(table, Mock())

        first = store.list_all_conversations()
        second = store.list_all_conversations(include_deleted=True)

        assert table.query_entities.call_count == 1
        first[0]["conversation_title"] = "mutated"
        assert store.list_all_conversations()[0]["conversation_title"] != "mutated"
        assert second[0]["id"] == "one"

    @staticmethod
    def test_delete_invalidates_conversation_scan_cache():
        """A write forces the next admin page to rescan conversations."""
        table = Mock()
        table.query_entities.return_value = [
            _conversation_entity("alice", "one", updated="2026-11-01 08:00:00"),
        ]
        table.get_entity.return_value = {
            "PartitionKey": "alice",
            "RowKey": "one",
        }
        store = ConversationMetadataStore(table, Mock())

        store.list_all_conversations()
        store.delete_conversation("alice", "one")
        store.list_all_conversations()

        assert table.query_entities.call_count == 2  # noqa: PLR2004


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

    @staticmethod
    def test_get_user_search_history_parameterises_username():
        """Search-history lookups also pass user names as OData parameters."""
        table = Mock()
        table.query_entities.return_value = []
        store = KnowledgeSearchMetadataStore(table, Mock())
        username = "alice@example.com' or PartitionKey ne ''"

        store.get_user_search_history(username)

        table.query_entities.assert_called_once_with(
            query_filter="PartitionKey eq @username",
            parameters={"username": username},
        )

    @staticmethod
    def test_search_scan_caches_and_invalidates_after_delete():
        """Search list pages reuse scans and refresh after a deletion."""
        table = Mock()
        table.query_entities.return_value = [
            {
                "PartitionKey": "alice",
                "RowKey": "search-1",
                "query": "safety",
                "search_timestamp": "2026-11-30 08:00:00",
            },
        ]
        store = KnowledgeSearchMetadataStore(table, Mock())

        store.list_all_search_logs()
        store.list_all_search_logs()
        assert table.query_entities.call_count == 1

        store.delete_search_log("alice", "search-1")
        store.list_all_search_logs()

        assert table.query_entities.call_count == 2  # noqa: PLR2004

    @staticmethod
    def test_store_search_log_accepts_failed_search_payload():
        """Failed searches are persisted even without settings or results."""
        table = Mock()
        blob_store = Mock()
        blob_store.store_search_blob.return_value = "alice/failed.json"
        store = KnowledgeSearchMetadataStore(table, blob_store)

        ok = store.store_search_log(
            username="alice",
            search_id="failed",
            search_settings=None,
            relevance=0.2,
            results_info=None,
            results=None,
            plots=None,
            download_dict=None,
            message="",
            error_info={"error": "TimeoutError: embedding timed out"},
        )

        assert ok is True
        entity = table.create_entity.call_args.kwargs["entity"]
        assert entity["has_error"] is True
        assert "embedding timed out" in entity["error_message"]
        blob_data = blob_store.store_search_blob.call_args.args[2]
        assert blob_data["results"] == []
        assert blob_data["download_dict"]["settings"] is None
        assert blob_data["error"]["error"].startswith("TimeoutError")

    @staticmethod
    def test_load_detailed_search_tolerates_failed_search_payload():
        """Error logs can be loaded without assuming a successful result set."""
        table = Mock()
        table.get_entity.return_value = {
            "PartitionKey": "alice",
            "RowKey": "failed",
            "query": "",
            "search_type": "",
            "search_timestamp": "2026-11-30 08:00:00",
        }
        blob_store = Mock()
        blob_store.retrieve_search_blob.return_value = {
            "results": [],
            "plots": {},
            "download_dict": {
                "settings": None,
                "results": [],
                "search_start_time": None,
                "username": "alice",
            },
            "message": "",
            "error": {"error": "boom"},
        }
        store = KnowledgeSearchMetadataStore(table, blob_store)

        loaded = store.load_detailed_search("alice", "failed")

        assert loaded is not None
        assert loaded["results"].empty
        assert loaded["download_dict"]["settings"] is None
        assert loaded["plots"] == {}


class TestDefensiveTimestampParsing:
    """Malformed legacy timestamps must not break user-facing lists."""

    @staticmethod
    def test_conversation_list_keeps_rows_with_bad_timestamps():
        """A bad row sorts last instead of raising for the whole list."""
        table = Mock()
        table.query_entities.return_value = [
            _conversation_entity("alice", "bad", updated=None),
            _conversation_entity("alice", "good", updated="2026-11-30 08:00:00"),
        ]
        store = ConversationMetadataStore(table, Mock())

        rows = store.get_user_conversations_metadata("alice")

        assert [row["id"] for row in rows] == ["good", "bad"]

    @staticmethod
    def test_search_history_keeps_rows_with_bad_timestamps():
        """Search history uses the same defensive sorting."""
        table = Mock()
        table.query_entities.return_value = [
            {
                "PartitionKey": "alice",
                "RowKey": "bad",
                "query": "broken",
                "search_timestamp": None,
            },
            {
                "PartitionKey": "alice",
                "RowKey": "good",
                "query": "valid",
                "search_timestamp": "2026-11-30 08:00:00",
            },
        ]
        store = KnowledgeSearchMetadataStore(table, Mock())

        rows = store.get_user_search_history("alice")

        assert [row["search_id"] for row in rows] == ["good", "bad"]
