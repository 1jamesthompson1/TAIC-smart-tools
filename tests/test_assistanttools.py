"""Tests for the assistant_tools module."""

import asyncio
import contextvars
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import StatusCode

from backend import assistant_tools
from backend.assistant_tools import (
    SearchQuery,
    SkillReader,
    ToolCallInput,
    ToolRuntime,
    analyze_results,
    current_username,
    delegate_analysis,
    read_skill,
    reset_tool_runtime,
    search,
    set_tool_runtime,
)

SEARCH = {
    "query": "",
    "year_range": [2000, 2026],
    "document_type": ["section"],
    "modes": ["0"],
    "agencies": ["TAIC"],
}

TRACE_INPUT_TOKENS = 120
TRACE_OUTPUT_TOKENS = 30
TRACE_CACHED_TOKENS = 10
TRACE_REASONING_TOKENS = 5
DELEGATE_TOOL_COUNT = 2


@pytest.fixture
def analysis_df() -> pd.DataFrame:
    """Build a small search-results frame for analysis tests.

    Returns:
        pd.DataFrame: Search-like rows with varied columns.
    """
    return pd.DataFrame(
        {
            "document": [
                "engine failure",
                "fire",
                "engine failure",
                "collision",
                "fire",
            ],
            "document_id": ["d1", "d2", "d3", "d4", "d5"],
            "report_id": ["R1", "R2", "R3", "R4", "R5"],
            "agency_id": ["A1", "A1", "A2", "A3", "A3"],
            "year": [2020, 2021, 2020, 2022, 2022],
            "mode": ["0", "0", "1", "2", "2"],
            "agency": ["TAIC", "TAIC", "ATSB", "TSB", "TSB"],
            "document_type": [
                "safety_issue",
                "recommendation",
                "summary",
                "section",
                "summary",
            ],
            "location": ["A", "B", "C", "D", "E"],
            "occurrence_type": ["type1", "type2", "type3", "type4", "type5"],
            "fatalities": [0, 1, 2, 0, 3],
            "injuries": [1, 0, 2, 0, 1],
        },
    )


def _build_searcher(
    frame: pd.DataFrame,
    *,
    side_effect: Exception | None = None,
) -> Mock:
    """Build a mocked searcher for a result frame.

    Returns:
        Mock: The configured searcher.
    """
    searcher = Mock()
    if side_effect is not None:
        searcher.knowledge_search.side_effect = side_effect
    else:
        searcher.knowledge_search.return_value = (
            frame,
            {"total_results": len(frame), "relevant_results": len(frame)},
            {},
        )
    return searcher


def _configure_searcher(
    frame: pd.DataFrame,
    *,
    side_effect: Exception | None = None,
) -> Mock:
    """Configure the tool runtime with a mocked searcher.

    Returns:
        Mock: The configured searcher.
    """
    searcher = _build_searcher(frame, side_effect=side_effect)
    set_tool_runtime(ToolRuntime(searcher=searcher))
    return searcher


@pytest.fixture(autouse=True)
def analysis_searcher(analysis_df: pd.DataFrame):
    """Configure a searcher whose embedded search returns fixture rows.

    Yields:
        Mock: The configured searcher.
    """
    searcher = _build_searcher(analysis_df)
    token = set_tool_runtime(ToolRuntime(searcher=searcher))
    yield searcher
    reset_tool_runtime(token)


def _run(params: dict) -> dict:
    """Execute a statistics call and decode the JSON result.

    Returns:
        dict: Decoded analysis payload.
    """
    result = analyze_results(search=SEARCH, **params)
    return json.loads(result)


def _run_search(**kwargs) -> str:
    """Call the search tool with the shared nested request model.

    Returns:
        str: Tool output.
    """
    return search(SearchQuery(**kwargs))


def test_analyze_groupby_document_type():
    """Count rows by document type."""
    result = _run({"fn": "size", "by": ["document_type"]})

    assert result["matched_rows"] == 5  # noqa: PLR2004
    counts = {row["document_type"]: row["value"] for row in result["rows"]}
    assert counts == {
        "safety_issue": 1,
        "recommendation": 1,
        "summary": 2,
        "section": 1,
    }
    assert result["groups"] == 4  # noqa: PLR2004


