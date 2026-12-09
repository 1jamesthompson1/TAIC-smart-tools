"""Plain functions that the AI assistant can use to search and read reports.

Agent Framework infers each tool's name, description, and JSON schema from the
function signature (``Annotated`` fields) and docstring. Per-turn dependencies
(searcher, user, delegated-analysis client) live in a :class:`ToolRuntime` held
in a ``ContextVar``, so concurrent user requests do not share state.
"""

from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from opentelemetry import context as otel_context
from opentelemetry import trace as otel_trace
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, Field, field_validator

from .result_analysis import AnalysisError, ResultAnalysis
from .searching import Searcher, SearchParams
from .usage import TokenUsage

if TYPE_CHECKING:
    import pandas as pd

logger = logging.getLogger(__name__)

_DELEGATE_AGENT_ID = "taic-delegated-analyst"
_DELEGATE_AGENT_NAME = "TAIC delegated analyst"
_TRACE_PREVIEW_CHARS = 2_000
MAX_DELEGATED_TOOL_CALLS = 5


@dataclass(frozen=True)
class ToolRuntime:
    """Dependencies scoped to one assistant turn."""

    searcher: Searcher
    username: str | None = None
    conversation_id: str | None = None
    analysis_client: Any | None = None
    analysis_model: str | None = None
    delegate_system_prompt: str | None = None


_RUNTIME: ContextVar[ToolRuntime | None] = ContextVar(
    "assistant_tool_runtime",
    default=None,
)


def set_tool_runtime(runtime: ToolRuntime) -> Token[ToolRuntime | None]:
    """Set the runtime for the current request/task.

    Args:
        runtime: Dependencies for this turn.

    Returns:
        Token: Token for restoring the previous runtime.
    """
    return _RUNTIME.set(runtime)


def reset_tool_runtime(token: Token[ToolRuntime | None]) -> None:
    """Restore the runtime that was active before ``set_tool_runtime``.

    Tokens are bound to the context that created them. Async generators can be
    finalised by a different asyncio task (for example when a streamed response
    is cancelled), in which case resetting the token would raise ``ValueError``.
    Clear the current context instead so an abandoned turn cannot leak its
    runtime.

    Args:
        token: Token returned by ``set_tool_runtime``.
    """
    try:
        _RUNTIME.reset(token)
    except ValueError:
        logger.debug("Tool runtime token belongs to a different context; clearing")
        _RUNTIME.set(None)


def current_runtime() -> ToolRuntime:
    """Return the runtime for the current request/task.

    Returns:
        ToolRuntime: Active runtime.

    Raises:
        RuntimeError: If a tool was called outside an assistant turn.
    """
    runtime = _RUNTIME.get()
    if runtime is None:
        msg = "Tool runtime is not set; tools must run inside an assistant turn"
        raise RuntimeError(msg)
    return runtime


@contextmanager
def use_tool_runtime(runtime: ToolRuntime):
    """Install a tool runtime for the duration of one turn.

    The runtime is carried in a ContextVar because the Agent Framework invokes
    tools with their schema-defined arguments only; there is no extra parameter
    through which a per-request runtime could be passed. The context manager
    makes the lifetime explicit and guarantees cleanup, including when a
    streamed run is cancelled and finalised in another context.

    Args:
        runtime: Dependencies for this turn.

    Yields:
        ToolRuntime: The installed runtime.
    """
    token = set_tool_runtime(runtime)
    try:
        yield runtime
    finally:
        reset_tool_runtime(token)


def current_username() -> str | None:
    """Return the active username for tool execution.

    Returns:
        str | None: Active username, if any.
    """
    runtime = _RUNTIME.get()
    return runtime.username if runtime is not None else None


def _execute_search(
    query: SearchQuery,
    *,
    username: str | None,
) -> tuple[SearchParams, pd.DataFrame, dict]:
    """Run a knowledge search using the shared query model.

    Args:
        query: Validated search parameters.
        username: User for log correlation.

    Returns:
        tuple: Parsed SearchParams, result DataFrame, and info dict.
    """
    params = query.to_search_params()
    results, info, _plots = current_runtime().searcher.knowledge_search(
        params,
        limit=query.limit,
        username=username,
        include_plots=False,
    )
    return params, results, info


