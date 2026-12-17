"""Dashboard, filtering, pagination, and trace-usage helpers."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.conversation import parse_stored_timestamp
from backend.usage import TokenUsage, calculate_cost

from .telemetry import TraceQueryError

logger = logging.getLogger(__name__)

CONVERSATIONS_PER_PAGE = 50
SEARCHES_PER_PAGE = 50
ERRORS_PER_PAGE = 50
HALF_DAY_HOURS = 12


try:
    NZ_TZ = ZoneInfo("Pacific/Auckland")
except ZoneInfoNotFoundError:  # pragma: no cover - only without tzdata
    NZ_TZ = timezone(timedelta(hours=12))


def format_nzt(value: Any) -> str:
    """Format a stored UTC timestamp in New Zealand time.

    Args:
        value: Stored timestamp.

    Returns:
        str: Friendly NZT timestamp, or an empty string.
    """
    parsed = parse_stored_timestamp(value)
    if parsed is None:
        return ""
    local = parsed.astimezone(NZ_TZ)
    hour = local.hour % HALF_DAY_HOURS or HALF_DAY_HOURS
    meridiem = "am" if local.hour < HALF_DAY_HOURS else "pm"
    return f"{local.day} {local:%b %Y}, {hour}:{local:%M} {meridiem} NZT"


def _count_since(
    records: list[dict[str, Any]],
    field: str,
    since: datetime,
) -> int:
    """Count records whose timestamp is at or after ``since``.

    Args:
        records: Records to inspect.
        field: Timestamp field.
        since: Cutoff.

    Returns:
        int: Matching record count.
    """
    count = 0
    for record in records:
        timestamp = parse_stored_timestamp(record.get(field))
        if timestamp and timestamp >= since:
            count += 1
    return count


def paginate(
    items: list[Any],
    page: int,
    per_page: int,
) -> tuple[list[Any], int, int]:
    """Slice a list for one page.

    Args:
        items: Full result set.
        page: Requested 1-based page.
        per_page: Page size.

    Returns:
        tuple[list[Any], int, int]: Page items, current page, total pages.
    """
    pages = max(1, math.ceil(len(items) / per_page))
    current = min(max(page, 1), pages)
    start = (current - 1) * per_page
    return items[start : start + per_page], current, pages


def safe_records(loader: Any, *, label: str) -> list[dict[str, Any]]:
    """Run a storage query without breaking the dashboard.

    Args:
        loader: Zero-argument callable returning records.
        label: Human-readable data source for logs.

    Returns:
        list[dict[str, Any]]: Records, or an empty list on failure.
    """
    try:
        records = loader()
    except Exception:
        logger.exception("Failed to load %s for admin console", label)
        return []
    return records if isinstance(records, list) else []


def _usage_window(
    usage: dict[str, dict[str, Any]] | None,
) -> tuple[int, float]:
    """Return total tokens and list-price cost for a usage map.

    Args:
        usage: Usage summaries keyed by conversation ID.

    Returns:
        tuple[int, float]: Token total and USD cost.
    """
    tokens = 0
    cost = 0.0
    for summary in (usage or {}).values():
        current = TokenUsage.from_mapping(summary)
        tokens += current.total_tokens
        if summary.get("cost_usd") is None:
            priced = calculate_cost(current)
            cost += priced["total_cost_usd"]
        else:
            cost += float(summary.get("cost_usd") or 0)
    return tokens, cost


def version_usage(conversations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Summarise active conversations by application version.

    Args:
        conversations: Conversation metadata rows.

    Returns:
        list[dict[str, Any]]: Version and conversation count, ordered by the
        most recently active version first.
    """
    by_version: dict[str, dict[str, Any]] = {}
    for row in conversations:
        if row.get("deleted"):
            continue
        version = str(row.get("app_version") or "unknown")
        entry = by_version.setdefault(
            version,
            {"version": version, "conversations": 0, "last_updated": ""},
        )
        entry["conversations"] += 1
        updated = str(row.get("last_updated") or "")
        if updated > str(entry["last_updated"]):
            entry["last_updated"] = updated
    ordered = sorted(
        by_version.values(),
        key=lambda entry: (
            parse_stored_timestamp(entry.get("last_updated"))
            or datetime.min.replace(tzinfo=timezone.utc),
            entry["version"],
        ),
        reverse=True,
    )
    return [
        {
            "version": entry["version"],
            "conversations": entry["conversations"],
        }
        for entry in ordered
    ]


