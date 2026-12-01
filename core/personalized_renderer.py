"""Deterministic rendering of verified source facts into ATS-readable PDF/DOCX."""

from __future__ import annotations

import io
from html import escape
from pathlib import Path

from docx import Document
from docx.shared import Inches, Pt
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

SECTIONS = {
    "summary": "Summary",
    "experience": "Experience",
    "skills": "Skills",
    "education": "Education",
    "certification": "Certifications",
    "project": "Projects",
    "achievement": "Achievements",
}


def markdown(profile, facts: list[dict]) -> str:
    lines = [
        "# " + profile.full_name,
        " | ".join(
            value for value in (profile.email, profile.phone_full, profile.location) if value
        ),
    ]
    for key, label in SECTIONS.items():
        rows = [fact for fact in facts if fact["section"] == key]
        if rows:
            lines.extend(["", "## " + label])
            lines.extend(fact["text"] for fact in rows)
    return "\n".join(lines)


def render(profile, facts, output: Path, settings) -> dict:
    if settings.template == "reconstructed":
        from core.reconstructed_template import render_reconstructed

        return render_reconstructed(profile, facts, output, settings)
    if settings.template == "original":
        from core.original_template import render_original

        return render_original(profile, facts, output, settings)
    output.mkdir(parents=True, exist_ok=True)
    text = markdown(profile, facts)
    (output / "resume.md").write_text(text, encoding="utf-8")
    style = ParagraphStyle(
        "body",
        fontName=settings.font,
        fontSize=settings.font_size,
        leading=settings.font_size * 1.25,
        spaceAfter=4,
    )
    heading = ParagraphStyle(
        "heading",
        parent=style,
        fontSize=settings.font_size + 2,
        spaceBefore=9,
        textColor=colors.black,
    )
    story = []
    document = Document()
    document.sections[0].top_margin = Inches(0.5)
    document.sections[0].bottom_margin = Inches(0.5)
    normal = document.styles["Normal"]
    normal.font.name = {
        "Helvetica": "Arial",
        "Times-Roman": "Times New Roman",
        "Courier": "Courier New",
    }[settings.font]
    normal.font.size = Pt(settings.font_size)
    for line in text.splitlines():
        if not line.strip():
            story.append(Spacer(1, 3 if settings.template == "compact" else 6))
            continue
        level = 1 if line.startswith("# ") else 2 if line.startswith("## ") else 0
        clean = line.lstrip("# ").strip() if level else line
        story.append(Paragraph(escape(clean), heading if level else style))
        if level:
            document.add_heading(clean, level=level)
        else:
            document.add_paragraph(clean)
    stream = io.BytesIO()
    SimpleDocTemplate(
        stream,
        pagesize=(8.5 * inch, 11 * inch),
        leftMargin=0.55 * inch,
        rightMargin=0.55 * inch,
        topMargin=0.5 * inch,
        bottomMargin=0.5 * inch,
    ).build(story)
    pdf = stream.getvalue()
    pages = len(PdfReader(io.BytesIO(pdf)).pages)
    if pages > settings.max_pages:
        raise ValueError("Verified facts exceed page limit; edit facts or increase page limit")
    (output / "resume.pdf").write_bytes(pdf)
    document.save(str(output / "resume.docx"))
    return {"pages": pages, "markdown": text}