class SearchQuery(BaseModel):
    """Structured search parameters shared by both search tools."""

    query: str = Field(
        default="",
        description="Search query. Empty string returns all results matching other filters.",
    )
    year_range: list[int] = Field(
        description="Year range [start, end]. Valid range 2000-current year.",
    )
    document_type: list[str] = Field(
        description="Filter by document type: safety_issue, recommendation, section, or summary.",
    )
    modes: list[str] = Field(
        description="Filter by mode: 0=aviation, 1=rail, 2=marine.",
    )
    agencies: list[str] = Field(
        description="Filter by agency: TAIC, ATSB, or TSB.",
    )
    search_type: Literal["fts", "vector"] | None = Field(
        default=None,
        description="Optional. fts for keyword matches, vector for semantic similarity. Omit for filter-only searches.",
    )
    limit: int = Field(
        default=150,
        description="Maximum search rows to retrieve. Default 150, maximum 5000.",
    )
    exclude_document: bool | None = Field(
        default=None,
        description="Drop the document column. Omit for the broad-search default.",
    )
    report_ids: list[str] | None = Field(
        default=None,
        description="Filter by report IDs (e.g. ['ATSB_a_2000_648']).",
    )
    agency_ids: list[str] | None = Field(
        default=None,
        description="Filter by agency IDs (e.g. ['AO-2000-003', '200002648']).",
    )
    location: str | None = Field(
        default=None,
        description="Filter by location text (e.g. 'Broome', 'Wellington').",
    )
    occurrence_type: list[str] | None = Field(
        default=None,
        description="Filter by occurrence type (e.g. 'Engine failure or malfunction').",
    )
    fatalities_range: list[int] | None = Field(
        default=None,
        description="Filter by fatalities range, e.g. [1, 10]. Use -1 for no upper bound.",
    )
    injuries_range: list[int] | None = Field(
        default=None,
        description="Filter by injuries range, e.g. [0, 5]. Use -1 for no upper bound.",
    )
    metadata_filter: str | None = Field(
        default=None,
        description="Filter metadata_json. 'key=value' targets a field; plain text searches the whole JSON.",
    )

    @field_validator("limit")
    @classmethod
    def _validate_limit(cls, value: int) -> int:
        """Clamp the result limit to a safe range.

        Args:
            value: Requested limit.

        Returns:
            int: Limit between 1 and 5000.
        """
        return max(1, min(int(value), 5000))

    @field_validator("year_range", "fatalities_range", "injuries_range")
    @classmethod
    def _validate_range(cls, value: list[int] | None) -> list[int] | None:
        """Require two-element ranges.

        Args:
            value: Requested range.

        Returns:
            list[int] | None: Validated range.

        Raises:
            ValueError: If the range does not contain exactly two values.
        """
        if value is not None and len(value) != 2:  # noqa: PLR2004
            msg = "Ranges must contain exactly two values: [start, end]"
            raise ValueError(msg)
        return value

    def resolved_exclude_document(self, *, broad_default: bool = True) -> bool:
        """Return whether document text should be omitted from results.

        Args:
            broad_default: Apply the broad-search default when the field is
                omitted. The search tool enables this; embedded analysis does
                not, because it needs document text for filtering.

        Returns:
            bool: Explicit value, or the applicable default.
        """
        if self.exclude_document is not None:
            return bool(self.exclude_document)
        if not broad_default:
            return False
        query = self.query.strip()
        return not query or self.limit >= 200  # noqa: PLR2004

    def to_search_params(self) -> SearchParams:
        """Build the LanceDB search parameters for this query.

        Returns:
            SearchParams: Normalised search parameters.
        """
        query = self.query.strip()
        search_type: Literal["fts", "vector"] | None = None
        if query:
            search_type = self.search_type or "fts"
        return SearchParams(
            query=query,
            search_type=search_type,
            year_range=tuple(self.year_range),
            document_type=self.document_type,
            modes=self.modes,
            agencies=self.agencies,
            location=self.location,
            occurrence_type=self.occurrence_type or [],
            fatalities_range=(
                tuple(self.fatalities_range) if self.fatalities_range else None
            ),
            injuries_range=(
                tuple(self.injuries_range) if self.injuries_range else None
            ),
            metadata_filter=self.metadata_filter,
            report_ids=self.report_ids or [],
            agency_ids=self.agency_ids or [],
        )


def _coerce_search_query(value: SearchQuery | dict[str, Any]) -> SearchQuery:
    """Return a SearchQuery from a model object or a mapping.

    Args:
        value: Search query model or mapping.

    Returns:
        SearchQuery: Validated query.
    """
    if isinstance(value, SearchQuery):
        return value
    return SearchQuery.model_validate(value)


class ToolCallInput(BaseModel):
    """One delegated tool call."""

    name: str = Field(
        description="Tool name to call (e.g. search, search_report_text, read_report).",
    )
    arguments: dict[str, Any] = Field(
        description="Arguments to pass to the tool.",
    )


