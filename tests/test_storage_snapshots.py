"""Tests for snapshot-derived conversation loading and purge behaviour."""

from __future__ import annotations

from azure.core.exceptions import ResourceModifiedError

from backend.conversation import ConversationHistory
from backend.storage import ConversationMetadataStore


class FakeTable:
    """Minimal Table client with one conversation row."""

    def __init__(self, *, deleted: bool = False, fail_upsert: bool = False):
        """Create the fixture row."""
        self.fail_upsert = fail_upsert
        self.upsert_etags: list[str | None] = []
        self.entity = {
            "PartitionKey": "user@example.com",
            "RowKey": "conversation-1",
            "conversation_title": "Test conversation",
            "title_user_message_count": 1,
            "message_count": 2,
            "user_message_count": 1,
            "created_at": "2026-01-01 00:00:00",
            "last_updated": "2026-01-01 00:00:00",
            "deleted": deleted,
            "deleted_at": "",
            "app_version": "1.0",
            "db_version": "1",
            "etag": "etag-1",
        }
        self.deleted_rows: list[tuple[str, str]] = []
        self.upserts = 0

    def get_entity(self, *, partition_key, row_key):  # noqa: ARG002
        """Return the fixture metadata row."""
        return dict(self.entity)

    def update_entity(self, entity):
        """Replace the fixture metadata row."""
        self.entity = dict(entity)

    def upsert_entity(self, *, entity, etag=None, match_condition=None):  # noqa: ARG002
        """Replace the fixture metadata row, optionally conditionally.

        Raises:
            ResourceModifiedError: When ``fail_upsert`` is set.
        """
        if self.fail_upsert:
            msg = "entity changed"
            raise ResourceModifiedError(msg)
        self.upserts += 1
        self.upsert_etags.append(etag)
        self.entity = dict(entity)

    def delete_entity(self, *, partition_key, row_key):
        """Record a metadata deletion."""
        self.deleted_rows.append((partition_key, row_key))


class FakeBlobStore:
    """Minimal blob store holding a canonical snapshot."""

    def __init__(self, snapshot, *, fail_snapshot_delete=False):
        """Store the canonical snapshot fixture."""
        self.snapshot = snapshot
        self.fail_snapshot_delete = fail_snapshot_delete
        self.deleted_snapshots: list[tuple[str, str]] = []

    @staticmethod
    def snapshot_blob_name(username, conversation_id):
        """Return the fixture snapshot blob name."""
        return f"{username}/{conversation_id}.agui.json"

    def retrieve_snapshot_blob(self, _username, _conversation_id):
        """Return the canonical snapshot."""
        return self.snapshot

    def delete_snapshot_blob(self, username, conversation_id):
        """Record a canonical snapshot deletion.

        Returns:
            bool: Always True for the fixture.

        Raises:
            RuntimeError: When ``fail_snapshot_delete`` is set.
        """
        if self.fail_snapshot_delete:
            msg = "storage unavailable"
            raise RuntimeError(msg)
        self.deleted_snapshots.append((username, conversation_id))
        return True


SNAPSHOT = {
    "messages": [
        {"id": "u1", "role": "user", "content": "Hello"},
        {"id": "a1", "role": "assistant", "content": "Hi"},
    ],
    "state": None,
    "interrupt": None,
    "session_state": None,
}


def test_load_derives_display_from_canonical_snapshot():
    """The display transcript is generated from the AG-UI snapshot."""
    store = ConversationMetadataStore(FakeTable(), FakeBlobStore(SNAPSHOT))

    loaded = store.load_single_conversation("user@example.com", "conversation-1")

    assert loaded is not None
    assert [entry["content"] for entry in loaded["messages"]] == ["Hello", "Hi"]


class LegacyBlobStore(FakeBlobStore):
    """Blob store with only a pre-AG-UI flat-list conversation blob."""

    def __init__(self, legacy_entries):
        """Store the legacy blob fixture."""
        super().__init__(None)
        self.legacy_entries = legacy_entries
        self.requested: list[str] = []

    def retrieve_blob(self, name):
        """Return the legacy entries for the legacy blob name."""
        self.requested.append(name)
        if name == "user@example.com/conversation-1.json":
            return self.legacy_entries
        return None


def test_load_derives_display_from_legacy_flat_entries():
    """Old flat role/content blobs remain readable through the adapter."""
    legacy_entries = [
        {"role": "user", "content": "Old question", "metadata": None, "options": None},
        {
            "role": "assistant",
            "content": "Old answer",
            "metadata": {"title": "Answer"},
            "options": None,
        },
        {
            "role": "assistant",
            "content": "🔧 search({})",
            "metadata": {"title": "🔧 search"},
            "options": None,
        },
    ]
    blob_store = LegacyBlobStore(legacy_entries)
    store = ConversationMetadataStore(FakeTable(), blob_store)

    loaded = store.load_single_conversation("user@example.com", "conversation-1")

    assert loaded is not None
    assert [entry["content"] for entry in loaded["messages"]] == [
        "Old question",
        "Old answer",
        "🔧 search({})",
    ]
    assert all("model_items" in entry for entry in loaded["messages"])
    assert loaded["messages"][2]["kind"] == "tool"
    assert "user@example.com/conversation-1.json" in blob_store.requested


