"""Tests for the Assistant module."""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from agent_framework import (
    BaseChatClient,
    ChatResponse,
    ChatResponseUpdate,
    Content,
    FunctionInvocationConfiguration,
    FunctionInvocationLayer,
    Message,
)

from backend.assistant import Assistant
from backend.assistant_turn import AssistantTurn
from backend.conversation import ConversationHistory


async def _collect_async(generator):
    """Collect an async generator into a list.

    Returns:
        list: All items yielded by the generator.
    """
    return [item async for item in generator]


class ScriptedChatClient(BaseChatClient):
    """Deterministic Agent Framework chat client for assistant tests."""

    def __init__(self, responses):
        """Store scripted responses.

        Args:
            responses: One list of stream updates per model call.
        """
        super().__init__()
        self.responses = list(responses)
        self.calls = []

    def _inner_get_response(
        self,
        *,
        messages,
        stream,
        options,  # noqa: ARG002
        **kwargs,  # noqa: ARG002
    ):
        """Return the next scripted response."""
        self.calls.append(messages)
        response = self.responses.pop(0)
        if stream:

            async def generate():  # noqa: RUF029
                for update in response:
                    yield update

            return self._build_response_stream(generate())

        async def get_response():  # noqa: RUF029
            return ChatResponse(messages=[Message("assistant", response)])

        return get_response()


class ScriptedToolClient(FunctionInvocationLayer, BaseChatClient):
    """Scripted client with the real Agent Framework tool-invocation loop."""

    def __init__(self, responses):
        """Store scripted responses and enable tool invocation.

        Args:
            responses: One list of stream updates per model call.
        """
        self.responses = list(responses)
        self.calls = []
        super().__init__(
            function_invocation_configuration=FunctionInvocationConfiguration(
                max_iterations=5,
                allow_concurrent_invocation=True,
            ),
        )

    def _inner_get_response(
        self,
        *,
        messages,
        stream,
        options,  # noqa: ARG002
        **kwargs,  # noqa: ARG002
    ):
        """Return the next scripted response."""
        self.calls.append(messages)
        response = self.responses.pop(0)
        if stream:

            async def generate():  # noqa: RUF029
                for update in response:
                    yield update

            return self._build_response_stream(generate())

        async def get_response():  # noqa: RUF029
            return ChatResponse(messages=[Message("assistant", response)])

        return get_response()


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


def test_legacy_reasoning_is_not_replayed_to_model():
    """Reasoning from pre-flag conversations is excluded from model input."""
    history = ConversationHistory(
        [
            {"role": "user", "content": "Hello", "model_items": []},
            {
                "role": "assistant",
                "content": "Old reasoning text.",
                "metadata": {"title": "🧠 Reasoning"},
                "model_items": [],
            },
            {"role": "assistant", "content": "The answer.", "model_items": []},
        ],
    )

    assert history.to_model_items() == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "The answer."},
    ]