def dashboard_stats(  # noqa: PLR0914
    conversations: list[dict[str, Any]],
    searches: list[dict[str, Any]],
    *,
    usage_7d: dict[str, dict[str, Any]] | None = None,
    usage_30d: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the usage summary shown on the admin dashboard.

    Args:
        conversations: All conversation metadata.
        searches: All search metadata.
        usage_7d: Trace-derived usage for the last seven days.
        usage_30d: Trace-derived usage for the last thirty days.

    Returns:
        dict[str, Any]: Dashboard summary values.
    """
    now = datetime.now(tz=timezone.utc)
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    active_conversations = [row for row in conversations if not row.get("deleted")]
    users = {
        row.get("username", "") for row in active_conversations if row.get("username")
    }
    top_users: dict[str, int] = {}
    for row in active_conversations:
        username = str(row.get("username", ""))
        if username:
            top_users[username] = top_users.get(username, 0) + 1

    def _window(rows: list[dict[str, Any]], cutoff: datetime) -> list[dict[str, Any]]:
        return [
            row
            for row in rows
            if (parsed := parse_stored_timestamp(row.get("last_updated")))
            and parsed >= cutoff
        ]

    active_7d = _window(active_conversations, week_ago)
    active_30d = _window(active_conversations, month_ago)
    user_messages_7d = sum(int(row.get("user_message_count") or 0) for row in active_7d)
    user_messages_30d = sum(
        int(row.get("user_message_count") or 0) for row in active_30d
    )
    tokens_7d, cost_7d = _usage_window(usage_7d)
    tokens_30d, cost_30d = _usage_window(usage_30d)
    costed_30d = sum(
        1
        for summary in (usage_30d or {}).values()
        if summary.get("cost_usd")
        or summary.get("input_tokens")
        or summary.get("output_tokens")
    )

    return {
        "conversations_total": len(conversations),
        "conversations_active": len(active_conversations),
        "conversations_deleted": len(conversations) - len(active_conversations),
        "conversations_7d": len(active_7d),
        "conversations_30d": len(active_30d),
        "messages_total": sum(
            int(row.get("message_count") or 0) for row in active_conversations
        ),
        "user_messages_7d": user_messages_7d,
        "user_messages_30d": user_messages_30d,
        "avg_user_messages_7d": round(user_messages_7d / len(active_7d), 1)
        if active_7d
        else 0,
        "avg_user_messages_30d": round(user_messages_30d / len(active_30d), 1)
        if active_30d
        else 0,
        "tokens_total": tokens_30d,
        "tokens_7d": tokens_7d,
        "tokens_30d": tokens_30d,
        "cost_total": cost_30d,
        "cost_7d": cost_7d,
        "cost_30d": cost_30d,
        "avg_cost_30d": round(cost_30d / costed_30d, 4) if costed_30d else 0,
        "conversations_with_usage": costed_30d,
        "users_total": len(users),
        "users_7d": len(
            {row.get("username", "") for row in active_7d if row.get("username")},
        ),
        "users_30d": len(
            {row.get("username", "") for row in active_30d if row.get("username")},
        ),
        "searches_total": len(searches),
        "searches_7d": _count_since(searches, "search_timestamp", week_ago),
        "search_errors": sum(bool(row.get("has_error")) for row in searches),
        "conversation_errors": sum(
            row.get("last_run_status") == "error" for row in active_conversations
        ),
        "top_users": sorted(
            top_users.items(),
            key=lambda item: (-item[1], item[0].casefold()),
        )[:5],
    }


def usage_totals(trace_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum token fields from trace rows.

    Args:
        trace_rows: Rows returned by the trace query service.

    Returns:
        dict[str, Any]: Aggregate usage fields.
    """
    usage = TokenUsage()
    cost_usd = 0.0
    for row in trace_rows:
        usage += TokenUsage.from_mapping(row)
        cost_usd += float(row.get("cost_usd") or 0)
    return {
        **usage.as_dict(),
        "cost_usd": cost_usd,
        "total_tokens": usage.total_tokens,
        "turns": len(trace_rows),
    }


def apply_trace_usage(
    rows: list[dict[str, Any]],
    usage_map: dict[str, dict[str, Any]],
) -> None:
    """Attach trace-derived token and cost fields to conversation rows.

    Args:
        rows: Conversation metadata rows.
        usage_map: Usage keyed by conversation ID.
    """
    for row in rows:
        raw = usage_map.get(str(row.get("id", "")))
        if not raw:
            row["trace_tokens"] = 0
            row["trace_cost"] = None
            row["trace_turns"] = 0
            continue
        usage = TokenUsage.from_mapping(raw)
        row["trace_tokens"] = usage.total_tokens
        if raw.get("cost_usd") is None:
            priced = calculate_cost(usage)
            row["trace_cost"] = priced["total_cost_usd"]
        else:
            row["trace_cost"] = float(raw.get("cost_usd") or 0)
        row["trace_turns"] = int(raw.get("turns") or 0)


def load_trace_usage(
    trace_service: Any,
    conversation_ids: list[str] | None = None,
    *,
    days: int = 90,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Load usage for conversations without breaking the admin page.

    Args:
        trace_service: Trace query service.
        conversation_ids: Conversation IDs to query, or None for all.
        days: Trace retention window to aggregate.

    Returns:
        tuple[dict, str]: Usage map and an error message, if any.
    """
    if conversation_ids is not None and not conversation_ids:
        return {}, ""
    try:
        return trace_service.usage_by_conversation(conversation_ids, days=days), ""
    except TraceQueryError as exc:
        logger.warning("Could not load trace usage: %s", exc)
        return {}, str(exc)
    except Exception as exc:
        logger.exception("Could not load trace usage")
        return {}, str(exc)


def load_trace_usage_windows(
    trace_service: Any,
    conversation_ids: list[str] | None = None,
    *,
    days: int = 30,
    recent_days: int = 7,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], str]:
    """Load long- and short-window usage in one trace query.

    Args:
        trace_service: Trace query service.
        conversation_ids: Conversation IDs to query, or None for all.
        days: Long retention window.
        recent_days: Short retention window.

    Returns:
        tuple[dict, dict, str]: Recent usage, long-window usage, and an error
        message, if any.
    """
    if conversation_ids is not None and not conversation_ids:
        return {}, {}, ""
    try:
        usage = trace_service.usage_by_conversation(
            conversation_ids,
            days=days,
            recent_days=recent_days,
        )
    except TraceQueryError as exc:
        logger.warning("Could not load trace usage: %s", exc)
        return {}, {}, str(exc)
    except Exception as exc:
        logger.exception("Could not load trace usage")
        return {}, {}, str(exc)
    recent = {
        conversation_id: {
            **TokenUsage.from_mapping(row, suffix="_recent").as_dict(),
            "cost_usd": (float(row["cost_recent"]) if "cost_recent" in row else None),
        }
        for conversation_id, row in usage.items()
    }
    return recent, usage, ""


def filter_conversations(
    conversations: list[dict[str, Any]],
    *,
    query: str,
    username: str,
    include_deleted: bool,
) -> list[dict[str, Any]]:
    """Filter conversation metadata for the admin list.

    Args:
        conversations: All conversation metadata.
        query: Free-text search across title, ID, and username.
        username: Username filter.
        include_deleted: Whether deleted conversations are included.

    Returns:
        list[dict[str, Any]]: Filtered conversations.
    """
    text = query.strip().casefold()
    user_filter = username.strip().casefold()
    filtered: list[dict[str, Any]] = []
    for row in conversations:
        if row.get("deleted") and not include_deleted:
            continue
        row_username = str(row.get("username", ""))
        if user_filter and user_filter not in row_username.casefold():
            continue
        if text:
            haystack = " ".join(
                (
                    row_username,
                    str(row.get("id", "")),
                    str(row.get("conversation_title", "")),
                ),
            ).casefold()
            if text not in haystack:
                continue
        filtered.append(row)
    return filtered


def filter_searches(
    searches: list[dict[str, Any]],
    *,
    query: str,
    username: str,
    errors_only: bool,
) -> list[dict[str, Any]]:
    """Filter search metadata for the admin list.

    Args:
        searches: All search metadata.
        query: Free-text search across query, ID, and username.
        username: Username filter.
        errors_only: Only include searches with errors.

    Returns:
        list[dict[str, Any]]: Filtered searches.
    """
    text = query.strip().casefold()
    user_filter = username.strip().casefold()
    filtered: list[dict[str, Any]] = []
    for row in searches:
        if errors_only and not row.get("has_error"):
            continue
        row_username = str(row.get("username", ""))
        if user_filter and user_filter not in row_username.casefold():
            continue
        if text:
            haystack = " ".join(
                (
                    row_username,
                    str(row.get("search_id", "")),
                    str(row.get("query", "")),
                ),
            ).casefold()
            if text not in haystack:
                continue
        filtered.append(row)
    return filtered