def test_analyze_filter_unique_reports():
    """Filter by agency and count unique reports."""
    result = _run(
        {
            "fn": "nunique",
            "column": "report_id",
            "filters": {"agency": "TAIC"},
        },
    )

    assert result["value"] == 2  # noqa: PLR2004
    assert result["matched_rows"] == 2  # noqa: PLR2004


def test_analyze_groupby_year_size():
    """Group by year and count rows."""
    result = _run({"fn": "size", "by": ["year"]})

    assert {row["year"]: row["value"] for row in result["rows"]} == {
        2020: 2,
        2021: 1,
        2022: 2,
    }


def test_analyze_mean_fatalities():
    """Calculate the average fatalities."""
    result = _run({"fn": "mean", "column": "fatalities"})

    assert result["value"] == pytest.approx(1.2)
    assert result["matched_rows"] == 5  # noqa: PLR2004


def test_analyze_groupby_agency_nunique():
    """Group by agency and count unique reports."""
    result = _run(
        {
            "by": ["agency"],
            "fn": "nunique",
            "column": "report_id",
        },
    )

    assert {row["agency"]: row["value"] for row in result["rows"]} == {
        "TAIC": 2,
        "ATSB": 1,
        "TSB": 2,
    }


def test_analyze_groupby_mean_round():
    """Group by mode, average fatalities, and round the result."""
    result = _run(
        {
            "by": ["mode"],
            "fn": "mean",
            "column": "fatalities",
            "round": 1,
        },
    )

    assert {row["mode"]: row["value"] for row in result["rows"]} == {
        "0": 0.5,
        "1": 2.0,
        "2": 1.5,
    }


def test_analyze_mean_fatalities_with_filter():
    """Average fatalities for aviation only."""
    result = _run(
        {
            "fn": "mean",
            "column": "fatalities",
            "filters": {"mode": "0"},
        },
    )

    assert result["value"] == pytest.approx(0.5)
    assert result["matched_rows"] == 2  # noqa: PLR2004


def test_analyze_fatal_accidents():
    """Average fatalities among fatal accidents only."""
    result = _run(
        {
            "fn": "mean",
            "column": "fatalities",
            "filters": {"fatalities": {">": 0}},
            "distinct_by": "report_id",
        },
    )

    assert result["value"] == pytest.approx(2.0)
    assert result["matched_rows"] == 3  # noqa: PLR2004


def test_analyze_numeric_range_filter():
    """Combine two numeric comparisons on one column."""
    result = _run(
        {
            "fn": "mean",
            "column": "fatalities",
            "filters": {"fatalities": {">=": 1, "<": 3}},
        },
    )

    assert result["value"] == pytest.approx(1.5)
    assert result["matched_rows"] == 2  # noqa: PLR2004


def test_analyze_text_contains():
    """Count reports whose document text contains a phrase."""
    result = _run(
        {
            "fn": "size",
            "filters": {"document": {"contains": "ENGINE"}},
            "distinct_by": "report_id",
        },
    )

    assert result["value"] == 2  # noqa: PLR2004
    assert result["matched_rows"] == 2  # noqa: PLR2004


def test_analyze_deduplicates_reports():
    """Average fatalities counts each report once."""
    frame = pd.DataFrame(
        {
            "report_id": ["R1", "R1", "R2"],
            "fatalities": [2, 2, 0],
        },
    )
    _configure_searcher(frame)

    result = _run(
        {
            "fn": "mean",
            "column": "fatalities",
            "distinct_by": "report_id",
        },
    )

    assert result["value"] == pytest.approx(1.0)
    assert result["matched_rows"] == 2  # noqa: PLR2004


def test_analyze_document_excluded_warns():
    """Filtering on an excluded document column gives a loud message."""
    frame = pd.DataFrame({"report_id": ["R1"], "document": ["text"]})
    _configure_searcher(frame)

    result = analyze_results(
        search={**SEARCH, "exclude_document": True},
        fn="size",
        filters={"document": {"contains": "engine"}},
    )

    assert "Cannot filter on `document`" in result
    assert "exclude_document=true" in result


