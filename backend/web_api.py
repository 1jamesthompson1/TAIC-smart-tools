"""JSON and AG-UI API for the TAIC Smart Tools SPA.

Provides session, conversation, streamed assistant turns, knowledge search,
and documentation endpoints. The SPA is served separately by FastAPI.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import re
import uuid
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from agent_framework import Message
from agent_framework.ag_ui import (
    AgentFrameworkAgent,
    add_agent_framework_fastapi_endpoint,
)
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.datastructures import MutableHeaders

from backend import searching as searching_module
from backend import version
from backend.admin import service as admin_service
from backend.admin.auth import CurrentUser, require_user
from backend.agui_store import (
    AzureAGUIThreadSnapshotStore,
    InMemoryAGUIThreadSnapshotStore,
    current_agui_scope,
)
from backend.assistant import AssistantPrompts
from backend.assistant_tools import (
    ToolRuntime,
    use_tool_runtime,
)
from backend.conversation_titles import (
    TitleRegistry,
    conversation_title,
    normalise_generated_title,
    retitle_every,
    title_due,
    title_request,
)
from backend.storage import is_valid_record_id
from backend.transcript_pdf import render_conversation_pdf

logger = logging.getLogger(__name__)


class NoStoreApiMiddleware:
    """Add Cache-Control: no-store to every /api response.

    This is a pure ASGI middleware so streaming responses (AG-UI SSE) are not
    buffered or broken.
    """

    def __init__(self, app):
        """Store the wrapped ASGI application."""
        self.app = app

    async def __call__(self, scope, receive, send):
        """Wrap the response start event and add the no-store header."""
        if scope.get("type") != "http" or not scope.get("path", "").startswith(
            "/api/",
        ):
            await self.app(scope, receive, send)
            return

        async def send_with_no_store(message):
            if message.get("type") == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("cache-control", "no-store, private")
            await send(message)

        await self.app(scope, receive, send_with_no_store)


def _require_record_id(value: str, label: str) -> str:
    """Validate a storage record ID from a URL path.

    Args:
        value: Record ID.
        label: Human-readable name for the error message.

    Returns:
        str: The validated ID.

    Raises:
        HTTPException: 400 when the ID contains unsafe characters.
    """
    if not is_valid_record_id(value):
        raise HTTPException(status_code=400, detail=f"Invalid {label}")
    return value


def _as_int(value: Any, *, field: str, default: int) -> int:
    """Parse an optional integer request value.

    Args:
        value: Raw request value.
        field: Field name for the error message.
        default: Value to use when the field is absent.

    Returns:
        int: Parsed integer.

    Raises:
        HTTPException: 400 when the value is not an integer.
    """
    if value is None or (isinstance(value, str) and not value):
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"{field} must be an integer",
        ) from exc


def _as_float(value: Any, *, field: str, default: float) -> float:
    """Parse an optional finite float request value.

    Args:
        value: Raw request value.
        field: Field name for the error message.
        default: Value to use when the field is absent.

    Returns:
        float: Parsed finite float.

    Raises:
        HTTPException: 400 when the value is not a finite number.
    """
    if value is None or (isinstance(value, str) and not value):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"{field} must be a number",
        ) from exc
    if not math.isfinite(parsed):
        raise HTTPException(status_code=400, detail=f"{field} must be finite")
    return parsed


def search_result_records(
    results: Any,
    *,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Convert search result rows into JSON-safe dictionaries.

    Search result frames can contain NaN/NaT values in numeric or datetime
    columns. Replacing missing values with None on the original dtypes turns
    them back into NaN/NaT, which then fails strict JSON serialization with an
    internal server error. Converting to object dtype first keeps None intact.

    Args:
        results: Candidate result frame.
        limit: Maximum number of rows to return.

    Returns:
        list[dict[str, Any]]: JSON-safe result records.
    """
    if not isinstance(results, pd.DataFrame) or results.empty:
        return []
    display = results.head(limit).copy()
    if "document" in display.columns:
        display["document"] = display["document"].astype(str).str.slice(0, 2000)
    display = display.astype(object)
    display = display.where(pd.notna(display), None)
    display = display.replace([float("inf"), float("-inf")], None)
    return display.to_dict(orient="records")


_DOCUMENT_TYPE_LABELS = {
    "safety_issue": "Safety issue",
    "recommendation": "Recommendation",
    "section": "Section",
    "summary": "Summary",
    "report_text": "Report text",
}


