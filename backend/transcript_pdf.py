"""Render a conversation transcript as a formatted PDF."""

from __future__ import annotations

import io
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

logger = logging.getLogger(__name__)

BRAND = colors.HexColor("#0f766e")
INK = colors.HexColor("#0f172a")
MUTED = colors.HexColor("#64748b")
LINE = colors.HexColor("#cbd5e1")
USER_BG = colors.HexColor("#e8f1fb")
ASSISTANT_BG = colors.HexColor("#f3f5f8")
ACTIVITY_BG = colors.HexColor("#f8fafc")
CODE_BG = colors.HexColor("#0f172a")
USER_LABEL_BG = colors.HexColor("#1d4ed8")
ASSISTANT_LABEL_BG = BRAND
USER_BODY_BG = colors.HexColor("#f8fbff")
ASSISTANT_BODY_BG = colors.white
ACTIVITY_LABEL_BG = colors.HexColor("#ccfbf1")

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 18 * mm
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN

_FONT_REGULAR = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"
_FONT_MONO = "Courier"
_FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
if (_FONT_DIR / "DejaVuSans.ttf").is_file():
    try:
        pdfmetrics.registerFont(TTFont("DejaVuSans", str(_FONT_DIR / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", str(_FONT_DIR / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFont(TTFont("DejaVuSans-Oblique", str(_FONT_DIR / "DejaVuSans-Oblique.ttf")))
        pdfmetrics.registerFont(
            TTFont("DejaVuSans-BoldOblique", str(_FONT_DIR / "DejaVuSans-BoldOblique.ttf")),
        )
        pdfmetrics.registerFontFamily(
            "DejaVuSans",
            normal="DejaVuSans",
            bold="DejaVuSans-Bold",
            italic="DejaVuSans-Oblique",
            boldItalic="DejaVuSans-BoldOblique",
        )
        if (_FONT_DIR / "DejaVuSansMono.ttf").is_file():
            pdfmetrics.registerFont(TTFont("DejaVuSansMono", str(_FONT_DIR / "DejaVuSansMono.ttf")))
            _FONT_MONO = "DejaVuSansMono"
        _FONT_REGULAR = "DejaVuSans"
        _FONT_BOLD = "DejaVuSans-Bold"
    except Exception:
        logger.debug("Could not register DejaVu fonts for transcript PDFs", exc_info=True)

_EMOJI_RE = re.compile(
    r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF"
    r"\U0001F1E6-\U0001F1FF\u2300-\u23FF\uFE0F\u200D]",
)


def _clean_text(text: str) -> str:
    """Remove emoji that the PDF fonts cannot render."""
    return _EMOJI_RE.sub("", str(text or "")).strip()


def _style(name: str, **kwargs: Any) -> ParagraphStyle:
    defaults: dict[str, Any] = {
        "fontName": _FONT_REGULAR,
        "fontSize": 9.5,
        "leading": 13,
        "textColor": INK,
    }
    defaults.update(kwargs)
    return ParagraphStyle(name, **defaults)


BRAND_LABEL = _style("TranscriptBrand", fontName=_FONT_BOLD, fontSize=8, leading=10, textColor=BRAND, spaceAfter=2)
TITLE = _style("TranscriptTitle", fontName=_FONT_BOLD, fontSize=16, leading=20, textColor=INK, spaceAfter=2)
SUBTITLE = _style("TranscriptSubtitle", fontSize=9.5, leading=12, textColor=MUTED, spaceAfter=6)
META_KEY = _style("TranscriptMetaKey", fontName=_FONT_BOLD, fontSize=8, leading=10.5, textColor=MUTED)
META_VALUE = _style("TranscriptMetaValue", fontSize=8.5, leading=11, textColor=INK)
BODY = _style("TranscriptBody", fontSize=9.5, leading=13, spaceAfter=4)
BODY_RESPONSE = _style("TranscriptResponseBody", fontSize=10.2, leading=14.2, spaceAfter=5)
BULLET = _style("TranscriptBullet", fontSize=9.5, leading=13, leftIndent=12, bulletIndent=2, spaceAfter=2)
HEADING = _style("TranscriptHeading", fontName=_FONT_BOLD, fontSize=10.5, leading=13, textColor=BRAND, spaceBefore=4, spaceAfter=3)
SPEAKER_USER = _style("TranscriptSpeakerUser", fontName=_FONT_BOLD, fontSize=8, leading=10, textColor=colors.white)
SPEAKER_ASSISTANT = _style("TranscriptSpeakerAssistant", fontName=_FONT_BOLD, fontSize=8, leading=10, textColor=colors.white)
RESPONSE_LABEL = _style("TranscriptResponseLabel", fontName=_FONT_BOLD, fontSize=7, leading=9, textColor=BRAND, spaceAfter=2)
ACTIVITY_LABEL = _style("TranscriptActivityLabel", fontName=_FONT_BOLD, fontSize=8.5, leading=10.5, textColor=colors.HexColor("#115e59"))
ACTIVITY_STEP = _style("TranscriptActivityStep", fontSize=8.2, leading=11, leftIndent=2, spaceAfter=2, wordWrap="CJK")
SUFFIX = _style("TranscriptSuffix", fontSize=8, leading=10.5, textColor=MUTED, spaceBefore=3)
CODE_TEXT = _style(
    "TranscriptCodeText",
    fontName=_FONT_MONO,
    fontSize=7.8,
    leading=10.5,
    textColor=INK,
    backColor=colors.HexColor("#f1f5f9"),
    borderColor=colors.HexColor("#e2e8f0"),
    borderWidth=0.4,
    borderPadding=5,
    spaceBefore=2,
    spaceAfter=4,
    wordWrap="CJK",
)
TABLE_CELL = _style("TranscriptTableCell", fontSize=7.8, leading=10.5)
TABLE_HEADER = _style("TranscriptTableHeader", fontName=_FONT_BOLD, fontSize=7.8, leading=10.5, textColor=colors.white)
BODY_WIDTH = CONTENT_WIDTH - 20


def _inline_markdown(text: str) -> str:
    """Convert a small subset of inline Markdown to ReportLab markup."""
    escaped = escape(_clean_text(text))
    escaped = re.sub(
        r"`([^`]+)`",
        rf'<font face="{_FONT_MONO}" size="8">\1</font>',
        escaped,
    )
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", escaped)
    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        r'<a href="\2" color="#0f766e">\1</a>',
        escaped,
    )
    return escaped.replace("\n", "<br/>")


def _paragraph(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(_inline_markdown(text), style)


def _table_block(lines: list[str], width: float = CONTENT_WIDTH) -> Table | None:
    """Build a simple Markdown table, or return None when it is malformed."""
    rows: list[list[str]] = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells):
            continue
        rows.append(cells)
    if len(rows) < 2:  # noqa: PLR2004
        return None
    columns = max(len(row) for row in rows)
    if columns == 0 or columns > 8:  # noqa: PLR2004
        return None
    normalised = [row + [""] * (columns - len(row)) for row in rows]
    data = []
    for index, row in enumerate(normalised):
        style = TABLE_HEADER if index == 0 else TABLE_CELL
        data.append([Paragraph(_inline_markdown(cell), style) for cell in row])
    column_width = width / columns
    table = Table(data, colWidths=[column_width] * columns, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), BRAND),
                ("GRID", (0, 0), (-1, -1), 0.4, LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ],
        ),
    )
    return table


