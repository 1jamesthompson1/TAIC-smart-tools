"""Gradio presentation layer for TAIC Smart Tools.

This module owns the assistant and knowledge-search handlers, the shared theme
and Blocks layout, and the mounting of the Gradio interfaces. ``app.py`` remains
the composition root: it loads configuration, sets up auth/storage, creates the
long-lived services, and passes them to :func:`mount_ui`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import gradio as gr
import pandas as pd
from gradio.utils import get_upload_folder

from . import searching, version
from .admin.service import current_admin
from .conversation import ConversationHistory

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppServices:
    """Long-lived services shared by the web UI and its handlers."""

    searching: Any
    assistant: Any
    conversation_store: Any
    knowledge_search_store: Any
    static_path: Path


DEV_MODE_BANNER = """
<div style="background:#fef3c7;border:1px solid #f59e0b;color:#78350f;
            padding:6px 10px;border-radius:6px;font-weight:600;text-align:center;">
  DEV MODE — authentication and logging may be disabled. Do not use in production.
</div>
"""


def is_dev_mode() -> bool:
    """Return whether the DEV=true switch is enabled.

    Returns:
        bool: True only when DEV=true.
    """
    return os.getenv("DEV", "false").strip().lower() == "true"


def _delete_confirmation_js(label: str, value: str) -> str:
    """Build a JavaScript confirmation handler with safely encoded values.

    Parameters:
        label: Human-readable name shown in the confirmation dialog.
        value: Value returned when the user confirms.

    Returns:
        str: JavaScript event handler source.
    """
    return (
        "() => {"
        f"const label = {json.dumps(label)};"
        "const message = 'Are you sure you want to delete\\n\\n' + label + "
        "'\\n\\nThis action cannot be undone.';"
        f"return confirm(message) ? {json.dumps(value)} : null;"
        "}"
    )


_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
# Write exports inside Gradio's cache so DownloadButton serves them in place
# instead of making a second copy that would also need cleaning up.
_EXPORT_DIR = Path(get_upload_folder()) / "taic_search_exports"
_EXPORT_TTL_SECONDS = 6 * 60 * 60


def _safe_filename_component(value: str, max_length: int = 20) -> str:
    """Return a filesystem-safe filename component.

    Parameters:
        value: Raw text to sanitise.
        max_length: Maximum length of the returned component.

    Returns:
        str: Sanitised component, or ``"search"`` when nothing usable remains.
    """
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", value).strip("._-")
    return cleaned[:max_length] or "search"


def _cleanup_expired_exports() -> None:
    """Remove stale search-export files from the temporary export directory."""
    if not _EXPORT_DIR.exists():
        return
    cutoff = time.time() - _EXPORT_TTL_SECONDS
    for path in _EXPORT_DIR.iterdir():
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:  # noqa: PERF203 - skip files that disappear mid-cleanup
            _log.debug("Could not remove expired export %s", path, exc_info=True)


def get_welcome_message(request: gr.Request, *, services: AppServices):
    """Get welcome message with user name and version info.

    Returns:
        Tuple of (username string, version info markdown string).
    """
    admin_link = ""
    try:
        fastapi_request = request.request
        if fastapi_request is not None and current_admin(fastapi_request) is not None:
            admin_link = " • [Admin console](/admin)"
    except Exception:  # noqa: BLE001 - the header must never break the page
        _log.debug("Could not determine admin link visibility", exc_info=True)
    return (
        request.username,
        f"**Data:** {services.searching.last_updated} • **App:** {version.get_display_version()} • **DB:** {services.searching.db_version}{admin_link}",
    )


def get_user_name(request: gr.Request):
    """Get the current user's name from the request.

    Returns:
        str: Username.
    """
    return request.username


TAIC_theme = gr.themes.Default(
    primary_hue=gr.themes.utils.colors.Color(
        name="primary_hue",
        c50="#2e679c",
        **{f"c{n}": "#2e679c" for n in range(100, 901, 100)},
        c950="#2e679c",
    ),
    secondary_hue=gr.themes.utils.colors.Color(
        name="secondary_hue",
        c50="#e6dca1",
        **{f"c{n}": "#e6dca1" for n in range(100, 901, 100)},
        c950="#e6dca1",
    ),
    neutral_hue="gray",
)


def get_footer(*, services: AppServices):
    """Read and return the footer HTML content.

    Returns:
        gr.HTML component with footer content.
    """
    with (services.static_path / "footer.html").open(
        "r",
        encoding="utf-8",
    ) as f:
        footer_html = f.read()
    return gr.HTML(footer_html, padding=True)


def handle_undo(history: ConversationHistory, undo_data: gr.UndoData):
    """Handle undo action on a chat message.

    Returns:
        Tuple of (updated history, gradio format, last message).
    """
    last_message = history.undo(undo_data.index)
    return history, history.to_gradio(), last_message


def handle_edit(history: ConversationHistory, edit_data: gr.EditData):
    """Handle edit action on a chat message.

    Returns:
        Tuple of (updated history, gradio format, None, edited value).
    """
    history.edit(edit_data.index, edit_data.value)
    return history, history.to_gradio(), None, edit_data.value


def handle_example_select(
    selection: gr.SelectData,
    current_conversation: ConversationHistory,
):
    """Handle selection of an example query.

    Returns:
        Result of handle_submit for the selected example.
    """
    return handle_submit(selection.value["text"], current_conversation)


def handle_submit(
    user_input,
    history: ConversationHistory = None,
    conversation_id=None,
):
    """Handle submission of a user message.

    Returns:
        Tuple of (textbox, user input string, history, gradio format, conversation id).
    """
    if history is None:
        history = ConversationHistory([])
    history.add_message("user", user_input)

    if conversation_id is None:
        conversation_id = str(uuid.uuid4())

    return (
        gr.Textbox(interactive=False, value=None),
        user_input,
        history,
        history.to_gradio(),
        conversation_id,
    )


def create_or_update_conversation(
    request: gr.Request,
    conversation_id,
    conversation_title,
    history: ConversationHistory,
    *,
    services: AppServices,
):
    """Create or update a conversation in storage.

    Returns:
        Updated conversation title, or None if history is empty.
    """
    if not history:  # ignore instance when history is empty
        return None

    username = request.username

    # Generate conversation title only every 3rd after the first message that
    # the user sends
    if (
        len(
            [msg for msg in history.to_gradio() if msg["role"] == "user"],
        )
        % 3
        == 1
    ):
        try:
            conversation_title = services.assistant.provide_conversation_title(
                history,
            )
        except Exception:  # noqa: BLE001 - title generation is cosmetic
            _log.exception(
                "Failed to generate conversation title for %s; saving without it",
                conversation_id,
            )

    _log.info(f"Looking at updating conversation {conversation_id} for user {username}")

    if os.getenv("NO_LOGS", "false").lower() == "true":
        _log.info(
            "[orange]⚠ NO_LOGS is set to true, skipping storing conversation[/orange]",
        )
        return conversation_title

    # Clean conversation_id to just the UUID part if it has extra formatting
    uuid_regex = (
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    )
    match = re.search(uuid_regex, conversation_id)
    cleaned_conversation_id = match.group(0) if match else conversation_id

    # Store using blob storage (JSON in blob + metadata in table)
    success = services.conversation_store.create_or_update_conversation(
        username=username,
        conversation_id=cleaned_conversation_id,
        history=history,
        conversation_title=conversation_title,
        db_version=services.searching.db_version,
    )

    if not success:
        _log.error(
            f"[bold red]✗ Failed to store conversation {conversation_id}[/bold red]",
        )

    return conversation_title


def get_user_conversations_metadata(request: gr.Request, *, services: AppServices):
    """Get conversation metadata for the current user.

    Returns:
        List of conversation metadata dicts.
    """
    username = request.username

    # Get only conversation metadata (no full message history)
    return services.conversation_store.get_user_conversations_metadata(username)


def load_conversation(
    request: gr.Request,
    conversation_id: str,
    *,
    services: AppServices,
):
    """Load a conversation from storage.

    Returns:
        Tuple of (history, gradio format, conversation id, title, button).
    """
    username = request.username

    _log.info(
        f"[orange]Loading conversation {conversation_id} for user {username}[/orange]",
    )

    # Load the full conversation with message history
    conversation = services.conversation_store.load_single_conversation(
        username,
        conversation_id,
    )
    if conversation:
        # Check version compatibility
        stored_version = conversation.get("app_version")
        is_compatible, version_message = version.is_compatible(stored_version or "")

        if not is_compatible:
            _log.info(
                f"[bold red]⚠ Version incompatibility for conversation {conversation_id}: {version_message}[/bold red]",
            )
            formatted_id = f"ID: `{conversation['id']}`"
            formatted_title = (
                f"{conversation['conversation_title']} ⚠️ *Version Incompatible*"
            )
            # Return empty messages with error indication
            error_message = {
                "display": {
                    "role": "assistant",
                    "content": f"⚠️ **Version Compatibility Error**\n\n{version_message}\n\nThis conversation may not load correctly due to version differences. Consider creating a new conversation.",
                },
                "ai": {
                    "role": "assistant",
                    "content": f"⚠️ **Version Compatibility Error**\n\n{version_message}\n\nThis conversation may not load correctly due to version differences. Consider creating a new conversation.",
                },
            }
            error_messages = [error_message] + conversation["messages"]
            history = ConversationHistory(error_messages)
            return (
                history,
                history.to_gradio(),
                formatted_id,
                formatted_title,
                gr.Button(
                    visible=True,
                ),
            )

        if version_message:  # Minor version differences
            _log.info(
                f"[orange]⚠ Version warning for conversation {conversation_id}: {version_message}[/orange]",
            )
            # Add a subtle warning to the title but still load the conversation
            formatted_title = f"{conversation['conversation_title']}"
        else:
            formatted_title = conversation["conversation_title"]

        _log.info(f"[bold green]✓ Loaded conversation {conversation_id}[/bold green]")

        history = ConversationHistory(conversation["messages"])

        return (
            history,
            history.to_gradio(),
            conversation["id"],
            formatted_title,
            gr.Button(
                visible=True,
            ),
        )
    _log.error(f"[bold red]✗ Failed to load conversation {conversation_id}[/bold red]")
    history = ConversationHistory([])
    return history, [], conversation_id, "Failed to load", gr.Button(visible=True)


def delete_conversation(  # noqa: PLR0913, PLR0917
    request: gr.Request,
    current_conv: gr.State,
    chatbot: gr.Chatbot,
    current_conv_id: gr.State,
    current_conv_title: gr.State,
    to_delete: str | None,
    *,
    services: AppServices,
):
    """Delete a conversation and clear current conversation state if needed.

    Will ask the user for confirmation before calling this function.

    Args:
        request (gr.Request): Gradio request object containing user info.
        current_conv (gr.State): Current conversation state.
        chatbot (gr.Chatbot): Chatbot component to update.
        current_conv_id (gr.State): Current conversation ID state.
        current_conv_title (gr.State): Current conversation title state.
        to_delete (str | None): ID of the conversation to delete, or None if cancelled.
        services: Application services used by the handler.

    Returns:
        Tuple of (updated conversation state, chatbot, conversation id, title, button).
    """
    username = request.username

    if current_conv_id is None:
        new_conversation_button = gr.Button(visible=False)
    else:
        new_conversation_button = gr.Button(visible=True)

    if to_delete is None:
        _log.info("[orange]Deletion of conversation cancelled by user[/orange]")
        return (
            current_conv,
            chatbot,
            current_conv_id,
            current_conv_title,
            new_conversation_button,
        )

    if current_conv_id == to_delete:
        # Clear current conversation if it's the one being deleted
        current_conv = ConversationHistory([])
        chatbot = gr.Chatbot(value=current_conv.to_gradio())
        current_conv_id = None
        current_conv_title = None
        new_conversation_button = gr.Button(visible=False)

    success = services.conversation_store.delete_conversation(
        username,
        to_delete,
    )

    if success:
        _log.info(f"[bold green]✓ Deleted conversation {to_delete}[/bold green]")
    else:
        _log.error(f"[bold red]✗ Failed to delete conversation {to_delete}[/bold red]")
        gr.Warning("Failed to delete conversation. Try again later.")

    return (
        current_conv,
        chatbot,
        current_conv_id,
        current_conv_title,
        new_conversation_button,
    )


def get_user_search_history(request: gr.Request, *, services: AppServices):
    """Get search history for the current user.

    Returns:
        List of search history metadata dicts.
    """
    username = request.username

    # Get only search metadata (no full detailed data)
    searches = services.knowledge_search_store.get_user_search_history(
        username,
        limit=20,
    )
    _log.info(
        f"[bold green]✓ Retrieved metadata for {len(searches)} searches[/bold green]",
    )
    return searches


def delete_search(
    request: gr.Request,
    search_id_to_delete: gr.State,
    *,
    services: AppServices,
):
    """Delete a search.

    Will ask the user for confirmation before calling this function.
    """
    username = request.username

    if search_id_to_delete is None:
        _log.info("[orange]Deletion of search cancelled by user[/orange]")
        return

    success = services.knowledge_search_store.delete_search_log(
        username,
        search_id_to_delete,
    )

    if success:
        _log.info(f"[bold green]✓ Deleted search {search_id_to_delete}[/bold green]")
    else:
        _log.error(
            f"[bold red]✗ Failed to delete search {search_id_to_delete}[/bold red]",
        )
        gr.Warning("Failed to delete search. Try again later.")

    return


def create_complete_search_params(
    query: str,
    year_range: list,
    document_type: list,
    modes: list,
    agencies: list,
):
    """Create complete SearchParams by filling in defaults for any missing fields.

    Returns:
        searching.SearchParams with all fields populated.
    """
    search_type = (
        "none"
        if (not query or query is None)
        else ("fts" if query[0] == '"' and query[-1] == '"' else "vector")
    )
    if search_type == "fts":
        query = query[1:-1]  # Remove quotes for exact match search

    document_type_mapping = {
        "Safety issues": "safety_issue",
        "Safety recommendations": "recommendation",
        "Report sections": "section",
        "Report summaries": "summary",
    }

    mapped_document_type = [
        document_type_mapping[dt] for dt in document_type if dt in document_type_mapping
    ]

    return searching.SearchParams(
        query=query,
        search_type=search_type,
        year_range=year_range,
        document_type=mapped_document_type,
        modes=modes,
        agencies=agencies,
    )


def format_search_results(  # noqa: PLR0913, PLR0917
    results: pd.DataFrame,
    plots: dict,
    info: dict,
    search_settings: searching.SearchParams,
    search_start_time: datetime,
    username: str,
):
    """Format the search results for display and download.

    Returns:
        Tuple of (formatted results DataFrame, results info dict, message string,
        download dict, plots dict).
    """
    results_to_download = results.copy()
    if not results.empty:
        message = f"""Found {info["relevant_results"]} results from database.