def search(
    request: Annotated[
        SearchQuery,
        Field(
            description="Search parameters. Empty query returns all results matching the other filters.",
        ),
    ],
) -> str:
    """Search the all_document_types table (~145k rows) containing safety issues, recommendations, report sections, and summaries from TAIC, ATSB, and TSB.

    This is either FTS (keyword) or vector (semantic) search. Use search_type="fts" for keyword matches, search_type="vector" for semantic similarity.

    Use query="" (empty string) for filter-only searches — this returns all results matching the filters without a text relevance ranking.

    Document types:

    - safety_issue — AI extraction from report text + website scraping for ATSB post-2008. All agencies.
      TAIC: confident extraction. TSB: inferred from "findings as to risk". ATSB post-2008: scraped; pre-2008: best-effort.
    - recommendation — website scraping for TSB/TAIC; AI extraction for ATSB. All agencies.
      TSB/TAIC: scraped from websites. ATSB: AI extracted (confident); context/recipient/made fields are best-effort.
    - section — AI extraction. All agencies. Report text chunked by page/section from parsed PDF.
    - summary — website scraping. TAIC and ATSB only. Brief overviews from agency report webpages.

    For more quantitative analysis you might find that the analyze_results tool or the search_report_text tool are more useful. Particularly for metadata filtering (i.e counts of occurrences by aircraft types etc) using the search_report_text tool would be better.

    For counts, totals, or breakdowns, use `analyze_results` rather than retrieving rows and tallying them yourself. `search` results are a relevance-ranked sample, not a census.

    Context management: broad searches (empty query or limit >= 200) default to `exclude_document=true`, so only metadata and IDs are returned. Set `exclude_document=false` only when you need the document text. If you need to analyse more than about 100 matching documents, use `delegate_analysis` with this search as one of its tool calls instead of pulling all documents into the conversation.

    Examples:
    # Filter-only: find all helicopter safety issues since 2020
    search(request={"query": "", "year_range": [2020, 2026], "document_type": ["safety_issue"], "modes": ["0"], "agencies": ["TAIC", "ATSB", "TSB"], "metadata_filter": "aircraft_type=Helicopter"})

    # Filter-only: find all rail accidents since 2010
    search(request={"query": "", "year_range": [2010, 2023], "document_type": ["summary", "section"], "modes": ["1"], "agencies": ["TAIC", "ATSB"]})

    # Semantic search: find similar safety issues or recommendations
    search(request={"query": "operate its ships against international and domestic requirements", "search_type": "vector", "year_range": [2010, 2023], "document_type": ["safety_issue", "recommendation"], "modes": ["0"], "agencies": ["TAIC"]})

    # Filter with text: find helicopter accidents mentioning engine failure
    search(request={"query": "engine failure", "search_type": "fts", "year_range": [2020, 2026], "document_type": ["summary", "section"], "modes": ["0"], "agencies": ["TAIC", "ATSB", "TSB"], "metadata_filter": "aircraft_type=Helicopter"})

    # Filter-only by metadata: find piston-engine aircraft accidents
    search(request={"query": "", "year_range": [2000, 2023], "document_type": ["safety_issue", "section"], "modes": ["0"], "agencies": ["TAIC", "ATSB"], "metadata_filter": "type_of_engines=piston"})

    # Filter-only metadata lookup without document text (low overhead, returns more rows)
    search(request={"query": "", "year_range": [2000, 2026], "document_type": ["safety_issue", "recommendation"], "modes": ["0", "1", "2"], "agencies": ["TAIC", "ATSB", "TSB"], "exclude_document": True, "limit": 500})

    Returns:
        str: Markdown/HTML search results with report IDs, metadata, and
        optionally document text.
    """
    search_query = _coerce_search_query(request)
    exclude_document = search_query.resolved_exclude_document()
    username = current_username()

    tool_start = time.perf_counter()
    try:
        _search_params, results, info = _execute_search(
            search_query,
            username=username,
        )
    except Exception as e:
        elapsed = time.perf_counter() - tool_start
        logger.exception(
            "search failed user=%s query=%r",
            username or "<none>",
            search_query.query,
        )
        if isinstance(e, TimeoutError):
            return (
                f"Search timed out after {elapsed:.1f}s "
                f"(query={search_query.query!r}). "
                f"Vector embedding via Azure AI likely hung. Error: {e}"
            )
        return f"Search failed after {elapsed:.1f}s: {e}"

    summary = (
        f"**Search results:** {info.get('relevant_results', len(results))} "
        f"relevant out of {len(results)} total"
    )
    if info.get("info_message"):
        summary += f"\n_{info['info_message']}_"
    if exclude_document:
        summary += (
            "\n_document column excluded (exclude_document=true) — reduced context overhead. "
            "Set exclude_document=false if you need the document text; use delegate_analysis "
            "to analyse many documents._"
        )

    if "url" in results.columns:
        results = results.rename(columns={"url": "report_url"})

    results = results.drop(
        columns=[c for c in ["year", "agency", "report_id"] if c in results.columns],
    )
    if exclude_document and "document" in results.columns:
        results = results.drop(columns=["document"])

    md = results.to_html(index=False)
    return f"{summary}\n\n{md}"


def documentation(
    documents: Annotated[
        list[Literal["readme", "user-documentation"]],
        Field(
            description="Documents to retrieve: readme or user-documentation.",
            min_length=1,
        ),
    ],
) -> str:
    """Provides access to the smart tools platform documentation. This includes information about the project itself (github readme) and the user documentation (which provides information for users on how to use the webapp).

    Returns:
        str: The requested documentation text.
    """
    project_root = Path(__file__).parent.parent
    found_documents: list[str] = []

    if "readme" in documents:
        readme_path = project_root / "README.md"
        if readme_path.exists():
            found_documents.append(readme_path.read_text(encoding="utf-8"))
        else:
            found_documents.append("README file not found.")

    if "user-documentation" in documents:
        user_doc_paths = (
            project_root / "docs" / "user-guide" / "overview.md",
            project_root / "docs" / "user-guide" / "assistant.md",
            project_root / "docs" / "user-guide" / "search.md",
            project_root / "docs" / "user-guide" / "database.md",
        )
        user_docs = [
            path.read_text(encoding="utf-8") for path in user_doc_paths if path.exists()
        ]
        found_documents.append(
            "\n\n".join(user_docs)
            if user_docs
            else "User documentation files not found.",
        )

    return "\n\n".join(found_documents)