def test_analyze_runs_embedded_search(analysis_searcher: Mock):
    """Analysis performs its own search instead of reading global state."""
    _run({"fn": "size"})

    analysis_searcher.knowledge_search.assert_called_once()
    assert not hasattr(assistant_tools, "_last_results")


def test_analyze_limit_requires_grouping():
    """Reject limit when there is no group-by instead of ignoring it."""
    result = analyze_results(
        search=SEARCH,
        fn="mean",
        column="fatalities",
        limit=10,
    )

    assert "`limit` only applies when `by` is provided" in result


def test_analyze_rejects_column_with_size():
    """Reject a column when fn=size instead of silently ignoring it."""
    result = analyze_results(search=SEARCH, fn="size", column="report_id")

    assert "`column` is not used when fn='size'" in result


def test_analyze_rejects_excessive_limit():
    """Reject limit values above the cap instead of silently reducing them."""
    result = analyze_results(
        search=SEARCH,
        fn="size",
        by=["agency"],
        limit=500,
    )

    assert "`limit` cannot exceed 200" in result


def test_analyze_rejects_unknown_column():
    """Reject column names that are not part of the search results."""
    result = analyze_results(
        search=SEARCH,
        fn="mean",
        column="__import__('os')",
    )

    assert "Analysis error" in result
    assert "Unknown column" in result


def _search_results_frame() -> pd.DataFrame:
    """Build a minimal search-results frame.

    Returns:
        pd.DataFrame: One safety-issue row.
    """
    return pd.DataFrame(
        {
            "document": ["supervision issue"],
            "document_id": ["d1"],
            "report_id": ["R1"],
            "agency_id": ["A1"],
            "year": [2020],
            "mode": ["0"],
            "agency": ["TAIC"],
            "document_type": ["safety_issue"],
            "url": [None],
        },
    )


@pytest.mark.parametrize(
    ("query", "limit", "document_expected"),
    [
        ("", 150, False),
        ("supervision", 150, True),
        ("supervision", 500, False),
    ],
)
def test_search_defaults_exclude_document_for_broad_queries(
    query: str,
    limit: int,
    document_expected: bool,  # noqa: FBT001
):
    """Broad searches omit document text by default; narrow queries keep it."""
    _configure_searcher(_search_results_frame())

    result = _run_search(
        query=query,
        limit=limit,
        year_range=(2015, 2026),
        document_type=["safety_issue"],
        modes=["0"],
        agencies=["TAIC"],
    )

    assert ("supervision issue" in result) is document_expected


def test_search_explicit_exclude_document_override():
    """An explicit exclude_document=false keeps document text for broad searches."""
    _configure_searcher(_search_results_frame())

    result = _run_search(
        query="supervision",
        limit=500,
        exclude_document=False,
        year_range=(2015, 2026),
        document_type=["safety_issue"],
        modes=["0"],
        agencies=["TAIC"],
    )

    assert "supervision issue" in result
    assert "document column excluded" not in result


def test_search_failure_reports_original_error():
    """A failing search must not mask the cause with UnboundLocalError."""
    _configure_searcher(
        pd.DataFrame(),
        side_effect=ValueError("No field named safety_issue"),
    )

    result = _run_search(
        query="",
        year_range=(2020, 2025),
        document_type=["safety_issue"],
        modes=["0"],
        agencies=["TAIC"],
    )

    assert result.startswith("Search failed after")
    assert "No field named safety_issue" in result


def test_search_skips_plots_and_escapes_report_values():
    """Assistant searches skip Plotly work and never emit raw report HTML."""
    searcher = _configure_searcher(_search_results_frame())
    searcher.knowledge_search.return_value = (
        pd.DataFrame(
            {
                "document": ["<script>alert(1)</script>"],
                "agency_id": ["A1"],
                "url": ["https://example.com/<b>report</b>"],
            },
        ),
        {"total_results": 1, "relevant_results": 1},
        {},
    )

    result = _run_search(
        query="supervision",
        limit=150,
        exclude_document=False,
        year_range=(2015, 2026),
        document_type=["safety_issue"],
        modes=["0"],
        agencies=["TAIC"],
    )

    assert searcher.knowledge_search.call_args.kwargs["include_plots"] is False
    assert "<a href" not in result
    assert "&lt;script&gt;" in result
    assert "report_url" in result
    assert "https://example.com/" in result


