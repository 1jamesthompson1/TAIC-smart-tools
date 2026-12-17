"""Canonical token-usage values, pricing, and conversions.

Token counts arrive from three places: OpenAI response objects, Application
Insights query rows, and OpenTelemetry span attributes. They all use the same
five counters, so this module is the single place that knows their names, the
mapping between those representations, and the list-price cost model.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

TOKEN_FIELDS: tuple[str, ...] = (
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "reasoning_output_tokens",
)

OTEL_USAGE_KEYS: dict[str, str] = {
    "input_tokens": "gen_ai.usage.input_tokens",
    "output_tokens": "gen_ai.usage.output_tokens",
    "cached_input_tokens": "gen_ai.usage.cache_read.input_tokens",
    "cache_write_tokens": "gen_ai.usage.cache_creation.input_tokens",
    "reasoning_output_tokens": "gen_ai.usage.reasoning.output_tokens",
}


def _as_int(value: Any) -> int:
    """Return a token count as an integer.

    Args:
        value: Value read from a response, row, or span attribute.

    Returns:
        int: Integer token count, or zero for missing/invalid values.
    """
    if value is None or isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _read_field(value: Any, name: str) -> Any:
    """Read one field from an object or mapping.

    Args:
        value: Object or mapping to inspect.
        name: Field name.

    Returns:
        Any: Field value, or None.
    """
    if isinstance(value, Mapping):
        return value.get(name)
    return getattr(value, name, None)


def _first_int(value: Any, *names: str) -> int:
    """Return the first usable integer field from an object or mapping.

    Args:
        value: Object or mapping to inspect.
        names: Candidate field names.

    Returns:
        int: First integer field, or zero when none are present.
    """
    for name in names:
        raw = _read_field(value, name)
        if raw is not None:
            return _as_int(raw)
    return 0


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Token counts for one model call or a group of calls.

    Args:
        input_tokens: Uncached plus cached input tokens.
        output_tokens: Completion tokens.
        cached_input_tokens: Input tokens served from the prompt cache.
        cache_write_tokens: Input tokens written to the prompt cache.
        reasoning_output_tokens: Output tokens spent on reasoning.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        """Input plus output token count.

        Returns:
            int: Total provider token count.
        """
        return self.input_tokens + self.output_tokens

    def __add__(self, other: TokenUsage) -> TokenUsage:
        """Add two usage values field by field.

        Args:
            other: Usage to add.

        Returns:
            TokenUsage: Combined usage.
        """
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cached_input_tokens=self.cached_input_tokens + other.cached_input_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            reasoning_output_tokens=(
                self.reasoning_output_tokens + other.reasoning_output_tokens
            ),
        )

    def as_dict(self) -> dict[str, int]:
        """Return the five token counters as a dictionary.

        Returns:
            dict[str, int]: Token counts keyed by ``TOKEN_FIELDS``.
        """
        return {field: getattr(self, field) for field in TOKEN_FIELDS}

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any] | None,
        *,
        suffix: str = "",
    ) -> TokenUsage:
        """Build usage from a mapping, optionally reading suffixed fields.

        Args:
            value: Mapping containing token fields.
            suffix: Suffix appended to each field name, such as ``"_recent"``.

        Returns:
            TokenUsage: Parsed token counts.
        """
        if not value:
            return cls()
        return cls(
            **{field: _as_int(value.get(f"{field}{suffix}")) for field in TOKEN_FIELDS},
        )

    @classmethod
    def from_openai_usage(cls, usage: Any) -> TokenUsage:
        """Build usage from an OpenAI response usage object or mapping.

        Args:
            usage: OpenAI usage object or mapping.

        Returns:
            TokenUsage: Parsed token counts.
        """
        if usage is None:
            return cls()

        input_details = _read_field(usage, "input_tokens_details") or _read_field(
            usage,
            "prompt_tokens_details",
        )
        output_details = _read_field(usage, "output_tokens_details") or _read_field(
            usage,
            "completion_tokens_details",
        )
        return cls(
            input_tokens=_first_int(usage, "input_tokens", "prompt_tokens"),
            output_tokens=_first_int(usage, "output_tokens", "completion_tokens"),
            cached_input_tokens=_first_int(input_details, "cached_tokens"),
            cache_write_tokens=_first_int(
                input_details,
                "cache_write_tokens",
                "cache_creation_tokens",
            ),
            reasoning_output_tokens=_first_int(output_details, "reasoning_tokens"),
        )

    def to_otel_attributes(self) -> dict[str, int]:
        """Return GenAI span attributes for these token counts.

        Returns:
            dict[str, int]: OpenTelemetry attribute names mapped to counts.
        """
        return {OTEL_USAGE_KEYS[field]: getattr(self, field) for field in TOKEN_FIELDS}


def _configured_nzd_rate() -> float:
    """Return the configured USD-to-NZD conversion rate.

    Returns:
        float: Positive rate, falling back to 1.84 when unset or invalid.
    """
    try:
        value = float(os.getenv("NZD_PER_USD", "1.84"))
    except ValueError:
        return 1.84
    return value if value > 0 else 1.84


NZD_PER_USD = _configured_nzd_rate()


PRICE_VERIFIED = "2026-12-09"
DEFAULT_MODEL = "gpt-6-luna"
DEFAULT_LONG_CONTEXT_INPUT_TOKENS = 272_000
DEFAULT_LONG_CONTEXT_INPUT_MULTIPLIER = 2.0
DEFAULT_LONG_CONTEXT_OUTPUT_MULTIPLIER = 1.5

# Public OpenAI list prices in USD per million tokens:
# (input, output, cached input, cache write). Checked on 2026-12-09.
MODEL_PRICES = {
    "gpt-6-luna": (0.10, 0.50, 0.01, 0.125),
    "gpt-6.1-terra": (1.00, 5.00, 0.05, 1.25),
    "gpt-6.2-sol": (2.00, 10.00, 0.10, 2.50),
    "gpt-5": (1.25, 10.00, 0.125, 1.5625),
    "gpt-5-mini": (0.25, 2.00, 0.025, 0.3125),
}


@dataclass(frozen=True)
class ModelPrice:
    """Public list price for one model."""

    input_per_million: float
    output_per_million: float
    cached_input_per_million: float
    cache_write_per_million: float


def _env_float(name: str, default: float | None = None) -> float | None:
    """Read a float from the environment.

    Args:
        name: Environment variable name.
        default: Value when the variable is absent or invalid.

    Returns:
        float | None: Parsed value.
    """
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _model_key(model: str | None) -> str:
    """Return a normalised model key used by the price table.

    Args:
        model: Model/deployment name.

    Returns:
        str: Lower-case model key.
    """
    return (model or os.getenv("OPENAI_MODEL") or DEFAULT_MODEL).strip().lower()


def resolve_model_price(model: str | None = None) -> tuple[ModelPrice, str]:
    """Resolve list price for a model, allowing environment overrides.

    Environment overrides are useful when Azure pricing, a regional uplift, or
    a negotiated rate differs from the public OpenAI list price.

    Args:
        model: Model/deployment name.

    Returns:
        tuple[ModelPrice, str]: Price and the model key it came from.
    """
    key = _model_key(model)
    # Prefer the most specific model prefix: "gpt-5-mini" must not match
    # "gpt-5" merely because gpt-5 appears first in the price table.
    pricing_key = max(
        (name for name in MODEL_PRICES if key.startswith(name)),
        key=len,
        default=DEFAULT_MODEL,
    )
    input_rate, output_rate, cached_rate, write_rate = MODEL_PRICES[pricing_key]
    input_rate = _env_float("OPENAI_INPUT_COST_PER_MILLION", input_rate)
    output_rate = _env_float("OPENAI_OUTPUT_COST_PER_MILLION", output_rate)
    cached_rate = _env_float("OPENAI_CACHED_INPUT_COST_PER_MILLION", cached_rate)
    write_rate = _env_float("OPENAI_CACHE_WRITE_COST_PER_MILLION", write_rate)
    return (
        ModelPrice(
            input_per_million=float(input_rate or 0),
            output_per_million=float(output_rate or 0),
            cached_input_per_million=float(cached_rate or 0),
            cache_write_per_million=float(write_rate or 0),
        ),
        pricing_key,
    )


def calculate_cost(  # noqa: PLR0914
    usage: TokenUsage | Mapping[str, Any],
    model: str | None = None,
) -> dict[str, Any]:
    """Calculate list-price cost from recorded token usage.

    Args:
        usage: Canonical usage, or a mapping containing token counters.
        model: Model/deployment name. Defaults to ``OPENAI_MODEL``.

    Returns:
        dict[str, Any]: Cost breakdown and pricing metadata.
    """
    if not isinstance(usage, TokenUsage):
        usage = TokenUsage.from_mapping(usage)
    input_tokens = usage.input_tokens
    output_tokens = usage.output_tokens
    cached_tokens = min(usage.cached_input_tokens, input_tokens)
    cache_write_tokens = min(
        usage.cache_write_tokens,
        max(input_tokens - cached_tokens, 0),
    )
    total_tokens = usage.total_tokens
    price, pricing_key = resolve_model_price(model)
    long_context_limit = int(
        _env_float(
            "OPENAI_LONG_CONTEXT_THRESHOLD",
            DEFAULT_LONG_CONTEXT_INPUT_TOKENS,
        )
        or DEFAULT_LONG_CONTEXT_INPUT_TOKENS,
    )
    long_context = input_tokens > long_context_limit
    input_multiplier = (
        _env_float(
            "OPENAI_LONG_CONTEXT_INPUT_MULTIPLIER",
            DEFAULT_LONG_CONTEXT_INPUT_MULTIPLIER,
        )
        if long_context
        else 1.0
    ) or 1.0
    output_multiplier = (
        _env_float(
            "OPENAI_LONG_CONTEXT_OUTPUT_MULTIPLIER",
            DEFAULT_LONG_CONTEXT_OUTPUT_MULTIPLIER,
        )
        if long_context
        else 1.0
    ) or 1.0
    region_multiplier = _env_float("OPENAI_COST_REGION_MULTIPLIER", 1.0) or 1.0

    uncached_tokens = max(input_tokens - cached_tokens - cache_write_tokens, 0)
    input_cost = (
        (
            uncached_tokens * price.input_per_million
            + cached_tokens * price.cached_input_per_million
            + cache_write_tokens * price.cache_write_per_million
        )
        * input_multiplier
        * region_multiplier
        / 1_000_000
    )
    output_cost = (
        output_tokens
        * price.output_per_million
        * output_multiplier
        * region_multiplier
        / 1_000_000
    )

    return {
        "available": total_tokens > 0,
        "reason": ""
        if total_tokens
        else "No token usage was recorded for this conversation.",
        "currency": "USD",
        "model": model or os.getenv("OPENAI_MODEL") or DEFAULT_MODEL,
        "pricing_model": pricing_key,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "cached_input_tokens": cached_tokens,
        "cache_write_tokens": cache_write_tokens,
        "reasoning_output_tokens": usage.reasoning_output_tokens,
        "uncached_input_tokens": uncached_tokens,
        "input_cost_usd": round(input_cost, 8),
        "output_cost_usd": round(output_cost, 8),
        "total_cost_usd": round(input_cost + output_cost, 8),
        "nzd_per_usd": NZD_PER_USD,
        "input_cost_nzd": round(input_cost * NZD_PER_USD, 8),
        "output_cost_nzd": round(output_cost * NZD_PER_USD, 8),
        "total_cost_nzd": round((input_cost + output_cost) * NZD_PER_USD, 8),
        "input_cost_per_million": price.input_per_million,
        "output_cost_per_million": price.output_per_million,
        "cached_input_cost_per_million": price.cached_input_per_million,
        "cache_write_cost_per_million": price.cache_write_per_million,
        "long_context": long_context,
        "long_context_threshold": long_context_limit,
        "input_multiplier": input_multiplier,
        "output_multiplier": output_multiplier,
        "region_multiplier": region_multiplier,
        "price_verified": PRICE_VERIFIED,
        "price_source": (
            f"OpenAI public list price for {pricing_key}: "
            f"${price.input_per_million:g} input, "
            f"${price.output_per_million:g} output, "
            f"${price.cached_input_per_million:g} cached input, "
            f"${price.cache_write_per_million:g} cache write per 1M tokens. "
            f"Requests over {long_context_limit:,} input tokens use "
            f"{input_multiplier:g}x input/cache and {output_multiplier:g}x "
            "output rates."
        ),
        "note": (
            "Calculated from recorded provider token usage, including delegated "
            "analysis. Embedding, title generation, and search charges are not "
            "included. Set OPENAI_*_COST_PER_MILLION or "
            "OPENAI_COST_REGION_MULTIPLIER when contract or regional pricing "
            "differs."
        ),
    }