def analyze_results(  # noqa: PLR0911, PLR0913, PLR0917
    search: Annotated[
        SearchQuery,
        Field(
            description="Search parameters. Same model as the search tool request. The search runs inside this call.",
        ),
    ],
    fn: Annotated[
        Literal[
            "size",
            "count",
            "nunique",
            "sum",
            "mean",
            "median",
            "min",
            "max",
            "std",
        ],
        Field(description="Aggregation function. Use size for row counts."),
    ],
    column: Annotated[
        str | None,
        Field(
            description="Column to analyse. Required unless fn is size.",
        ),
    ] = None,
    by: Annotated[
        list[str] | None,
        Field(description="Optional group-by column(s). Omit for a single value."),
    ] = None,
    filters: Annotated[
        dict[str, Any] | None,
        Field(
            description="Optional filters. Values may be scalars, lists, or operator objects.",
        ),
    ] = None,
    distinct_by: Annotated[
        str | None,
        Field(
            description="Optional column to deduplicate on before calculating, e.g. report_id.",
        ),
    ] = None,
    limit: Annotated[
        int | None,
        Field(
            description="Maximum grouped rows. Default 50, max 200.",
        ),
    ] = None,
    round: Annotated[  # noqa: A002
        int | None,
        Field(
            description="Round numeric results to this many decimal places (0-6).",
        ),
    ] = None,
) -> str:
    """Run a search and calculate simple statistics on its results in one call.

    Use this for any count, total, or breakdown instead of retrieving search rows and
    tallying them yourself. Use `distinct_by="document_id"` to count safety issues and
    `distinct_by="report_id"` to count reports.

    Pass the same `search` object you would pass to the search tool, plus `fn` and
    `column` (except for fn="size"). The search is executed internally, so no prior
    search is required. Repeating a search is fine; it keeps tool state independent.

    If `by` is omitted you get one number; if `by` is provided you get one row per group.

    `fn` is one of: size, count, nunique, sum, mean, median, min, max, std. `size` counts rows and needs no column.
    Optional `filters` maps a column to a value, a list (match any), or an operator object such as
    {">": 0} or {"contains": "engine failure"}. Supported operators: ==, !=, >, >=, <, <=, in, not_in, contains.
    `contains` is case-insensitive and works on text columns.
    Optional `distinct_by` deduplicates rows before calculating, e.g. "report_id" to count each report once.
    Optional `round` rounds numbers and `limit` caps grouped rows (default 50, max 200).

    Useful columns: document, document_type, agency, mode, year, fatalities, injuries, report_id, occurrence_type, location.

    Examples:
    - Average fatalities per report: {"fn": "mean", "column": "fatalities", "distinct_by": "report_id"}
    - Average fatalities in fatal accidents: {"fn": "mean", "column": "fatalities", "filters": {"fatalities": {">": 0}}, "distinct_by": "report_id"}
    - Average fatalities in aviation: {"fn": "mean", "column": "fatalities", "filters": {"mode": "0"}}
    - Reports mentioning engine failure: {"fn": "size", "filters": {"document": {"contains": "engine failure"}}, "distinct_by": "report_id"}
    - Safety issues by agency: {"fn": "size", "by": ["agency"], "distinct_by": "document_id"}
    - Count by document type: {"fn": "size", "by": ["document_type"]}
    - Unique reports by agency: {"fn": "nunique", "column": "report_id", "by": ["agency"]}

    Returns:
        str: JSON-encoded statistics result or an error message.
    """
    username = current_username()
    if not isinstance(search, (SearchQuery, dict)):
        return (
            "A `search` object is required. Pass the same search parameters "
            "you would use with the search tool."
        )
    try:
        search_query = _coerce_search_query(search)
    except Exception as exc:  # noqa: BLE001
        return f"Invalid search parameters: {exc}"

    exclude_document = search_query.resolved_exclude_document(broad_default=False)

    params: dict[str, Any] = {"fn": fn}
    optional = {
        "column": column,
        "by": by,
        "filters": filters,
        "distinct_by": distinct_by,
        "limit": limit,
        "round": round,
    }
    params.update(
        {key: value for key, value in optional.items() if value is not None},
    )

    try:
        search_params, results, info = _execute_search(
            search_query,
            username=username,
        )
    except Exception as exc:
        logger.exception(
            "analyze_results search failed: user=%s search=%r",
            username or "<none>",
            search_query.model_dump(),
        )
        return f"Search failed: {type(exc).__name__}: {exc}"

    if results.empty:
        logger.info("analyze_results: empty search user=%s", username or "<none>")
        return "No search results matched the embedded search."

    if exclude_document and "document" in results.columns:
        results = results.drop(columns=["document"])

    logger.info(
        "analyze_results: user=%s fn=%r search=%r params=%r",
        username or "<none>",
        fn,
        search_query.model_dump(),
        params,
    )
    try:
        result = ResultAnalysis(
            results,
            document_excluded=exclude_document,
        ).run(params)
    except AnalysisError as exc:
        logger.warning(
            "analyze_results rejected: user=%s params=%r error=%s",
            username or "<none>",
            params,
            exc,
        )
        available = ", ".join(str(column) for column in results.columns)
        return f"Analysis error: {exc}\n\nAvailable columns: {available}"
    except Exception as exc:
        logger.exception(
            "analyze_results failed: user=%s params=%r",
            username or "<none>",
            params,
        )
        return f"Analysis failed ({type(exc).__name__}): {exc}"

    result["search"] = {
        "query": search_params.query,
        "total_results": info.get("total_results", len(results)),
        "relevant_results": info.get("relevant_results", len(results)),
    }
    return json.dumps(
        result,
        indent=2,
        ensure_ascii=False,
        allow_nan=False,
    )


def read_report(
    report_id: Annotated[
        str | None,
        Field(description="Report ID from search results."),
    ] = None,
    agency_id: Annotated[
        str | None,
        Field(description="Agency's own report ID."),
    ] = None,
) -> str:
    """Read the full text of a report from the report_text table (~4k rows). Provide report_id or agency_id.

    Returns:
        str: The report text or a not-found message.
    """
    username = current_username()
    report_id = report_id or ""
    agency_id = agency_id or ""

    logger.info(
        "read_report started: user=%s report_id=%r agency_id=%r",
        username or "<none>",
        report_id,
        agency_id,
    )

    if not report_id and not agency_id:
        logger.warning(
            "read_report missing identifier user=%s",
            username or "<none>",
        )
        return "Either report_id or agency_id must be provided."

    result = current_runtime().searcher.read_report(
        report_id=report_id or None,
        agency_id=agency_id or None,
        username=username,
    )

    if result is None:
        identifier = report_id or agency_id
        return f"No report found with '{identifier}'."

    return result


