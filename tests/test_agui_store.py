"""Tests for the AG-UI snapshot/display conversion helpers."""

from types import SimpleNamespace

import pytest

from backend.agui_store import (
    AzureAGUIThreadSnapshotStore,
    InMemoryAGUIThreadSnapshotStore,
    agui_messages_to_history,
    conversation_title,
)
from backend.conversation_titles import TitleRegistry


def test_agui_messages_to_history_preserves_tool_calls():
    """AG-UI tool calls become display tool cards with results."""
    messages = [
        {"id": "1", "role": "user", "content": "Find reports"},
        {
            "id": "2",
            "role": "assistant",
            "content": None,
            "toolCalls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "search", "arguments": '{"query": "x"}'},
                },
            ],
        },
        {"id": "3", "role": "tool", "toolCallId": "call-1", "content": "result text"},
        {"id": "4", "role": "assistant", "content": "Here is the answer"},
    ]

    history = agui_messages_to_history(messages)
    tool_entries = [entry for entry in history.entries if entry.model_items]
    assert tool_entries
    assert tool_entries[0].model_items[0]["type"] == "function_call"
    assert any(
        item.get("type") == "function_call_output"
        for item in tool_entries[0].model_items
    )
    assert any(entry.content == "Here is the answer" for entry in history.entries)


async def test_snapshot_store_reset_writes_empty_branch():
    """Resetting a thread clears the stored snapshot without deleting data."""

    class BlobStore:
        def __init__(self):
            self.stored = {"user/thread.agui.json": {"messages": [{"role": "user"}]}}

        def store_blob(self, name, data):
            self.stored[name] = data
            return name

        def store_snapshot_blob(self, username, thread_id, data):
            return self.store_blob(f"{username}/{thread_id}.agui.json", data)

    class ConversationStore:
        def __init__(self):
            self.blob_store = BlobStore()

        @staticmethod
        def get_conversation_metadata(_scope, _thread_id, **_kwargs):
            return None

    conversation_store = ConversationStore()
    store = AzureAGUIThreadSnapshotStore(conversation_store, db_version=1)

    await store.reset(scope="user", thread_id="thread")

    saved = conversation_store.blob_store.stored["user/thread.agui.json"]
    assert saved["messages"] == []
    assert saved["state"] is None
    assert saved["session_state"] is None


def test_conversation_title_is_capped_for_the_sidebar():
    """Derived titles stay within a predictable word and character budget."""
    title = conversation_title(
        "Please compare the safety issues that TAIC and ATSB identified in "
        "aviation between 2020 and 2025 and summarise the top differences",
    )
    assert len(title.split()) <= 8  # noqa: PLR2004
    assert len(title) <= 64  # noqa: PLR2004
    assert title.endswith("…")


def test_conversation_title_handles_empty_text():
    """An empty first message still produces a useful title."""
    assert conversation_title("") == "New conversation"


async def test_snapshot_store_skips_persistence_when_logs_disabled(monkeypatch):
    """NO_LOGS disables AG-UI snapshot reads and writes."""

    class BlobStore:
        def __init__(self):
            self.stored = []
            self.retrieved = 0

        def retrieve_blob(self, _name):
            self.retrieved += 1
            return {"messages": [{"role": "user", "content": "old"}]}

        def store_blob(self, name, data):
            self.stored.append((name, data))
            return name

    class ConversationStore:
        def __init__(self):
            self.blob_store = BlobStore()
            self.saved = 0

        @staticmethod
        def load_single_conversation(_scope, _thread_id, **_kwargs):
            return None

        def create_or_update_conversation(self, **_kwargs):
            self.saved += 1
            return True

    conversation_store = ConversationStore()
    store = AzureAGUIThreadSnapshotStore(conversation_store, db_version=1)
    monkeypatch.setenv("NO_LOGS", "true")

    assert await store.get(scope="user", thread_id="thread") is None
    await store.save(
        scope="user",
        thread_id="thread",
        snapshot=SimpleNamespace(
            messages=[{"role": "user", "content": "new"}],
            state=None,
            interrupt=None,
            session_state=None,
        ),
    )

    assert conversation_store.blob_store.retrieved == 0
    assert conversation_store.blob_store.stored == []
    assert conversation_store.saved == 0


async def test_snapshot_store_does_not_hydrate_deleted_conversation():
    """A soft-deleted conversation is never loaded through AG-UI."""

    class BlobStore:
        @staticmethod
        def retrieve_snapshot_blob(_scope, _thread_id):
            return {"messages": [{"role": "user", "content": "secret"}]}

    class ConversationStore:
        def __init__(self):
            self.blob_store = BlobStore()

        @staticmethod
        def get_conversation_metadata(_scope, _thread_id, **_kwargs):
            return {"deleted": True}

    store = AzureAGUIThreadSnapshotStore(ConversationStore(), db_version=1)

    assert await store.get(scope="user", thread_id="thread") is None