def group_report_results(results: Any) -> pd.DataFrame:
    """Collapse matching snippet rows into one row per report.

    Args:
        results: Matched search result rows.

    Returns:
        pd.DataFrame: One row per report with a ``matched`` summary column.
    """
    if not isinstance(results, pd.DataFrame) or results.empty:
        return pd.DataFrame() if not isinstance(results, pd.DataFrame) else results
    if "report_id" not in results.columns:
        return results

    grouped_rows: list[dict[str, Any]] = []
    for _, group in results.groupby("report_id", sort=False, dropna=False):
        row = group.iloc[0].to_dict()
        if "relevance" in results.columns:
            row["relevance"] = group["relevance"].max()
        type_counts = (
            group["document_type"].dropna().astype(str).value_counts()
            if "document_type" in group.columns
            else pd.Series(dtype="int64")
        )
        matched = ", ".join(
            f"{_DOCUMENT_TYPE_LABELS.get(doc_type, doc_type)} ({int(count)})"
            for doc_type, count in type_counts.items()
        )
        row["matched"] = matched or "—"
        row["document_type"] = "report"
        row.pop("document_id", None)
        grouped_rows.append(row)
    return pd.DataFrame(grouped_rows)


def _format_search_outcome(
    results: pd.DataFrame,
    info: dict[str, Any],
    *,
    entire_reports: bool,
) -> tuple[pd.DataFrame, str]:
    """Group results when requested and build the result summary message.

    Args:
        results: Raw matching snippet rows.
        info: Search info dictionary updated in place.
        entire_reports: Whether to collapse rows into reports.

    Returns:
        tuple[pd.DataFrame, str]: Final result frame and message.
    """
    if entire_reports and isinstance(results, pd.DataFrame):
        results = group_report_results(results)
        info["total_results"] = len(results)
        info["relevant_results"] = len(results)
    noun = "reports" if entire_reports else "results"
    message = (
        f"Found {info.get('relevant_results', len(results))} {noun} from database."
        if not results.empty
        else "No results found for the given criteria."
    )
    return results, message


