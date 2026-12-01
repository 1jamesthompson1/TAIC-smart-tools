"""Read conversation traces and token usage from Application Insights.

Conversation blobs contain the transcript. Traces are telemetry, not
conversation state, so the admin console resolves them by
``gen_ai.conversation.id``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.request
from dataclasses import dataclass
from typing import Any

from azure.identity import DefaultAzureCredential

logger = logging.getLogger(__name__)

try:
    DEFAULT_TRACE_DAYS = int(os.getenv("APP_INSIGHTS_TRACE_DAYS", "90"))
except ValueError:
    DEFAULT_TRACE_DAYS = 90
CACHE_SECONDS = 60
_TOKEN_SCOPE = "https://api.applicationinsights.io/.default"  # noqa: S105
_QUERY_URL = "https://api.applicationinsights.io/v1/apps/{app_id}/query"
_UUID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")


class TraceQueryError(RuntimeError):
    """Raised when Application Insights tracing cannot be queried."""


_cache: dict[tuple[Any, ...], tuple[float, Any]] = {}
_cache_lock = threading.Lock()
_token_lock = threading.Lock()
_token: tuple[str, float] | None = None
_credential: DefaultAzureCredential | None = None


def _app_id() -> str:
    """Return the Application Insights application ID.

    Returns:
        str: Application ID.

    Raises:
        TraceQueryError: If the connection string is not configured.
    """
    connection = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "")
    for part in connection.split(";"):
        if part.startswith("ApplicationId="):
            return part.split("=", 1)[1]
    msg = "APPLICATIONINSIGHTS_CONNECTION_STRING is missing ApplicationId"
    raise TraceQueryError(msg)


def _access_token() -> str:
    """Return a cached Application Insights API token.

    Returns:
        str: Bearer token.

    Raises:
        TraceQueryError: If the credential cannot obtain a token.
    """
    global _credential, _token  # noqa: PLW0603
    with _token_lock:
        now = time.time()
        if _token and _token[1] - 60 > now:
            return _token[0]
        try:
            if _credential is None:
                _credential = DefaultAzureCredential(
                    exclude_interactive_browser_credential=True,
                )
            token = _credential.get_token(_TOKEN_SCOPE)
        except Exception as exc:
            msg = f"Could not authenticate to Application Insights: {exc}"
            raise TraceQueryError(msg) from exc
        _token = (token.token, token.expires_on)
        return token.token


def _query(kql: str, *, days: int = DEFAULT_TRACE_DAYS) -> list[dict[str, Any]]:
    """Run one Application Insights query and return rows as dictionaries.

    Args:
        kql: KQL query.
        days: Retention window.

    Returns:
        list[dict[str, Any]]: Query rows.

    Raises:
        TraceQueryError: If the query fails.
    """
    days = max(1, min(int(days), 90))
    body = json.dumps({"query": kql, "timespan": f"P{days}D"}).encode()
    request = urllib.request.Request(  # noqa: S310 - fixed HTTPS endpoint
        _QUERY_URL.format(app_id=_app_id()),
        data=body,
        headers={
            "Authorization": f"Bearer {_access_token()}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            payload = json.load(response)
    except Exception as exc:
        msg = f"Application Insights query failed: {exc}"
        raise TraceQueryError(msg) from exc

    tables = payload.get("tables") or []
    if not tables:
        return []
    table = tables[0]
    columns = [column["name"] for column in table.get("columns", [])]
    return [
        dict(zip(columns, row, strict=False))
        for row in table.get("rows", [])
    ]


def _cached(key: tuple[Any, ...], loader):
    """Return a cached value or load it.

    Args:
        key: Cache key.
        loader: Zero-argument loader.

    Returns:
        Any: Cached or loaded value.
    """
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    value = loader()
    with _cache_lock:
        _cache[key] = (now + CACHE_SECONDS, value)
    return value


def _safe_id(value: str) -> str:
    """Validate a conversation ID before inserting it into KQL.

    Args:
        value: Conversation ID.

    Returns:
        str: Validated ID.

    Raises:
        TraceQueryError: If the value is not a safe identifier.
    """
    if not _UUID_RE.fullmatch(value):
        msg = "Invalid conversation ID for trace lookup"
        raise TraceQueryError(msg)
    return value


def conversation_turns(
    conversation_id: str,
    *,
    days: int = DEFAULT_TRACE_DAYS,
) -> list[dict[str, Any]]:
    """Return trace-turn metadata and provider token usage for a conversation.

    Args:
        conversation_id: Conversation UUID.
        days: Retention window.

    Returns:
        list[dict[str, Any]]: One row per turn, ordered by time.
    """
    conversation_id = _safe_id(conversation_id)
    days = max(1, min(int(days), 90))

    def load() -> list[dict[str, Any]]:
        query = f"""