def search_report_text(  # noqa: PLR0913, PLR0917
    query: Annotated[
        str,
        Field(description="Keyword query to search in full report text."),
    ],
    year_range: Annotated[
        list[int] | None,
        Field(description="Year range [start, end]."),
    ] = None,
    modes: Annotated[
        list[str] | None,
        Field(description="Filter by mode: 0=aviation, 1=rail, 2=marine."),
    ] = None,
    agencies: Annotated[
        list[str] | None,
        Field(description="Filter by agency: TAIC, ATSB, or TSB."),
    ] = None,
    location: Annotated[
        str | None,
        Field(description="Filter by location text."),
    ] = None,
    occurrence_type: Annotated[
        list[str] | None,
        Field(description="Filter by occurrence type."),
    ] = None,
    fatalities_range: Annotated[
        list[int] | None,
        Field(description="Filter by fatalities range. Use -1 for no upper bound."),
    ] = None,
    injuries_range: Annotated[
        list[int] | None,
        Field(description="Filter by injuries range. Use -1 for no upper bound."),
    ] = None,
    metadata_filter: Annotated[
        str | None,
        Field(description="Filter metadata_json. 'key=value' or free text."),
    ] = None,
    limit: Annotated[
        int,
        Field(description="Maximum results to return. Default 250."),
    ] = 250,
) -> str:
    """Search the report_text table (~4k rows) using FTS to find relevant report IDs and agency IDs.

    This is useful for filtering: first search here to find which reports mention a topic, then pass the report_ids/agency_ids to the main search tool.

    Use this with keyword-only searches (FTS) — it does not support vector/semantic search.

    This is also very useful for filtering by metadata fields (e.g. aircraft type, engine type, occurrence type) to find relevant reports. As you can guarantee that each report is only listed once (unlike the main search tool which returns multiple rows per report), you can use this to get a concise list of reports for further analysis.

    Returns a concise list of report IDs and agency IDs with their matching text excerpts.

    Returns:
        str: Matching report rows and metadata.
    """
    username = current_username()
    limit = max(1, min(int(limit), 5000))
    logger.info(
        "search_report_text started: user=%s query=%r",
        username or "<none>",
        query,
    )
    params = SearchParams(
        query=query,
        search_type="fts",
        year_range=year_range or (2000, datetime.now(tz=timezone.utc).year),
        document_type=["report_text"],
        modes=modes or ["0", "1", "2"],
        agencies=agencies or ["TAIC", "ATSB", "TSB"],
        location=location,
        occurrence_type=occurrence_type or [],
        fatalities_range=fatalities_range,
        injuries_range=injuries_range,
        metadata_filter=metadata_filter,
    )

    results, _info = current_runtime().searcher.knowledge_search_report_text(
        params,
        limit=limit,
        username=username,
    )

    if results.empty:
        logger.info(
            "search_report_text completed: user=%s query=%r rows=0",
            username or "<none>",
            query,
        )
        return "No matching reports found in report_text table."

    summary = results[["report_id", "agency_id", "agency", "year"]].drop_duplicates()
    logger.info(
        "search_report_text completed: user=%s query=%r rows=%d reports=%d",
        username or "<none>",
        query,
        len(results),
        len(summary),
    )
    lines = [f"Found {len(results)} matches"]
    lines.append("")
    for _, row in summary.iterrows():
        lines.append(
            f"- report_id={row['report_id']}, agency_id={row['agency_id']}",
        )
    return "\n".join(lines)


