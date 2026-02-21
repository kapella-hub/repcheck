"""Paid PDF report generator.

RepCheck's $3 product is a shareable, professional PDF that summarizes the analysis
result and highlights concrete tells.

Implementation notes:
- Uses ReportLab (already a project dependency).
- Produces bytes for storage/upload, and can optionally write to a path.
- Adds a subtle diagonal RepCheck watermark on every page for viral sharing.

The generator is intentionally tolerant of partial/missing fields: it should
*never* crash the user flow due to a missing optional string.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from typing import Iterable, Literal, Sequence

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    SimpleDocTemplate,
    Spacer,
    Paragraph,
    Table,
    TableStyle,
    Flowable,
)


Verdict = Literal["authentic", "suspicious", "likely_fake", "inconclusive"]


class PDFGenerationError(RuntimeError):
    """Raised when the PDF report cannot be produced."""


# --- Brand / design tokens (mirrors docs/PDF_DESIGN.md) ---


@dataclass(frozen=True)
class PDFTheme:
    page_size: tuple[float, float] = LETTER
    margin: float = 0.7 * inch

    # Core palette
    ink: colors.Color = colors.HexColor("#111827")  # gray-900
    muted: colors.Color = colors.HexColor("#6B7280")  # gray-500
    border: colors.Color = colors.HexColor("#E5E7EB")  # gray-200
    panel: colors.Color = colors.HexColor("#F9FAFB")  # gray-50

    brand: colors.Color = colors.HexColor("#2563EB")  # blue-600

    verdict_auth: colors.Color = colors.HexColor("#16A34A")  # green-600
    verdict_susp: colors.Color = colors.HexColor("#F59E0B")  # amber-500
    verdict_fake: colors.Color = colors.HexColor("#DC2626")  # red-600
    verdict_inconclusive: colors.Color = colors.HexColor("#6B7280")  # gray-500

    watermark: colors.Color = colors.HexColor("#111827")


@dataclass(frozen=True)
class WatchInfo:
    brand: str = ""
    model: str = ""
    reference: str = ""


@dataclass(frozen=True)
class PDFReportData:
    report_id: str
    created_at: datetime

    watch: WatchInfo
    verdict: Verdict

    authenticity_confidence: int  # 0..100
    assessment_confidence: int  # 0..100

    # Human-readable bullet points (already composed by the analysis engine)
    key_findings: Sequence[str]

    # More structured details (optional; used if present)
    red_flags: Sequence[str] = ()
    green_flags: Sequence[str] = ()

    missing_views: Sequence[str] = ()
    model_notes: str = ""


def _clamp_int(x: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(x)))


def _safe_str(s: object) -> str:
    return "" if s is None else str(s)


def _verdict_label(verdict: Verdict) -> str:
    return {
        "authentic": "Authentic",
        "suspicious": "Suspicious",
        "likely_fake": "Likely Fake",
        "inconclusive": "Inconclusive",
    }[verdict]


def _verdict_icon(verdict: Verdict) -> str:
    # Use plain unicode glyphs (work well in most PDF viewers).
    return {
        "authentic": "✓",
        "suspicious": "⚠",
        "likely_fake": "✗",
        "inconclusive": "?",
    }[verdict]


def _verdict_color(theme: PDFTheme, verdict: Verdict) -> colors.Color:
    return {
        "authentic": theme.verdict_auth,
        "suspicious": theme.verdict_susp,
        "likely_fake": theme.verdict_fake,
        "inconclusive": theme.verdict_inconclusive,
    }[verdict]


class ConfidenceBar(Flowable):
    def __init__(
        self,
        *,
        label: str,
        value: int,
        color: colors.Color,
        width: float = 5.8 * inch,
        height: float = 0.22 * inch,
    ) -> None:
        super().__init__()
        self.label = label
        self.value = _clamp_int(value, 0, 100)
        self.color = color
        self.width = width
        self.height = height

    def wrap(self, availWidth: float, availHeight: float):  # noqa: N802 (reportlab API)
        return (min(self.width, availWidth), self.height + 14)

    def draw(self) -> None:
        c = self.canv
        w = self.width
        h = self.height

        # Label
        c.setFont("Helvetica", 9)
        c.setFillColor(colors.HexColor("#374151"))
        c.drawString(0, h + 4, f"{self.label}: {self.value}%")

        # Track
        c.setFillColor(colors.HexColor("#E5E7EB"))
        c.roundRect(0, 0, w, h, 4, stroke=0, fill=1)

        # Fill
        fill_w = w * (self.value / 100.0)
        c.setFillColor(self.color)
        c.roundRect(0, 0, fill_w, h, 4, stroke=0, fill=1)


class VerdictBadge(Flowable):
    def __init__(
        self,
        *,
        verdict: Verdict,
        theme: PDFTheme,
        width: float = 2.6 * inch,
        height: float = 0.7 * inch,
    ) -> None:
        super().__init__()
        self.verdict = verdict
        self.theme = theme
        self.width = width
        self.height = height

    def wrap(self, availWidth: float, availHeight: float):  # noqa: N802
        return (min(self.width, availWidth), self.height)

    def draw(self) -> None:
        c = self.canv
        w = self.width
        h = self.height
        col = _verdict_color(self.theme, self.verdict)

        c.setFillColor(colors.white)
        c.setStrokeColor(self.theme.border)
        c.roundRect(0, 0, w, h, 10, stroke=1, fill=1)

        # Left colored pill
        c.setFillColor(col)
        c.roundRect(8, 8, 36, h - 16, 8, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 18)
        c.drawCentredString(26, (h / 2) - 6, _verdict_icon(self.verdict))

        # Text
        c.setFillColor(self.theme.ink)
        c.setFont("Helvetica-Bold", 12)
        c.drawString(52, h - 26, "Verdict")
        c.setFillColor(col)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(52, 14, _verdict_label(self.verdict))


def _bullets(items: Sequence[str]) -> list[str]:
    # Normalize and drop empties.
    out: list[str] = []
    for s in items:
        s2 = _safe_str(s).strip()
        if s2:
            out.append(s2)
    return out


def _watermark_and_footer(theme: PDFTheme, report_id: str):
    """Create an onPage callback for SimpleDocTemplate."""

    def _cb(canvas, doc) -> None:  # reportlab callback signature
        canvas.saveState()

        # Watermark: subtle diagonal "RepCheck" + report id.
        canvas.setFillColor(theme.watermark)
        # Alpha support varies slightly by ReportLab version; best-effort.
        try:
            canvas.setFillAlpha(0.045)
        except Exception:  # noqa: BLE001
            pass
        canvas.setFont("Helvetica-Bold", 56)

        page_w, page_h = theme.page_size
        canvas.translate(page_w * 0.5, page_h * 0.55)
        canvas.rotate(35)
        canvas.drawCentredString(0, 0, "RepCheck")

        canvas.setFont("Helvetica", 14)
        canvas.drawCentredString(0, -42, f"Report ID {report_id}")
        canvas.restoreState()

        # Footer
        canvas.saveState()
        canvas.setStrokeColor(theme.border)
        canvas.setLineWidth(1)
        canvas.line(theme.margin, theme.margin - 10, page_w - theme.margin, theme.margin - 10)

        canvas.setFont("Helvetica", 8.5)
        canvas.setFillColor(theme.muted)
        footer = (
            "Photo-based assessment. Not a guarantee. "
            "RepCheck is not affiliated with any watch manufacturer."
        )
        canvas.drawString(theme.margin, theme.margin - 24, footer)

        canvas.setFont("Helvetica", 8.5)
        canvas.setFillColor(theme.muted)
        canvas.drawRightString(
            page_w - theme.margin,
            theme.margin - 24,
            f"Page {doc.page}",
        )
        canvas.restoreState()

    return _cb


def report_data_from_analysis_result(
    *,
    report_id: str,
    created_at: datetime,
    analysis_result: "object",
) -> PDFReportData:
    """Build PDFReportData from `repcheck.analysis.AnalysisResult`.

    This keeps the PDF generator usable without forcing downstream code to
    understand the PDF's internal data model.

    The function is typed loosely to avoid import cycles in early MVP refactors.
    """

    # Defensive attribute access: don't crash if fields evolve.
    verdict: Verdict = getattr(analysis_result, "verdict")
    watch = WatchInfo(
        brand=_safe_str(getattr(analysis_result, "suspected_brand", "")),
        model=_safe_str(getattr(analysis_result, "suspected_model", "")),
        reference=_safe_str(getattr(analysis_result, "suspected_reference", "")),
    )

    # Pull flags (if available) into short strings.
    vision = getattr(analysis_result, "vision", None)
    red_flags: list[str] = []
    green_flags: list[str] = []
    missing_views: list[str] = []
    model_notes = ""
    if vision is not None:
        for f in getattr(vision, "red_flags", []) or []:
            red_flags.append(_safe_str(getattr(f, "description", "")).strip())
        for f in getattr(vision, "green_flags", []) or []:
            green_flags.append(_safe_str(getattr(f, "description", "")).strip())
        missing_views = [
            _safe_str(x).strip() for x in (getattr(vision, "missing_views", []) or []) if _safe_str(x).strip()
        ]
        model_notes = _safe_str(getattr(vision, "model_notes", ""))

    return PDFReportData(
        report_id=report_id,
        created_at=created_at,
        watch=watch,
        verdict=verdict,
        authenticity_confidence=_clamp_int(int(getattr(analysis_result, "authenticity_confidence", 0)), 0, 100),
        assessment_confidence=_clamp_int(int(getattr(analysis_result, "assessment_confidence", 0)), 0, 100),
        key_findings=tuple(getattr(analysis_result, "top_reasons", []) or []),
        red_flags=tuple(x for x in red_flags if x),
        green_flags=tuple(x for x in green_flags if x),
        missing_views=tuple(missing_views),
        model_notes=model_notes,
    )


class PDFReportGenerator:
    def __init__(self, theme: PDFTheme | None = None) -> None:
        self.theme = theme or PDFTheme()
        self._ensure_fonts_registered()

    def generate(self, *, data: PDFReportData, output_path: str | None = None) -> bytes:
        """Generate the PDF report.

        Args:
            data: Structured report content.
            output_path: If provided, also write the PDF bytes to this path.

        Returns:
            PDF bytes.
        """

        try:
            buf = BytesIO()
            doc = SimpleDocTemplate(
                buf,
                pagesize=self.theme.page_size,
                leftMargin=self.theme.margin,
                rightMargin=self.theme.margin,
                topMargin=self.theme.margin,
                bottomMargin=self.theme.margin + 24,  # reserve room for footer
                title=f"RepCheck Report {data.report_id}",
                author="RepCheck",
            )

            styles = self._styles()
            story: list[Flowable] = []

            story.extend(self._build_header(data=data, styles=styles))
            story.append(Spacer(1, 12))

            story.extend(self._build_watch_info(data=data, styles=styles))
            story.append(Spacer(1, 14))

            story.extend(self._build_verdict_section(data=data, styles=styles))
            story.append(Spacer(1, 14))

            story.extend(self._build_findings(data=data, styles=styles))
            story.append(Spacer(1, 10))

            story.extend(self._build_missing_views(data=data, styles=styles))
            story.append(Spacer(1, 10))

            if _safe_str(data.model_notes).strip():
                story.extend(self._build_notes(data=data, styles=styles))

            doc.build(
                story,
                onFirstPage=_watermark_and_footer(self.theme, data.report_id),
                onLaterPages=_watermark_and_footer(self.theme, data.report_id),
            )

            pdf_bytes = buf.getvalue()
            if output_path:
                with open(output_path, "wb") as f:
                    f.write(pdf_bytes)
            return pdf_bytes
        except Exception as e:  # noqa: BLE001
            raise PDFGenerationError(f"Failed to generate PDF report: {e}") from e

    # --- internals ---

    def _ensure_fonts_registered(self) -> None:
        """Register optional nicer fonts if available.

        ReportLab ships with Helvetica/Times/Courier. If the environment includes
        DejaVu, register it for better unicode coverage. This is best-effort.
        """

        try:
            # DejaVuSans is common on Linux images.
            pdfmetrics.registerFont(TTFont("DejaVuSans", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
            pdfmetrics.registerFont(
                TTFont("DejaVuSans-Bold", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
            )
        except Exception:  # noqa: BLE001
            # Fall back silently.
            return

    def _styles(self):
        theme = self.theme
        base = getSampleStyleSheet()

        # Keep style names explicit to avoid surprises.
        base.add(
            ParagraphStyle(
                name="RC_H1",
                parent=base["Heading1"],
                fontName="Helvetica-Bold",
                fontSize=18,
                leading=22,
                textColor=theme.ink,
                spaceAfter=6,
            )
        )
        base.add(
            ParagraphStyle(
                name="RC_Label",
                parent=base["BodyText"],
                fontName="Helvetica",
                fontSize=9,
                leading=12,
                textColor=theme.muted,
            )
        )
        base.add(
            ParagraphStyle(
                name="RC_Body",
                parent=base["BodyText"],
                fontName="Helvetica",
                fontSize=10.5,
                leading=14,
                textColor=theme.ink,
            )
        )
        base.add(
            ParagraphStyle(
                name="RC_Small",
                parent=base["BodyText"],
                fontName="Helvetica",
                fontSize=9,
                leading=12,
                textColor=theme.ink,
            )
        )
        base.add(
            ParagraphStyle(
                name="RC_SectionTitle",
                parent=base["Heading2"],
                fontName="Helvetica-Bold",
                fontSize=12,
                leading=16,
                textColor=theme.ink,
                spaceAfter=6,
            )
        )
        return base

    def _build_header(self, *, data: PDFReportData, styles) -> list[Flowable]:
        theme = self.theme
        created = data.created_at.date() if isinstance(data.created_at, datetime) else date.today()

        # "Logo": text-based so we don't depend on an asset pipeline yet.
        logo = Paragraph(
            '<font color="#2563EB"><b>Rep</b></font><font color="#111827"><b>Check</b></font>',
            styles["RC_H1"],
        )

        meta = [
            Paragraph("<b>Report ID</b>", styles["RC_Label"]),
            Paragraph(_safe_str(data.report_id), styles["RC_Body"]),
            Spacer(1, 6),
            Paragraph("<b>Date</b>", styles["RC_Label"]),
            Paragraph(created.isoformat(), styles["RC_Body"]),
        ]

        t = Table(
            [[logo, meta]],
            colWidths=[4.3 * inch, 2.2 * inch],
            style=TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEBELOW", (0, 0), (-1, -1), 1, theme.border),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ]
            ),
        )
        return [t]

    def _build_watch_info(self, *, data: PDFReportData, styles) -> list[Flowable]:
        theme = self.theme

        def cell(label: str, value: str) -> list[Flowable]:
            return [
                Paragraph(f"<b>{label}</b>", styles["RC_Label"]),
                Paragraph(_safe_str(value) or "—", styles["RC_Body"]),
            ]

        w = data.watch
        tbl = Table(
            [[cell("Brand", w.brand), cell("Model", w.model), cell("Reference", w.reference)]],
            colWidths=[2.1 * inch, 2.3 * inch, 2.1 * inch],
            style=TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BACKGROUND", (0, 0), (-1, -1), theme.panel),
                    ("BOX", (0, 0), (-1, -1), 1, theme.border),
                    ("INNERGRID", (0, 0), (-1, -1), 1, theme.border),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]
            ),
        )
        return [Paragraph("Watch", styles["RC_SectionTitle"]), tbl]

    def _build_verdict_section(self, *, data: PDFReportData, styles) -> list[Flowable]:
        theme = self.theme
        col = _verdict_color(theme, data.verdict)

        badge = VerdictBadge(verdict=data.verdict, theme=theme)
        bars = [
            ConfidenceBar(label="Authenticity confidence", value=data.authenticity_confidence, color=col),
            Spacer(1, 6),
            ConfidenceBar(label="Assessment confidence (photo quality/coverage)", value=data.assessment_confidence, color=theme.brand),
        ]

        right = Table(
            [[bars]],
            style=TableStyle([( "VALIGN", (0, 0), (-1, -1), "TOP" )]),
        )

        row = Table(
            [[badge, right]],
            colWidths=[2.7 * inch, 3.8 * inch],
            style=TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ]
            ),
        )

        expl = {
            "authentic": "Consistent with authentic examples based on visible tells.",
            "suspicious": "Some details are inconsistent or uncertain; more photos could change this.",
            "likely_fake": "Multiple replica-consistent tells are visible. Treat as high risk.",
            "inconclusive": "Photo quality/coverage is insufficient to make a reliable call.",
        }[data.verdict]

        note = Paragraph(f"<font color=\"#6B7280\">{expl}</font>", styles["RC_Small"])

        return [Paragraph("Summary", styles["RC_SectionTitle"]), row, Spacer(1, 8), note]

    def _build_findings(self, *, data: PDFReportData, styles) -> list[Flowable]:
        theme = self.theme

        findings = _bullets(list(data.key_findings))
        if not findings:
            findings = ["No specific tells could be reliably extracted from the provided photos."]

        bullet_ps = styles["RC_Body"]
        bullet_paras: list[Flowable] = [Paragraph(f"• {_escape_xml(x)}", bullet_ps) for x in findings]

        # Optional red/green lists (from structured flags)
        reds = _bullets(list(data.red_flags))
        greens = _bullets(list(data.green_flags))

        blocks: list[Flowable] = [Paragraph("Key findings", styles["RC_SectionTitle"])]

        # Panel container
        panel_content: list[Flowable] = []
        panel_content.extend(_stack(bullet_paras, gap=4))
        blocks.append(_panel(theme, *panel_content))

        if reds or greens:
            blocks.append(Spacer(1, 10))
            blocks.append(Paragraph("Tells", styles["RC_SectionTitle"]))

            # Two-column tells table
            left_items = [Paragraph(f"<font color=\"#DC2626\">• {_escape_xml(s)}</font>", styles["RC_Small"]) for s in reds] or [
                Paragraph("<font color=\"#6B7280\">—</font>", styles["RC_Small"])
            ]
            right_items = [Paragraph(f"<font color=\"#16A34A\">• {_escape_xml(s)}</font>", styles["RC_Small"]) for s in greens] or [
                Paragraph("<font color=\"#6B7280\">—</font>", styles["RC_Small"])
            ]

            tells_tbl = Table(
                [
                    [
                        Paragraph("<b>Red flags</b>", styles["RC_Label"]),
                        Paragraph("<b>Green flags</b>", styles["RC_Label"]),
                    ],
                    [left_items, right_items],
                ],
                colWidths=[3.25 * inch, 3.25 * inch],
                style=TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("BACKGROUND", (0, 0), (-1, -1), theme.panel),
                        ("BOX", (0, 0), (-1, -1), 1, theme.border),
                        ("INNERGRID", (0, 0), (-1, -1), 1, theme.border),
                        ("LEFTPADDING", (0, 0), (-1, -1), 10),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                        ("TOPPADDING", (0, 0), (-1, -1), 8),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                    ]
                ),
            )

            blocks.append(tells_tbl)

        return blocks

    def _build_missing_views(self, *, data: PDFReportData, styles) -> list[Flowable]:
        missing = _bullets(list(data.missing_views))
        if not missing:
            return []

        theme = self.theme
        items = [Paragraph(f"• {_escape_xml(x)}", styles["RC_Small"]) for x in missing]

        return [
            Paragraph("What would increase confidence", styles["RC_SectionTitle"]),
            _panel(
                theme,
                Paragraph(
                    "If you re-run with these shots, your verdict and confidence may change:",
                    styles["RC_Small"],
                ),
                Spacer(1, 6),
                *items,
            ),
        ]

    def _build_notes(self, *, data: PDFReportData, styles) -> list[Flowable]:
        theme = self.theme
        return [
            Paragraph("Model notes", styles["RC_SectionTitle"]),
            _panel(theme, Paragraph(_escape_xml(_safe_str(data.model_notes)), styles["RC_Small"])),
        ]


def _escape_xml(text: str) -> str:
    # ReportLab Paragraph uses a tiny subset of HTML/XML; escape defensively.
    return (
        _safe_str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _stack(items: Iterable[Flowable], *, gap: float) -> list[Flowable]:
    out: list[Flowable] = []
    first = True
    for it in items:
        if not first:
            out.append(Spacer(1, gap))
        out.append(it)
        first = False
    return out


def _panel(theme: PDFTheme, *content: Flowable) -> Flowable:
    # Single-cell table as a rounded-ish panel substitute.
    return Table(
        [[list(content)]],
        colWidths=[6.5 * inch],
        style=TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), theme.panel),
                ("BOX", (0, 0), (-1, -1), 1, theme.border),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        ),
    )


def _card_open(theme: PDFTheme) -> Flowable:
    # Placeholder: we use a 1-cell table as a card background.
    return Table(
        [[""]],
        colWidths=[6.5 * inch],
        rowHeights=[0.0001],
        style=TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), theme.panel),
                ("BOX", (0, 0), (-1, -1), 1, theme.border),
            ]
        ),
    )


def _card_close(theme: PDFTheme) -> Flowable:
    # No-op symmetrical helper for readability.
    return Spacer(1, 0)