def _code_paragraph(text: str) -> Paragraph:
    """Render a wrapping code block without overflowing the page."""
    escaped = escape(_clean_text(text)).replace(" ", "&nbsp;").replace("\n", "<br/>")
    return Paragraph(escaped, CODE_TEXT)


def _markdown_flowables(
    text: str,
    body_style: ParagraphStyle,
    *,
    width: float = CONTENT_WIDTH,
) -> list[Any]:
    """Convert common Markdown blocks into ReportLab flowables."""
    flowables: list[Any] = []
    lines = text.replace("\r\n", "\n").split("\n")
    index = 0
    paragraph: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            flowables.append(_paragraph(" ".join(part.strip() for part in paragraph), body_style))
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_paragraph()
            index += 1
            code: list[str] = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code.append(lines[index])
                index += 1
            index += 1
            if code:
                flowables.extend((_code_paragraph("\n".join(code[:80])), Spacer(1, 4)))
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            flush_paragraph()
            table_lines: list[str] = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                table_lines.append(lines[index].strip())
                index += 1
                if len(table_lines) > 60:  # noqa: PLR2004
                    break
            table = _table_block(table_lines, width=width)
            if table is not None:
                flowables.extend((table, Spacer(1, 5)))
            else:
                flowables.append(_paragraph(" ".join(table_lines), body_style))
            continue
        if not stripped:
            flush_paragraph()
            index += 1
            continue
        if stripped.startswith("#"):
            flush_paragraph()
            heading = stripped.lstrip("#").strip()
            flowables.append(_paragraph(heading, HEADING))
            index += 1
            continue
        if re.match(r"^([-*]|\d+\.)\s+", stripped):
            flush_paragraph()
            marker = "•" if re.match(r"^[-*]\s+", stripped) else stripped.split(".", 1)[0] + "."
            content = re.sub(r"^([-*]|\d+\.)\s+", "", stripped, count=1)
            flowables.append(Paragraph(_inline_markdown(content), BULLET, bulletText=marker))
            index += 1
            continue
        paragraph.append(line)
        index += 1
    flush_paragraph()
    return flowables