class SkillReader:
    """Read investigator skill markdown files from a directory."""

    def __init__(self, directory: Path | None = None):
        """Store the skills directory.

        Args:
            directory: Skills directory. Defaults to the project ``skills/``.
        """
        self.directory = directory or Path(__file__).parent.parent / "skills"

    def available_markdown(self) -> str:
        """Return a markdown list of available skills and descriptions.

        Returns:
            str: Bullet list, or an empty string when there are no skills.
        """
        if not self.directory.exists():
            return ""

        skill_files = sorted(self.directory.glob("*.md"))
        if not skill_files:
            return ""

        lines: list[str] = []
        for skill_file in skill_files:
            content = skill_file.read_text(encoding="utf-8")
            name = skill_file.stem
            description = "No description available."
            if content.startswith("---"):
                parts = content.split("---", 2)
                if len(parts) >= 3:  # noqa: PLR2004
                    for line in parts[1].strip().split("\n"):
                        line = line.strip()  # noqa: PLW2901
                        if line.startswith("name:"):
                            name = line.split(":", 1)[1].strip().strip('"')
                        elif line.startswith("description:"):
                            description = line.split(":", 1)[1].strip().strip('"')
            lines.append(f"- **{name}** — {description}")
        return "\n".join(lines)

    def read(self, skill_name: str) -> str:
        """Read one skill by name.

        Returns:
            str: Skill body, or a human-readable error message.
        """
        if not skill_name:
            return "Please provide a skill_name parameter."
        if not isinstance(skill_name, str) or not self._is_valid_name(skill_name):
            return "Invalid skill name. Use a name like 'finding-previous-occurrences'."

        skill_name = skill_name.strip()
        skill_path = self._resolve(skill_name)
        if skill_path is None:
            content = self._find_by_frontmatter(skill_name)
            if content is not None:
                return content
            return f"Skill '{skill_name}' not found."

        content = skill_path.read_text(encoding="utf-8")
        body = self._strip_frontmatter(content)
        return body or content

    @staticmethod
    def _is_valid_name(skill_name: str) -> bool:
        """Return whether a skill name is safe to resolve."""
        return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", skill_name.strip()))

    @staticmethod
    def _strip_frontmatter(content: str) -> str:
        """Remove YAML frontmatter from markdown content.

        Returns:
            str: Markdown body without frontmatter.
        """
        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:  # noqa: PLR2004
                return parts[2].strip()
        return content

    def _resolve(self, skill_name: str) -> Path | None:
        """Resolve a skill name to a safe file inside the skills directory.

        Returns:
            Path | None: Safe path, or None when the name is invalid.
        """
        if not isinstance(skill_name, str):
            return None

        skill_name = skill_name.strip()
        if not self._is_valid_name(skill_name):
            return None

        skills_dir = self.directory.resolve()
        candidate = self.directory / f"{skill_name}.md"
        if candidate.is_symlink():
            return None

        resolved = candidate.resolve()
        try:
            resolved.relative_to(skills_dir)
        except ValueError:
            return None

        return resolved if resolved.is_file() else None

    def _find_by_frontmatter(self, skill_name: str) -> str | None:
        """Find a skill by its frontmatter name.

        Returns:
            str | None: Skill body, or None when no safe match exists.
        """
        skills_dir = self.directory.resolve()
        for skill_file in sorted(self.directory.glob("*.md")):
            if skill_file.is_symlink():
                continue
            resolved = skill_file.resolve()
            try:
                resolved.relative_to(skills_dir)
            except ValueError:
                continue
            if not resolved.is_file():
                continue

            content = resolved.read_text(encoding="utf-8")
            if not content.startswith("---"):
                continue
            parts = content.split("---", 2)
            if len(parts) < 3:  # noqa: PLR2004
                continue
            if any(
                line.strip() == f"name: {skill_name}"
                for line in parts[1].strip().split("\n")
            ):
                body = self._strip_frontmatter(content)
                return body or content
        return None


def read_skill(
    skill_name: Annotated[
        str,
        Field(
            description="Name of the skill to read (e.g. 'finding-previous-occurrences').",
        ),
    ],
) -> str:
    """Read the full content of a specific investigator skill for detailed guidance.

    Call with a skill name (e.g. 'finding-previous-occurrences') to get the complete instructions.

    You are not required to follow the skill guidance yet if it seems relevant to your current task or user question follow the provided instructions.

    Returns:
        str: Skill guidance or a not-found message.
    """
    return SkillReader().read(skill_name)


def _preview(value: Any, limit: int = _TRACE_PREVIEW_CHARS) -> str:
    """Return a bounded text preview for a trace attribute.

    Args:
        value: Value to stringify.
        limit: Maximum number of characters to keep.

    Returns:
        str: Preview text, with a truncation marker when needed.
    """
    text = str(value or "")
    if len(text) <= limit:
        return text
    return f"{text[:limit]}… ({len(text)} chars)"


def _record_usage(span: Any, usage: Any) -> dict[str, int]:
    """Attach GenAI token usage to a span.

    Args:
        span: Span to update.
        usage: Response usage object or mapping.

    Returns:
        dict[str, int]: Attributes that were recorded.
    """
    attributes = TokenUsage.from_openai_usage(usage).to_otel_attributes()
    for key, value in attributes.items():
        span.set_attribute(key, value)
    return attributes


def _normalise_delegated_args(
    tool_name: str,
    tool_args: dict[str, Any],
) -> tuple[dict[str, Any], str | None]:
    """Normalise arguments for a nested tool call.

    Args:
        tool_name: Tool being invoked.
        tool_args: Arguments supplied by the delegated caller.

    Returns:
        tuple: Effective arguments and an optional validation error.
    """
    if tool_name != "search":
        return tool_args, None

    request_payload = tool_args.get("request")
    if request_payload is None:
        request_payload = {
            key: value for key, value in tool_args.items() if key != "request"
        }
    if not isinstance(request_payload, dict):
        return tool_args, "search.request must be an object of search parameters"
    if "exclude_document" not in request_payload:
        # Delegation exists to analyse the result text, so include it unless
        # the caller explicitly asked for metadata only.
        request_payload["exclude_document"] = False
    return {"request": request_payload}, None