_These are the relevant results (out of {info["total_results"]}) from the search of the database, there is a no guarantee of its completeness._"""

    else:
        message = "No results found for the given criteria."
        # Ensure plots are None if no results
        plots = dict.fromkeys(
            ["document_type", "mode", "year", "agency", "event_type"],
        )

    download_dict = {
        "settings": search_settings,
        "results": results_to_download,
        "search_start_time": search_start_time,
        "username": username,
    }

    # Prepare results information
    results_info = {
        "total_results": info.get("total_results", 0),
        "relevant_results": info.get("relevant_results", 0),
        "has_results": results is not None,
        "plots_generated": plots is not None,
    }

    # Add trimmed results data for storage (if available)
    if results is not None:
        # Prepare results for storage (trimmed version)
        trimmed_results = results.head(100).drop(columns=["document"], errors="ignore")
        results_info["sample_results"] = trimmed_results.to_dict(orient="records")

    return results, results_info, message, download_dict, plots


def perform_actual_search(
    settings: searching.SearchParams,
    relevance: float,
    limit: int = 5000,
    username: str | None = None,
    *,
    services: AppServices,
):
    """Execute the actual search against the vector database with logging.

    Returns:
        Tuple of (results DataFrame, info dict, plots dict).

    Raises:
        TimeoutError: If vector embedding times out.
        Exception: Propagates underlying search errors with logging.
    """  # noqa: DOC502
    _log.info(
        "perform_actual_search started: user=%s query=%r search_type=%r limit=%d relevance=%s",
        username or "<none>",
        settings.query,
        settings.search_type,
        limit,
        relevance,
    )
    start = datetime.now(tz=timezone.utc)
    try:
        results, info, plots = services.searching.knowledge_search(
            settings,
            relevance=relevance,
            limit=limit,
            username=username,
        )
    except TimeoutError as e:
        _log.error(
            "perform_actual_search TIMEOUT: user=%s query=%r search_type=%r limit=%d after %.2fs: %s",
            username or "<none>",
            settings.query,
            settings.search_type,
            limit,
            (datetime.now(tz=timezone.utc) - start).total_seconds(),
            e,
            exc_info=True,
        )
        raise
    except Exception:
        _log.error(
            "perform_actual_search FAILED: user=%s query=%r search_type=%r limit=%d",
            username or "<none>",
            settings.query,
            settings.search_type,
            limit,
            exc_info=True,
        )
        raise
    elapsed = (datetime.now(tz=timezone.utc) - start).total_seconds()
    _log.info(
        "perform_actual_search completed in %.2fs: user=%s query=%r rows=%d",
        elapsed,
        username or "<none>",
        settings.query,
        len(results) if hasattr(results, "__len__") else -1,
    )
    if elapsed > 15:  # noqa: PLR2004
        _log.warning(
            "Slow perform_actual_search: %.2fs user=%s query=%r search_type=%r",
            elapsed,
            username or "<none>",
            settings.query,
            settings.search_type,
        )
    return results, info, plots


def perform_search(  # noqa: PLR0913, PLR0917
    username: str,
    query: str,
    year_range_start: int,
    year_range_end: int,
    document_type: list,
    modes: list,
    agencies: list,
    relevance: float,
    *,
    services: AppServices,
):
    """Execute a complete search workflow: search, format, store, and return results.

    Returns:
        Tuple of (results DataFrame, download dict, message string, plots...).

    Raises:
        gradio.Error: If the search encounters a processing error.
    """
    search_start_time = datetime.now(tz=timezone.utc)
    year_range = sorted([int(year_range_start), int(year_range_end)])
    _log.info(
        "perform_search requested: user=%s query=%r year_range=%r document_type=%r modes=%r agencies=%r relevance=%s",
        username,
        query,
        year_range,
        document_type,
        modes,
        agencies,
        relevance,
    )
    error_info = None
    # Ensure these are defined even if create_complete_search_params fails
    search_settings = None
    results = None
    results_info = {}
    plots = {}
    download_dict = {}
    message = ""
    try:  # noqa: PLW0717
        # Build complete search parameters
        search_settings = create_complete_search_params(
            query=query,
            year_range=year_range,
            document_type=document_type,
            modes=modes,
            agencies=agencies,
        )
        _log.info("perform_search params built: %r", search_settings)

        results, info, plots = perform_actual_search(
            settings=search_settings,
            relevance=relevance,
            username=username,
            services=services,
        )

        results, results_info, message, download_dict, plots = format_search_results(
            results,
            plots,
            info,
            search_settings,
            search_start_time,
            username,
        )
        elapsed = (datetime.now(tz=timezone.utc) - search_start_time).total_seconds()
        _log.info(
            "perform_search succeeded in %.2fs: user=%s query=%r rows=%d",
            elapsed,
            username,
            query,
            len(results) if hasattr(results, "__len__") else -1,
        )

    except TimeoutError as e:
        elapsed = (datetime.now(tz=timezone.utc) - search_start_time).total_seconds()
        _log.error(
            "perform_search TIMEOUT after %.2fs: user=%s query=%r error=%s",
            elapsed,
            username,
            query,
            e,
            exc_info=True,
        )
        error_info = {
            "error": f"TimeoutError: {e}",
            "error_type": "TimeoutError",
            "error_trace": traceback.format_exc(),
            "occurred_at": datetime.now(tz=timezone.utc).isoformat(),
            "query": query,
        }
    except Exception as e:  # noqa: BLE001
        elapsed = (datetime.now(tz=timezone.utc) - search_start_time).total_seconds()
        _log.error(
            "perform_search FAILED after %.2fs: user=%s query=%r error=%s",
            elapsed,
            username,
            query,
            e,
            exc_info=True,
        )
        error_info = {
            "error": str(e),
            "error_type": type(e).__name__,
            "error_trace": traceback.format_exc(),
            "occurred_at": datetime.now(tz=timezone.utc).isoformat(),
            "query": query,
        }

    if os.getenv("NO_LOGS", "false").lower() == "true":
        _log.warning(
            "NO_LOGS is true — skipping storing search log (user=%s query=%r)",
            username,
            query,
        )
    else:
        search_id = str(uuid.uuid4())
        try:
            services.knowledge_search_store.store_search_log(
                username=username,
                search_id=search_id,
                search_settings=search_settings,
                relevance=relevance,
                results_info=results_info,
                results=results,
                plots=plots,
                download_dict=download_dict,
                message=message,
                error_info=error_info,
            )
            _log.info(
                "Stored search log: id=%s user=%s query=%r error=%s",
                search_id,
                username,
                query,
                bool(error_info),
            )
        except Exception as e:  # noqa: BLE001
            _log.error(
                "Failed to store search log: id=%s user=%s query=%r error=%s",
                search_id,
                username,
                query,
                e,
                exc_info=True,
            )

    if error_info is not None:
        # Provide more actionable message for timeouts (likely vector embedding hang)
        if error_info.get("error_type") == "TimeoutError":
            msg = (
                "Vector search timed out — the embedding service (Azure OpenAI) "
                "did not respond in time. This usually means the Azure OpenAI "
                "endpoint is slow or unreachable.\n"
                f"Query: {query!r}\n"
                "Try again with a shorter query, use FTS (wrap query in quotes), "
                "or contact support with the query and time."
            )
        else:
            msg = (
                "An error has occurred during your search. Please refresh the "
                "page and try again. If it keeps happening, contact support and "
                "quote the time of the search."
            )
        raise gr.Error(
            title="Error while conducting search",
            message=msg,
            duration=8,
        )

    # Return plots along with results and message
    return (
        results,
        download_dict,
        message,
        plots.get("document_type"),
        plots.get("mode"),
        plots.get("year"),
        plots.get("agency"),
        plots.get("event_type"),
    )


def update_download_button(download_dict: dict):
    """Create a temporary file with search results and update the download button.

    Returns:
        gr.DownloadButton with the file path, or hidden if no usable results.
    """
    results = download_dict.get("results")
    settings = download_dict.get("settings")
    search_start_time = download_dict.get("search_start_time")
    if (
        results is None
        or not isinstance(results, pd.DataFrame)
        or results.empty
        or not isinstance(settings, searching.SearchParams)
        or not isinstance(search_start_time, datetime)
    ):
        return gr.DownloadButton(visible=False)

    save_name = (
        f"{_safe_filename_component(settings.query)}"
        f"_{search_start_time.strftime('%Y-%m-%d_%H-%M-%S')}"
        f"_{uuid.uuid4().hex[:8]}.xlsx"
    )
    _EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    _cleanup_expired_exports()
    file_path = _EXPORT_DIR / save_name

    username = download_dict.get("username", "unknown")
    summary_data = [
        [
            "This spreadsheet contains the results of a search conducted using the TAIC knowledge search tool.",
            "",
        ],
        [
            f"The search was conducted on {search_start_time.strftime('%Y-%m-%d %H:%M:%S')} by {username}. The settings used for the search can be found below and the full results can be found in the 'Results' sheet.",
            "",
        ],
    ]
    for key, value in settings._asdict().items():
        summary_data.append([f"{key}:", str(value)])
    summary_df = pd.DataFrame(summary_data, columns=["Setting", "Value"])

    with pd.ExcelWriter(file_path, engine="xlsxwriter") as writer:
        summary_df.to_excel(writer, index=False, header=False, sheet_name="Summary")
        results.to_excel(writer, index=False, sheet_name="Results")

    return gr.DownloadButton(
        label="Download results (spreadsheet)",
        value=file_path,
        visible=True,
    )


def mount_ui(  # noqa: C901, PLR0913, PLR0914, PLR0915
    fastapi_app,
    auth_dependency,
    *,
    searching,
    assistant,
    conversation_store,
    knowledge_search_store,
    static_path,
):
    """Build and mount the Gradio tool UI and login page.

    Args:
        fastapi_app: FastAPI application to mount the Gradio apps on.
        auth_dependency: Callable used to authenticate Gradio requests.
        searching: Shared Searcher instance.
        assistant: Shared Assistant instance.
        conversation_store: Conversation metadata store.
        knowledge_search_store: Knowledge-search metadata store.
        static_path: Path to the static asset directory.

    Returns:
        The FastAPI app with both Gradio interfaces mounted.
    """
    services = AppServices(
        searching=searching,
        assistant=assistant,
        conversation_store=conversation_store,
        knowledge_search_store=knowledge_search_store,
        static_path=static_path,
    )

    def welcome(request: gr.Request):
        return get_welcome_message(request, services=services)

    def conversations_metadata(request: gr.Request):
        return get_user_conversations_metadata(request, services=services)

    def search_history(request: gr.Request):
        return get_user_search_history(request, services=services)

    def save_conversation(
        request: gr.Request,
        conversation_id,
        conversation_title,
        history: ConversationHistory,
    ):
        return create_or_update_conversation(
            request,
            conversation_id,
            conversation_title,
            history,
            services=services,
        )

    def remove_conversation(  # noqa: PLR0913, PLR0917
        request: gr.Request,
        current_conv: gr.State,
        chatbot: gr.Chatbot,
        current_conv_id: gr.State,
        current_conv_title: gr.State,
        to_delete: str | None,
    ):
        return delete_conversation(
            request,
            current_conv,
            chatbot,
            current_conv_id,
            current_conv_title,
            to_delete,
            services=services,
        )

    def remove_search(request: gr.Request, search_id_to_delete: gr.State):
        return delete_search(request, search_id_to_delete, services=services)

    def run_search(  # noqa: PLR0913, PLR0917
        username: str,
        query: str,
        year_range_start: int,
        year_range_end: int,
        document_type: list,
        modes: list,
        agencies: list,
        relevance: float,
    ):
        return perform_search(
            username,
            query,
            year_range_start,
            year_range_end,
            document_type,
            modes,
            agencies,
            relevance,
            services=services,
        )

    _cleanup_expired_exports()
    with gr.Blocks(  # noqa: PLR1702
        title="TAIC smart tools",
        fill_height=True,
        fill_width=True,
    ) as smart_tools:
        if is_dev_mode():
            gr.HTML(DEV_MODE_BANNER, padding=False)

        username = gr.State()
        smart_tools.load(get_user_name, inputs=None, outputs=username)

        with gr.Row():
            gr.Markdown("# TAIC smart tools")
            data_update = gr.Markdown("Data last updated: ")
            gr.Markdown("Logged in as:")
            username_display = gr.Markdown()
            _logout_button = gr.Button("Logout", link="/logout")

        smart_tools.load(
            welcome,
            inputs=None,
            outputs=[username_display, data_update],
        )

        with gr.Tabs():
            with gr.TabItem("Assistant") as _assistant_tab:
                user_conversations = gr.State([])
                new_input = gr.State(None)
                current_conversation = gr.State(None)
                current_conversation_id = gr.State(None)
                current_conversation_title = gr.State(None)

                chatbot_interface = gr.Chatbot(
                    height="90%",
                    min_height=400,
                    show_label=False,
                    buttons=["copy"],
                    watermark="This paragraph was generated by AI, please check thoroughly before using.",
                    editable="user",
                    avatar_images=(
                        None,
                        "https://www.taic.org.nz/themes/custom/taic/favicon/android-icon-192x192.png",
                    ),
                    render=False,
                    examples=[
                        {
                            "text": "How many safety issues since 2015 mention 'supervision'? Count distinct safety issues and break the result down by agency and mode.",
                        },
                        {
                            "text": "Search for helicopter accidents mentioning engine failure in the last 10 years. How many unique reports, and what were the most common occurrence types?",
                        },
                        {
                            "text": "Compare the safety issues TAIC and ATSB identified in aviation between 2020-2025. What are the top 3 differences in focus areas between the two agencies?",
                        },
                    ],
                    placeholder="#### Welcome to the TAIC smart assistant\nI have access to TAIC's, ATSB's and TSB's investigations reports, safety issues and recommendations from 2000 to present day. Ask me anything in the box below, or try out one of the example questions!\n\n*Please note that while I strive to provide accurate and helpful information, I may occasionally generate incorrect or nonsensical responses. Always verify critical information from authoritative sources.*\n\n##### Example queries (click one to try out)",
                )

                input_text = gr.Textbox(
                    placeholder="Please enter your query here...",
                    show_label=False,
                    submit_btn="Send",
                    render=False,
                    # lines=1 makes Enter submit; Shift+Enter still adds a newline.
                    lines=1,
                )
                new_conversation_button = gr.Button(
                    "New conversation",
                    visible="hidden",
                    render=False,
                )

                smart_tools.load(
                    fn=conversations_metadata,
                    inputs=None,
                    outputs=user_conversations,
                )

                assistant_process = new_input.change(
                    services.assistant.process_input,
                    inputs=[current_conversation, username, current_conversation_id],
                    outputs=[current_conversation, chatbot_interface],
                    trigger_mode="once",
                )
                _ui_update = (
                    assistant_process
                    # Re-enable input before the (potentially slow) storage and
                    # title-generation work so the UI does not appear locked.
                    .then(
                        lambda: gr.Textbox(interactive=True),
                        None,
                        input_text,
                    )
                    .then(
                        lambda: gr.Button(visible=True),
                        None,
                        new_conversation_button,
                    )
                    .then(
                        save_conversation,
                        inputs=[
                            current_conversation_id,
                            current_conversation_title,
                            current_conversation,
                        ],
                        outputs=current_conversation_title,
                    )
                    .then(
                        conversations_metadata,
                        inputs=None,
                        outputs=user_conversations,
                    )
                )
                with gr.Row():
                    with gr.Column(scale=1):
                        gr.Markdown("## Previous conversations")

                        to_delete = gr.JSON(None, visible="hidden")
                        to_delete.change(
                            fn=remove_conversation,
                            inputs=[
                                current_conversation,
                                chatbot_interface,
                                current_conversation_id,
                                current_conversation_title,
                                to_delete,
                            ],
                            outputs=[
                                current_conversation,
                                chatbot_interface,
                                current_conversation_id,
                                current_conversation_title,
                                new_conversation_button,
                            ],
                        ).then(
                            conversations_metadata,
                            inputs=None,
                            outputs=user_conversations,
                        )

                        @gr.render(inputs=[user_conversations])
                        def render_conversations(conversations):
                            """Render the list of previous conversations."""
                            for conversation in conversations:
                                with gr.Group(), gr.Row():
                                    gr.Markdown(
                                        f"### {conversation['conversation_title']}",
                                        container=False,
                                    )
                                    with gr.Column(min_width=40):

                                        def create_load_function(conv_id):
                                            def load_func(request: gr.Request):
                                                return load_conversation(
                                                    request,
                                                    conv_id,
                                                )

                                            return load_func

                                        gr.Button("load conversation", size="sm").click(
                                            fn=create_load_function(conversation["id"]),
                                            inputs=None,
                                            outputs=[
                                                current_conversation,
                                                chatbot_interface,
                                                current_conversation_id,
                                                current_conversation_title,
                                                new_conversation_button,
                                            ],
                                        )
                                        js = _delete_confirmation_js(
                                            conversation["conversation_title"],
                                            conversation["id"],
                                        )
                                        gr.Button(
                                            "delete conversation",
                                            size="sm",
                                        ).click(
                                            None,
                                            None,
                                            to_delete,
                                            js=js,
                                        )

                    with gr.Column(scale=3):
                        with gr.Row():
                            conversation_title = gr.Markdown(None)
                        with gr.Row():
                            conversation_id = gr.Markdown(None)
                            new_conversation_button.render()

                        chatbot_interface.render()

                        # Update the conversation title and id displays when the current conversation state changes
                        current_conversation_title.change(
                            lambda title: f"## {title}" if title else None,
                            inputs=current_conversation_title,
                            outputs=conversation_title,
                        ).then(
                            lambda cid: f"ID: `{cid}`" if cid else None,
                            current_conversation_id,
                            conversation_id,
                        )

                        input_text.render()

                # Handling the clearning of the conversation
                clear_trigger = gr.State(None)
                clear_trigger.change(
                    lambda: (
                        None,
                        [],
                        ConversationHistory([]),
                        None,
                        None,
                    ),
                    None,
                    [
                        conversation_id,
                        chatbot_interface,
                        current_conversation,
                        current_conversation_id,
                        current_conversation_title,
                    ],
                ).then(
                    conversations_metadata,
                    inputs=None,
                    outputs=user_conversations,
                ).then(
                    lambda: gr.Button(visible=False),
                    None,
                    new_conversation_button,
                )

                # uuid.uuid4 is evaluated server-side to produce a fresh trigger value.
                # (js=True would try to transpile it to JS, which isn't possible.)
                chatbot_interface.clear(
                    uuid.uuid4,
                    None,
                    clear_trigger,
                )

                new_conversation_button.click(
                    uuid.uuid4,
                    None,
                    clear_trigger,
                )

                # Handle undo action
                chatbot_interface.undo(
                    fn=handle_undo,
                    inputs=current_conversation,
                    outputs=[current_conversation, chatbot_interface, input_text],
                )

                # Handle examples, edit and submit actions

                chatbot_interface.edit(
                    fn=handle_edit,
                    inputs=current_conversation,
                    outputs=[
                        current_conversation,
                        chatbot_interface,
                        input_text,
                        new_input,
                    ],
                )

                input_text.submit(
                    fn=handle_submit,
                    inputs=[input_text, current_conversation, current_conversation_id],
                    outputs=[
                        input_text,
                        new_input,
                        current_conversation,
                        chatbot_interface,
                        current_conversation_id,
                    ],
                )

                chatbot_interface.example_select(
                    fn=handle_example_select,
                    inputs=[current_conversation],
                    outputs=[
                        input_text,
                        new_input,
                        current_conversation,
                        chatbot_interface,
                        current_conversation_id,
                    ],
                )

            with gr.TabItem("Knowledge Search"):
                search_results_to_download = gr.State(None)
                user_search_history = gr.State([])
                smart_tools.load(
                    search_history,
                    inputs=None,
                    outputs=user_search_history,
                )

                with gr.Row():
                    search_id_to_delete = gr.JSON(None, visible="hidden")
                    search_results = gr.Dataframe(
                        max_chars=1500,
                        max_height=10000,
                        pinned_columns=1,
                        wrap=True,
                        type="pandas",
                        datatype=[
                            "number",
                            "str",
                            "str",
                            "str",
                            "number",
                            "str",
                            "str",
                            "str",
                            "str",
                            "str",
                        ],
                        show_search="search",
                        buttons=["fullscreen"],
                        render=False,
                    )
                    with gr.Column(scale=1):
                        gr.Markdown("## Previous searches")

                        search_id_to_delete.change(
                            remove_search,
                            inputs=search_id_to_delete,
                            outputs=None,
                        ).then(
                            search_history,
                            inputs=None,
                            outputs=user_search_history,
                        )

                        @gr.render(inputs=[user_search_history])
                        def render_search_history(search_history):
                            """Render the list of previous searches."""
                            for search in search_history:
                                with gr.Group(), gr.Row():
                                    query_text = search.get("query", "No query")
                                    max_query_display_length = 30
                                    if len(query_text) > max_query_display_length:
                                        query_text = (
                                            query_text[:max_query_display_length]
                                            + "..."
                                        )
                                    timestamp = search.get(
                                        "search_timestamp",
                                        "Unknown",
                                    )
                                    results_count = search.get("relevant_results", 0)

                                    gr.Markdown(
                                        f"**{query_text}**  \n*{timestamp}* ({results_count} results)",
                                        container=False,
                                    )

                                    js = _delete_confirmation_js(
                                        query_text,
                                        search["search_id"],
                                    )
                                    with gr.Column(min_width=40):
                                        gr.Button(
                                            "delete",
                                            size="sm",
                                        ).click(
                                            None,
                                            None,
                                            search_id_to_delete,
                                            js=js,
                                        )

                    with gr.Column(scale=2):
                        query = gr.Textbox(
                            label="Search Query",
                            submit_btn="Search",
                            placeholder="Enter your search query here...",
                        )
                        with gr.Row():
                            with gr.Column():
                                search_summary = gr.Markdown()
                            with gr.Column():
                                download_button = gr.DownloadButton(
                                    "Download results",
                                    visible=False,
                                )
                    with (
                        gr.Column(scale=1),
                        gr.Accordion("Advanced Search Options", open=True),
                    ):
                        current_year = datetime.now(tz=timezone.utc).year
                        # gradio-rangeslider does not support Gradio 6, so use two native sliders.
                        with gr.Row():
                            year_range_start = gr.Slider(
                                label="Year from",
                                minimum=2000,
                                maximum=current_year,
                                step=1,
                                precision=0,
                                value=2007,
                            )
                            year_range_end = gr.Slider(
                                label="Year to",
                                minimum=2000,
                                maximum=current_year,
                                step=1,
                                precision=0,
                                value=current_year,
                            )
                        document_type = gr.CheckboxGroup(
                            label="Document Type",
                            choices=[
                                "Safety issues",
                                "Safety recommendations",
                                "Report sections",
                                "Report summaries",
                            ],
                            value=["Safety issues", "Safety recommendations"],
                        )
                        modes = gr.CheckboxGroup(
                            label="Modes of Transport",
                            choices=["Aviation", "Rail", "Maritime"],
                            value=["Aviation", "Rail", "Maritime"],
                            type="index",
                        )
                        agencies = gr.CheckboxGroup(
                            label="Agencies",
                            choices=["TAIC", "ATSB", "TSB"],
                            value=["TAIC"],
                        )
                        gr.Markdown(
                            "*Note: Relevance threshold is highly sensitive and should be tuned if too many or too few results are being returned. Increase relevance to reduce the number of results*",
                        )
                        relevance = gr.Slider(
                            label="Relevance",
                            minimum=0,
                            maximum=1,
                            step=0.01,
                            value=0.2,
                        )

                with gr.Accordion(label="Result graphs", open=False), gr.Row():
                    doc_type_plot = gr.Plot()
                    mode_plot = gr.Plot()
                    agency_plot = gr.Plot()
                    year_hist = gr.Plot()
                    event_type_plot = gr.Plot()

                with gr.Row():
                    search_results.render()

                search_outputs = [
                    search_results,
                    search_results_to_download,
                    search_summary,
                    doc_type_plot,
                    mode_plot,
                    year_hist,
                    agency_plot,
                    event_type_plot,
                ]

                search_results.change(
                    update_download_button,
                    search_results_to_download,
                    download_button,
                ).then(
                    search_history,
                    inputs=None,
                    outputs=user_search_history,
                )

                query.submit(
                    run_search,
                    inputs=[
                        username,
                        query,
                        year_range_start,
                        year_range_end,
                        document_type,
                        modes,
                        agencies,
                        relevance,
                    ],
                    outputs=search_outputs,
                )

            with gr.TabItem("Documentation"):
                # read the contents of the user-documentation.md file
                with (services.static_path / "user-documentation.html").open(
                    "r",
                ) as doc_file:
                    documentation_content = doc_file.read()
                gr.HTML(documentation_content, padding=True)

    fastapi_app = gr.mount_gradio_app(
        fastapi_app,
        smart_tools,
        path="/tools",
        auth_dependency=auth_dependency,
        footer_links=[],
        run_history=False,
        theme=TAIC_theme,
        head='<link rel="icon" href="/static/favicon.png" type="image/png">',
        css_paths=["static/styles.css"],
    )

    # Login page shown to unauthenticated users
    with gr.Blocks(
        title="TAIC smart tools login",
        fill_height=True,
    ) as login_page:
        with gr.Column(elem_classes="complete-center"):
            if is_dev_mode():
                gr.HTML(DEV_MODE_BANNER, padding=False)
            gr.Markdown("# TAIC smart tools")
            gr.Markdown(f"**App version:** {version.get_display_version()}")
            gr.Markdown("Please login to continue:")
            gr.Button("Login", link="/login")
            gr.Button("📚 Documentation", link="/documentation", variant="primary")

        _footer = get_footer(services=services)

    return gr.mount_gradio_app(
        fastapi_app,
        login_page,
        path="/login-page",
        footer_links=[],
        run_history=False,
        theme=TAIC_theme,
        head='<link rel="icon" href="/static/favicon.png" type="image/png">',
        css_paths=["static/styles.css"],
    )
