"""Tests for the conversation transcript PDF renderer."""

from backend.transcript_pdf import render_conversation_pdf


def test_render_conversation_pdf_includes_markdown_and_activity():
    """The PDF renderer handles messages, activity steps, and Markdown tables."""
    transcript = [
        {"kind": "message", "role": "user", "content": "Hello **world**"},
        {
            "kind": "activity",
            "count": 2,
            "names": ["Planning", "search"],
            "pending": False,
            "steps": [
                {
                    "kind": "reasoning",
                    "title": "Reasoning",
                    "content": "Look up reports.",
                    "arguments": "",
                    "output": "",
                    "call_id": "",
                    "status": "done",
                },
                {
                    "kind": "tool",
                    "title": "search",
                    "name": "search",
                    "arguments": '{"query": "engine"}',
                    "output": "Found 3 results",
                    "content": "",
                    "call_id": "call-1",
                    "status": "done",
                },
            ],
        },
        {
            "kind": "message",
            "role": "assistant",
            "content": (
                "## Summary\n\n- One\n- Two\n\n"
                "| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
                "[TAIC](https://taic.org.nz)"
            ),
            "suffix": "Completed in 3.2s",
        },
    ]

    pdf = render_conversation_pdf(
        conversation_title="Helicopter engine failures",
        conversation_id="conversation-1",
        created_at="2026-01-01 00:00:00",
        last_updated="2026-01-02 00:00:00",
        transcript=transcript,
    )

    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 3000  # noqa: PLR2004


def test_render_conversation_pdf_handles_empty_transcript():
    """An empty conversation still produces a valid PDF."""
    pdf = render_conversation_pdf(
        conversation_title="Empty conversation",
        conversation_id="conversation-2",
    )

    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 1000  # noqa: PLR2004
