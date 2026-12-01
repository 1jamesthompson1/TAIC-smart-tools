"""Tests for token usage aggregation and public list-price costs."""

from __future__ import annotations

import pytest

from backend.admin.telemetry import calculate_cost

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
