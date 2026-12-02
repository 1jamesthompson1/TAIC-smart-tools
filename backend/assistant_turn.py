"""Agent Framework turn execution.

``AssistantTurn`` owns one MAF agent run and writes its streamed reasoning,
tool calls, and text directly into a :class:`ConversationHistory`. The history
is the UI-agnostic boundary; Gradio only converts it at the end with
``to_gradio()``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from agent_framework import Agent, Content, Message
from agent_framework.openai import OpenAIChatClient, OpenAIChatOptions
from opentelemetry import trace as otel_trace
from opentelemetry.context import Context
from opentelemetry.trace import Status, StatusCode

from .version import get_display_version, get_environment_name

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Iterator

    from .conversation import ConversationHistory

logger = logging.getLogger(__name__)


def _hash_identifier(value: str | None) -> str:
    """Return a short, non-reversible identifier for trace attributes.

    Args:
        value: Username or other identifier.

    Returns:
        str: Stable hash, or ``"anonymous"`` when no value is supplied.
    """
    if not value:
        return "anonymous"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _reasoning_item_id(content: Any) -> str | None:
    """Return the provider reasoning item ID for a streamed content chunk.

    Args:
        content: MAF content item.

    Returns:
        str | None: Stable reasoning item ID, if the provider supplied one.
    """
    item_id = getattr(content, "id", None)
    raw = getattr(content, "raw_representation", None)
    raw_item_id = getattr(raw, "item_id", None) or getattr(raw, "id", None)
    base_id = item_id or raw_item_id
    if not base_id:
        return None

    # A reasoning item can contain multiple summary/content parts. OpenAI uses
    # one item_id for all parts, so include the part index in our display key.
    part_index = getattr(raw, "summary_index", None)
    if part_index is None:
        part_index = getattr(raw, "content_index", None)
    if part_index is None:
        return str(base_id)
    return f"{base_id}:{part_index}"


class AssistantTurn:
    """Run one MAF agent turn and update the conversation history."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        client: OpenAIChatClient,
        tools: list[Any],
        agent_id: str,
        model: str,
        instructions: str,
        history: ConversationHistory,
        conversation_id: str | None,
        username: str | None,
        reasoning_effort: str | None = "medium",
    ):
        """Store the inputs for one turn.

        Args:
            client: Shared MAF chat client.
            tools: Function tools bound to the active user.
            agent_id: Agent ID used in telemetry and Foundry.
            model: Model/deployment name for trace attributes.
            instructions: Executor system prompt.
            history: Conversation history to update.
            conversation_id: Conversation identifier for trace grouping.
            username: Active user for trace attributes.
            reasoning_effort: Reasoning effort, or "off" to disable summaries.
        """
        self.client = client
        self.tools = tools
        self.agent_id = agent_id
        self.model = model
        self.instructions = instructions
        self.history = history
        self.messages = self.history_to_messages(history)
        self.conversation_id = conversation_id
        self.username = username
        self.reasoning_effort = reasoning_effort
        self.history_length = len(history)
        self._saw_text = False

    @staticmethod
    def history_to_messages(history: ConversationHistory) -> list[Message]:
        """Convert persisted display history to Agent Framework messages.

        Args:
            history: Conversation history with a ``to_model_items()`` method.

        Returns:
            list[Message]: Messages including prior tool calls and results.
        """
        messages: list[Message] = []
        for item in history.to_model_items():
            item_type = item.get("type")
            if item_type == "function_call":
                call_id = item.get("call_id") or item.get("id") or ""
                if not call_id:
                    continue
                messages.append(
                    Message(
                        "assistant",
                        [
                            Content.from_function_call(
                                call_id=call_id,
                                name=item.get("name") or "tool",
                                arguments=item.get("arguments"),
                            ),
                        ],
                    ),
                )
            elif item_type == "function_call_output":
                call_id = item.get("call_id") or ""
                if not call_id:
                    continue
                messages.append(
                    Message(
                        "tool",
                        [
                            Content.from_function_result(
                                call_id=call_id,
                                result=item.get("output"),
                            ),
                        ],
                    ),
                )
            else:
                role = item.get("role", "user")
                content = item.get("content", "")
                messages.append(
                    Message(role, [Content.from_text(str(content or ""))]),
                )
        return messages

    def _chat_options(self) -> OpenAIChatOptions:
        """Build per-turn OpenAI Responses options.

        Returns:
            OpenAIChatOptions: Stateless options with reasoning summaries when enabled.
        """
        options: dict[str, Any] = {
            "store": False,
            "allow_multiple_tool_calls": True,
        }
        effort = (self.reasoning_effort or "").strip().lower()
        if effort and effort not in {"off", "none", "disabled"}:
            options["reasoning"] = {
                "effort": effort,
                "summary": "auto",
            }
        return OpenAIChatOptions(**options)

    def _build_agent(self) -> Agent:
        """Create the executor agent for this turn.

        Returns:
            Agent: Configured Agent Framework executor.
        """
        return Agent(
            client=self.client,
            name="TAIC assistant",
            id=self.agent_id,
            instructions=self.instructions,
            tools=self.tools,
            default_options=self._chat_options(),
        )

    def _apply_update(self, update: Any) -> bool:  # noqa: C901, PLR0912
        """Write one MAF stream update into the conversation history.

        Args:
            update: ``AgentResponseUpdate`` from ``agent.run(..., stream=True)``.

        Returns:
            bool: True when the history changed.
        """
        text_contents: list[Any] = []
        changed = False
        for content in getattr(update, "contents", None) or []:
            content_type = getattr(content, "type", None)
            if content_type == "text_reasoning":
                text = getattr(content, "text", None)
                if text:
                    self.history.add_reasoning(
                        text,
                        item_id=_reasoning_item_id(content),
                        replace=getattr(content, "merge_mode", None) == "replace",
                    )
                    changed = True
            elif content_type == "function_call":
                arguments = getattr(content, "arguments", None) or ""
                if isinstance(arguments, dict):
                    arguments = json.dumps(arguments, default=str)
                self.history.start_tool_call(
                    call_id=getattr(content, "call_id", None),
                    name=getattr(content, "name", None) or "tool",
                    arguments=arguments,
                )
                changed = True
            elif content_type == "function_result":
                result = getattr(content, "result", None)
                self.history.finish_tool_call(
                    call_id=getattr(content, "call_id", None),
                    result=str(result) if result is not None else None,
                )
                changed = True
            elif content_type == "text":
                text_contents.append(content)

        if text_contents:
            replacement = [
                content
                for content in text_contents
                if getattr(content, "merge_mode", None) == "replace"
            ]
            if replacement:
                text = "".join(
                    getattr(content, "text", "") or "" for content in replacement
                )
                self.history.add_assistant_text(text, replace=True)
            else:
                text = "".join(
                    getattr(content, "text", "") or "" for content in text_contents
                )
                if text:
                    self.history.add_assistant_text(text)
            self._saw_text = True
            changed = True
        else:
            text = getattr(update, "text", None)
            if text:
                self.history.add_assistant_text(text)
                self._saw_text = True
                changed = True

        return changed

    async def _stream_updates(self) -> AsyncGenerator[None, None]:
        """Run the agent stream and apply each update to history.

        Yields:
            None: A signal that the history changed.
        """
        agent = self._build_agent()
        stream = agent.run(self.messages, stream=True)
        async for update in stream:
            if self._apply_update(update):
                yield
        final = await stream.get_final_response()
        if not self._saw_text and final.text:
            self.history.add_assistant_text(final.text)
            self._saw_text = True
            yield

    async def run(self) -> AsyncGenerator[ConversationHistory, None]:
        """Run the agent and yield the history after each change.

        Yields:
            ConversationHistory: Updated conversation history.
        """
        started = time.perf_counter()
        self.history.begin_turn()
        with self._turn_span() as span:
            try:
                async for _ in self._stream_updates():
                    yield self.history
            except Exception as e:
                logger.exception(
                    "Assistant run failed user=%s",
                    self.username or "<none>",
                )
                span.record_exception(e)
                span.set_status(Status(StatusCode.ERROR, str(e)))
                self.history.add_message(
                    "assistant",
                    "I hit an error while working on that request. "
                    "Please try again; if it keeps happening, contact support.",
                )
            self.history.finish_turn()
            self.history.set_completion_time(time.perf_counter() - started)
            yield self.history

    @contextmanager
    def _turn_span(self) -> Iterator[Any]:
        """Create the root span for one user turn.

        Yields:
            Any: The active OpenTelemetry span.
        """
        tracer = otel_trace.get_tracer("taic.assistant")
        environment = get_environment_name()
        version = get_display_version()
        # Start a new trace for the turn so App Insights operation_Name is
        # the deployment environment rather than the Gradio HTTP route.
        # Evals set TAIC_TRACE_ROOT=0 so the turn joins Promptfoo's trace.
        root_context = None if os.getenv("TAIC_TRACE_ROOT", "1") == "0" else Context()
        with tracer.start_as_current_span(environment, context=root_context) as root:
            root.set_attribute("deployment.environment", environment)
            root.set_attribute("service.version", version)
            with tracer.start_as_current_span("taic.turn") as span:
                span.set_attribute("gen_ai.operation.name", "chat")
                span.set_attribute("gen_ai.agent.name", "TAIC assistant")
                span.set_attribute("gen_ai.agent.id", self.agent_id)
                span.set_attribute("gen_ai.provider.name", "openai")
                span.set_attribute("gen_ai.conversation.id", self.conversation_id or "")
                span.set_attribute("enduser.pseudo.id", _hash_identifier(self.username))
                span.set_attribute("taic.history.length", self.history_length)
                span.set_attribute("taic.model", self.model)
                yield span
