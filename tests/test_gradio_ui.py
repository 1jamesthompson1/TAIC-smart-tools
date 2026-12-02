"""Tests for security-sensitive Gradio UI helpers."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import gradio as gr
import pandas as pd
import pytest

from backend import gradio_ui
from backend.conversation import ConversationHistory
from backend.gradio_ui import (
    _delete_confirmation_js,  # noqa: PLC2701
    _safe_filename_component,  # noqa: PLC2701
    create_or_update_conversation,
    format_search_results,
    perform_search,
    update_download_button,
)
from backend.searching import SearchParams


def _search_params() -> SearchParams:
    """Build minimal search settings for formatting tests.

    Returns:
        SearchParams: Search settings.
    """
    return SearchParams(
        query="engine failure",
        search_type="fts",
        year_range=(2020, 2024),
        document_type=["safety_issue"],
        modes=["0"],
        agencies=["TAIC"],
    )


def test_format_search_results_keeps_url_as_plain_text():
    """Report URLs stay in their own column instead of becoming HTML anchors."""
    frame = pd.DataFrame(
        {
            "agency_id": ["A1"],
            "url": ["https://example.com/<script>alert(1)</script>"],
            "document": ["text"],
        },
    )

    results, _info, _message, download, _plots = format_search_results(
        frame,
        {},
        {"relevant_results": 1, "total_results": 1},
        _search_params(),
        datetime.now(tz=timezone.utc),
        "alice@example.com",
    )

    assert "url" in results.columns
    assert "<a href" not in results["agency_id"].iloc[0]
    assert results["url"].iloc[0] == "https://example.com/<script>alert(1)</script>"
    assert download["results"]["url"].iloc[0] == results["url"].iloc[0]


def test_delete_confirmation_js_encodes_user_values():
    """Dynamic confirmation text is JSON-encoded, not interpolated raw."""
    label = "Report'); alert('xss'); //"
    value = "id'); alert('xss'); //"

    js = _delete_confirmation_js(label, value)

    assert f"const label = {json.dumps(label)};" in js
    assert f"return confirm(message) ? {json.dumps(value)} : null;" in js
    assert "confirm(`" not in js


def test_safe_filename_component_strips_path_characters():
    """Download names cannot contain path separators or empty components."""
    assert _safe_filename_component("../../etc/passwd") == "etc_passwd"
    assert _safe_filename_component("") == "search"
    assert "/" not in _safe_filename_component("a/b")


def test_update_download_button_uses_sanitised_name(tmp_path, monkeypatch):
    """Generated spreadsheets use the sanitised name in the export directory."""
    monkeypatch.setattr(gradio_ui, "_EXPORT_DIR", tmp_path)

    button = update_download_button(
        {
            "settings": _search_params(),
            "results": pd.DataFrame({"value": [1, 2]}),
            "search_start_time": datetime.now(tz=timezone.utc),
            "username": "alice@example.com",
        },
    )

    path = Path(button.value["path"])
    assert path.name.startswith("engine_failure_")
    assert path.suffix == ".xlsx"
    assert path.exists()


def test_update_download_button_hides_incomplete_payload():
    """A failed/partial previous-search payload cannot crash the download handler."""
    button = update_download_button({})

    assert button.visible is False


def test_failed_search_still_reaches_storage(monkeypatch):
    """A failed search must be handed to storage with its error metadata."""
    searching = Mock()
    searching.knowledge_search.side_effect = TimeoutError("embedding timed out")
    search_store = Mock()
    services = gradio_ui.AppServices(
        searching=searching,
        assistant=Mock(),
        conversation_store=Mock(),
        knowledge_search_store=search_store,
        static_path=Path("static"),
    )
    monkeypatch.setenv("NO_LOGS", "false")

    with pytest.raises(gr.Error):
        perform_search(
            username="alice@example.com",
            query="engine failure",
            year_range_start=2020,
            year_range_end=2024,
            document_type=["Safety issues"],
            modes=[0],
            agencies=["TAIC"],
            relevance=0.2,
            services=services,
        )

    search_store.store_search_log.assert_called_once()
    error_info = search_store.store_search_log.call_args.kwargs["error_info"]
    assert error_info["error_type"] == "TimeoutError"


def test_conversation_save_survives_title_generation_failure(monkeypatch):
    """A cosmetic title failure must not prevent the conversation blob being stored."""
    assistant = Mock()
    assistant.provide_conversation_title.side_effect = RuntimeError("model down")
    conversation_store = Mock()
    conversation_store.create_or_update_conversation.return_value = True
    services = gradio_ui.AppServices(
        searching=Mock(db_version=1),
        assistant=assistant,
        conversation_store=conversation_store,
        knowledge_search_store=Mock(),
        static_path=Path("static"),
    )
    monkeypatch.setenv("NO_LOGS", "false")

    history = ConversationHistory([])
    history.add_message("user", "Hello")
    request = SimpleNamespace(username="alice@example.com")

    title = create_or_update_conversation(
        request,
        "11111111-1111-1111-1111-111111111111",
        None,
        history,
        services=services,
    )

    assert title is None
    conversation_store.create_or_update_conversation.assert_called_once()
