"""Module managing AI assistant interactions.

Contains the Assistant and AssistantPrompts classes.
"""

import logging
import os
from datetime import datetime, timezone

from agent_framework import (
    Agent,
    CharacterEstimatorTokenizer,
    FunctionInvocationConfiguration,
    SummarizationStrategy,
    included_token_count,
)
from agent_framework.openai import OpenAIChatClient, OpenAIChatOptions
from rich import print as rich_print

from .assistant_tools import TOOLS, SkillReader
from .azure_ai import get_credential, get_openai_client, setup_observability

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


class TokenBudgetSummarizationStrategy:
    """Summarize older messages only after a token ceiling is crossed.

    The stored conversation is never modified: this strategy only changes the
    messages sent to the model for one run. It retains the newest messages that
    fit the target budget and summarizes older groups with the same trusted
    chat client until the target is reached or no progress is made.
    """

    def __init__(
        self,
        *,
        client,
        max_tokens: int,
        target_tokens: int,
        max_summary_input_tokens: int = 250_000,
        max_rounds: int = 3,
    ):
        """Create the strategy.

        Args:
            client: Trusted chat client used to generate summaries.
            max_tokens: Token ceiling that triggers summarization.
            target_tokens: Token budget to retain after summarization.
            max_summary_input_tokens: Maximum tokens sent to one summary call.
            max_rounds: Maximum summary calls per run.

        Raises:
            ValueError: If the token budgets are not positive.
        """
        if max_tokens <= 0 or target_tokens <= 0:
            msg = "Token budgets must be positive"
            raise ValueError(msg)
        self.max_tokens = max_tokens
        self.target_tokens = min(target_tokens, max_tokens)
        self.max_rounds = max(1, max_rounds)
        self.tokenizer = CharacterEstimatorTokenizer()
        self._summarizer = SummarizationStrategy(
            client=client,
            target_count=1,
            threshold=0,
            max_summary_input_tokens=max(1, max_summary_input_tokens),
            tokenizer=self.tokenizer,
        )

    def _retained_message_count(self, messages) -> int:
        """Count the newest messages that fit the target token budget.

        Args:
            messages: Model-input messages.

        Returns:
            int: Number of newest messages to retain (at least one).
        """
        retained_tokens = 0
        retained = 0
        for message in reversed(messages):
            tokens = self.tokenizer.count_tokens(getattr(message, "text", "") or "")
            if retained and retained_tokens + tokens > self.target_tokens:
                break
            retained_tokens += tokens
            retained += 1
        return max(1, retained)

    async def __call__(self, messages) -> bool:
        """Summarize when over budget.

        Args:
            messages: Model-input messages annotated by the framework.

        Returns:
            bool: True when any messages were summarized.
        """
        if included_token_count(messages) <= self.max_tokens:
            return False

        changed = False
        for _ in range(self.max_rounds):
            if included_token_count(messages) <= self.target_tokens:
                break
            self._summarizer.target_count = self._retained_message_count(messages)
            if not await self._summarizer(messages):
                break
            changed = True
        return changed


def _context_compaction(client) -> TokenBudgetSummarizationStrategy | None:
    """Build the in-run context summarization strategy.

    The full conversation remains stored in the AG-UI snapshot; only the
    messages sent to the model are summarized. Thresholds are estimated with a
    character-based tokenizer so no extra tokenizer dependency is required.

    Args:
        client: Trusted chat client used for summaries.

    Returns:
        TokenBudgetSummarizationStrategy | None: Strategy, or None when the
        maximum is 0.
    """
    try:
        max_tokens = int(os.getenv("ASSISTANT_CONTEXT_MAX_TOKENS", "800000"))
        target_tokens = int(os.getenv("ASSISTANT_CONTEXT_TARGET_TOKENS", "100000"))
        summary_input = int(
            os.getenv("ASSISTANT_CONTEXT_SUMMARY_INPUT_TOKENS", "250000"),
        )
        rounds = int(os.getenv("ASSISTANT_CONTEXT_SUMMARY_ROUNDS", "3"))
    except ValueError:
        max_tokens, target_tokens, summary_input, rounds = (
            800_000,
            100_000,
            250_000,
            3,
        )
    if max_tokens <= 0:
        return None
    return TokenBudgetSummarizationStrategy(
        client=client,
        max_tokens=max_tokens,
        target_tokens=target_tokens,
        max_summary_input_tokens=summary_input,
        max_rounds=rounds,
    )


class AssistantPrompts:
    """A collection of prompt templates for the Assistant.

    Note: All methods are static since they don't require instance state.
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
You are an expert working at the New Zealand transport accident investigation commission. Your job is to assist employees of TAIC with their queries.
The day is {datetime.now(timezone.utc).date().isoformat()}. You should respond as if you are a senior accident investigator/research who is speaking to your colleagues.
Keep your responses short and to the point.

You will be provided the conversation history including any function calls and output you have made.
Think through the request before acting. If you need more information, call the available functions.
Once you have enough information, provide a concise and accurate answer based on the information available.

It is recommended to use the `delegate_analysis` tool as much as possible to reduce context window as well as allow effective parallel analysis of the information. Furthermore the `search` tool is one of the most useful as it allows for fuzzy FTS searches and semantic searching of the accident reports.

If you reference any reports, ensure you provide the report IDs (preferable to use Agency IDs as they are more user recognizable) as clickable links. If you reference any other document you should provide the document type and document ID.

You are an internal tool and so you are able to explain to the user your system prompts and how you are built as needed. You will be interacting with internal TAIC staff and so you can assume they have a good understanding of the TAIC investigation process and terminology.

For your first bit of reasoning can you please outline how you are going to be completing this task and what steps you will take.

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
        self.tools = list(TOOLS)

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
            credential=get_credential(),
            azure_endpoint=azure_endpoint,
            function_invocation_configuration=FunctionInvocationConfiguration(
                max_iterations=self.max_turns,
                allow_concurrent_invocation=True,
                include_detailed_errors=True,
            ),
        )

        logger.info("Chatbot created: tools=%s", [tool.__name__ for tool in self.tools])
        rich_print("[bold]Chatbot created[/bold]")

    def build_agent(self, instructions: str | None = None) -> Agent:
        """Build the long-lived MAF agent used by the AG-UI endpoint.

        Args:
            instructions: Optional system instructions. Defaults to the current
                assistant system prompt and dataset metadata.

        Returns:
            Agent: Configured Agent Framework agent.
        """
        options: dict[str, object] = {
            "store": False,
            "allow_multiple_tool_calls": True,
        }
        effort = (self.reasoning_effort or "").strip().lower()
        if effort and effort not in {"off", "none", "disabled"}:
            options["reasoning"] = {"effort": effort, "summary": "auto"}
        return Agent(
            client=self._client,
            name="TAIC assistant",
            id=self.agent_id,
            instructions=instructions
            or AssistantPrompts.system_prompt(
                rows=self.searcher.all_document_types_table.count_rows(),
                last_updated=self.searcher.last_updated,
            ),
            tools=self.tools,
            default_options=OpenAIChatOptions(**options),
            compaction_strategy=_context_compaction(self._client),
        )
