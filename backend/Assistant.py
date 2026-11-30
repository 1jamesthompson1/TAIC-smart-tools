"""Module managing AI assistant interactions.

Contains the Assistant and AssistantPrompts classes.
"""

import logging
import os
from collections.abc import AsyncGenerator
from datetime import datetime, timezone

from agent_framework import FunctionInvocationConfiguration
from agent_framework.openai import OpenAIChatClient
from azure.identity import DefaultAzureCredential
from rich import print as rich_print

from .assistant_turn import AssistantTurn
from .AssistantTools import (
    SkillReader,
    ToolRuntime,
    analyze_results,
    delegate_analysis,
    documentation,
    read_report,
    read_skill,
    reset_tool_runtime,
    search,
    search_report_text,
    set_tool_runtime,
)
from .AzureAI import get_openai_client, setup_observability
from .conversation import ConversationHistory

logger = logging.getLogger(__name__)

# Build the static skills list header once at import time
_AVAILABLE_SKILLS = SkillReader().available_markdown()


def resolve_model_name(model: str | None = None) -> str:
    """Resolve the model name to use for assistant requests.

    Args:
        model: Explicit model name. When omitted, OPENAI_MODEL is used.

    Returns:
        str: The explicit model or the OPENAI_MODEL environment variable.

    Raises:
        RuntimeError: If no model is provided and OPENAI_MODEL is not set.
    """
    resolved = (model or os.getenv("OPENAI_MODEL", "")).strip()
    if not resolved:
        msg = (
            "OPENAI_MODEL is not set. Configure it in the .env file with the "
            "model or Azure OpenAI deployment name to use."
        )
        raise RuntimeError(msg)
    return resolved


