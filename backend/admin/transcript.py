"""Transcript grouping for the admin conversation view."""

from __future__ import annotations

import json
from typing import Any

from backend.conversation import TOOL_RESULT_MARKER, ChatEntry


def _split_tool_content(content: str) -> tuple[str, str]:
    """Split a stored tool card into call text and output.

    Args:
        content: Stored display content.

    Returns:
        tuple[str, str]: Call text and tool output.
    """
    if TOOL_RESULT_MARKER in content:
        call, output = content.split(TOOL_RESULT_MARKER, 1)
        return call.strip(), output.strip()
    return content.strip(), ""


def _tool_step(entry: ChatEntry) -> dict[str, Any]:
    """Build one collapsed activity step from an entry.

    Args:
        entry: Stored conversation entry.

    Returns:
        dict[str, Any]: Display step.
    """
    metadata = entry.metadata or {}
    title = str(metadata.get("title", ""))
    content = entry.content
    model_items = entry.model_items
    first_call = next(
        (item for item in model_items if item.get("type") == "function_call"),
        None,
    )
    call_text, output = _split_tool_content(content)

    if entry.kind == "reasoning":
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
        try:
            entry = ChatEntry.from_storage(raw)
        except (TypeError, ValueError):
            continue

        if entry.kind == "activity":
            continue

        if entry.kind in {"reasoning", "tool"}:
            metadata = entry.metadata or {}
            key = str(metadata.get("parent_id") or "legacy")
            if activity_key is not None and key != activity_key:
                flush_activity()
            activity_key = key
            activity.append(_tool_step(entry))
            continue

        flush_activity()
        activity_key = None
        metadata = entry.metadata or {}
        items.append(
            {
                "kind": "message",
                "role": entry.role,
                "content": entry.content,
                "suffix": entry.display_suffix or "",
                "title": str(metadata.get("title", "")),
            },
        )
    flush_activity()
    return items
