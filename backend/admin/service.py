"""Shared authentication and data helpers for the admin API.

The React admin is backed by :mod:`backend.admin.api`. This module contains
only the server-side authorization, filtering, transcript, trace/cost, and
dashboard helpers; there is no HTML rendering here.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if TYPE_CHECKING:
    from fastapi import Request

from .telemetry import calculate_cost

try:
    NZ_TZ = ZoneInfo("Pacific/Auckland")
except ZoneInfoNotFoundError:  # pragma: no cover - only without tzdata
    NZ_TZ = timezone(timedelta(hours=12))

logger = logging.getLogger(__name__)

CONVERSATIONS_PER_PAGE = 50
SEARCHES_PER_PAGE = 50
ERRORS_PER_PAGE = 50
HALF_DAY_HOURS = 12


def _configured_admins() -> set[str]:
    """Return the normalised ``ADMIN_USERS`` allowlist.

    Returns:
        set[str]: Lower-case identities.
    """
    raw = os.getenv("ADMIN_USERS", "")
    return {part.strip().casefold() for part in re.split(r"[,;]+", raw) if part.strip()}


def admin_stats_names() -> set[str]:
    """Return identities to exclude from dashboard statistics by default.

    Conversation owners and admin allowlist entries are stable email/UPN
    identities.

    Returns:
        set[str]: Normalised admin emails/UPNs.
    """
    return {
        part.strip().casefold()
        for part in re.split(r"[,;]+", os.getenv("ADMIN_USERS", ""))
        if part.strip()
    }


def _dev_no_login() -> bool:
    """Return whether the developer no-login mode is active.

    Returns:
        bool: True for DEV=true and NO_LOGIN=true.
    """
    dev = os.getenv("DEV", "false").strip().lower() == "true"
    no_login = os.getenv("NO_LOGIN", "false").strip().lower() == "true"
    return dev and no_login


def _session_user(request: Request) -> dict[str, Any]:
    """Return the logged-in user claims, including dev no-login mode.

    Args:
        request: Current request.

    Returns:
        dict[str, Any]: User claims, or an empty dict.
    """
    user = request.session.get("user")
    if isinstance(user, dict):
        return user
    if _dev_no_login():
        username = os.getenv("DEV_USERNAME", "devuser")
        user = {
            "name": username,
            "preferred_username": username,
            "email": username,
        }
        request.session["user"] = user
        return user
    return {}


class UserIdentityError(ValueError):
    """Raised when a signed-in user has no email claim."""


def user_identity(user: dict[str, Any]) -> str:
    """Return the email address used for conversation ownership.

    Args:
        user: OIDC/session user claims.

    Returns:
        str: Normalised email address.

    Raises:
        UserIdentityError: If the OIDC claims contain no email address.
    """
    email = user.get("email")
    if not (isinstance(email, str) and email.strip()):
        userinfo = user.get("userinfo")
        if isinstance(userinfo, dict):
            email = userinfo.get("email")
    if isinstance(email, str) and email.strip():
        normalised = email.strip().lower()
        if "@" in normalised:
            return normalised
    msg = "Signed-in user has no valid email claim; cannot determine conversation owner"
    raise UserIdentityError(msg)


def _identity_candidates(user: dict[str, Any]) -> list[str]:
    """Return identities that may match the admin allowlist.

    Args:
        user: Session user claims.

    Returns:
        list[str]: Lower-case identity candidates.
    """
    email = user.get("email")
    if isinstance(email, str) and email.strip():
        return [email.strip().casefold()]
    userinfo = user.get("userinfo")
    if isinstance(userinfo, dict):
        email = userinfo.get("email")
        if isinstance(email, str) and email.strip():
            return [email.strip().casefold()]
    return []


def current_admin(request: Request) -> str | None:
    """Return the matching admin identity, or None.

    Args:
        request: Current request.

    Returns:
        str | None: The allowlist identity that matched.
    """
    admins = _configured_admins()
    if not admins:
        return None
    for candidate in _identity_candidates(_session_user(request)):
        if candidate in admins:
            return candidate
    return None


def is_admin_name(username: str | None) -> bool:
    """Check whether a bare username is in the admin allowlist.

    This is used by the Gradio header, where only ``request.username`` is
    available. Email/UPN matching is handled by :func:`current_admin`.

    Args:
        username: Display username.

    Returns:
        bool: True when the name is allowlisted.
    """
    if not username:
        return False
    return username.strip().casefold() in _configured_admins()


def csrf_token(request: Request) -> str:
    """Return the session CSRF token, creating it when needed.

    Args:
        request: Current request.

    Returns:
        str: CSRF token.
    """
    token = request.session.get("admin_csrf")
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        request.session["admin_csrf"] = token
    return token


def _parse_timestamp(value: Any) -> datetime | None:
    """Parse a stored timestamp into an aware UTC datetime.

    Args:
        value: Datetime or string timestamp.

    Returns:
        datetime | None: Parsed timestamp, or None.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:  # noqa: PERF203 - three formats only
            continue
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def format_nzt(value: Any) -> str:
    """Format a stored UTC timestamp in New Zealand time.

    Args:
        value: Stored timestamp.

    Returns:
        str: Friendly NZT timestamp, or an empty string.
    """
    parsed = _parse_timestamp(value)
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
        timestamp = _parse_timestamp(record.get(field))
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
        row = {
            "input_tokens": int(summary.get("input_tokens") or 0),
            "output_tokens": int(summary.get("output_tokens") or 0),
            "cached_input_tokens": int(summary.get("cached_input_tokens") or 0),
            "cache_write_tokens": int(summary.get("cache_write_tokens") or 0),
            "reasoning_output_tokens": int(
                summary.get("reasoning_output_tokens") or 0,
            ),
        }
        priced = calculate_cost(row)
        tokens += priced["total_tokens"]
        cost += priced["total_cost_usd"]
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
            _parse_timestamp(entry.get("last_updated"))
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
    users = {row.get("username", "") for row in active_conversations if row.get("username")}
    top_users: dict[str, int] = {}
    for row in active_conversations:
        username = str(row.get("username", ""))
        if username:
            top_users[username] = top_users.get(username, 0) + 1

    def _window(rows: list[dict[str, Any]], cutoff: datetime) -> list[dict[str, Any]]:
        return [
            row
            for row in rows
            if (parsed := _parse_timestamp(row.get("last_updated")))
            and parsed >= cutoff
        ]

    active_7d = _window(active_conversations, week_ago)
    active_30d = _window(active_conversations, month_ago)
    user_messages_7d = sum(
        int(row.get("user_message_count") or 0) for row in active_7d
    )
    user_messages_30d = sum(
        int(row.get("user_message_count") or 0) for row in active_30d
    )
    tokens_7d, cost_7d = _usage_window(usage_7d)
    tokens_30d, cost_30d = _usage_window(usage_30d)
    costed_30d = len(usage_30d or {})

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
            {
                row.get("username", "")
                for row in active_7d
                if row.get("username")
            },
        ),
        "users_30d": len(
            {
                row.get("username", "")
                for row in active_30d
                if row.get("username")
            },
        ),
        "searches_total": len(searches),
        "searches_7d": _count_since(searches, "search_timestamp", week_ago),
        "search_errors": sum(bool(row.get("has_error")) for row in searches),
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
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_output_tokens": 0,
    }
    for row in trace_rows:
        for key in totals:
            totals[key] += int(row.get(key) or 0)
    totals["total_tokens"] = totals["input_tokens"] + totals["output_tokens"]
    totals["turns"] = len(trace_rows)
    return totals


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
        usage = {
            "input_tokens": int(raw.get("input_tokens") or 0),
            "output_tokens": int(raw.get("output_tokens") or 0),
            "cached_input_tokens": int(raw.get("cached_input_tokens") or 0),
            "cache_write_tokens": int(raw.get("cache_write_tokens") or 0),
            "reasoning_output_tokens": int(
                raw.get("reasoning_output_tokens") or 0,
            ),
        }
        cost = calculate_cost(usage)
        row["trace_tokens"] = cost["total_tokens"]
        row["trace_cost"] = cost["total_cost_usd"] if cost["available"] else None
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
    except Exception as exc:
        logger.exception("Could not load trace usage")
        return {}, str(exc)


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