let turns = union traces, dependencies, requests
| where timestamp > ago({int(days)}d)
| where tostring(customDimensions["gen_ai.conversation.id"]) == "{conversation_id}"
| where name == "taic.turn"
| distinct operation_Id, turn_span_id=id, timestamp, history_length=toint(customDimensions["taic.history.length"]);
let usage = union traces, dependencies, requests
| where timestamp > ago({int(days)}d)
| where name startswith "invoke_agent"
| where operation_Id in (turns)
| summarize
    input_tokens=sum(toint(customDimensions["gen_ai.usage.input_tokens"])),
    output_tokens=sum(toint(customDimensions["gen_ai.usage.output_tokens"])),
    cached_input_tokens=sum(toint(customDimensions["gen_ai.usage.cache_read.input_tokens"])),
    cache_write_tokens=sum(toint(customDimensions["gen_ai.usage.cache_creation.input_tokens"])),
    reasoning_output_tokens=sum(toint(customDimensions["gen_ai.usage.reasoning.output_tokens"]))
    by operation_Id;
turns
| join kind=leftouter usage on operation_Id
| project
    trace_id=operation_Id,
    span_id=turn_span_id,
    timestamp,
    history_length,
    input_tokens=coalesce(input_tokens, 0),
    output_tokens=coalesce(output_tokens, 0),
    cached_input_tokens=coalesce(cached_input_tokens, 0),
    cache_write_tokens=coalesce(cache_write_tokens, 0),
    reasoning_output_tokens=coalesce(reasoning_output_tokens, 0)
| order by timestamp asc
"""
        return _query(query, days=days)

    return _cached(("turns", conversation_id, int(days)), load)


def usage_by_conversation(
    conversation_ids: list[str] | None = None,
    *,
    days: int = DEFAULT_TRACE_DAYS,
) -> dict[str, dict[str, Any]]:
    """Aggregate provider token usage by conversation.

    Args:
        conversation_ids: Optional IDs to restrict the query. None aggregates
            every conversation visible in the retention window.
        days: Retention window.

    Returns:
        dict[str, dict[str, Any]]: Usage summary keyed by conversation ID.
    """
    ids = sorted(set(conversation_ids or []))
    if ids:
        ids = [_safe_id(value) for value in ids]
    days = max(1, min(int(days), 90))

    def load() -> dict[str, dict[str, Any]]:
        id_filter = ""
        if ids:
            quoted = ", ".join(f'"{value}"' for value in ids)
            id_filter = f"| where conversation_id in ({quoted})"
        query = f"""
let turns = union traces, dependencies, requests
| where timestamp > ago({int(days)}d)
| where name == "taic.turn"
| extend conversation_id=tostring(customDimensions["gen_ai.conversation.id"])
| where isnotempty(conversation_id)
{id_filter}
| distinct operation_Id, conversation_id;
let usage = union traces, dependencies, requests
| where timestamp > ago({int(days)}d)
| where name startswith "invoke_agent"
| where operation_Id in (turns)
| summarize
    input_tokens=sum(toint(customDimensions["gen_ai.usage.input_tokens"])),
    output_tokens=sum(toint(customDimensions["gen_ai.usage.output_tokens"])),
    cached_input_tokens=sum(toint(customDimensions["gen_ai.usage.cache_read.input_tokens"])),
    cache_write_tokens=sum(toint(customDimensions["gen_ai.usage.cache_creation.input_tokens"])),
    reasoning_output_tokens=sum(toint(customDimensions["gen_ai.usage.reasoning.output_tokens"]))
    by operation_Id;
