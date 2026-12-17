"""Tests for token usage aggregation and public list-price costs."""

from __future__ import annotations

import io
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

from backend.admin import telemetry
from backend.admin.telemetry import TraceQueryError
from backend.usage import NZD_PER_USD, calculate_cost

INPUT_TOKENS_BASE = 200_000
OUTPUT_TOKENS_BASE = 100_000
LUNA_INPUT_COST = 0.02
LUNA_OUTPUT_COST = 0.05
LUNA_TOTAL_COST = 0.07
CACHED_WRITE_COST = 0.0169
INPUT_TOKENS = 1200
OUTPUT_TOKENS = 300
TOTAL_TOKENS = 1500
CACHED_TOKENS = 100
REASONING_TOKENS = 50
SMALL_INPUT_TOKENS = 10


def test_cost_uses_public_gpt6_luna_rates():
    """A million input and output tokens match the public list price."""
    usage = {
        "input_tokens": INPUT_TOKENS_BASE,
        "output_tokens": OUTPUT_TOKENS_BASE,
        "total_tokens": INPUT_TOKENS_BASE + OUTPUT_TOKENS_BASE,
    }

    cost = calculate_cost(usage, model="gpt-6-luna")

    assert cost["available"] is True
    assert cost["input_cost_usd"] == pytest.approx(LUNA_INPUT_COST)
    assert cost["output_cost_usd"] == pytest.approx(LUNA_OUTPUT_COST)
    assert cost["total_cost_usd"] == pytest.approx(LUNA_TOTAL_COST)


@pytest.mark.parametrize(
    ("model", "input_rate", "output_rate", "cached_rate", "write_rate"),
    [
        ("gpt-6.1-terra", 1.00, 5.00, 0.05, 1.25),
        ("gpt-6.2-sol", 2.00, 10.00, 0.10, 2.50),
    ],
)
def test_cost_supports_terra_and_sol(
    model,
    input_rate,
    output_rate,
    cached_rate,
    write_rate,
):
    """Each supported model resolves to its own public list price."""
    usage = {"input_tokens": 100_000, "output_tokens": 100_000}

    cost = calculate_cost(usage, model=model)

    assert cost["pricing_model"] == model
    assert cost["input_cost_per_million"] == pytest.approx(input_rate)
    assert cost["output_cost_per_million"] == pytest.approx(output_rate)
    assert cost["cached_input_cost_per_million"] == pytest.approx(cached_rate)
    assert cost["cache_write_cost_per_million"] == pytest.approx(write_rate)
    assert cost["input_cost_usd"] == pytest.approx(0.1 * input_rate)
    assert cost["output_cost_usd"] == pytest.approx(0.1 * output_rate)


@pytest.mark.parametrize("model", ["gpt-5-mini", "gpt-5-mini-2025"])
def test_cost_prefers_the_most_specific_model_prefix(model):
    """gpt-5-mini must not be priced as the more expensive gpt-5 tier."""
    cost = calculate_cost({"input_tokens": 100_000}, model=model)

    assert cost["pricing_model"] == "gpt-5-mini"
    assert cost["input_cost_usd"] == pytest.approx(0.025)


def test_cost_counts_cached_and_cache_write_tokens():
    """Cached input and cache writes use their own public rates."""
    usage = {
        "input_tokens": INPUT_TOKENS_BASE,
        "output_tokens": 0,
        "cached_input_tokens": 40_000,
        "cache_write_tokens": 20_000,
    }

    cost = calculate_cost(usage, model="gpt-6-luna")

    # 700K uncached * $0.10 + 200K cached * $0.01 + 100K write * $0.125
    assert cost["input_cost_usd"] == pytest.approx(CACHED_WRITE_COST)
    assert cost["output_cost_usd"] == 0
    assert cost["total_cost_usd"] == pytest.approx(CACHED_WRITE_COST)


def test_cost_applies_long_context_multipliers():
    """Long requests use 2x input and 1.5x output rates."""
    usage = {
        "input_tokens": 300_000,
        "output_tokens": 100_000,
    }

    cost = calculate_cost(usage, model="gpt-6-luna")

    assert cost["long_context"] is True
    assert cost["input_cost_usd"] == pytest.approx(0.06)
    assert cost["output_cost_usd"] == pytest.approx(0.075)
    assert cost["total_cost_usd"] == pytest.approx(0.135)