def _entry_parts(item: Any) -> dict[str, Any] | None:
    """Normalise a canonical or legacy stored entry for display.

    Args:
        item: Stored message.

    Returns:
        dict[str, Any] | None: Role, content, metadata, model items, or None.
    """
    if not isinstance(item, dict):
        return None
    if "display" in item:
        display = item.get("display")
        if not isinstance(display, dict):
            return None
        role = display.get("role")
        content = display.get("content")
        metadata = display.get("metadata")
        suffix = display.get("display_suffix")
        ai = item.get("ai")
        if isinstance(ai, list):
            model_items = [part for part in ai if isinstance(part, dict)]
        elif isinstance(ai, dict):
            model_items = [ai]
        else:
            model_items = []
    else:
        role = item.get("role")
        content = item.get("content")
        metadata = item.get("metadata")
        suffix = item.get("display_suffix")
        model_items = item.get("model_items")
        if not isinstance(model_items, list):
            model_items = []
        model_items = [part for part in model_items if isinstance(part, dict)]

    return {
        "role": str(role or "assistant"),
        "content": str(content or ""),
        "metadata": metadata if isinstance(metadata, dict) else {},
        "model_items": model_items,
        "suffix": str(suffix) if suffix else "",
    }


def _split_tool_content(content: str) -> tuple[str, str]:
    """Split a stored tool card into call text and output.

    Args:
        content: Stored display content.

    Returns:
        tuple[str, str]: Call text and tool output.
    """
    marker = "\n|\nv\n"
    if marker in content:
        call, output = content.split(marker, 1)
        return call.strip(), output.strip()
    return content.strip(), ""


