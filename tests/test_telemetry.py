"""Tests for Application Insights telemetry query construction."""

from __future__ import annotations

from backend.admin import telemetry


def test_usage_query_reads_model_chat_spans(monkeypatch):
    """Usage is based on per-model chat spans, not invocation aggregates."""
    captured: dict[str, str] = {}

    def fake_query(query: str, *, days: int):
        captured["query"] = query
        assert days > 0
        return []

    monkeypatch.setattr(telemetry, "_query", fake_query)
    monkeypatch.setattr(telemetry, "_cached", lambda _key, loader: loader())

    telemetry.usage_by_conversation(days=30)

    query = captured["query"]
    assert 'name startswith "chat "' in query
    assert "gen_ai.usage.input_tokens" in query
    assert "taic.turn" in query