def _truncate(value: str, limit: int) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _boxed_table(
    label: str,
    label_style: ParagraphStyle,
    label_bg: colors.Color,
    body: list[Any],
    body_bg: colors.Color,
) -> Table:
    """Build one labelled message/activity card."""
    body = body or [Paragraph("", BODY)]
    table = Table(
        [[Paragraph(_inline_markdown(label), label_style)], [body]],
        colWidths=[CONTENT_WIDTH],
        splitByRow=1,
        splitInRow=1,
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), label_bg),
                ("BACKGROUND", (0, 1), (-1, 1), body_bg),
                ("BOX", (0, 0), (-1, -1), 0.6, LINE),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, 0), 5),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 5),
                ("TOPPADDING", (0, 1), (-1, 1), 9),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 9),
            ],
        ),
    )
    return table


def _activity_flowables(item: dict[str, Any]) -> list[Any]:
    steps = item.get("steps") or []
    count = int(item.get("count") or len(steps))
    names = item.get("names") or []
    label = f"Working — {count} {'step' if count == 1 else 'steps'}"
    if names:
        label += " · " + " · ".join(str(name) for name in names[:4])

    body: list[Any] = []
    for step in steps:
        kind = str(step.get("kind") or "tool")
        if kind == "reasoning":
            preview = _truncate(" ".join(str(step.get("content") or "").split()), 240)
            text = "<b>Planning</b>"
            if preview:
                text += f" — {_inline_markdown(preview)}"
            body.append(Paragraph(text, ACTIVITY_STEP))
            continue
        name = str(step.get("name") or step.get("title") or "Tool call").replace("🔧", "").strip()
        arguments = _truncate(" ".join(str(step.get("arguments") or "").split()), 240)
        if step.get("status") == "pending":
            name += " (running)"
        line = f"<b>{_inline_markdown(name)}</b>"
        if arguments:
            line += f' <font face="{_FONT_MONO}" size="7.5">{escape(_clean_text(arguments))}</font>'
        body.append(Paragraph(line, ACTIVITY_STEP))

    if not body:
        body.append(Paragraph("No tool calls recorded.", ACTIVITY_STEP))

    return [
        _boxed_table(label, ACTIVITY_LABEL, ACTIVITY_LABEL_BG, body, ACTIVITY_BG),
        Spacer(1, 9),
    ]


