"""Tests for the Assistant and conversation display helpers."""

import os
from unittest.mock import Mock

import pytest

from backend.assistant import Assistant, _context_compaction  # noqa: PLC2701
from backend.conversation import ConversationHistory


def test_assistant_initialization(mock_searcher):
    """Test that Assistant can be initialized."""
    assistant = Assistant(
        openai_endpoint="https://test.openai.azure.com/",
        searcher=mock_searcher,
        model="test-model",
    )
    assert assistant.openai_client is not None
    assert assistant.searcher == mock_searcher
    assert len(assistant.tools) > 0  # Should have tools


def test_assistant_requires_model(mock_searcher, monkeypatch):
    """Test that Assistant requires OPENAI_MODEL instead of using a default."""
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_MODEL"):
        Assistant(
            openai_endpoint="https://test.openai.azure.com/",
            searcher=mock_searcher,
        )


def test_assistant_model_can_be_set_from_env(mock_searcher, monkeypatch):
    """Test that the model is read from OPENAI_MODEL."""
    monkeypatch.setenv("OPENAI_MODEL", "gpt-6-luna-test")
    assistant = Assistant(
        openai_endpoint="https://test.openai.azure.com/",
        searcher=mock_searcher,
    )
    assert assistant.model == "gpt-6-luna-test"
    assert "delegate_analysis" in {tool.__name__ for tool in assistant.tools}


def test_tools_are_plain_functions(mock_searcher):
    """The assistant registers plain functions for Agent Framework."""
    assistant = Assistant(
        searcher=mock_searcher,
        openai_endpoint="https://test.openai.azure.com/openai/v1/",
        model="test-model",
    )
    documentation_tool = next(
        tool for tool in assistant.tools if tool.__name__ == "documentation"
    )

    assert callable(documentation_tool)
    assert documentation_tool.__name__ == "documentation"

    result = documentation_tool(documents=["readme"])

    assert "TAIC smart tools" in result

    user_result = documentation_tool(documents=["user-documentation"])

    assert "Steering a response" in user_result


def test_conversation_history_initialization():
    """Test ConversationHistory initialization."""
    history = ConversationHistory([])
    assert len(history) == 0


def test_conversation_history_add_message():
    """Test adding messages to the conversation history."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")

    assert len(history) == 1
    entry = history[0]
    assert entry.role == "user"
    assert entry.content == "Hello"
    assert entry.metadata is None
    assert entry.model_items == []


def test_complete_function_call_matches_out_of_order_call_id():
    """Parallel tool outputs can complete in any order."""
    history = ConversationHistory([])
    history.begin_turn()
    history.start_tool_call(call_id="call_1", name="first_tool", arguments="{}")
    history.start_tool_call(call_id="call_2", name="second_tool", arguments="{}")

    history.finish_tool_call(call_id="call_2", result="second result")
    history.finish_tool_call(call_id="call_1", result="first result")

    tool_entries = [
        entry
        for entry in history
        if entry.model_items and entry.model_items[0].get("type") == "function_call"
    ]
    assert tool_entries[0].model_items[1]["output"] == "first result"
    assert tool_entries[1].model_items[1]["output"] == "second result"
    assert all(entry.metadata["status"] == "done" for entry in tool_entries)


def test_history_groups_activity_under_one_parent():
    """Reasoning and tools sit under one collapsible activity card."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()

    history.add_reasoning("Looking this up.", item_id="rs_1")
    history.start_tool_call(call_id="call_1", name="documentation", arguments="{}")
    history.finish_tool_call(call_id="call_1", result="README")
    history.add_assistant_text("The answer.")
    history.finish_turn()

    parents = [
        entry
        for entry in history
        if entry.metadata is not None and entry.metadata.get("title") == "🛠️ Working"
    ]
    assert len(parents) == 1
    parent = parents[0]
    assert parent.metadata["status"] == "done"

    children = [
        entry
        for entry in history
        if entry.metadata is not None
        and entry.metadata.get("parent_id") == parent.metadata["id"]
    ]
    assert [child.metadata["title"] for child in children] == [
        "🧠 Reasoning",
        "🔧 documentation ✓",
    ]
    assert all(child.metadata["status"] == "done" for child in children)
    assert history[-1].content == "The answer."


def test_conversation_history_storage_round_trip():
    """The persisted Blob shape round-trips without losing tool entries."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()
    history.add_reasoning("Thinking.", item_id="rs_1")
    history.start_tool_call(call_id="call_1", name="documentation", arguments="{}")
    history.finish_tool_call(call_id="call_1", result="README")
    history.finish_turn()

    stored = history.to_storage()
    restored = ConversationHistory(stored)

    assert restored.to_storage() == stored


def test_storage_uses_canonical_entry_shape():
    """New blobs store the same fields used by ChatEntry in memory."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()
    history.start_tool_call(call_id="call_1", name="documentation", arguments="{}")
    history.finish_tool_call(call_id="call_1", result="README")
    history.finish_turn()

    stored = history.to_storage()

    for item in stored:
        assert set(item) == {
            "role",
            "content",
            "metadata",
            "model_items",
            "display_suffix",
            "kind",
        }
        assert isinstance(item["model_items"], list)
        assert "display" not in item
        assert "ai" not in item


