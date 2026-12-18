"""JSON API for the React admin console.

Server-side authorization, filtering, transcript, trace, and cost helpers live
in :mod:`backend.admin.service`. The API returns JSON so the same FastAPI
process can serve the compiled SPA from ``frontend/dist``.
"""

from __future__ import annotations

import json
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from backend import version
from backend.conversation import parse_stored_timestamp
from backend.storage import is_valid_partition_key, is_valid_record_id
from backend.usage import NZD_PER_USD, calculate_cost

from . import service as admin_service
from . import telemetry as trace_queries
from .auth import AdminUser, require_admin

logger = logging.getLogger(__name__)
DEFAULT_DEV_ACCOUNT = "smart-tools-dev@taic.org.nz"


def _dev_accounts() -> set[str]:
    """Return synthetic dev account identities hidden from the admin console."""
    accounts = {DEFAULT_DEV_ACCOUNT}
    configured = os.getenv("DEV_EMAIL", "").strip().lower()
    if configured:
        accounts.add(configured)
    return accounts


def _without_dev_accounts(
    rows: list[dict[str, Any]],
    *,
    include_dev: bool,
) -> list[dict[str, Any]]:
    """Filter synthetic dev-account rows unless explicitly requested.

    Returns:
        list[dict[str, Any]]: Filtered rows.
    """
    if include_dev:
        return rows
    accounts = _dev_accounts()
    return [
        row
        for row in rows
        if str(row.get("username") or "").strip().lower() not in accounts
    ]