def _optional_non_negative_int(value: Any, *, field: str) -> int | None:
    """Parse an optional non-negative integer filter value.

    Args:
        value: Raw request value.
        field: Field name for validation errors.

    Returns:
        int | None: Parsed value, or None when omitted.

    Raises:
        HTTPException: 400 when the value is not a non-negative integer.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    parsed = _as_int(value, field=field, default=0)
    if parsed < 0:
        raise HTTPException(status_code=400, detail=f"{field} must be >= 0")
    return parsed


def _fatalities_range(body: dict[str, Any]) -> tuple[int, int] | None:
    """Build a fatalities range from optional min/max request fields.

    Args:
        body: Search request body.

    Returns:
        tuple[int, int] | None: Inclusive bounds, with -1 for no upper bound.

    Raises:
        HTTPException: 400 when values are invalid or min exceeds max.
    """
    lower = _optional_non_negative_int(
        body.get("fatalities_min"),
        field="fatalities_min",
    )
    upper = _optional_non_negative_int(
        body.get("fatalities_max"),
        field="fatalities_max",
    )
    if lower is None and upper is None:
        return None
    if lower is None:
        lower = 0
    if upper is None:
        return (lower, -1)
    if lower > upper:
        raise HTTPException(
            status_code=400,
            detail="fatalities_min must be less than or equal to fatalities_max",
        )
    return (lower, upper)


def _as_str_list(
    value: Any,
    *,
    field: str,
    default: list[str],
) -> list[str]:
    """Parse an optional list-of-strings request value.

    Args:
        value: Raw request value.
        field: Field name for the error message.
        default: Values to use when the field is absent.

    Returns:
        list[str]: Parsed list.

    Raises:
        HTTPException: 400 when the value is not a list of strings.
    """
    if value is None:
        return list(default)
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise HTTPException(
            status_code=400,
            detail=f"{field} must be a list of strings",
        )
    return value


def mount_web_api(  # noqa: C901, PLR0915
    app,
    *,
    assistant,
    searching,
    conversation_store,
    knowledge_search_store,
):
    """Mount the SPA JSON and AG-UI API.

    The application must already have ``NoStoreApiMiddleware`` installed by
    its factory; this function only registers routes.

    Args:
        app: FastAPI application.
        assistant: Shared Assistant instance.
        searching: Shared Searcher instance.
        conversation_store: Conversation metadata store.
        knowledge_search_store: Knowledge search metadata store.

    Returns:
        The FastAPI application.
    """
    router = APIRouter(
        prefix="/api",
        include_in_schema=False,
        dependencies=[Depends(require_user)],
    )

    def _load_detailed_search(username: str, search_id: str) -> dict[str, Any]:
        """Load one saved search or raise 404.

        Args:
            username: Search owner.
            search_id: Validated search ID.

        Returns:
            dict[str, Any]: Stored search data.

        Raises:
            HTTPException: 404 when the search does not exist.
        """
        data = knowledge_search_store.load_detailed_search(username, search_id)
        if data is None:
            raise HTTPException(status_code=404, detail="Search not found")
        return data

    @router.get("/session")
    def session(request: Request, user: CurrentUser) -> dict[str, Any]:
        """Return the signed-in user, CSRF token, and app metadata."""
        return {
            "username": user.username,
            "display_name": user.display_name,
            "is_admin": user.is_admin,
            "csrf_token": admin_service.csrf_token(request),
            "app_version": version.get_display_version(),
            "app_version_url": version.get_display_version_url(),
            "production_app_url": version.get_production_app_url(),
            "db_version": searching.db_version,
            "data_last_updated": searching.last_updated,
            "environment": version.get_environment(),
            "dev_mode": version.is_local_environment(),
        }

    @router.get("/conversations")
    def list_conversations(user: CurrentUser) -> dict[str, Any]:
        """List the current user's conversations."""
        rows = conversation_store.get_user_conversations_metadata(user.username)
        return {
            "rows": [
                {
                    **row,
                    "conversation_title": conversation_title(
                        str(row.get("conversation_title") or ""),
                    ),
                }
                for row in rows
            ],
        }

    @router.get("/conversations/{conversation_id}")
    def get_conversation(conversation_id: str, user: CurrentUser) -> dict[str, Any]:
        """Load one conversation and its display transcript."""
        conversation_id = _require_record_id(conversation_id, "conversation ID")
        convo = conversation_store.load_single_conversation(
            user.username,
            conversation_id,
        )
        if convo is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        messages = convo.get("messages") or []
        title = conversation_title(str(convo.get("conversation_title") or ""))
        return {
            "conversation": {
                "id": convo.get("id"),
                "conversation_title": title,
                "created_at": convo.get("created_at"),
                "last_updated": convo.get("last_updated"),
                "message_count": convo.get("message_count", len(messages)),
                "app_version": convo.get("app_version"),
            },
            "transcript": admin_service.conversation_entries(messages),
            "raw_message_count": len(messages),
        }

    @router.get("/conversations/{conversation_id}/transcript.pdf")
    def download_transcript(conversation_id: str, user: CurrentUser):
        """Download one conversation transcript as a formatted PDF."""
        conversation_id = _require_record_id(conversation_id, "conversation ID")
        convo = conversation_store.load_single_conversation(
            user.username,
            conversation_id,
        )
        if convo is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        messages = convo.get("messages") or []
        title = conversation_title(
            str(convo.get("conversation_title") or "Conversation")
        )
        safe_title = (
            re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:60] or "conversation"
        )
        pdf = render_conversation_pdf(
            conversation_title=title,
            conversation_id=conversation_id,
            created_at=str(convo.get("created_at") or ""),
            last_updated=str(convo.get("last_updated") or ""),
            transcript=admin_service.conversation_entries(messages),
        )
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{safe_title}.pdf"'},
        )

    @router.post("/conversations/{conversation_id}/delete")
    def delete_conversation(
        request: Request,
        conversation_id: str,
        user: CurrentUser,
    ) -> dict[str, Any]:
        """Soft-delete a conversation."""
        admin_service.verify_csrf(request)
        conversation_id = _require_record_id(conversation_id, "conversation ID")
        ok = conversation_store.delete_conversation(user.username, conversation_id)
        return {"ok": ok}

    # --- Knowledge search ---
    @router.get("/searches")
    def list_searches(user: CurrentUser) -> dict[str, Any]:
        """List the current user's recent knowledge searches."""
        return {
            "rows": knowledge_search_store.get_user_search_history(
                user.username,
                limit=20,
            )
        }

    @router.get("/searches/{search_id}")
    def get_search(search_id: str, user: CurrentUser) -> dict[str, Any]:
        """Load one saved search and its result rows."""
        search_id = _require_record_id(search_id, "search ID")
        data = _load_detailed_search(user.username, search_id)
        results = data.get("results")
        records = search_result_records(results)
        download = data.get("download_dict", {})
        settings = download.get("settings")
        return {
            "search_id": search_id,
            "query": data.get("query"),
            "settings": settings.as_dict()
            if isinstance(settings, searching_module.SearchParams)
            else {},
            "relevance_threshold": data.get("relevance_threshold"),
            "results": records,
            "message": data.get("message", ""),
            "total_results": data.get("total_results"),
            "relevant_results": data.get("relevant_results"),
            "search_timestamp": data.get("search_timestamp"),
        }

    @router.post("/searches/{search_id}/delete")
    def delete_search(
        request: Request,
        search_id: str,
        user: CurrentUser,
    ) -> dict[str, Any]:
        """Delete a saved search log."""
        admin_service.verify_csrf(request)
        search_id = _require_record_id(search_id, "search ID")
        return {
            "ok": knowledge_search_store.delete_search_log(
                user.username,
                search_id,
            )
        }

    @router.get("/search/options")
    def search_options() -> dict[str, Any]:
        """Return available values for knowledge-search filter inputs."""
        return {"occurrence_types": searching.get_occurrence_types()}

    @router.post("/search")
    def run_search(  # noqa: PLR0914, PLR0915
        request: Request,
        user: CurrentUser,
        body: dict[str, Any] | None = None,
    ):
        """Run a knowledge search and return display-ready rows.

        This is a sync route so FastAPI runs the blocking LanceDB/Azure calls
        in its thread pool instead of blocking the event loop.
        """
        username = user.username
        admin_service.verify_csrf(request)
        body = body or {}
        query = str(body.get("query") or "")
        if len(query) > 10_000:  # noqa: PLR2004
            raise HTTPException(status_code=400, detail="query is too long")
        year_start = _as_int(
            body.get("year_start"),
            field="year_start",
            default=2007,
        )
        year_end = _as_int(
            body.get("year_end"),
            field="year_end",
            default=datetime.now(tz=timezone.utc).year,
        )
        year_range = sorted([year_start, year_end])
        document_types_ui = _as_str_list(
            body.get("document_types"),
            field="document_types",
            default=[],
        )
        modes_ui = _as_str_list(body.get("modes"), field="modes", default=[])
        agencies = _as_str_list(
            body.get("agencies"),
            field="agencies",
            default=["TAIC"],
        )
        if not agencies:
            agencies = ["TAIC"]
        relevance = _as_float(body.get("relevance"), field="relevance", default=0.2)
        location_value = body.get("location")
        if location_value is not None and not isinstance(location_value, str):
            raise HTTPException(status_code=400, detail="location must be a string")
        location = (location_value or "").strip() or None
        occurrence_types = [
            item.strip()
            for item in _as_str_list(
                body.get("occurrence_types"),
                field="occurrence_types",
                default=[],
            )
            if item.strip()
        ]
        fatalities_range = _fatalities_range(body)
        entire_reports = bool(body.get("entire_reports"))

        search_type = (
            "none"
            if not query
            else (
                "fts"
                if query.startswith('"') and query.endswith('"') and len(query) > 1
                else "vector"
            )
        )
        clean_query = query[1:-1] if search_type == "fts" else query

        doc_map = {
            "Safety issues": "safety_issue",
            "Safety recommendations": "recommendation",
            "Report sections": "section",
            "Report summaries": "summary",
        }
        mapped_docs = [doc_map[d] for d in document_types_ui if d in doc_map]
        mapped_modes = [searching_module.MODE_IDS.get(m, m) for m in modes_ui]

        params = searching_module.SearchParams(
            query=clean_query,
            search_type=search_type,
            year_range=tuple(year_range),
            document_type=mapped_docs,
            modes=mapped_modes,
            agencies=agencies,
            location=location,
            occurrence_type=occurrence_types,
            fatalities_range=fatalities_range,
        )

        search_start = datetime.now(tz=timezone.utc)
        search_id = str(uuid.uuid4())
        error_info = None
        results_df = pd.DataFrame()
        info: dict[str, Any] = {}
        message = ""
        try:
            results_df, info, _plots = searching.knowledge_search(
                params,
                relevance=relevance,
                limit=5000,
                username=username,
                include_plots=False,
            )
            results_df, message = _format_search_outcome(
                results_df,
                info,
                entire_reports=entire_reports,
            )
        except Exception as exc:
            logger.exception("Search failed")
            error_info = {"error": str(exc), "error_type": type(exc).__name__}
            message = f"Search failed: {exc}"

        records = search_result_records(results_df)

        if not version.logs_disabled():
            try:
                download_dict = {
                    "settings": params,
                    "results": results_df
                    if isinstance(results_df, pd.DataFrame)
                    else pd.DataFrame(),
                    "search_start_time": search_start,
                    "username": username,
                }
                knowledge_search_store.store_search_log(
                    username=username,
                    search_id=search_id,
                    search_settings=params,
                    relevance=relevance,
                    results_info={
                        "total_results": info.get("total_results", 0),
                        "relevant_results": info.get("relevant_results", 0),
                    },
                    results=results_df
                    if isinstance(results_df, pd.DataFrame)
                    else pd.DataFrame(),
                    plots={},
                    download_dict=download_dict,
                    message=message,
                    error_info=error_info,
                )
            except Exception:
                logger.exception("Failed to store search log")

        if error_info:
            raise HTTPException(status_code=500, detail=message)

        return {
            "search_id": search_id,
            "results": records,
            "message": message,
            "total_results": info.get("total_results", len(records)),
            "relevant_results": info.get("relevant_results", len(records)),
        }

    @router.get("/searches/{search_id}/export")
    def export_search(search_id: str, user: CurrentUser):
        """Download a saved search as an Excel workbook."""
        search_id = _require_record_id(search_id, "search ID")
        data = _load_detailed_search(user.username, search_id)
        download_dict = data.get("download_dict", {})
        results = download_dict.get("results")
        settings = download_dict.get("settings")
        if not isinstance(results, pd.DataFrame) or results.empty:
            raise HTTPException(status_code=404, detail="No results to export")

        output = io.BytesIO()
        summary = [["TAIC Smart Tools search export", ""]]
        for key, value in (
            settings.as_dict()
            if isinstance(settings, searching_module.SearchParams)
            else {}
        ).items():
            summary.append([f"{key}:", str(value)])
        summary_df = pd.DataFrame(summary, columns=["Setting", "Value"])
        with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
            summary_df.to_excel(writer, index=False, header=False, sheet_name="Summary")
            results.to_excel(writer, index=False, sheet_name="Results")
        output.seek(0)
        filename = f"search_{search_id[:8]}.xlsx"
        return Response(
            content=output.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # --- MAF AG-UI endpoint for the assistant-ui thread ---
    agui_agent = assistant.build_agent()
    title_registry = TitleRegistry()
    snapshot_store = (
        InMemoryAGUIThreadSnapshotStore()
        if version.logs_disabled()
        else AzureAGUIThreadSnapshotStore(
            conversation_store,
            db_version=searching.db_version,
            title_registry=title_registry,
        )
    )

    @router.post("/conversations/{conversation_id}/reset-thread")
    async def reset_thread(
        request: Request,
        conversation_id: str,
        user: CurrentUser,
    ) -> dict[str, bool]:
        """Clear the stored AG-UI branch before an edited message is sent."""
        admin_service.verify_csrf(request)
        conversation_id = _require_record_id(conversation_id, "conversation ID")
        await snapshot_store.reset(scope=user.username, thread_id=conversation_id)
        return {"ok": True}

    class ToolRuntimeAgent:
        """Wrap a MAF agent with the per-user ToolRuntime around each run."""

        def __init__(
            self,
            agent,
            *,
            assistant,
            searching,
            conversation_store,
            title_registry,
        ):
            self._agent = agent
            self._assistant = assistant
            self._searching = searching
            self._conversation_store = conversation_store
            self._title_registry = title_registry
            self._delegate_prompt = AssistantPrompts.delegate_system_prompt()

        @property
        def id(self):
            """Underlying agent id."""
            return self._agent.id

        @property
        def name(self):
            """Underlying agent name."""
            return self._agent.name

        @property
        def description(self):
            """Underlying agent description."""
            return self._agent.description

        def create_session(self, *, session_id=None):
            """Create a session on the underlying agent."""
            return self._agent.create_session(session_id=session_id)

        def get_session(self, service_session_id, *, session_id=None):
            """Get a session from the underlying agent."""
            return self._agent.get_session(service_session_id, session_id=session_id)

        async def _maybe_generate_title(self, messages, session) -> None:
            """Ask the same agent for a title using the cached conversation prefix."""
            if version.logs_disabled():
                return
            scope = current_agui_scope()
            metadata = getattr(session, "metadata", None) or {}
            thread_id = str(metadata.get("ag_ui_thread_id") or "")
            if not scope or not thread_id or not messages:
                return
            message_list = (
                list(messages) if isinstance(messages, (list, tuple)) else [messages]
            )
            user_texts = [
                str(getattr(message, "text", "") or "").strip()
                for message in message_list
                if getattr(message, "role", "") == "user"
                and str(getattr(message, "text", "") or "").strip()
            ]
            if not user_texts:
                return
            existing = await asyncio.to_thread(
                self._conversation_store.load_single_conversation,
                scope,
                thread_id,
                include_deleted=True,
            )
            if existing and existing.get("deleted"):
                return
            old_first_user = next(
                (
                    str(entry.get("content") or "")
                    for entry in (existing or {}).get("messages", [])
                    if isinstance(entry, dict) and entry.get("role") == "user"
                ),
                "",
            )
            first_user_changed = bool(
                old_first_user and old_first_user != user_texts[0],
            )
            title = existing.get("conversation_title") if existing else None
            title_count = (
                int(existing.get("title_user_message_count") or 0) if existing else 0
            )
            if not title_due(
                title=title,
                title_count=title_count,
                user_count=len(user_texts),
                first_user_changed=first_user_changed,
                retitle_every=retitle_every(),
            ):
                return
            prompt = title_request(
                None if (not title or first_user_changed) else title,
            )
            try:
                response = await self._agent.run(
                    [*message_list, Message("user", prompt)],
                    stream=False,
                    session=None,
                )
                generated = normalise_generated_title(getattr(response, "text", ""))
            except Exception:
                logger.exception("Conversation title request failed")
                generated = ""
            self._title_registry.set(
                scope,
                thread_id,
                generated or conversation_title(user_texts[0]),
                len(user_texts),
            )

        async def _record_run_error(self, error: BaseException, session) -> None:
            """Persist a failed run so the admin console can surface it."""
            scope = current_agui_scope()
            metadata = getattr(session, "metadata", None) or {}
            thread_id = str(metadata.get("ag_ui_thread_id") or "")
            if not scope or not thread_id:
                return
            message = f"{type(error).__name__}: {error}"
            try:
                await asyncio.to_thread(
                    self._conversation_store.record_run_error,
                    scope,
                    thread_id,
                    message,
                )
            except Exception:
                logger.exception("Could not record assistant run error")

        def run(self, messages=None, *, stream=False, session=None, **kwargs):
            """Run the underlying agent with the current user's tool runtime."""
            scope = current_agui_scope() or "unknown"
            runtime = ToolRuntime(
                searcher=self._searching,
                username=scope,
                analysis_client=self._assistant.openai_client,
                analysis_model=self._assistant.model,
                delegate_system_prompt=self._delegate_prompt,
            )
            if not stream:

                async def _run():
                    try:
                        with use_tool_runtime(runtime):
                            result = await self._agent.run(
                                messages,
                                session=session,
                                **kwargs,
                            )
                            await self._maybe_generate_title(messages, session)
                            return result
                    except Exception as exc:
                        await self._record_run_error(exc, session)
                        raise

                return _run()

            async def _stream():
                try:
                    with use_tool_runtime(runtime):
                        async for update in self._agent.run(
                            messages,
                            stream=True,
                            session=session,
                            **kwargs,
                        ):
                            yield update
                        await self._maybe_generate_title(messages, session)
                except Exception as exc:
                    await self._record_run_error(exc, session)
                    raise

            return _stream()

    def _agui_scope(request: Request) -> str:
        """Authenticate an AG-UI run and return its authorization scope."""
        user = require_user(request)
        admin_service.verify_csrf(request)
        return user.username

    add_agent_framework_fastapi_endpoint(
        app,
        AgentFrameworkAgent(
            ToolRuntimeAgent(
                agui_agent,
                assistant=assistant,
                searching=searching,
                conversation_store=conversation_store,
                title_registry=title_registry,
            ),
            name="TAIC assistant",
            snapshot_store=snapshot_store,
        ),
        path="/api/agent",
        authorization_scope_resolver=_agui_scope,
        keepalive_seconds=15,
    )

    app.include_router(router)
    return app
