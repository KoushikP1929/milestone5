"""Render the generated Markdown documents to PDF and DOCX for submission.

The Markdown files stay the source of truth. This script only produces readable
copies, so a reviewer can open the pulse or the fee explainer without a Markdown
viewer.

    python -m src.export_docs
"""

from __future__ import annotations

import re
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from docx.shared import Pt
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from .paths import FEE_EXPLAINER, OUTPUT_DIR, WEEKLY_PULSE

LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITALIC = re.compile(r"(?<![\w/])_([^_\n]+)_(?![\w/])")
FONT_CANDIDATES = (
    Path("C:/Windows/Fonts/segoeui.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
)


def _plain(text: str) -> str:
    text = LINK.sub(r"\1 (\2)", text)
    return text.replace("**", "").replace("_", "").replace("★", "*").strip()


def _html(text: str) -> str:
    parts: list[str] = []
    last = 0
    for match in LINK.finditer(text):
        parts.append(escape(text[last : match.start()]))
        label = escape(match.group(1))
        url = escape(match.group(2), {'"': "&quot;"})
        parts.append(f'<link href="{url}" color="#007a58">{label}</link>')
        last = match.end()
    parts.append(escape(text[last:]))
    out = "".join(parts)
    out = BOLD.sub(r"<b>\1</b>", out)
    out = ITALIC.sub(r"<i>\1</i>", out)
    return out.replace("★", "*")


def _register_font() -> str:
    for path in FONT_CANDIDATES:
        if path.is_file():
            try:
                pdfmetrics.registerFont(TTFont("DocFont", str(path)))
                return "DocFont"
            except Exception:  # noqa: BLE001 - fall back to a built-in font
                continue
    return "Helvetica"


def to_pdf(markdown: str, path: Path) -> Path:
    font = _register_font()
    styles = getSampleStyleSheet()
    title = ParagraphStyle(
        "DocTitle", parent=styles["Title"], fontName=font, fontSize=19, leading=24, spaceAfter=10
    )
    heading = ParagraphStyle(
        "DocHeading", parent=styles["Heading2"], fontName=font, fontSize=12.5, leading=16,
        spaceBefore=10, spaceAfter=5, textColor=colors.HexColor("#0f6b4f"),
    )
    body = ParagraphStyle(
        "DocBody", parent=styles["BodyText"], fontName=font, fontSize=9.8, leading=14.5,
        alignment=TA_LEFT, spaceAfter=4,
    )
    bullet = ParagraphStyle(
        "DocBullet", parent=body, leftIndent=13, bulletIndent=3, spaceAfter=3.5
    )
    quote = ParagraphStyle(
        "DocQuote", parent=body, leftIndent=12, textColor=colors.HexColor("#4a5a55"),
        borderPadding=4, spaceBefore=3, spaceAfter=5,
    )

    story: list = []
    for raw in markdown.splitlines():
        line = raw.strip()
        if not line:
            story.append(Spacer(1, 3))
            continue
        if line.startswith("# "):
            story.append(Paragraph(_html(line[2:]), title))
        elif line.startswith("## "):
            story.append(Paragraph(_html(line[3:]), heading))
        elif line.startswith("**") and line.endswith("**"):
            story.append(Paragraph(_html(line.strip("*")), heading))
        elif line.startswith("> "):
            story.append(Paragraph(_html(line[2:]), quote))
        elif re.match(r"^\d+\.\s", line):
            number, text = line.split(".", 1)
            story.append(Paragraph(_html(text.strip()), bullet, bulletText=f"{number}."))
        elif line.startswith("- "):
            story.append(Paragraph(_html(line[2:]), bullet, bulletText="•"))
        else:
            story.append(Paragraph(_html(line), body))

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(path), pagesize=A4,
        leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
        title=path.stem.replace("_", " ").title(),
    )
    doc.build(story)
    return path


def to_docx(markdown: str, path: Path) -> Path:
    document = Document()
    style = document.styles["Normal"]
    style.font.name = "Segoe UI"
    style.font.size = Pt(10)

    for raw in markdown.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# "):
            document.add_heading(_plain(line[2:]), level=1)
        elif line.startswith("## "):
            document.add_heading(_plain(line[3:]), level=2)
        elif line.startswith("**") and line.endswith("**"):
            document.add_heading(_plain(line.strip("*")), level=2)
        elif line.startswith("> "):
            paragraph = document.add_paragraph(_plain(line[2:]))
            paragraph.style = document.styles["Intense Quote"]
        elif re.match(r"^\d+\.\s", line):
            document.add_paragraph(_plain(re.sub(r"^\d+\.\s+", "", line)), style="List Number")
        elif line.startswith("- "):
            document.add_paragraph(_plain(line[2:]), style="List Bullet")
        else:
            document.add_paragraph(_plain(line))

    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))
    return path


def export(markdown_path: Path) -> list[Path]:
    markdown = markdown_path.read_text(encoding="utf-8")
    stem = markdown_path.stem
    return [
        to_pdf(markdown, OUTPUT_DIR / f"{stem}.pdf"),
        to_docx(markdown, OUTPUT_DIR / f"{stem}.docx"),
    ]


def main() -> int:
    written: list[Path] = []
    for source in (WEEKLY_PULSE, FEE_EXPLAINER):
        if not source.is_file():
            raise SystemExit(f"Missing {source}. Run `python -m src.cli run` first.")
        written.extend(export(source))
    for path in written:
        print(path.relative_to(OUTPUT_DIR.parent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
