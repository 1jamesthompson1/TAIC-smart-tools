"""Canonical token-usage values and conversions.

Token counts arrive from three places: OpenAI response objects, Application
Insights query rows, and OpenTelemetry span attributes. They all use the same
five counters, so this module is the single place that knows their names and
the mapping between those representations.
"""

from __future__ import annotations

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