def test_conversation_history_to_gradio():
    """Test Gradio and model adapters for reasoning and tool cards."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.add_message("assistant", "Hi there")
    history.add_message("user", "Can you tell me about recent ATSB investigations?")
    history.begin_turn()
    history.add_reasoning(
        "I need to find information about ATSB investigations.",
        item_id="rs_1",
    )
    history.start_tool_call(
        call_id="manual",
        name="search_knowledge",
        arguments='{"query": "ATSB investigations"}',
    )
    history.finish_tool_call(
        call_id="manual",
        result="Found 3 relevant ATSB investigations.",
    )
    history.finish_turn()

    gradio_messages = history.to_gradio()
    expected_message_len = (
        6  # user, assistant, user, activity, thought, function call + result
    )
    assert len(gradio_messages) == expected_message_len
    assert gradio_messages[0]["role"] == "user"
    assert gradio_messages[0]["content"] == "Hello"
    assert gradio_messages[1]["role"] == "assistant"
    assert gradio_messages[1]["content"] == "Hi there"

    # thought
    thought_message = history[-2]
    assert thought_message.role == "assistant"
    assert (
        "I need to find information about ATSB investigations."
        in thought_message.content
    )
    # Check the collapsed function call + result entry
    function_call = history[-1]
    assert function_call.role == "assistant"
    assert "search_knowledge" in function_call.content
    assert "Found 3 relevant ATSB investigations." in function_call.content
    # Reasoning is display-only and must not be replayed to the model.
    assert thought_message.metadata["display_only"] is True
    model_items = history.to_model_items()
    expected_ai_item_count = (
        5  # user, assistant, user, function_call, function_call_output
    )
    assert len(model_items) == expected_ai_item_count
    assert all(
        "I need to find information about ATSB investigations." not in str(item)
        for item in model_items
    )
    assert model_items[-1]["type"] == "function_call_output"
    assert model_items[-1]["output"] == "Found 3 relevant ATSB investigations."
    assert model_items[-2]["type"] == "function_call"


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


def test_process_input_uses_agent_framework_loop(mock_searcher):
    """The MAF turn maps reasoning, tool calls, and text into history."""
    assistant = Assistant(
        searcher=mock_searcher,
        openai_endpoint="https://test.openai.azure.com/openai/v1/",
        model="test-model",
    )
    assistant._client = ScriptedChatClient(  # noqa: SLF001
        [
            [
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_text_reasoning(
                            text="I should check the project documentation.",
                        ),
                    ],
                ),
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_function_call(
                            call_id="call_1",
                            name="documentation",
                            arguments='{"documents":',
                        ),
                    ],
                ),
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_function_call(
                            call_id="call_1",
                            name="documentation",
                            arguments='{"documents": ["readme"]}',
                        ),
                    ],
                ),
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_function_result(
                            call_id="call_1",
                            result="README RESULT",
                        ),
                    ],
                ),
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_function_call(
                            call_id="call_2",
                            name="documentation",
                            arguments='{"documents": ["user-documentation"]}',
                        ),
                    ],
                ),
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_function_result(
                            call_id="call_2",
                            result="USER DOC RESULT",
                        ),
                    ],
                ),
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_text(
                            "Final answer from the tool results.",
                        ),
                    ],
                ),
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_text(
                            "Final answer from the tool results.",
                            merge_mode="replace",
                        ),
                    ],
                ),
            ],
        ],
    )

    history = ConversationHistory([])
    history.add_message("user", "What is this project?")

    results = asyncio.run(
        _collect_async(
            assistant.process_input(
                history,
                username="tester",
                conversation_id="conversation-1",
            ),
        ),
    )

    assert results
    thoughts = [
        entry
        for entry in history
        if entry.metadata is not None and entry.metadata.get("title") == "🧠 Reasoning"
    ]
    assert len(thoughts) == 1
    assert thoughts[0].content == "I should check the project documentation."

    tool_entries = [
        entry
        for entry in history
        if entry.model_items and entry.model_items[0].get("type") == "function_call"
    ]
    assert len(tool_entries) == 2  # noqa: PLR2004
    assert {entry.model_items[0]["call_id"] for entry in tool_entries} == {
        "call_1",
        "call_2",
    }
    assert {entry.model_items[1]["output"] for entry in tool_entries} == {
        "README RESULT",
        "USER DOC RESULT",
    }
    call_1_entry = next(
        entry for entry in tool_entries if entry.model_items[0]["call_id"] == "call_1"
    )
    assert call_1_entry.model_items[0]["arguments"] == '{"documents": ["readme"]}'
    assert history[-1].content == "Final answer from the tool results."
    assert len(assistant._client.calls) == 1  # noqa: SLF001

    model_items = history.to_model_items()
    assert [item.get("type", "message") for item in model_items] == [
        "message",
        "function_call",
        "function_call_output",
        "function_call",
        "function_call_output",
        "message",
    ]


def test_process_input_executes_tools_through_maf(mock_searcher):
    """MAF's function-invocation loop runs the adapted TAIC tool."""
    assistant = Assistant(
        searcher=mock_searcher,
        openai_endpoint="https://test.openai.azure.com/openai/v1/",
        model="test-model",
    )
    assistant._client = ScriptedToolClient(  # noqa: SLF001
        [
            [
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_text_reasoning(
                            text="I should read the README.",
                        ),
                    ],
                ),
                ChatResponseUpdate(
                    role="assistant",
                    contents=[
                        Content.from_function_call(
                            call_id="call_1",
                            name="documentation",
                            arguments='{"documents": ["readme"]}',
                        ),
                    ],
                ),
            ],
            [
                ChatResponseUpdate(
                    role="assistant",
                    contents=[Content.from_text("Tool answer.")],
                ),
            ],
        ],
    )

    history = ConversationHistory([])
    history.add_message("user", "Read the README.")

    asyncio.run(
        _collect_async(
            assistant.process_input(
                history,
                username="tester",
                conversation_id="conversation-tools",
            ),
        ),
    )

    thoughts = [
        entry
        for entry in history
        if entry.metadata is not None and entry.metadata.get("title") == "🧠 Reasoning"
    ]
    assert len(thoughts) == 1
    assert thoughts[0].content == "I should read the README."

    tool_entries = [
        entry
        for entry in history
        if entry.model_items and entry.model_items[0].get("type") == "function_call"
    ]
    assert len(tool_entries) == 1
    assert "TAIC smart tools" in tool_entries[0].model_items[1]["output"]
    assert len(assistant._client.calls) == 2  # noqa: PLR2004, SLF001
    assert history[-1].content == "Tool answer."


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