def _run_delegated_tool(
    index: int,
    tool_call: dict[str, Any],
    runtime: ToolRuntime,
    tracer: Any,
    parent_context: Any,
) -> tuple[int, str, dict[str, Any], Any, bool]:
    """Execute one nested tool call inside a delegated analysis span.

    Args:
        index: Position in the original tool-call list.
        tool_call: Name and arguments to execute.
        runtime: Tool runtime copied into the worker thread.
        tracer: OpenTelemetry tracer for nested spans.
        parent_context: Context of the delegated analysis span.

    Returns:
        tuple: Index, tool name, effective arguments, output, and failure flag.
    """
    tool_name = str(tool_call.get("name", ""))
    tool_args = dict(tool_call.get("arguments", {}))
    tool = _tool_by_name(tool_name)
    context_token = otel_context.attach(parent_context)
    failed = False
    output: Any = ""

    try:  # noqa: PLR1702
        with tracer.start_as_current_span(
            f"execute_tool {tool_name or 'unknown'}",
        ) as span:
            span.set_attribute("gen_ai.operation.name", "execute_tool")
            span.set_attribute("gen_ai.tool.name", tool_name or "unknown")
            span.set_attribute("gen_ai.tool.type", "function")
            span.set_attribute("taic.delegate.tool", value=True)
            span.set_attribute("taic.delegate.tool.index", index)

            started = time.perf_counter()
            try:
                with use_tool_runtime(runtime):
                    tool_args, argument_error = _normalise_delegated_args(
                        tool_name,
                        tool_args,
                    )
                    if not tool:
                        output = f"Error: Unknown tool '{tool_name}'"
                        failed = True
                        span.set_status(Status(StatusCode.ERROR, output))
                    elif argument_error:
                        output = f"Error: {argument_error}"
                        failed = True
                        span.set_status(Status(StatusCode.ERROR, output))
                    else:
                        try:
                            output = tool(**tool_args)
                        except Exception as e:  # noqa: BLE001
                            output = f"Error executing {tool_name}: {e}"
                            failed = True
                            span.record_exception(e)
                            span.set_status(Status(StatusCode.ERROR, str(e)))
            finally:
                span.set_attribute(
                    "taic.delegate.tool.duration_ms",
                    round((time.perf_counter() - started) * 1000, 2),
                )
                span.set_attribute(
                    "taic.delegate.tool.arguments",
                    _preview(json.dumps(tool_args, default=str)),
                )
                span.set_attribute(
                    "taic.delegate.tool.output.chars",
                    len(str(output or "")),
                )
                span.set_attribute(
                    "taic.delegate.tool.output.preview",
                    _preview(output),
                )
                span.set_attribute(
                    "taic.delegate.tool.status",
                    "error" if failed else "ok",
                )

            return index, tool_name, tool_args, output, failed
    finally:
        otel_context.detach(context_token)


def _run_delegated_chat(
    runtime: ToolRuntime,
    tracer: Any,
    system_prompt: str,
    input_text: str,
) -> tuple[Any, dict[str, int]]:
    """Call the delegated analysis model and record its chat span.

    Args:
        runtime: Tool runtime with the analysis client and model.
        tracer: OpenTelemetry tracer for the chat span.
        system_prompt: Instructions for the delegated analyst.
        input_text: Combined tool results and analysis instruction.

    Returns:
        tuple: Provider response and recorded usage attributes.
    """
    with tracer.start_as_current_span(
        f"chat {runtime.analysis_model}",
    ) as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.provider.name", "openai")
        span.set_attribute("gen_ai.request.model", runtime.analysis_model)
        span.set_attribute("gen_ai.agent.name", _DELEGATE_AGENT_NAME)
        span.set_attribute("gen_ai.agent.id", _DELEGATE_AGENT_ID)
        if runtime.conversation_id:
            span.set_attribute("gen_ai.conversation.id", runtime.conversation_id)
        span.set_attribute("taic.delegate_analysis", value=True)
        span.set_attribute("taic.delegate.input.chars", len(input_text))
        span.set_attribute(
            "taic.delegate.system_prompt.chars",
            len(system_prompt),
        )

        started = time.perf_counter()
        try:
            response = runtime.analysis_client.responses.create(
                model=runtime.analysis_model,
                instructions=system_prompt,
                input=input_text,
                store=False,
            )
        finally:
            span.set_attribute(
                "taic.delegate.chat.duration_ms",
                round((time.perf_counter() - started) * 1000, 2),
            )

        response_model = getattr(response, "model", None)
        if isinstance(response_model, str) and response_model:
            span.set_attribute("gen_ai.response.model", response_model)
        response_id = getattr(response, "id", None)
        if isinstance(response_id, str) and response_id:
            span.set_attribute("gen_ai.response.id", response_id)
        response_status = getattr(response, "status", None)
        if isinstance(response_status, str) and response_status:
            span.set_attribute("taic.delegate.response.status", response_status)

        usage_attributes = _record_usage(
            span,
            getattr(response, "usage", None),
        )
        output = getattr(response, "output_text", "") or ""
        span.set_attribute("taic.delegate.output.chars", len(output))
        span.set_attribute("taic.delegate.output.preview", _preview(output))

    return response, usage_attributes


def _run_delegated_tools(
    calls: list[dict[str, Any]],
    runtime: ToolRuntime,
    tracer: Any,
) -> tuple[list[str], list[str]]:
    """Run nested tool calls concurrently inside the delegated analysis span.

    Args:
        calls: Normalised tool calls.
        runtime: Tool runtime copied into worker threads.
        tracer: OpenTelemetry tracer for nested spans.

    Returns:
        tuple: Combined result blocks and names of failed tools.
    """
    results: list[str] = [""] * len(calls)
    failed_tools: list[str] = []
    parent_context = otel_context.get_current()
    with ThreadPoolExecutor(max_workers=len(calls)) as executor:
        futures = [
            executor.submit(
                _run_delegated_tool,
                i,
                call,
                runtime,
                tracer,
                parent_context,
            )
            for i, call in enumerate(calls)
        ]
        for future in as_completed(futures):
            i, tool_name, tool_args, output, failed = future.result()
            if failed:
                failed_tools.append(tool_name)
            results[i] = (
                f"## Tool: {tool_name}\n"
                f"Arguments: {json.dumps(tool_args, default=str)}\n\n"
                f"Output:\n{output}"
            )
    return results, failed_tools