async def test_snapshot_store_refuses_deleted_conversation_before_writing():
    """Save checks deletion before writing a replacement snapshot."""

    class BlobStore:
        def __init__(self):
            self.stored = []

        def store_snapshot_blob(self, _scope, _thread_id, data):
            self.stored.append(data)

    class ConversationStore:
        def __init__(self):
            self.blob_store = BlobStore()

        @staticmethod
        def get_conversation_metadata(_scope, _thread_id, **_kwargs):
            return {"deleted": True}

    conversation_store = ConversationStore()
    store = AzureAGUIThreadSnapshotStore(conversation_store, db_version=1)

    with pytest.raises(ValueError, match="deleted"):
        await store.save(
            scope="user",
            thread_id="thread",
            snapshot=SimpleNamespace(
                messages=[{"role": "user", "content": "secret"}],
                state=None,
                interrupt=None,
                session_state=None,
            ),
        )

    assert conversation_store.blob_store.stored == []


async def test_in_memory_snapshot_store_keeps_canonical_snapshot():
    """The NO_LOGS store keeps the canonical snapshot only in memory."""
    store = InMemoryAGUIThreadSnapshotStore()
    snapshot = SimpleNamespace(
        messages=[{"id": "u1", "role": "user", "content": "hello"}],
        state={"turn": 1},
        interrupt=None,
        session_state={"response_id": "resp-1"},
    )

    await store.save(scope="user", thread_id="thread", snapshot=snapshot)

    assert await store.get(scope="user", thread_id="thread") is snapshot
    assert await store.delete(scope="user", thread_id="thread") is True
    assert await store.get(scope="user", thread_id="thread") is None


async def test_snapshot_is_removed_when_metadata_save_loses_a_race():
    """A concurrent delete after the pre-check cannot leave a live snapshot."""

    class BlobStore:
        def __init__(self):
            self.deleted: list[tuple[str, str]] = []

        @staticmethod
        def store_snapshot_blob(_scope, _thread_id, _data):
            return "stored"

        def delete_snapshot_blob(self, scope, thread_id):
            self.deleted.append((scope, thread_id))
            return True

    class ConversationStore:
        def __init__(self):
            self.blob_store = BlobStore()

        @staticmethod
        def get_conversation_metadata(_scope, _thread_id, **_kwargs):
            return None

        @staticmethod
        def create_or_update_conversation(**_kwargs):
            return False

    conversation_store = ConversationStore()
    store = AzureAGUIThreadSnapshotStore(conversation_store, db_version=1)

    with pytest.raises(ValueError, match="concurrently"):
        await store.save(
            scope="user",
            thread_id="thread",
            snapshot=SimpleNamespace(
                messages=[{"role": "user", "content": "secret"}],
                state=None,
                interrupt=None,
                session_state=None,
            ),
        )

    assert conversation_store.blob_store.deleted == [("user", "thread")]


async def test_snapshot_store_applies_agent_generated_titles():
    """The agent wrapper's title is persisted with the snapshot save."""

    class BlobStore:
        @staticmethod
        def store_blob(_name, _data):
            return "stored"

        @staticmethod
        def store_snapshot_blob(_username, _thread_id, _data):
            return "stored"

    class ConversationStore:
        def __init__(self, existing=None):
            self.blob_store = BlobStore()
            self.existing = existing
            self.saved = None

        def get_conversation_metadata(self, _scope, _thread_id, **_kwargs):
            return self.existing

        def create_or_update_conversation(self, **kwargs):
            self.saved = kwargs
            return True

    def snapshot(*users):
        messages = []
        for user in users:
            messages.extend(
                (
                    {"id": f"u-{user}", "role": "user", "content": user},
                    {"id": f"a-{user}", "role": "assistant", "content": "ok"},
                ),
            )
        return SimpleNamespace(
            messages=messages, state=None, interrupt=None, session_state=None
        )

    title_registry = TitleRegistry()
    conversation_store = ConversationStore()
    store = AzureAGUIThreadSnapshotStore(
        conversation_store,
        db_version=1,
        title_registry=title_registry,
    )

    title_registry.set("user", "thread", "AI generated title", 1)
    await store.save(
        scope="user", thread_id="thread", snapshot=snapshot("First question")
    )
    assert conversation_store.saved["conversation_title"] == "AI generated title"
    assert conversation_store.saved["title_user_message_count"] == 1

    conversation_store.existing = {
        "conversation_title": "AI generated title",
        "title_user_message_count": 1,
        "messages": [{"role": "user", "content": "First question"}],
    }
    await store.save(
        scope="user",
        thread_id="thread",
        snapshot=snapshot("First question", "Second question"),
    )
    assert conversation_store.saved["conversation_title"] == "AI generated title"
    assert conversation_store.saved["title_user_message_count"] == 1

    title_registry.set("user", "thread", "Refreshed AI title", 3)
    await store.save(
        scope="user",
        thread_id="thread",
        snapshot=snapshot("First question", "Second question", "Third question"),
    )
    assert conversation_store.saved["conversation_title"] == "Refreshed AI title"
    assert conversation_store.saved["title_user_message_count"] == 3  # noqa: PLR2004