def test_history_to_messages_preserves_tool_calls():
    """Persisted tool calls and results are converted back to MAF messages."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()
    history.start_tool_call(call_id="call_1", name="documentation", arguments="{}")
    history.finish_tool_call(call_id="call_1", result="result")

    messages = AssistantTurn.history_to_messages(history)

    assert [message.role for message in messages] == ["user", "assistant", "tool"]
    assert messages[1].contents[0].type == "function_call"
    assert messages[2].contents[0].type == "function_result"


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

    model_items = history.to_model_items()
    assert not any(
        item.get("role") == "assistant" and not item.get("content")
        for item in model_items
    )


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

    assert restored.to_model_items() == history.to_model_items()
    assert restored.to_gradio() == history.to_gradio()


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


def test_completion_time_is_rendered_but_not_sent_to_model():
    """Duration appears in the final display message, not the model input."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()
    history.add_assistant_text("The answer.")
    history.finish_turn()
    history.set_completion_time(12.34)

    display = history.to_gradio()[-1]
    assert display["content"].endswith("⏱️ Completed in 12.3s")
    assert history.to_model_items()[-1] == {
        "role": "assistant",
        "content": "The answer.",
    }


def test_storage_reads_legacy_display_ai_entries():
    """Legacy display/ai blobs remain readable."""
    history = ConversationHistory([
        {
            "display": {"role": "assistant", "content": "Old display message"},
            "ai": {"role": "assistant", "content": "Old display message"},
        },
    ])

    assert [entry.content for entry in history] == ["Old display message"]
    assert history.to_gradio()[0] == {
        "role": "assistant",
        "content": "Old display message",
    }


def test_storage_rejects_pre_0_3_flat_entries():
    """Flat role/content entries from before the canonical format are unsupported."""
    with pytest.raises(ValueError, match=r"pre-0\.3"):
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


def test_turn_keeps_reasoning_summary_parts_separate():
    """Reasoning summary parts share an item ID but have distinct indices."""
    history = ConversationHistory([])
    history.add_message("user", "Hello")
    history.begin_turn()
    turn = AssistantTurn(
        client=Mock(),
        tools=[],
        agent_id="test-agent",
        model="test-model",
        instructions="test",
        history=history,
        conversation_id="conversation-1",
        username="tester",
    )

    for index, text in enumerate(("First summary.", "Second summary.")):
        content = Content.from_text_reasoning(
            id="rs_1",
            text=text,
            merge_mode="replace",
            raw_representation=SimpleNamespace(
                item_id="rs_1",
                summary_index=index,
                content_index=None,
            ),
        )
        turn._apply_update(  # noqa: SLF001
            SimpleNamespace(contents=[content], text=None),
        )
    history.finish_turn()

    thoughts = [
        entry
        for entry in history
        if entry.metadata is not None and entry.metadata.get("title") == "🧠 Reasoning"
    ]
    assert len(thoughts) == 1
    assert thoughts[0].content == "First summary.\n\nSecond summary."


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