def _message_flowables(item: dict[str, Any]) -> list[Any]:
    role = str(item.get("role") or "assistant")
    is_user = role == "user"
    label = "YOU" if is_user else "TAIC ASSISTANT"
    body = str(item.get("content") or "")
    body_style = BODY if is_user else BODY_RESPONSE
    flowables = _markdown_flowables(body, body_style, width=BODY_WIDTH)
    if not is_user:
        flowables.insert(0, Paragraph("RESPONSE", RESPONSE_LABEL))
    suffix = str(item.get("suffix") or "")
    if suffix:
        flowables.append(Paragraph(_inline_markdown(suffix), SUFFIX))
    return [
        _boxed_table(
            label,
            SPEAKER_USER if is_user else SPEAKER_ASSISTANT,
            USER_LABEL_BG if is_user else ASSISTANT_LABEL_BG,
            flowables,
            USER_BODY_BG if is_user else ASSISTANT_BODY_BG,
        ),
        Spacer(1, 9),
    ]


def _meta_table(
    *,
    conversation_id: str,
    created_at: str,
    last_updated: str,
    generated: datetime,
) -> Table:
    rows = [("Conversation ID", conversation_id)]
    if created_at:
        rows.append(("Created", created_at))
    if last_updated:
        rows.append(("Updated", last_updated))
    rows.append(("Generated", generated.strftime("%d %b %Y %H:%M UTC")))
    data = [
        [Paragraph(key, META_KEY), Paragraph(_inline_markdown(value), META_VALUE)]
        for key, value in rows
    ]
    table = Table(data, colWidths=[34 * mm, CONTENT_WIDTH - 34 * mm])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2e8f0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ],
        ),
    )
    return table


def _draw_footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setStrokeColor(LINE)
    canvas.setLineWidth(0.4)
    canvas.line(MARGIN, 14 * mm, PAGE_WIDTH - MARGIN, 14 * mm)
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN, 9 * mm, "TAIC Smart Assistant — conversation transcript")
    canvas.drawRightString(PAGE_WIDTH - MARGIN, 9 * mm, f"Page {doc.page}")
    canvas.restoreState()


def render_conversation_pdf(
    *,
    conversation_title: str,
    conversation_id: str,
    created_at: str = "",
    last_updated: str = "",
    transcript: list[dict[str, Any]] | None = None,
    generated_at: datetime | None = None,
) -> bytes:
    """Return a formatted PDF transcript for one conversation."""
    buffer = io.BytesIO()
    title = (conversation_title or "Untitled Conversation").strip()
    generated = generated_at or datetime.now(timezone.utc)
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title,
        author="TAIC Smart Tools",
        subject="Conversation transcript",
    )
    story: list[Any] = [
        Paragraph("TAIC SMART TOOLS", BRAND_LABEL),
        Paragraph(_inline_markdown(title), TITLE),
        Paragraph("Conversation transcript", SUBTITLE),
        _meta_table(
            conversation_id=conversation_id,
            created_at=created_at,
            last_updated=last_updated,
            generated=generated,
        ),
        Spacer(1, 7),
        HRFlowable(width="100%", thickness=0.8, color=BRAND, spaceBefore=2, spaceAfter=11),
    ]

    for item in transcript or []:
        if not isinstance(item, dict):
            continue
        if item.get("kind") == "activity":
            story.extend(_activity_flowables(item))
        elif item.get("kind") == "message":
            story.extend(_message_flowables(item))

    if not transcript:
        story.append(_boxed_table(
            "TAIC ASSISTANT",
            SPEAKER_ASSISTANT,
            ASSISTANT_LABEL_BG,
            [Paragraph("This conversation has no transcript yet.", BODY)],
            ASSISTANT_BODY_BG,
        ))

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    return buffer.getvalue()
