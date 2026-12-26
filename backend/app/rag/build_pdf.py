"""Builds a PDF of each handbook for the coach to read and review.

    python -m app.rag.build_pdf            # both handbooks
    python -m app.rag.build_pdf --kb diet

Needs `reportlab` (in requirements-ai-dev.txt). The Markdown files stay the source of truth;
the PDF is only a readable copy. The build fails if a handbook passes MAX_PAGES.
"""

import argparse
import re
from html import escape
from pathlib import Path

from app.rag.loader import KBS, KNOWLEDGE_DIR, Chapter, load_chapters
from app.rag.review import APPROVED, load_approvals, review_status

MAX_PAGES = 250
TITLES = {"workout": "Workout Handbook", "diet": "Diet Handbook"}
DISCLAIMER = (
    "General fitness and nutrition guidance for coaches. It is not medical advice. "
    "A doctor's advice always comes first."
)


def pdf_path(kb: str, root: Path = KNOWLEDGE_DIR) -> Path:
    return root / f"{kb}_handbook.pdf"


def _inline(text: str) -> str:
    """Markdown bold, italic and code to the small HTML subset reportlab understands."""
    text = escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", text)
    return re.sub(r"`(.+?)`", r'<font face="Courier">\1</font>', text)


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _flowables(chapter: Chapter, styles: dict, status_line: str) -> list:
    from reportlab.lib import colors
    from reportlab.platypus import PageBreak, Paragraph, Spacer, Table, TableStyle

    story: list = [PageBreak()]
    paragraph: list[str] = []
    table: list[list[str]] = []

    def flush_paragraph() -> None:
        if paragraph:
            story.append(Paragraph(_inline(" ".join(paragraph)), styles["body"]))
            paragraph.clear()

    def flush_table() -> None:
        if not table:
            return
        rows = [[Paragraph(_inline(c), styles["cell"]) for c in row] for row in table]
        grid = Table(rows, repeatRows=1, hAlign="LEFT")
        grid.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c0cc")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.extend([grid, Spacer(1, 6)])
        table.clear()

    for line in chapter.body.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            flush_paragraph()
            if not re.fullmatch(r"[|\s:\-]+", stripped):
                table.append(_cells(stripped))
            continue
        flush_table()

        if not stripped:
            flush_paragraph()
        elif stripped.startswith("# "):
            flush_paragraph()
            story.append(Paragraph(_inline(stripped[2:]), styles["h1"]))
            story.append(Paragraph(_inline(status_line), styles["status"]))
            if chapter.summary:
                story.append(Paragraph(_inline(chapter.summary), styles["summary"]))
        elif stripped.startswith("## "):
            flush_paragraph()
            story.append(Paragraph(_inline(stripped[3:]), styles["h2"]))
        elif stripped.startswith("### "):
            flush_paragraph()
            story.append(Paragraph(_inline(stripped[4:]), styles["h3"]))
        elif stripped.lower().startswith("tags:"):
            flush_paragraph()
            story.append(Paragraph(_inline(stripped), styles["tags"]))
        elif stripped.startswith("- "):
            flush_paragraph()
            story.append(Paragraph(_inline(stripped[2:]), styles["bullet"], bulletText="\u2022"))
        elif match := re.match(r"(\d+)\.\s+(.*)", stripped):
            flush_paragraph()
            story.append(Paragraph(_inline(match.group(2)), styles["bullet"], bulletText=f"{match.group(1)}."))
        else:
            paragraph.append(stripped)
    flush_paragraph()
    flush_table()
    return story


def _styles() -> dict:
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle

    base = ParagraphStyle("body", fontName="Helvetica", fontSize=9.5, leading=12.5, spaceAfter=5)
    grey = colors.HexColor("#5b6472")
    return {
        "body": base,
        "cell": ParagraphStyle("cell", parent=base, fontSize=8.5, leading=10.5, spaceAfter=0),
        "bullet": ParagraphStyle("bullet", parent=base, leftIndent=14, bulletIndent=3, spaceAfter=2),
        "tags": ParagraphStyle("tags", parent=base, fontName="Helvetica-Oblique", fontSize=8, textColor=grey),
        "status": ParagraphStyle("status", parent=base, fontName="Helvetica-Bold", fontSize=8.5, textColor=grey),
        "summary": ParagraphStyle("summary", parent=base, fontName="Helvetica-Oblique", spaceAfter=8),
        "h1": ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=17, leading=21, spaceAfter=6),
        "h2": ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=12.5, leading=16, spaceBefore=9, spaceAfter=4),
        "h3": ParagraphStyle("h3", parent=base, fontName="Helvetica-Bold", fontSize=10.5, leading=13, spaceBefore=6, spaceAfter=3, keepWithNext=True),
        "title": ParagraphStyle("title", parent=base, fontName="Helvetica-Bold", fontSize=28, leading=34, spaceAfter=10),
        "subtitle": ParagraphStyle("subtitle", parent=base, fontSize=12, leading=16, spaceAfter=14),
    }


def _status_line(chapter: Chapter, approvals: dict) -> str:
    record = approvals.get(chapter.key, {})
    if review_status(chapter, approvals) == APPROVED:
        return f"Approved by {record['approved_by']} on {record['approved_at'][:10]}"
    return "DRAFT - not yet reviewed by a coach"


def build_pdf(kb: str, root: Path = KNOWLEDGE_DIR) -> tuple[Path, int]:
    """Writes the handbook PDF and returns its path and page count."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    chapters = load_chapters(kb, root)
    approvals = load_approvals(root)
    styles = _styles()
    title = TITLES[kb]
    approved = sum(review_status(c, approvals) == APPROVED for c in chapters)

    story: list = [
        Spacer(1, 60 * mm),
        Paragraph(f"DronaAI.fit {title}", styles["title"]),
        Paragraph("Reference guidance for the AI plan generator and its coaches", styles["subtitle"]),
        Paragraph(
            f"<b>Review status:</b> {approved} of {len(chapters)} chapters approved by a coach. "
            "Chapters marked DRAFT were written with AI assistance and are not used for "
            "customer plans until a coach approves them.",
            styles["body"],
        ),
        Paragraph(DISCLAIMER, styles["body"]),
        Spacer(1, 10 * mm),
        Paragraph("Chapters", styles["h2"]),
    ]
    story += [
        Paragraph(f"{c.number}. {escape(c.title)} - <i>{_status_line(c, approvals)}</i>", styles["bullet"])
        for c in chapters
    ]
    for chapter in chapters:
        story += _flowables(chapter, styles, _status_line(chapter, approvals))

    def footer(canvas, document) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillGray(0.4)
        canvas.drawString(18 * mm, 10 * mm, f"DronaAI.fit {title} - not medical advice")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {document.page}")
        canvas.restoreState()

    path = pdf_path(kb, root)
    document = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=17 * mm,
        title=f"DronaAI.fit {title}",
        author="DronaAI.fit",
    )
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return path, document.page


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the handbook PDFs")
    parser.add_argument("--kb", choices=KBS)
    args = parser.parse_args()

    too_long = []
    for kb in [args.kb] if args.kb else KBS:
        path, pages = build_pdf(kb)
        print(f"{path.name}: {pages} pages")
        if pages > MAX_PAGES:
            too_long.append(f"{path.name} has {pages} pages; the limit is {MAX_PAGES}")
    if too_long:
        raise SystemExit("; ".join(too_long))


if __name__ == "__main__":
    main()