def test_skill_reader_confined_to_skills_dir(tmp_path, monkeypatch):
    """SkillReader reads valid skills and rejects path traversal."""
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    (skills_dir / "good.md").write_text(
        "---\nname: good\n---\nGOOD CONTENT",
        encoding="utf-8",
    )
    reader = SkillReader(skills_dir)

    assert reader.read("good") == "GOOD CONTENT"
    assert "**good**" in reader.available_markdown()

    for skill_name in ("../outside", "/etc/passwd", "good.md"):
        result = reader.read(skill_name)
        assert result.startswith("Invalid skill name.")

    monkeypatch.setattr(assistant_tools, "SkillReader", lambda: reader)
    assert read_skill(skill_name="good") == "GOOD CONTENT"


@pytest.mark.skipif(
    os.getenv("TEST_USE_REAL_SERVICES", "").lower() != "true",
    reason="Requires real services",
)
def test_tool_execution_search(mock_searcher):
    """Test that search tool actually executes."""
    set_tool_runtime(ToolRuntime(searcher=mock_searcher))
    result = _run_search(
        query="safety factor",
        document_type=["safety_issue"],
        year_range=(2010, 2024),
        modes=["0", "1", "2"],
        agencies=["TAIC"],
        search_type="vector",
    )

    assert isinstance(result, str)
    assert len(result) > 0
    assert "table" in result.lower()  # Should return a html table


@pytest.mark.parametrize("as_model", [False, True])
def test_analyze_accepts_search_input(
    analysis_df: pd.DataFrame,
    *,
    as_model: bool,
):
    """Nested search input works as a model or a plain mapping."""
    _configure_searcher(analysis_df)
    search_value = SearchQuery(**SEARCH) if as_model else SEARCH

    result = analyze_results(
        search=search_value,
        fn="size",
        distinct_by="report_id",
    )

    assert json.loads(result)["value"] == 5  # noqa: PLR2004


def test_delegate_analysis_runs_plain_function():
    """Delegation resolves tool names to the module's plain functions."""
    client = Mock()
    client.responses.create.return_value.output_text = "Delegated summary"
    set_tool_runtime(
        ToolRuntime(
            searcher=Mock(),
            analysis_client=client,
            analysis_model="test-model",
            delegate_system_prompt="You are a delegated TAIC analyst.",
        ),
    )

    result = delegate_analysis(
        tool_calls=[
            ToolCallInput(
                name="documentation",
                arguments={"documents": ["readme"]},
            ),
        ],
        instruction="Summarize",
    )

    assert result == "Delegated summary"
    call = client.responses.create.call_args.kwargs
    assert "TAIC smart tools" in call["input"]
    assert call["instructions"] == "You are a delegated TAIC analyst."


def test_delegate_analysis_rejects_too_many_tool_calls():
    """Delegation refuses more than the configured tool-call limit."""
    calls = [
        ToolCallInput(
            name="documentation",
            arguments={"documents": ["readme"]},
        )
        for _ in range(assistant_tools.MAX_DELEGATED_TOOL_CALLS + 1)
    ]

    result = delegate_analysis(tool_calls=calls, instruction="Summarize")

    assert "Too many tool calls" in result
    assert str(assistant_tools.MAX_DELEGATED_TOOL_CALLS) in result