turns
| join kind=leftouter usage on operation_Id
| summarize
    input_tokens=sum(coalesce(input_tokens, 0)),
    output_tokens=sum(coalesce(output_tokens, 0)),
    cached_input_tokens=sum(coalesce(cached_input_tokens, 0)),
    cache_write_tokens=sum(coalesce(cache_write_tokens, 0)),
    reasoning_output_tokens=sum(coalesce(reasoning_output_tokens, 0)),
    turns=count()
    by conversation_id
| project conversation_id, input_tokens, output_tokens, cached_input_tokens, cache_write_tokens, reasoning_output_tokens, turns
"""
        rows = _query(query, days=days)
        return {str(row["conversation_id"]): row for row in rows}

    return _cached(("usage", tuple(ids), int(days)), load)


def trace_query_for(trace_id: str) -> str:
    """Return a copyable KQL query for one trace.

    Args:
        trace_id: Trace/operation ID.

    Returns:
        str: KQL.
    """
    return (
        "union requests, dependencies, traces, customEvents\n"
        f'| where operation_Id == "{trace_id}"\n'
        "| order by timestamp asc"
    )


def conversation_query_for(conversation_id: str) -> str:
    """Return a copyable KQL query for one conversation.

    Args:
        conversation_id: Conversation UUID.

    Returns:
        str: KQL.
    """
    return (
        "union requests, dependencies, traces, customEvents\n"
        '| where customDimensions["gen_ai.conversation.id"] == '
        f'"{conversation_id}"\n'
        "| order by timestamp asc"
    )


PRICE_VERIFIED = "2026-11-30"
DEFAULT_MODEL = "gpt-6-luna"
DEFAULT_LONG_CONTEXT_INPUT_TOKENS = 272_000
DEFAULT_LONG_CONTEXT_INPUT_MULTIPLIER = 2.0
DEFAULT_LONG_CONTEXT_OUTPUT_MULTIPLIER = 1.5

# Public OpenAI list prices in USD per million tokens. GPT-6 Luna was checked
# against the public pricing page on 2026-11-30.
MODEL_PRICES = {
    "gpt-6-luna": (0.10, 0.50, 0.01, 0.125),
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
    pricing_key = next(
        (name for name in MODEL_PRICES if key.startswith(name)),
        DEFAULT_MODEL,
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


def calculate_cost(
    usage: dict[str, Any],
    model: str | None = None,
) -> dict[str, Any]:
    """Calculate list-price cost from recorded token usage.

    Args:
        usage: Token counts keyed by ``input_tokens``, ``output_tokens``,
            ``cached_input_tokens``, ``cache_write_tokens``, and
            ``reasoning_output_tokens``.
        model: Model/deployment name. Defaults to ``OPENAI_MODEL``.

    Returns:
        dict[str, Any]: Cost breakdown and pricing metadata.
    """
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    cached_tokens = min(int(usage.get("cached_input_tokens") or 0), input_tokens)
    cache_write_tokens = min(
        int(usage.get("cache_write_tokens") or 0),
        max(input_tokens - cached_tokens, 0),
    )
    total_tokens = input_tokens + output_tokens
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
        "reasoning_output_tokens": int(usage.get("reasoning_output_tokens") or 0),
        "uncached_input_tokens": uncached_tokens,
        "input_cost_usd": round(input_cost, 8),
        "output_cost_usd": round(output_cost, 8),
        "total_cost_usd": round(input_cost + output_cost, 8),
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
            "OpenAI public list price for GPT-6 Luna: $0.10 input, $0.50 output, "
            "$0.01 cached input, $0.125 cache write per 1M tokens. Requests over "
            "272K input tokens use 2x input/cache and 1.5x output rates."
        ),
        "note": (
            "Calculated from recorded provider token usage. Embedding, title "
            "generation, delegated analysis, and search charges are not included. "
            "Set OPENAI_*_COST_PER_MILLION or OPENAI_COST_REGION_MULTIPLIER "
            "when contract or regional pricing differs."
        ),
    }