def _with_version_urls(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach GitHub version links to admin table rows.

    Args:
        rows: Conversation or search metadata rows.

    Returns:
        list[dict[str, Any]]: Copies with ``app_version_url`` set.
    """
    enriched: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        version_label = str(item.get("app_version") or "").strip()
        item["app_version_url"] = (
            version.url_for_version(version_label) if version_label else None
        )
        enriched.append(item)
    return enriched


def _require_admin_path(username: str, conversation_id: str) -> tuple[str, str]:
    """Validate admin path parameters used as storage keys.

    Args:
        username: Conversation owner partition key.
        conversation_id: Conversation row key.

    Returns:
        tuple[str, str]: Validated username and conversation ID.

    Raises:
        HTTPException: 400 when either value contains unsafe characters.
    """
    if not is_valid_partition_key(username):
        raise HTTPException(status_code=400, detail="Invalid username")
    if not is_valid_record_id(conversation_id):
        raise HTTPException(status_code=400, detail="Invalid conversation ID")
    return username, conversation_id


def mount_admin_api(  # noqa: C901, PLR0915
    app,
    *,
    conversation_store,
    knowledge_search_store,
    trace_service=None,
):
    """Mount the JSON admin API.

    Args:
        app: FastAPI application.
        conversation_store: Conversation metadata store.
        knowledge_search_store: Knowledge-search metadata store.
        trace_service: Application Insights trace service.

    Returns:
        The FastAPI application.
    """
    trace_service = trace_service or trace_queries

    def _admin_headers(response: Response) -> None:
        """Prevent caching of sensitive admin API responses."""
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Referrer-Policy"] = "no-referrer"

    router = APIRouter(
        prefix="/api/admin",
        include_in_schema=False,
        dependencies=[Depends(_admin_headers), Depends(require_admin)],
    )

    @router.get("/session")
    def session(request: Request, admin: AdminUser) -> dict[str, Any]:
        """Return the signed-in admin and a CSRF token.

        Returns:
            dict[str, Any]: Session metadata.
        """
        return {
            "admin": admin,
            "csrf_token": admin_service.csrf_token(request),
            "app_version": version.get_display_version(),
            "environment": version.get_environment(),
            "trace_days": trace_queries.DEFAULT_TRACE_DAYS,
        }

    @router.get("/overview")
    def overview(
        *,
        app_version: str = "",
        include_dev: bool = False,
    ) -> dict[str, Any]:
        """Return dashboard totals and recent records.

        Args:
            app_version: Restrict statistics to one application version.
            include_dev: Include the synthetic local dev account.

        Returns:
            dict[str, Any]: Dashboard payload.
        """
        with ThreadPoolExecutor(max_workers=3) as executor:
            conversations_future = executor.submit(
                admin_service.safe_records,
                lambda: conversation_store.list_all_conversations(
                    include_deleted=True,
                ),
                label="conversations",
            )
            searches_future = executor.submit(
                admin_service.safe_records,
                knowledge_search_store.list_all_search_logs,
                label="searches",
            )
            usage_future = executor.submit(
                admin_service.load_trace_usage_windows,
                trace_service,
                days=30,
                recent_days=7,
            )
            conversations = conversations_future.result()
            searches = searches_future.result()
            usage_7d, usage_30d, trace_error = usage_future.result()

        conversations = _without_dev_accounts(
            conversations,
            include_dev=include_dev,
        )
        searches = _without_dev_accounts(searches, include_dev=include_dev)
        versions = admin_service.version_usage(conversations)
        selected_version = app_version.strip()
        if selected_version:
            conversations = [
                row
                for row in conversations
                if str(row.get("app_version") or "unknown") == selected_version
            ]
            searches = [
                row
                for row in searches
                if str(row.get("app_version") or "unknown") == selected_version
            ]

        allowed_ids = {str(row.get("id", "")) for row in conversations}
        usage_7d = {key: value for key, value in usage_7d.items() if key in allowed_ids}
        usage_30d = {
            key: value for key, value in usage_30d.items() if key in allowed_ids
        }
        admin_service.apply_trace_usage(conversations, usage_30d)
        recent = _with_version_urls(
            [row for row in conversations if not row.get("deleted")][:10],
        )
        recent_searches = _with_version_urls(
            sorted(
                searches,
                key=lambda row: (
                    parse_stored_timestamp(
                        row.get("search_timestamp") or row.get("created_at"),
                    )
                    or datetime.min.replace(tzinfo=timezone.utc)
                ),
                reverse=True,
            )[:10],
        )
        return {
            "stats": admin_service.dashboard_stats(
                conversations,
                searches,
                usage_7d=usage_7d,
                usage_30d=usage_30d,
            ),
            "trace_error": trace_error,
            "recent_conversations": recent,
            "recent_searches": recent_searches,
            "versions": versions,
            "selected_version": selected_version,
            "nzd_per_usd": NZD_PER_USD,
        }

    @router.get("/conversations")
    def conversations(
        *,
        q: str = "",
        username: str = "",
        include_deleted: bool = False,
        include_dev: bool = False,
        page: int = 1,
    ) -> dict[str, Any]:
        """Return paginated conversation metadata.

        Returns:
            dict[str, Any]: Paginated conversations.
        """
        rows = admin_service.safe_records(
            lambda: conversation_store.list_all_conversations(include_deleted=True),
            label="conversations",
        )
        rows = _without_dev_accounts(rows, include_dev=include_dev)
        filtered = admin_service.filter_conversations(
            rows,
            query=q,
            username=username,
            include_deleted=include_deleted,
        )
        page_rows, current_page, pages = admin_service.paginate(
            filtered,
            page,
            admin_service.CONVERSATIONS_PER_PAGE,
        )
        usage_map, trace_error = admin_service.load_trace_usage(trace_service)
        admin_service.apply_trace_usage(page_rows, usage_map)
        return {
            "rows": _with_version_urls(page_rows),
            "total": len(filtered),
            "page": current_page,
            "pages": pages,
            "trace_error": trace_error,
            "nzd_per_usd": NZD_PER_USD,
        }

    @router.get("/conversations/{username}/{conversation_id}")
    def conversation_detail(
        username: str,
        conversation_id: str,
    ) -> dict[str, Any]:
        """Return one conversation with trace-derived usage and cost.

        Returns:
            dict[str, Any]: Conversation payload.

        Raises:
            HTTPException: When the conversation does not exist.
        """
        username, conversation_id = _require_admin_path(username, conversation_id)
        conversation = conversation_store.load_single_conversation(
            username,
            conversation_id,
            include_deleted=True,
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        messages = conversation.get("messages") or []
        raw_count = len(messages)
        try:
            trace_rows = trace_service.conversation_turns(conversation_id)
            trace_error = ""
        except Exception as exc:
            logger.exception("Could not load traces for %s", conversation_id)
            trace_rows = []
            trace_error = str(exc)

        for trace in trace_rows:
            trace["timestamp_nzt"] = admin_service.format_nzt(
                trace.get("timestamp"),
            )
            trace_usage = {
                "input_tokens": int(trace.get("input_tokens") or 0),
                "output_tokens": int(trace.get("output_tokens") or 0),
                "cached_input_tokens": int(trace.get("cached_input_tokens") or 0),
                "cache_write_tokens": int(trace.get("cache_write_tokens") or 0),
                "reasoning_output_tokens": int(
                    trace.get("reasoning_output_tokens") or 0,
                ),
            }
            trace["total_tokens"] = (
                trace_usage["input_tokens"] + trace_usage["output_tokens"]
            )
            if trace.get("cost_usd") is None:
                trace_cost = calculate_cost(trace_usage)
                trace["cost_usd"] = (
                    trace_cost["total_cost_usd"] if trace_cost["available"] else None
                )

        usage = admin_service.usage_totals(trace_rows)
        cost = calculate_cost(usage)
        if usage["cost_usd"]:
            cost["available"] = True
            cost["total_cost_usd"] = round(float(usage["cost_usd"]), 8)
            cost["total_cost_nzd"] = round(
                float(usage["cost_usd"]) * NZD_PER_USD,
                8,
            )
        conversation["created_at_nzt"] = admin_service.format_nzt(
            conversation.get("created_at"),
        )
        conversation["last_updated_nzt"] = admin_service.format_nzt(
            conversation.get("last_updated"),
        )
        conversation.pop("messages", None)
        conversation["app_version_url"] = (
            version.url_for_version(conversation.get("app_version"))
            if conversation.get("app_version")
            else None
        )
        return {
            "conversation": conversation,
            "transcript": admin_service.conversation_entries(messages),
            "traces": trace_rows,
            "usage": usage,
            "cost": cost,
            "trace_error": trace_error,
            "trace_query": (
                trace_queries.trace_query_for(trace_rows[0]["trace_id"])
                if trace_rows
                else ""
            ),
            "conversation_query": trace_queries.conversation_query_for(
                conversation_id,
            ),
            "raw_message_count": raw_count,
            "nzd_per_usd": NZD_PER_USD,
        }

    @router.get("/conversations/{username}/{conversation_id}/raw")
    def conversation_raw(
        username: str,
        conversation_id: str,
    ) -> Response:
        """Download one conversation as JSON.

        Returns:
            Response: JSON attachment.

        Raises:
            HTTPException: When the conversation does not exist.
        """
        username, conversation_id = _require_admin_path(username, conversation_id)
        conversation = conversation_store.load_single_conversation(
            username,
            conversation_id,
            include_deleted=True,
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        safe_id = re.sub(r"[^A-Za-z0-9._-]", "_", conversation_id) or "conversation"
        return Response(
            content=json.dumps(conversation, indent=2, ensure_ascii=False, default=str),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_id}.json"',
                "Cache-Control": "no-store, private",
            },
        )

    @router.post("/conversations/{username}/{conversation_id}/delete")
    def soft_delete(
        request: Request,
        username: str,
        conversation_id: str,
        admin: AdminUser,
    ) -> dict[str, Any]:
        """Soft-delete a conversation.

        Returns:
            dict[str, Any]: Operation result.
        """
        admin_service.verify_csrf(request)
        username, conversation_id = _require_admin_path(username, conversation_id)
        ok = conversation_store.delete_conversation(username, conversation_id)
        logger.info(
            "admin=%s action=conversation.delete target=%s/%s ok=%s",
            admin,
            username,
            conversation_id,
            ok,
        )
        return {
            "ok": ok,
            "message": "Conversation deleted." if ok else "Delete failed.",
        }

    @router.post("/conversations/{username}/{conversation_id}/restore")
    def restore(
        request: Request,
        username: str,
        conversation_id: str,
        admin: AdminUser,
    ) -> dict[str, Any]:
        """Restore a soft-deleted conversation.

        Returns:
            dict[str, Any]: Operation result.
        """
        admin_service.verify_csrf(request)
        username, conversation_id = _require_admin_path(username, conversation_id)
        ok = conversation_store.restore_conversation(username, conversation_id)
        logger.info(
            "admin=%s action=conversation.restore target=%s/%s ok=%s",
            admin,
            username,
            conversation_id,
            ok,
        )
        return {
            "ok": ok,
            "message": "Conversation restored." if ok else "Restore failed.",
        }

    @router.post("/conversations/{username}/{conversation_id}/purge")
    def purge(
        request: Request,
        username: str,
        conversation_id: str,
        admin: AdminUser,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Permanently delete a conversation.

        Returns:
            dict[str, Any]: Operation result.

        Raises:
            HTTPException: When confirmation does not match.
        """
        admin_service.verify_csrf(request)
        username, conversation_id = _require_admin_path(username, conversation_id)
        confirm = str((payload or {}).get("confirm") or "").strip()
        if confirm != conversation_id:
            raise HTTPException(
                status_code=400,
                detail="Type the conversation ID to confirm permanent deletion.",
            )
        ok = conversation_store.purge_conversation(username, conversation_id)
        logger.warning(
            "admin=%s action=conversation.purge target=%s/%s ok=%s",
            admin,
            username,
            conversation_id,
            ok,
        )
        return {
            "ok": ok,
            "message": "Conversation permanently deleted." if ok else "Purge failed.",
        }

    @router.get("/searches")
    def searches(
        *,
        q: str = "",
        username: str = "",
        errors_only: bool = False,
        include_dev: bool = False,
        page: int = 1,
    ) -> dict[str, Any]:
        """Return paginated search metadata.

        Returns:
            dict[str, Any]: Paginated searches.
        """
        rows = admin_service.safe_records(
            knowledge_search_store.list_all_search_logs,
            label="searches",
        )
        rows = _without_dev_accounts(rows, include_dev=include_dev)
        filtered = admin_service.filter_searches(
            rows,
            query=q,
            username=username,
            errors_only=errors_only,
        )
        page_rows, current_page, pages = admin_service.paginate(
            filtered,
            page,
            admin_service.SEARCHES_PER_PAGE,
        )
        return {
            "rows": _with_version_urls(page_rows),
            "total": len(filtered),
            "page": current_page,
            "pages": pages,
        }

    app.include_router(router)
    return app