def _tool_step(parts: dict[str, Any]) -> dict[str, Any]:
    """Build one collapsed activity step from a stored entry.

    Args:
        parts: Normalised entry parts.

    Returns:
        dict[str, Any]: Display step.
    """
    metadata = parts["metadata"]
    title = str(metadata.get("title", ""))
    content = parts["content"]
    model_items = parts["model_items"]
    first_call = next(
        (item for item in model_items if item.get("type") == "function_call"),
        None,
    )
    call_text, output = _split_tool_content(content)
    reasoning = title.startswith("🧠") or content.startswith("🧠")

    if reasoning:
        return {
            "kind": "reasoning",
            "title": title or "🧠 Reasoning",
            "content": content,
            "arguments": "",
            "output": "",
            "call_id": "",
            "status": str(metadata.get("status", "done")),
        }

    name = str((first_call or {}).get("name") or "")
    if not name:
        name = title.replace("🔧", "").replace("✓", "").strip() or "Tool call"
    arguments = (first_call or {}).get("arguments")
    if isinstance(arguments, dict):
        arguments = json.dumps(arguments, default=str)
    arguments = str(arguments or "")
    if not arguments and "(" in call_text:
        start = call_text.find("(") + 1
        arguments = call_text[start:].rsplit(")", 1)[0].strip()
    output_item = next(
        (item for item in model_items if item.get("type") == "function_call_output"),
        None,
    )
    if output_item is not None:
        output = str(output_item.get("output") or "")
    return {
        "kind": "tool",
        "title": title or f"🔧 {name}",
        "content": content,
        "name": name,
        "arguments": arguments,
        "output": output,
        "call_id": str((first_call or {}).get("call_id") or ""),
        "status": str(metadata.get("status", "done")),
    }


def conversation_entries(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group stored entries into messages and collapsible activity steps.

    Args:
        messages: Stored conversation messages.

    Returns:
        list[dict[str, Any]]: Transcript items in conversation order.
    """
    items: list[dict[str, Any]] = []
    activity: list[dict[str, Any]] = []
    activity_key: str | None = None

    def flush_activity() -> None:
        if not activity:
            return
        names = list(
            dict.fromkeys(
                step.get("name")
                or ("Planning" if step["kind"] == "reasoning" else "Tool")
                for step in activity
            ),
        )
        items.append(
            {
                "kind": "activity",
                "steps": list(activity),
                "count": len(activity),
                "names": names[:4],
                "extra_names": max(0, len(names) - 4),
                "pending": any(step["status"] == "pending" for step in activity),
            },
        )
        activity.clear()

    for raw in messages:
        parts = _entry_parts(raw)
        if parts is None:
            continue
        metadata = parts["metadata"]
        title = str(metadata.get("title", ""))
        content = parts["content"]
        if metadata.get("display_only"):
            continue
        internal = (
            bool(metadata.get("parent_id"))
            or title.startswith(
                ("🧠", "🔧", "📖"),
            )
            or content.startswith(("🧠", "🔧", "📖"))
        )
        if internal:
            key = str(metadata.get("parent_id") or "legacy")
            if activity_key is not None and key != activity_key:
                flush_activity()
            activity_key = key
            activity.append(_tool_step(parts))
            continue

        flush_activity()
        activity_key = None
        items.append(
            {
                "kind": "message",
                "role": parts["role"],
                "content": content,
                "suffix": parts["suffix"],
                "title": title,
            },
        )
    flush_activity()
    return items