def _tool_by_name(tool_name: str) -> Any | None:
    """Resolve a delegated tool name to its plain function.

    Returns:
        The tool function, or None when the name is unknown or not delegatable.
    """
    if tool_name not in DELEGATABLE_TOOL_NAMES:
        return None
    return TOOL_BY_NAME.get(tool_name)


def delegate_analysis(
    tool_calls: Annotated[
        list[ToolCallInput],
        Field(
            description="Tool calls to execute. Results are analysed together.",
            min_length=1,
            max_length=MAX_DELEGATED_TOOL_CALLS,
        ),
    ],
    instruction: Annotated[
        str,
        Field(
            description="Instructions for the analysis. Be specific about what to extract.",
        ),
    ],
) -> str:
    """Execute one or more tools and analyse their combined output with a separate AI.

    Useful when a search would return too much data for the conversation context. You specify tool calls
    (e.g. search, search_report_text, read_report) plus analysis instructions. The tools are executed,
    and their results are sent to a fresh AI that only sees that content.

    Use this for broad searches or more than about 100 result documents, especially when you need to
    read or classify the document text. Do not pull large result sets into the main conversation.
    For `search` calls, document text is included by default inside delegate_analysis unless
    `exclude_document=true` is set, because the delegated AI needs the text to analyse it.

    Examples:
    - delegate_analysis(tool_calls=[{"name": "search", "arguments": {"query": "engine failure helicopter", "limit": 50}}], instruction="Summarise the common safety themes...")
    - delegate_analysis(tool_calls=[{"name": "read_report", "arguments": {"report_id": "..."}}], instruction="List all safety issues")
    - Multiple: delegate_analysis(tool_calls=[{"name": "search", "arguments": {...}}, {"name": "search", "arguments": {...}}], instruction="Compare and contrast findings")

    Returns:
        str: The delegated analysis result.
    """
    if not tool_calls or not instruction:
        return "Both tool_calls and instruction are required."
    if len(tool_calls) > MAX_DELEGATED_TOOL_CALLS:
        return (
            f"Too many tool calls: delegate_analysis accepts at most "
            f"{MAX_DELEGATED_TOOL_CALLS}. Split the work into smaller calls."
        )
    runtime = current_runtime()
    if runtime.analysis_client is None or not runtime.analysis_model:
        return "Delegated analysis is not configured."

    calls = [
        call.model_dump() if isinstance(call, ToolCallInput) else call
        for call in tool_calls
    ]
    tool_names = [str(call.get("name", "unknown")) for call in calls]
    tracer = otel_trace.get_tracer("taic.assistant.delegated")
    started = time.perf_counter()

    with tracer.start_as_current_span(
        f"invoke_agent {_DELEGATE_AGENT_NAME}",
    ) as span:
        span.set_attribute("gen_ai.operation.name", "invoke_agent")
        span.set_attribute("gen_ai.agent.name", _DELEGATE_AGENT_NAME)
        span.set_attribute("gen_ai.agent.id", _DELEGATE_AGENT_ID)
        span.set_attribute("gen_ai.provider.name", "openai")
        span.set_attribute("gen_ai.request.model", runtime.analysis_model)
        if runtime.conversation_id:
            span.set_attribute("gen_ai.conversation.id", runtime.conversation_id)
        span.set_attribute("taic.delegate_analysis", value=True)
        span.set_attribute("taic.delegate.tool.count", len(calls))
        span.set_attribute("taic.delegate.tool.names", json.dumps(tool_names))
        span.set_attribute("taic.delegate.instruction.chars", len(instruction))
        span.set_attribute("taic.delegate.instruction", _preview(instruction))

        results, failed_tools = _run_delegated_tools(calls, runtime, tracer)
        combined_data = "\n\n---\n\n".join(results)
        input_text = (
            f"## Tool Results\n\n{combined_data}\n\n## Instructions\n\n{instruction}"
        )
        span.set_attribute("taic.delegate.input.chars", len(input_text))

        system_prompt = runtime.delegate_system_prompt or ""
        response, usage_attributes = _run_delegated_chat(
            runtime,
            tracer,
            system_prompt,
            input_text,
        )
        for key, value in usage_attributes.items():
            span.set_attribute(key, value)

        result = response.output_text or ""
        span.set_attribute("taic.delegate.output.chars", len(result))
        span.set_attribute("taic.delegate.output.preview", _preview(result))
        if not failed_tools:
            delegate_status = "ok"
        elif len(failed_tools) == len(calls):
            delegate_status = "error"
        else:
            delegate_status = "partial"
        span.set_attribute("taic.delegate.status", delegate_status)
        span.set_attribute("taic.delegate.error.count", len(failed_tools))
        if failed_tools:
            span.set_attribute(
                "taic.delegate.failed_tools",
                json.dumps(failed_tools),
            )
        span.set_attribute(
            "taic.delegate.duration_ms",
            round((time.perf_counter() - started) * 1000, 2),
        )

        logger.info(
            "Delegated analysis completed tools=%s duration=%.2fs "
            "input_tokens=%s output_tokens=%s result_chars=%d",
            ",".join(tool_names),
            time.perf_counter() - started,
            usage_attributes.get("gen_ai.usage.input_tokens"),
            usage_attributes.get("gen_ai.usage.output_tokens"),
            len(result),
        )

    return result


TOOLS = (
    read_skill,
    search,
    read_report,
    documentation,
    analyze_results,
    search_report_text,
    delegate_analysis,
)
TOOL_BY_NAME = {tool.__name__: tool for tool in TOOLS}
DELEGATABLE_TOOL_NAMES = frozenset(TOOL_BY_NAME) - {"delegate_analysis"}