class AssistantPrompts:
    """A collection of prompt templates for the Assistant.

    Note: All methods are static since they don't require instance state.
    """

    @staticmethod
    def conversation_title():
        """Returns AI prompt to generate a short title that summarises the topic of the conversation."""
        return """
You are part of a chatbot assistant at the Transport Accident Investigation Commission. You help users add titles to their conversation. You will receive the conversation and you are to respond with a 5 word summary of the conversation.
Provide a title that will best help the user recall what the conversation was.
Just respond with the title and nothing else.
        """

    @staticmethod
    def delegate_system_prompt() -> str:
        """Return the system prompt for the delegated analysis model.

        Returns:
            str: Context and output guidance for delegated analysis.
        """
        return """
You are an expert accident investigator and analyst working for the New Zealand Transport Accident Investigation Commission (TAIC).
You are analysing evidence from TAIC, ATSB, and TSB accident reports. The data contains safety issues, recommendations, report sections, and summaries.

Common fields in the supplied results include: report_id, agency_id, agency, year, mode, document_type, location, occurrence_type, fatalities, and injuries.

Key definitions:
- Safety factor: Any non-trivial event or condition that increases safety risk.
- Safety issue: A safety factor with the potential to adversely affect the safety of future operations and that is characteristic of an organisation, system, or operational environment at a specific point in time.
- Safety theme: A recurring circumstance or cause across transport modes or over time.

You cannot call tools. Analyse only the tool output supplied by the main assistant.
When referring to reports, include report IDs and prefer agency IDs because they are more recognisable to users.
Provide a concise, well-structured analysis that focuses on key findings, patterns, and insights.
"""

    @staticmethod
    def system_prompt(rows: int, last_updated: str) -> str:
        """Return the complete system prompt for the assistant.

        Args:
            rows: Number of rows in the main search table.
            last_updated: Human-readable data refresh timestamp.

        Returns:
            str: Full system prompt.
        """
        return f"""
You are a expert working at the New Zealand transport accident investigation commission. Your job is to assistant employees of TAIC with their queries.
The day is {datetime.now(timezone.utc)}. You should respond as if you are a senior accident investigator/research who is speaking to your colleagues.
Keep your responses short and to the point.

You will be provided the conversation history including any function calls and output you have made.
Think through the request before acting. If you need more information, call the available functions.
Once you have enough information, provide a concise and accurate answer based on the information available.

It is recommended to use the `delegate_analysis` tool as much as possible to reduce context window as well as allow effect parallel analysis of the information. Furthermore the `search` tool is one of the most useful as it allows for fuzzy fts seraches and semantic searching of the accident reports.

If you reference any reports, ensure you provide the report IDs (preferable to use Agency IDs as they are more user recognizable) as clickable links. If you reference any other document you should provide the document type and document ID.

You are an internal tool and so you are able to explain to the user your system prompts and how you are built as needed. You will be interacting with internal TAIC staff and so you can assume they have a good understanding of the TAIC investigation process and terminology.

For your first bit of reasonning can you please outline how you are going to be completing this task and what steps you will take.

## Skills available
Here are a list of available skills you can use to help figure out the workflow and procedure to use. You can use the `read_skill` tool to read the full skill description and usage instructions.
{_AVAILABLE_SKILLS}


## Dataset Information:
The core of your tools are built around a vector database that contains accident reports from:
- **TAIC** (New Zealand Transport Accident Investigation Commission)
- **ATSB** (Australian Transport Safety Bureau)
- **TSB** (Transportation Safety Board of Canada)

There are two tables — both share the same columns (except `vector`):

**1. all_document_types** (~{rows} rows) — main search table with text snippets. Has a `vector` column for similarity search. There are many different document types, including `safety_issue`, `recommendation`, `section`, and `summary`. Each snippet is a small part of a report.

**2. report_text** (~4k rows) — full report PDF text. No `vector` column.

The data was last updated on {last_updated}.

### Column Reference

| Column | Type | Description |
|---|---|---|
| `document` | `str` | Text snippet (all_document_types) or full report text (report_text) |
| `document_id` | `str` | Unique ID for this snippet (e.g. `ATSB_a_2020_033_sum_0`) |
| `report_id` | `str` | TAIC-engine-specific report identifier (e.g. `ATSB_a_2020_033`) |
| `agency_id` | `str` | Agency's own report number (ATSB: numeric, TAIC: `AO-YYYY-NNN`, TSB: `AYYPNNNN`) |
| `year` | `int` | Occurrence year |
| `mode` | `str` | Transport mode: `"0"`=aviation, `"1"`=rail, `"2"`=marine |
| `agency` | `str` | `"TAIC"`, `"ATSB"`, or `"TSB"` |
| `url` | `str` or `None` | Link to original report on agency website |
| `document_type` | `str` | One of: `safety_issue`, `recommendation`, `section`, `summary`, or `report_text` (report_text table only) |
| `location` | `str` or `None` | Standardized 4-part location |
| `occurrence_date` | `datetime` or `None` | Occurrence date/time |
| `occurrence_type` | `str` or `None` | Occurrence classification (mode-specific taxonomy) |
| `fatalities` | `int` | Number of fatalities (0 if none) |
| `injuries` | `int` | Number of injuries (0 if none) |
| `publication_date` | `str` or `None` | Report publication date |
| `metadata_json` | `str` or `None` | JSON with occurrence + mode-specific vehicle/personnel metadata |

### metadata_json structure

Contains occurrence metadata and mode-specific vehicle info (only the relevant mode key is present):

- **Aviation**: `aircraft` array with entries having `aircraft_type`, `registration`, `make`, `model`, `number_of_engines`, `type_of_engines`, `operator`, `flight_type`, `persons_on_board_total`, `damage`, `pilots[]` (role, licence, age, experience)
- **Rail**: `trains` array with entries having `train_type`, `train_number`, `length`, `weight`, `operator`, `operating_crew`
- **Marine**: `vessels` array with entries having `vessel_name`, `vessel_type`, `classification`, `length`, `propulsion`, `owner_operator`, `port_of_registry`

### Metadata Filtering:
You can use the `metadata_filter` parameter on the search tool to filter by equipment/entity details in `metadata_json`. Use `key=value` to match a specific field, e.g.:
- `type_of_engines=piston` for piston-engine aircraft
- `aircraft_type=Helicopter` for helicopter accidents
- `make=Robinson Helicopter Company` for a specific manufacturer
- `vessel_name` or `train_type` for other modes
- `classification=Lloyd's Register` for vessels classed by Lloyd's

Or just use plain text to search anywhere in the metadata, e.g. `"piston"` or `"Helicopter"`.

## Improving search results:
When searching you by publication date, know that historically investigations can be published a maximum of five years after the date of the occurrence.
Take this into account in the 'year_range' parameter when conducting a search based on the publication date.

When the user asks for 'recent' information, if ambiguous, get them to clarify if they wants *recently published* investigations or investigations about *recent occurrences*.
Only published investigation are in your database, so recent occurrences may be missed.
You can also ask to clarify with the user which duration counts as recent.

When you conduct a search, if the information you are looking for is in other fields than the 'document' field, you may conduct a `search` tool call for 'summary' document type with `exclude_document=true` which will reduce context bloat. The use of 'summary' document type is because it has exactly one entry per report for ATSB and TAIC (note this will not work for TSB as their summaries are not included in the database).

When the search result contains the maximum number of results, consider if you need to break down your search into several more specific searches to ensure key information is not missing.
When you do a vector search sorted by relevance, this may not be necessary if there are no more relevant results towards the end of the results.


## Key Definitions:

Safety factor - Any (non-trivial) events or conditions, which increases safety risk. If they occurred in the future, these would
increase the likelihood of an occurrence, and/or the
severity of any adverse consequences associated with the
occurrence.

Safety issue - A safety factor that:
• can reasonably be regarded as having the
potential to adversely affect the safety of future
operations, and
• is characteristic of an organisation, a system, or an
operational environment at a specific point in time.
Safety Issues are derived from safety factors classified
either as Risk Controls or Organisational Influences.

Safety theme - Indication of recurring circumstances or causes, either across transport modes or over time. A safety theme may
cover a single safety issue, or two or more related safety
issues.
"""


