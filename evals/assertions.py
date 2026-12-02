"""Deterministic Promptfoo assertions for the TAIC agent.

Promptfoo passes the final answer as ``output`` and the provider's
``metadata`` as ``context["metadata"]``.
"""

from __future__ import annotations

import re
from typing import Any

REPORT_ID = re.compile(r"\bAO-\d{4}-\d{3}\b", re.IGNORECASE)
RETRIEVAL_TOOLS = {"search", "search_report_text", "read_report", "delegate_analysis"}


def _metadata(context: dict[str, Any]) -> dict[str, Any]:
    """Return provider metadata from a Promptfoo assertion context.

    Args:
        context: Promptfoo assertion context.

    Returns:
        dict[str, Any]: Provider metadata, or an empty dict.
    """
    return context.get("metadata") or (context.get("providerResponse") or {}).get(
        "metadata",
        {},
    )


def _calls(context: dict[str, Any]) -> list[dict[str, Any]]:
    """Return tool calls from provider metadata.

    Args:
        context: Promptfoo assertion context.

    Returns:
        list[dict[str, Any]]: Tool calls.
    """
    calls = _metadata(context).get("tool_calls", [])
    return calls if isinstance(calls, list) else []


def check_citations(output: str, context: dict[str, Any]) -> dict[str, Any]:
    """Fail when a cited report ID never appeared in a tool result.

    Args:
        output: Final assistant answer.
        context: Promptfoo assertion context.

    Returns:
        dict: Promptfoo grading result.
    """
    cited = sorted({match.upper() for match in REPORT_ID.findall(output or "")})
    if not cited:
        return {"pass": False, "score": 0.0, "reason": "No report IDs cited."}

    evidence = "\n".join(str(call.get("output", "")) for call in _calls(context))
    missing = [identifier for identifier in cited if identifier not in evidence.upper()]
    if missing:
        return {
            "pass": False,
            "score": 0.0,
            "reason": "Cited IDs not found in tool outputs: " + ", ".join(missing),
        }
    return {
        "pass": True,
        "score": 1.0,
        "reason": f"All {len(cited)} cited IDs appeared in tool outputs.",
    }


def check_retrieval(output: str, context: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
    """Require at least one retrieval tool to have been used.

    Args:
        output: Final assistant answer (unused).
        context: Promptfoo assertion context.

    Returns:
        dict: Promptfoo grading result.
    """
    names = [str(call.get("name", "tool")) for call in _calls(context)]
    used = sorted(set(names) & RETRIEVAL_TOOLS)
    if not used:
        return {
            "pass": False,
            "score": 0.0,
            "reason": "No retrieval tool was called. Tools: " + ", ".join(names),
        }
    return {
        "pass": True,
        "score": 1.0,
        "reason": "Retrieval tools used: " + ", ".join(used),
    }


def check_tool_budget(output: str, context: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
    """Fail when the agent used more than 30 top-level tool calls.

    Args:
        output: Final assistant answer (unused).
        context: Promptfoo assertion context.

    Returns:
        dict: Promptfoo grading result.
    """
    count = _metadata(context).get("num_tool_calls", len(_calls(context)))
    if count > 30:  # noqa: PLR2004
        return {
            "pass": False,
            "score": 0.0,
            "reason": f"Used {count} tool calls; budget is 30.",
        }
    return {
        "pass": True,
        "score": 1.0,
        "reason": f"Used {count} tool calls (budget 30).",
    }