def test_delegate_analysis_traces_agent_tool_and_chat_spans(monkeypatch):
    """Delegation emits an invoke_agent span with tool and chat children."""
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(
        assistant_tools.otel_trace,
        "get_tracer",
        provider.get_tracer,
    )

    usage = SimpleNamespace(
        input_tokens=TRACE_INPUT_TOKENS,
        output_tokens=TRACE_OUTPUT_TOKENS,
        input_tokens_details=SimpleNamespace(cached_tokens=TRACE_CACHED_TOKENS),
        output_tokens_details=SimpleNamespace(
            reasoning_tokens=TRACE_REASONING_TOKENS,
        ),
    )
    response = SimpleNamespace(
        id="resp-1",
        model="test-model",
        status="completed",
        output_text="Delegated summary",
        usage=usage,
    )
    client = Mock()
    client.responses.create.return_value = response
    set_tool_runtime(
        ToolRuntime(
            searcher=Mock(),
            conversation_id="11111111-1111-1111-1111-111111111111",
            analysis_client=client,
            analysis_model="test-model",
            delegate_system_prompt="You are a delegated TAIC analyst.",
        ),
    )

    result = delegate_analysis(
        tool_calls=[
            ToolCallInput(
                name="documentation",
                arguments={"documents": ["readme"]},
            ),
            ToolCallInput(name="not_a_tool", arguments={}),
        ],
        instruction="Summarize",
    )

    assert result == "Delegated summary"
    spans = {span.name: span for span in exporter.get_finished_spans()}
    parent = spans["invoke_agent TAIC delegated analyst"]
    assert parent.parent is None
    assert parent.attributes["gen_ai.operation.name"] == "invoke_agent"
    assert parent.attributes["gen_ai.agent.id"] == "taic-delegated-analyst"
    assert (
        parent.attributes["gen_ai.conversation.id"]
        == "11111111-1111-1111-1111-111111111111"
    )
    assert parent.attributes["taic.delegate.tool.count"] == DELEGATE_TOOL_COUNT
    assert parent.attributes["taic.delegate.status"] == "partial"
    assert parent.attributes["taic.delegate.error.count"] == 1
    assert parent.attributes["gen_ai.usage.input_tokens"] == TRACE_INPUT_TOKENS

    tool_span = spans["execute_tool documentation"]
    assert tool_span.parent.span_id == parent.context.span_id
    assert tool_span.attributes["taic.delegate.tool.status"] == "ok"
    assert tool_span.attributes["taic.delegate.tool.output.chars"] > 0

    failed_span = spans["execute_tool not_a_tool"]
    assert failed_span.parent.span_id == parent.context.span_id
    assert failed_span.attributes["taic.delegate.tool.status"] == "error"
    assert failed_span.status.status_code == StatusCode.ERROR

    chat_span = spans["chat test-model"]
    assert chat_span.parent.span_id == parent.context.span_id
    assert chat_span.attributes["gen_ai.usage.input_tokens"] == TRACE_INPUT_TOKENS
    assert chat_span.attributes["gen_ai.usage.output_tokens"] == TRACE_OUTPUT_TOKENS
    assert (
        chat_span.attributes["gen_ai.usage.cache_read.input_tokens"]
        == TRACE_CACHED_TOKENS
    )
    assert (
        chat_span.attributes["gen_ai.usage.reasoning.output_tokens"]
        == TRACE_REASONING_TOKENS
    )
    assert chat_span.attributes["gen_ai.agent.name"] == "TAIC delegated analyst"
    assert chat_span.attributes["taic.delegate.output.chars"] > 0

    provider.shutdown()


def test_tool_runtime_is_isolated_between_tasks():
    """Concurrent turns keep separate usernames and services."""

    async def run_turn(username: str) -> str | None:
        token = set_tool_runtime(ToolRuntime(searcher=Mock(), username=username))
        try:
            await asyncio.sleep(0)
            return current_username()
        finally:
            reset_tool_runtime(token)

    async def run_concurrently():
        return await asyncio.gather(run_turn("alice"), run_turn("bob"))

    assert asyncio.run(run_concurrently()) == ["alice", "bob"]


def test_reset_tool_runtime_tolerates_token_from_another_context():
    """A cancelled turn finalised in another context must not raise."""
    token = set_tool_runtime(ToolRuntime(searcher=Mock(), username="alice"))
    other_context = contextvars.copy_context()

    other_context.run(reset_tool_runtime, token)

    assert other_context.run(current_username) is None
    # The original context can still restore its own runtime.
    reset_tool_runtime(token)