@patch("backend.assistant.Assistant.process_input")
def test_basic_conversation_flow(mock_process, mock_assistant):
    """Test basic conversation processing."""
    history = ConversationHistory([])
    history.add_message("user", "What is a safety factor?")

    # Mock the process_input to return a simple response
    mock_process.return_value = iter(
        [
            (history, history.to_gradio()),
        ],
    )

    # This would normally be called in the Gradio interface
    # For testing, we just verify the method exists and can be called
    assert hasattr(mock_assistant, "process_input")
    assert callable(mock_assistant.process_input)


def test_conversation_title_generation(mock_assistant):
    """Test conversation title generation."""
    history = ConversationHistory([])
    history.add_message("user", "Tell me about aviation safety")
    history.add_message("assistant", "Aviation safety is...")
    max_len = 100

    # Mock OpenAI response for title generation
    with patch.object(mock_assistant.openai_client, "responses") as mock_responses:
        mock_response = Mock()
        mock_response.output_text = "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Sed do eiusmod tempor incididunt ut labore et dolore magna."
        mock_responses.create.return_value = mock_response

        title = mock_assistant.provide_conversation_title(history)
        assert isinstance(title, str)
        assert len(title) > 0
        assert len(title) <= max_len


def test_history_format_validation():
    """Test that history format validation works."""
    # Valid format
    valid_history = [
        {
            "display": {"role": "user", "content": "Hello"},
            "ai": {"role": "user", "content": "Hello"},
        },
    ]
    history = ConversationHistory(valid_history)
    assert len(history) == 1

    # Invalid format should raise error
    with pytest.raises(ValueError, match=r"pre-0\.3"):
        ConversationHistory([{"invalid": "format"}])


def test_empty_history_processing_error(mock_assistant):
    """Test that processing empty history raises error."""
    history = ConversationHistory([])

    with pytest.raises(ValueError, match="history is empty"):
        asyncio.run(_collect_async(mock_assistant.process_input(history)))


@pytest.mark.skipif(
    not os.getenv("TEST_USE_REAL_SERVICES"),
    reason="Requires real services",
)
def test_real_assistant_initialization(mock_assistant):
    """Test that real Assistant initializes with actual dependencies."""
    assert mock_assistant.openai_client is not None
    assert mock_assistant.searcher is not None
    assert len(mock_assistant.tools) > 0


@pytest.mark.skipif(
    not os.getenv("TEST_USE_REAL_SERVICES"),
    reason="Requires real services",
)
def test_real_conversation_processing(mock_assistant):
    """Test actual conversation processing with real AI."""
    history = ConversationHistory([])
    history.add_message("user", "What is a safety factor in aviation?")

    # Process the input (this will make real API calls)
    results = asyncio.run(_collect_async(mock_assistant.process_input(history)))

    assert len(results) > 0
    final_history, gradio_messages = results[-1]
    assert len(final_history) > 1  # Should have user message + assistant response
    assert len(gradio_messages) > 1


@pytest.mark.skipif(
    not os.getenv("TEST_USE_REAL_SERVICES"),
    reason="Requires real services",
)
def test_basic_tool_use(mock_assistant):
    """Test basic tool usage."""
    history = ConversationHistory([])
    history.add_message(
        "user",
        "Use the search tool with query 'ATSB investigation' and list the top "
        "report IDs. You must call the tool.",
    )

    # Process the input (this will make real API calls)
    results = asyncio.run(_collect_async(mock_assistant.process_input(history)))

    assert len(results) > 0
    final_history, gradio_messages = results[-1]
    assert len(final_history) > 1  # Should have user message + assistant response
    assert len(gradio_messages) > 1
    # Check that a function call was made
    function_calls = [
        item
        for entry in final_history
        for item in entry.model_items
        if item.get("type") == "function_call"
    ]
    assert len(function_calls) > 0


@pytest.mark.skipif(
    not os.getenv("TEST_USE_REAL_SERVICES"),
    reason="Requires real services",
)
def test_real_title_generation(mock_assistant):
    """Test actual conversation title generation."""
    history = ConversationHistory([])
    history.add_message("user", "Tell me about runway safety")
    history.add_message("assistant", "Runway safety is crucial...")

    title = mock_assistant.provide_conversation_title(history)
    assert isinstance(title, str)
    assert len(title) > 0
    assert "runway" in title.lower() or "safety" in title.lower()