def test_load_derives_display_from_legacy_ai_display_entries():
    """Earliest blobs wrapped display entries in {ai, display} objects."""
    legacy_entries = [
        {
            "ai": {"role": "user", "content": "AI question"},
            "display": {"role": "user", "content": "Shown question"},
        },
        {
            "ai": {"role": "assistant", "content": "AI answer"},
            "display": {
                "role": "assistant",
                "content": "Shown answer",
                "metadata": {"title": "Answer"},
            },
        },
    ]
    blob_store = LegacyBlobStore(legacy_entries)
    store = ConversationMetadataStore(FakeTable(), blob_store)

    loaded = store.load_single_conversation("user@example.com", "conversation-1")

    assert loaded is not None
    assert [entry["content"] for entry in loaded["messages"]] == [
        "Shown question",
        "Shown answer",
    ]


def test_create_or_update_stores_environment():
    """New conversation rows record the environment alongside the version."""
    table = FakeTable()
    store = ConversationMetadataStore(table, FakeBlobStore(SNAPSHOT))
    history = ConversationHistory([])
    history.add_message("user", "hello")

    assert store.create_or_update_conversation(
        username="user@example.com",
        conversation_id="conversation-1",
        db_version=1,
        history=history,
    )
    assert table.entity["environment"] == "test"


def test_deleted_conversation_is_not_loaded_for_users():
    """Soft-deleted conversations are hidden from normal loads."""
    store = ConversationMetadataStore(
        FakeTable(deleted=True),
        FakeBlobStore(SNAPSHOT),
    )

    assert store.load_single_conversation("user@example.com", "conversation-1") is None


def test_purge_deletes_snapshot_and_metadata():
    """Purge removes the canonical snapshot and the metadata row."""
    blob_store = FakeBlobStore(SNAPSHOT)
    table = FakeTable()
    store = ConversationMetadataStore(table, blob_store)

    assert store.purge_conversation("user@example.com", "conversation-1") is True
    assert blob_store.deleted_snapshots == [("user@example.com", "conversation-1")]
    assert table.deleted_rows == [("user@example.com", "conversation-1")]


def test_purge_keeps_metadata_when_blob_deletion_fails():
    """A failed blob delete leaves the metadata row for a retry."""
    table = FakeTable()
    store = ConversationMetadataStore(
        table,
        FakeBlobStore(SNAPSHOT, fail_snapshot_delete=True),
    )

    assert store.purge_conversation("user@example.com", "conversation-1") is False
    assert table.deleted_rows == []


def test_create_or_update_refuses_deleted_conversation():
    """A deleted conversation is never resurrected by a late save."""
    table = FakeTable(deleted=True)
    store = ConversationMetadataStore(table, FakeBlobStore(SNAPSHOT))
    history = ConversationHistory([])
    history.add_message("user", "hello")

    assert (
        store.create_or_update_conversation(
            username="user@example.com",
            conversation_id="conversation-1",
            db_version=1,
            history=history,
        )
        is False
    )
    assert table.upserts == 0


def test_create_or_update_uses_the_row_etag():
    """Existing rows are written with an optimistic-concurrency check."""
    table = FakeTable()
    store = ConversationMetadataStore(table, FakeBlobStore(SNAPSHOT))
    history = ConversationHistory([])
    history.add_message("user", "hello")

    assert store.create_or_update_conversation(
        username="user@example.com",
        conversation_id="conversation-1",
        db_version=1,
        history=history,
    )
    assert table.upsert_etags == ["etag-1"]


def test_create_or_update_refuses_a_concurrent_change():
    """A changed row (for example a delete tombstone) is not overwritten."""
    table = FakeTable(fail_upsert=True)
    store = ConversationMetadataStore(table, FakeBlobStore(SNAPSHOT))
    history = ConversationHistory([])
    history.add_message("user", "hello")

    assert not store.create_or_update_conversation(
        username="user@example.com",
        conversation_id="conversation-1",
        db_version=1,
        history=history,
    )
    assert table.upserts == 0


def test_record_run_error_marks_the_conversation():
    """A failed assistant run is stored on the metadata row."""
    table = FakeTable()
    store = ConversationMetadataStore(table, FakeBlobStore(SNAPSHOT))

    assert store.record_run_error(
        "user@example.com",
        "conversation-1",
        "ChatClientException: input exceeds the context window",
    )
    assert table.entity["last_run_status"] == "error"
    assert "context window" in table.entity["last_error"]
    assert table.entity["last_error_at"]


def test_record_run_error_ignores_deleted_conversations():
    """Deleted conversations are not annotated or resurrected."""
    table = FakeTable(deleted=True)
    store = ConversationMetadataStore(table, FakeBlobStore(SNAPSHOT))

    assert not store.record_run_error(
        "user@example.com",
        "conversation-1",
        "boom",
    )
    assert "last_run_status" not in table.entity
