"""Promptfoo provider for the real TAIC assistant.

Promptfoo calls ``call_api`` once per test case. The provider returns the final
answer as ``output`` and the tool trajectory as ``metadata`` so Python
assertions can check both.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.propagate import extract
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env", override=False)

# Send eval traces to Promptfoo, not Application Insights, and let the
# assistant turn join Promptfoo's trace instead of starting a new root trace.
os.environ.pop("OTEL_SDK_DISABLED", None)
os.environ["APPLICATIONINSIGHTS_CONNECTION_STRING"] = ""
os.environ["TAIC_TRACE_ROOT"] = "0"
os.environ.setdefault("OTEL_SERVICE_NAME", "taic-smart-assistant-eval")
os.environ.setdefault("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "true")

# Promptfoo owns tracing during evals; hide the app's expected App Insights
# "connection string not set" warning.
logging.getLogger("backend.AzureAI").setLevel(logging.ERROR)
logging.getLogger("backend.azure_ai").setLevel(logging.ERROR)


@lru_cache(maxsize=1)
def _setup_tracing() -> TracerProvider:
    """Configure OTLP export to Promptfoo and enable Agent Framework spans.

    Returns:
        TracerProvider: Global tracer provider used by the assistant.
    """
    provider = TracerProvider(
        resource=Resource.create({"service.name": "taic-smart-assistant-eval"}),
    )
    provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)

    from agent_framework.observability import enable_instrumentation  # noqa: PLC0415

    enable_instrumentation(enable_sensitive_data=True)
    return provider


@lru_cache(maxsize=1)
def _get_assistant() -> Any:
    """Build the assistant once per process.

    Returns:
        Assistant: Configured assistant backed by the real model and vector DB.
    """
    try:
        from backend.assistant import Assistant  # noqa: PLC0415
        from backend.searching import Searcher  # noqa: PLC0415
    except ImportError:
        # Older branches use capitalized module names.
        from backend.Assistant import Assistant  # noqa: PLC0415
        from backend.Searching import Searcher  # noqa: PLC0415

    searcher = Searcher(
        db_uri=os.getenv("VECTORDB_PATH"),
        table_name=os.getenv("VECTORDB_TABLE_NAME"),
    )
    return Assistant(
        searcher=searcher,
        openai_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
        model=os.getenv("OPENAI_MODEL"),
    )


def _parse_arguments(raw: Any) -> dict[str, Any]:
    """Parse streamed tool arguments into a dict.

    Args:
        raw: JSON string, dict, or None.

    Returns:
        dict[str, Any]: Parsed arguments or a wrapped raw value.
    """
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {"_raw": str(raw)}
    return parsed if isinstance(parsed, dict) else {"_value": parsed}


async def _run(query: str) -> tuple[str, list[dict[str, Any]], float]:
    """Run one assistant turn and return answer, tool calls, and duration.

    Args:
        query: User query.

    Returns:
        tuple: Final answer, compact tool calls, and duration in seconds.
    """
    from backend.conversation import ConversationHistory  # noqa: PLC0415

    history = ConversationHistory()
    history.add_message("user", query)
    started = time.perf_counter()
    async for _ in _get_assistant().run_turn(history, username="promptfoo"):
        pass
    duration = time.perf_counter() - started

    items = history.to_model_items()
    outputs = {
        item.get("call_id"): str(item.get("output") or "")
        for item in items
        if item.get("type") == "function_call_output"
    }
    calls = [
        {
            "name": item.get("name") or "tool",
            "arguments": _parse_arguments(item.get("arguments")),
            "output": outputs.get(item.get("call_id") or "", "")[:8000],
        }
        for item in items
        if item.get("type") == "function_call"
    ]

    answer = ""
    for entry in reversed(history.entries):
        if entry.role == "assistant" and entry.metadata is None:
            answer = entry.content
            break
    return answer, calls, duration


def call_api(prompt: str, options: dict, context: dict) -> dict[str, Any]:  # noqa: ARG001
    """Run one test case through the assistant.

    Args:
        prompt: Rendered query from Promptfoo.
        options: Provider options (unused).
        context: Promptfoo test context, including ``traceparent``.

    Returns:
        dict: ``output`` answer plus ``metadata`` tool trace.
    """
    tracer_provider = _setup_tracing()
    traceparent = context.get("traceparent")
    parent = extract({"traceparent": traceparent}) if traceparent else None
    test = context.get("test") or {}
    tracer = trace.get_tracer("taic.evals.promptfoo")

    with tracer.start_as_current_span("promptfoo.case", context=parent) as span:
        span.set_attribute("eval.case", str(test.get("description", "")))
        try:
            answer, calls, duration = asyncio.run(_run(prompt))
        except Exception as exc:  # noqa: BLE001
            span.record_exception(exc)
            return {"error": f"{type(exc).__name__}: {exc}"}

        span.set_attribute("eval.tool_calls", len(calls))
        span.set_attribute("eval.duration_s", duration)

    tracer_provider.force_flush()
    return {
        "output": answer,
        "metadata": {
            "tool_calls": calls,
            "num_tool_calls": len(calls),
            "duration_s": round(duration, 1),
        },
    }