def test_cost_can_be_overridden_by_environment(monkeypatch):
    """Deployments can override public rates for regional or contract pricing."""
    monkeypatch.setenv("OPENAI_INPUT_COST_PER_MILLION", "2")
    monkeypatch.setenv("OPENAI_OUTPUT_COST_PER_MILLION", "8")

    cost = calculate_cost(
        {"input_tokens": INPUT_TOKENS_BASE, "output_tokens": OUTPUT_TOKENS_BASE},
        model="gpt-6-luna",
    )

    # 200K input * $2/M and 100K output * $8/M
    assert cost["input_cost_usd"] == pytest.approx(0.4)
    assert cost["output_cost_usd"] == pytest.approx(0.8)


def test_usage_windows_use_one_query(monkeypatch):
    """The dashboard's 7-day and 30-day totals share one chat-span query."""
    queries: list[str] = []
    now = datetime.now(tz=timezone.utc)

    def fake_query(query: str, **_kwargs: object) -> list[dict]:
        queries.append(query)
        return [
            {
                "conversation_id": "conversation-1",
                "trace_id": "trace-1",
                "timestamp": (now - timedelta(days=1)).isoformat(),
                "input_tokens": 200,
                "output_tokens": 50,
                "cached_input_tokens": 0,
                "cache_write_tokens": 0,
                "reasoning_output_tokens": 0,
            },
            {
                "conversation_id": "conversation-1",
                "trace_id": "trace-2",
                "timestamp": (now - timedelta(days=10)).isoformat(),
                "input_tokens": 100,
                "output_tokens": 50,
                "cached_input_tokens": 0,
                "cache_write_tokens": 0,
                "reasoning_output_tokens": 0,
            },
        ]

    monkeypatch.setattr(telemetry, "_query", fake_query)
    monkeypatch.setattr(telemetry, "_cache", {})

    rows = telemetry.usage_by_conversation(days=30, recent_days=7)

    assert len(queries) == 1
    assert 'name startswith "chat "' in queries[0]
    assert 'name startswith "invoke_agent"' in queries[0]
    assert rows["conversation-1"]["input_tokens_recent"] == 200  # noqa: PLR2004
    assert rows["conversation-1"]["input_tokens"] == 300  # noqa: PLR2004
    assert rows["conversation-1"]["turns"] == 2  # noqa: PLR2004


def test_query_403_explains_monitoring_reader_requirement(monkeypatch):
    """A missing role produces an actionable error instead of a bare 403."""
    error = urllib.error.HTTPError(
        "https://example.invalid",
        403,
        "Forbidden",
        None,
        io.BytesIO(b'{"error":{"message":"insufficient permissions"}}'),
    )
    monkeypatch.setattr(telemetry, "_app_id", lambda: "app-id")
    monkeypatch.setattr(telemetry, "_access_token", lambda: "not-a-jwt")
    monkeypatch.setattr(
        telemetry.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(error),
    )

    with pytest.raises(TraceQueryError) as exc_info:
        telemetry._query("traces | take 1")  # noqa: SLF001

    message = str(exc_info.value)
    assert "HTTP 403" in message
    assert "Monitoring Reader" in message
    assert "insufficient permissions" in message


def test_cost_is_priced_per_chat_request_not_per_turn(monkeypatch):
    """Long-context pricing applies to each model call, not an aggregated turn."""
    now = datetime.now(tz=timezone.utc).isoformat()

    def fake_query(_query: str, **_kwargs: object) -> list[dict]:
        return [
            {
                "conversation_id": "conversation-1",
                "trace_id": "trace-1",
                "timestamp": now,
                "model": "gpt-6-luna",
                "input_tokens": 150_000,
                "output_tokens": 0,
                "cached_input_tokens": 0,
                "cache_write_tokens": 0,
                "reasoning_output_tokens": 0,
            },
            {
                "conversation_id": "conversation-1",
                "trace_id": "trace-1",
                "timestamp": now,
                "model": "gpt-6-luna",
                "input_tokens": 150_000,
                "output_tokens": 0,
                "cached_input_tokens": 0,
                "cache_write_tokens": 0,
                "reasoning_output_tokens": 0,
            },
        ]

    monkeypatch.setattr(telemetry, "_query", fake_query)
    monkeypatch.setattr(telemetry, "_cache", {})

    rows = telemetry.usage_by_conversation(days=30)

    # 300K input split over two 150K requests: no long-context multiplier.
    assert rows["conversation-1"]["cost_usd"] == pytest.approx(0.03)
    assert rows["conversation-1"]["turns"] == 1


def test_cost_includes_nzd_conversion():
    """Cost summaries expose an indicative NZD total."""
    cost = calculate_cost(
        {"input_tokens": INPUT_TOKENS_BASE, "output_tokens": OUTPUT_TOKENS_BASE},
        model="gpt-6-luna",
    )

    assert cost["nzd_per_usd"] == NZD_PER_USD
    assert cost["total_cost_nzd"] == pytest.approx(
        cost["total_cost_usd"] * NZD_PER_USD,
    )