def test_storage_rejects_entries_without_model_items():
    """Flat role/content entries are unsupported."""
    with pytest.raises(ValueError, match="model_items"):
        ConversationHistory([{"role": "user", "content": "Old flat message"}])


def test_history_merges_consecutive_reasoning_items():
    """Consecutive reasoning items share one card, with chunks merged."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()

    history.add_reasoning("First ", item_id="rs_1")
    history.add_reasoning("thought.", item_id="rs_1")
    history.add_reasoning("First thought.", replace=True, item_id="rs_1")
    history.add_reasoning("Second thought.", item_id="rs_2")
    history.finish_turn()

    thoughts = [
        entry
        for entry in history
        if entry.metadata is not None and entry.metadata.get("title") == "🧠 Reasoning"
    ]
    assert len(thoughts) == 1
    assert thoughts[0].content == "First thought.\n\nSecond thought."
    assert thoughts[0].metadata["status"] == "done"


def test_history_keeps_unrelated_reasoning_replacements():
    """Missing item IDs must not overwrite separate reasoning summaries."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()

    history.add_reasoning("First summary.", replace=True)
    history.add_reasoning("Second summary.", replace=True)
    history.finish_turn()

    thoughts = [
        entry
        for entry in history
        if entry.metadata is not None and entry.metadata.get("title") == "🧠 Reasoning"
    ]
    assert len(thoughts) == 1
    assert thoughts[0].content == "First summary.\n\nSecond summary."


def test_history_creates_reasoning_cards_around_tool_calls():
    """Reasoning before and after a tool call gets separate cards."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()

    history.add_reasoning("Before the tool.", item_id="rs_1")
    history.start_tool_call(call_id="call_1", name="documentation", arguments="{}")
    history.add_reasoning("After the tool.", item_id="rs_2")
    history.finish_turn()

    thoughts = [
        entry
        for entry in history
        if entry.metadata is not None and entry.metadata.get("title") == "🧠 Reasoning"
    ]
    assert len(thoughts) == 2  # noqa: PLR2004
    assert thoughts[0].content == "Before the tool."
    assert thoughts[1].content == "After the tool."


def test_history_dedupes_streamed_tool_arguments():
    """Argument chunks for one call update a single tool card."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()

    history.start_tool_call(
        call_id="call_1",
        name="documentation",
        arguments='{"documents":',
    )
    history.start_tool_call(
        call_id="call_1",
        name="documentation",
        arguments='{"documents": ["readme"]}',
    )
    history.finish_tool_call(call_id="call_1", result="README")

    tool_entries = [
        entry
        for entry in history
        if entry.model_items and entry.model_items[0].get("type") == "function_call"
    ]
    assert len(tool_entries) == 1
    assert tool_entries[0].model_items[0]["arguments"] == '{"documents": ["readme"]}'
    assert "README" in tool_entries[0].content


def test_history_format_validation():
    """Test that history format validation works."""
    valid_history = [
        {
            "role": "user",
            "content": "Hello",
            "metadata": None,
            "model_items": [],
            "display_suffix": None,
            "kind": "message",
        },
    ]
    history = ConversationHistory(valid_history)
    assert len(history) == 1

    with pytest.raises(ValueError, match="model_items"):
        ConversationHistory([{"invalid": "format"}])


@pytest.mark.skipif(
    os.getenv("TEST_USE_REAL_SERVICES", "").lower() != "true",
    reason="Requires real services",
)
def test_real_assistant_initialization(mock_assistant):
    """Test that real Assistant initializes with actual dependencies."""
    assert mock_assistant.openai_client is not None
    assert mock_assistant.searcher is not None
    assert len(mock_assistant.tools) > 0


def test_context_compaction_is_configurable(monkeypatch):
    """Context summarization reads its token budgets from the environment."""
    monkeypatch.setenv("ASSISTANT_CONTEXT_MAX_TOKENS", "800000")
    monkeypatch.setenv("ASSISTANT_CONTEXT_TARGET_TOKENS", "100000")

    strategy = _context_compaction(Mock())

    assert strategy is not None
    assert strategy.max_tokens == 800_000  # noqa: PLR2004
    assert strategy.target_tokens == 100_000  # noqa: PLR2004


def test_context_compaction_can_be_disabled(monkeypatch):
    """A zero budget disables in-run summarization."""
    monkeypatch.setenv("ASSISTANT_CONTEXT_MAX_TOKENS", "0")

    assert _context_compaction(Mock()) is None
