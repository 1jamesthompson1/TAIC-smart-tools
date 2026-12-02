"""Read conversation traces and token usage from Application Insights.

Conversation blobs contain the transcript. Traces are telemetry, not
conversation state, so the admin console resolves them by
``gen_ai.conversation.id``.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from backend.azure_ai import get_credential
from backend.usage import TokenUsage

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Mapping

try:
    DEFAULT_TRACE_DAYS = int(os.getenv("APP_INSIGHTS_TRACE_DAYS", "90"))
except ValueError:
    DEFAULT_TRACE_DAYS = 90
CACHE_SECONDS = 60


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
_TOKEN_SCOPE = "https://api.applicationinsights.io/.default"  # noqa: S105
_QUERY_URL = "https://api.applicationinsights.io/v1/apps/{app_id}/query"
_UUID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")


class TraceQueryError(RuntimeError):
    """Raised when Application Insights tracing cannot be queried."""


_cache: dict[tuple[Any, ...], tuple[float, Any]] = {}
_cache_lock = threading.Lock()
_token_lock = threading.Lock()
_token: tuple[str, float] | None = None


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
    global _token  # noqa: PLW0603
    with _token_lock:
        now = time.time()
        if _token and _token[1] - 60 > now:
            return _token[0]
        try:
            token = get_credential().get_token(_TOKEN_SCOPE)
        except Exception as exc:
            msg = f"Could not authenticate to Application Insights: {exc}"
            raise TraceQueryError(msg) from exc
        _token = (token.token, token.expires_on)
        return token.token


def _token_identity(token: str) -> str:
    """Return a short, non-secret description of a token identity.

    Args:
        token: Bearer token.

    Returns:
        str: Identity hints such as the object ID and app ID.
    """
    try:
        payload = token.split(".")[1]
        padded = payload + "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded))
    except (IndexError, TypeError, ValueError):
        return "unknown identity"
    parts = [
        f"{name}={claims[name]}"
        for name in ("oid", "appid", "azp", "tid")
        if claims.get(name)
    ]
    return ", ".join(parts) or "unknown identity"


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
    token = _access_token()
    request = urllib.request.Request(  # noqa: S310 - fixed HTTPS endpoint
        _QUERY_URL.format(app_id=_app_id()),
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace").strip()[:400]
        except (OSError, ValueError):
            detail = ""
        msg = f"Application Insights query failed: HTTP {exc.code} {exc.reason}"
        if exc.code == 403:  # noqa: PLR2004 - HTTP status
            identity = _token_identity(token)
            client_id = os.getenv("AZURE_CLIENT_ID")
            source = (
                f"AZURE_CLIENT_ID={client_id} (user-assigned identity, or the "
                "az login user locally)"
                if client_id
                else "the app identity (system-assigned managed identity, or the "
                "az login user locally)"
            )
            msg += (
                f". The token for {identity} ({source}) is valid but not "
                "authorized. Grant that identity the Monitoring Reader role "
                "on the Application Insights resource, then reload."
            )
        if detail:
            msg += f" Response: {detail}"
        raise TraceQueryError(msg) from exc
    except Exception as exc:
        msg = f"Application Insights query failed: {exc}"
        raise TraceQueryError(msg) from exc

    tables = payload.get("tables") or []
    if not tables:
        return []
    table = tables[0]
    columns = [column["name"] for column in table.get("columns", [])]
    return [dict(zip(columns, row, strict=False)) for row in table.get("rows", [])]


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


def _timestamp(value: Any) -> datetime:
    """Parse an App Insights timestamp into an aware datetime.

    Args:
        value: Timestamp string.

    Returns:
        datetime: Parsed UTC timestamp, or the epoch when invalid.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _chat_rows(
    *,
    days: int,
    conversation_id: str | None = None,
    conversation_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return per-chat token usage joined to conversation turns.

    Args:
        days: Retention window.
        conversation_id: Optional single conversation ID.
        conversation_ids: Optional set of conversation IDs.

    Returns:
        list[dict[str, Any]]: One row per model chat span.
    """
    conversation_filter = ""
    if conversation_id:
        conversation_filter = f'| where conversation_id == "{conversation_id}"'
    elif conversation_ids:
        quoted = ", ".join(f'"{value}"' for value in conversation_ids)
        conversation_filter = f"| where conversation_id in ({quoted})"
    query = f"""
let turns = union traces, dependencies, requests
| where timestamp > ago({int(days)}d)
| where name == "taic.turn"
| extend conversation_id=tostring(customDimensions["gen_ai.conversation.id"])
| where isnotempty(conversation_id)
{conversation_filter}
| distinct operation_Id, conversation_id, turn_span_id=id, turn_timestamp=timestamp, history_length=toint(customDimensions["taic.history.length"]);
let chats = union traces, dependencies, requests
| where timestamp > ago({int(days)}d)
| where name startswith "chat "
| project
    operation_Id,
    chat_span_id=id,
    model=tostring(customDimensions["gen_ai.request.model"]),
    input_tokens=toint(customDimensions["gen_ai.usage.input_tokens"]),
    output_tokens=toint(customDimensions["gen_ai.usage.output_tokens"]),
    cached_input_tokens=toint(customDimensions["gen_ai.usage.cache_read.input_tokens"]),
    cache_write_tokens=toint(customDimensions["gen_ai.usage.cache_creation.input_tokens"]),
    reasoning_output_tokens=toint(customDimensions["gen_ai.usage.reasoning.output_tokens"])
| where operation_Id in (turns);
turns
| join kind=leftouter chats on operation_Id
| project
    conversation_id,
    trace_id=operation_Id,
    span_id=chat_span_id,
    turn_span_id,
    timestamp=turn_timestamp,
    history_length,
    input_tokens=coalesce(input_tokens, 0),
    output_tokens=coalesce(output_tokens, 0),
    cached_input_tokens=coalesce(cached_input_tokens, 0),
    cache_write_tokens=coalesce(cache_write_tokens, 0),
    reasoning_output_tokens=coalesce(reasoning_output_tokens, 0),
    model
| order by timestamp asc
"""
    return _query(query, days=days)


def conversation_turns(
    conversation_id: str,
    *,
    days: int = DEFAULT_TRACE_DAYS,
) -> list[dict[str, Any]]:
    """Return trace-turn metadata and provider token usage for a conversation.

    Costs are calculated per model call, then aggregated per turn, because
    long-context pricing applies to each request independently.

    Args:
        conversation_id: Conversation UUID.
        days: Retention window.

    Returns:
        list[dict[str, Any]]: One row per turn, ordered by time.
    """
    conversation_id = _safe_id(conversation_id)
    days = max(1, min(int(days), 90))

    def load() -> list[dict[str, Any]]:
        rows = _chat_rows(days=days, conversation_id=conversation_id)
        by_trace: dict[str, dict[str, Any]] = {}
        usage_by_trace: dict[str, TokenUsage] = {}
        for row in rows:
            trace_id = str(row.get("trace_id") or "")
            if not trace_id:
                continue
            entry = by_trace.setdefault(
                trace_id,
                {
                    "trace_id": trace_id,
                    "span_id": str(row.get("turn_span_id") or ""),
                    "timestamp": row.get("timestamp", ""),
                    "history_length": int(row.get("history_length") or 0),
                    "cost_usd": 0.0,
                    "chat_calls": 0,
                },
            )
            usage = TokenUsage.from_mapping(row)
            usage_by_trace[trace_id] = (
                usage_by_trace.get(trace_id, TokenUsage()) + usage
            )
            cost = calculate_cost(usage, model=str(row.get("model") or "") or None)
            entry["cost_usd"] += cost["total_cost_usd"]
            entry["chat_calls"] += 1
        for trace_id, entry in by_trace.items():
            usage = usage_by_trace[trace_id]
            entry.update(usage.as_dict())
            entry["total_tokens"] = usage.total_tokens
        return sorted(by_trace.values(), key=lambda item: str(item["timestamp"]))

    return _cached(("turns", conversation_id, int(days)), load)


def usage_by_conversation(
    conversation_ids: list[str] | None = None,
    *,
    days: int = DEFAULT_TRACE_DAYS,
    recent_days: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Aggregate provider token usage by conversation.

    Args:
        conversation_ids: Optional IDs to restrict the query. None aggregates
            every conversation visible in the retention window.
        days: Retention window.
        recent_days: When set, also return usage for this shorter window as
            ``<field>_recent`` columns.

    Returns:
        dict[str, dict[str, Any]]: Usage summary keyed by conversation ID.
    """
    ids = sorted(set(conversation_ids or []))
    if ids:
        ids = [_safe_id(value) for value in ids]
    days = max(1, min(int(days), 90))
    recent_days = None if recent_days is None else max(1, min(int(recent_days), days))
    recent_cutoff = (
        datetime.now(tz=timezone.utc) - timedelta(days=recent_days)
        if recent_days is not None
        else None
    )

    def load() -> dict[str, dict[str, Any]]:
        rows = _chat_rows(days=days, conversation_ids=ids or None)
        summaries: dict[str, dict[str, Any]] = {}
        usage_by_conversation: dict[str, TokenUsage] = {}
        recent_by_conversation: dict[str, TokenUsage] = {}
        seen_turns: dict[str, set[str]] = {}
        for row in rows:
            conversation_id = str(row.get("conversation_id") or "")
            trace_id = str(row.get("trace_id") or "")
            if not conversation_id:
                continue
            usage = TokenUsage.from_mapping(row)
            cost = calculate_cost(usage, model=str(row.get("model") or "") or None)
            entry = summaries.setdefault(
                conversation_id,
                {
                    "conversation_id": conversation_id,
                    "cost_usd": 0.0,
                },
            )
            usage_by_conversation[conversation_id] = (
                usage_by_conversation.get(conversation_id, TokenUsage()) + usage
            )
            entry["cost_usd"] += cost["total_cost_usd"]
            seen_turns.setdefault(conversation_id, set()).add(trace_id)
            if (
                recent_cutoff is not None
                and _timestamp(row.get("timestamp")) >= recent_cutoff
            ):
                entry["cost_recent"] = (
                    entry.get("cost_recent", 0.0) + cost["total_cost_usd"]
                )
                recent_by_conversation[conversation_id] = (
                    recent_by_conversation.get(conversation_id, TokenUsage()) + usage
                )
        for conversation_id, entry in summaries.items():
            usage = usage_by_conversation[conversation_id]
            entry.update(usage.as_dict())
            if conversation_id in recent_by_conversation:
                recent = recent_by_conversation[conversation_id]
                entry.update(
                    {
                        f"{field}_recent": value
                        for field, value in recent.as_dict().items()
                    },
                )
                entry["cost_recent"] = round(entry["cost_recent"], 8)
            entry["turns"] = len(seen_turns.get(conversation_id, set()))
            entry["cost_usd"] = round(entry["cost_usd"], 8)
        return summaries

    return _cached(
        ("usage", tuple(ids), int(days), recent_days),
        load,
    )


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
            "OpenAI public list price for GPT-6 Luna: $0.10 input, $0.50 output, "
            "$0.01 cached input, $0.125 cache write per 1M tokens. Requests over "
            "272K input tokens use 2x input/cache and 1.5x output rates."
        ),
        "note": (
            "Calculated from recorded provider token usage, including delegated "
            "analysis. Embedding, title generation, and search charges are not "
            "included. Set OPENAI_*_COST_PER_MILLION or "
            "OPENAI_COST_REGION_MULTIPLIER when contract or regional pricing "
            "differs."
        ),
    }