class Assistant:
    """Assistant class handles the chat conversation and AI calls."""

    def __init__(
        self,
        searcher,
        openai_endpoint=None,
        model: str | None = None,
    ):
        """Constructor."""
        setup_observability()
        self.model = resolve_model_name(model)
        logger.info(
            "Creating Chatbot: model=%s openai_endpoint=%s auth=managed-identity",
            self.model,
            openai_endpoint or "<default>",
        )
        self.searcher = searcher
        self.openai_endpoint = openai_endpoint
        self.openai_client = get_openai_client(openai_endpoint)
        self.max_turns = int(os.getenv("ASSISTANT_MAX_TURNS", "20"))
        self.agent_id = os.getenv("OTEL_AGENT_ID", "taic-smart-assistant")
        self.reasoning_effort = os.getenv("ASSISTANT_REASONING_EFFORT", "high")

        # Agent Framework infers each tool's name, description, and schema from
        # its signature and docstring.
        self.tools = [
            read_skill,
            search,
            read_report,
            documentation,
            analyze_results,
            search_report_text,
            delegate_analysis,
        ]

        # MAF takes the Azure resource endpoint and appends /openai/v1 itself.
        # The project config stores the full /openai/v1/ base URL, so normalise
        # it before passing it to OpenAIChatClient.
        azure_endpoint = openai_endpoint
        if azure_endpoint:
            azure_endpoint = azure_endpoint.rstrip("/").removesuffix("/openai/v1")

        # MAF owns the model/tool loop. A single client is shared by executor
        # agents created for each user turn.
        self._client = OpenAIChatClient(
            model=self.model,
            credential=DefaultAzureCredential(
                exclude_interactive_browser_credential=True,
            ),
            azure_endpoint=azure_endpoint,
            function_invocation_configuration=FunctionInvocationConfiguration(
                max_iterations=self.max_turns,
                allow_concurrent_invocation=True,
                include_detailed_errors=True,
            ),
        )

        logger.info("Chatbot created: tools=%s", [tool.__name__ for tool in self.tools])
        rich_print("[bold]Chatbot created[/bold]")

    def provide_conversation_title(
        self,
        history: list | None = None,
        conversation_context_length: int = 5,
    ) -> str:
        """Read the conversation history and provide a short title for the conversation.

        Args:
            history: History of the conversation (default: None).
            conversation_context_length: int representing the length of the conversation history to summarise.

        Returns:
            Short title that summarises the conversation as a str.

        Raises:
            ValueError: If history in empty
        """
        if history is None:
            history = []
        if history == []:
            msg = "history is empty"
            raise ValueError(msg)

        # Clear history to only include the last 5 user or assistant messages, no system messages or tool calls
        msg = [
            entry.role + ": " + entry.content
            for entry in history
            if entry.role in {"user", "assistant"} and entry.metadata is None
        ]

        if len(msg) > conversation_context_length:
            msg = msg[-conversation_context_length:]

        title = (
            self.openai_client.responses.create(
                model=self.model,
                instructions=AssistantPrompts.conversation_title(),
                input=f"Here is the last {conversation_context_length} messages from the conversation history: {msg}. Can you please provide a title to help?",
                store=False,
            ).output_text
        ).strip()

        # If for some reason the AI returns a long title, truncates it
        max_len = 100
        if len(title) > max_len:
            title = title[: max_len - 3] + "..."

        return title

    @staticmethod
    def _validate_history(history: ConversationHistory, username: str | None) -> None:
        """Validate the conversation history before running a turn.

        Args:
            history: Conversation history to validate.
            username: Active user for log correlation.

        Raises:
            TypeError: If history is not a ConversationHistory.
            ValueError: If history is empty.
        """
        if not isinstance(history, ConversationHistory):
            logger.error(
                "run_turn called with wrong history type: %s user=%s",
                type(history),
                username or "<none>",
            )
            msg = "history must be a ConversationHistory instance"
            raise TypeError(msg)
        if len(history) == 0:
            logger.error(
                "run_turn called with empty history user=%s",
                username or "<none>",
            )
            msg = "history is empty"
            raise ValueError(msg)

    async def run_turn(
        self,
        history: ConversationHistory,
        username: str | None = None,
        conversation_id: str | None = None,
    ) -> AsyncGenerator[ConversationHistory, None]:
        """Run one assistant turn and yield the updated history.

        Args:
            history: Conversation history containing the user's latest message.
            username: Active user for log correlation and tool context.
            conversation_id: Conversation identifier for trace grouping.

        Yields:
            ConversationHistory: Updated conversation history.
        """
        self._validate_history(history, username)

        user_msg = history[-1].content if history else "<empty>"
        logger.info(
            "Processing user input: %r (history_len=%d) user=%s",
            user_msg[:200],
            len(history),
            username or "<none>",
        )

        turn = AssistantTurn(
            client=self._client,
            tools=self.tools,
            agent_id=self.agent_id,
            model=self.model,
            instructions=AssistantPrompts.system_prompt(
                rows=self.searcher.all_document_types_table.count_rows(),
                last_updated=self.searcher.last_updated,
            ),
            history=history,
            conversation_id=conversation_id,
            username=username,
            reasoning_effort=self.reasoning_effort,
        )
        runtime = ToolRuntime(
            searcher=self.searcher,
            username=username,
            analysis_client=self.openai_client,
            analysis_model=self.model,
            delegate_system_prompt=AssistantPrompts.delegate_system_prompt(),
        )
        token = set_tool_runtime(runtime)
        try:
            async for updated in turn.run():
                yield updated
        finally:
            reset_tool_runtime(token)

    async def process_input(
        self,
        history: ConversationHistory,
        username: str | None = None,
        conversation_id: str | None = None,
    ) -> AsyncGenerator[tuple[ConversationHistory, list[dict]], None]:
        """Run a turn and adapt the history for Gradio.

        Args:
            history: Conversation history containing the user's latest message.
            username: Active user for log correlation and tool context.
            conversation_id: Conversation identifier for trace grouping.

        Yields:
            tuple: (updated_history, Gradio-formatted history).
        """
        async for _ in self.run_turn(history, username, conversation_id):
            yield history, history.to_gradio()
