"""Measured source-template layout, with explicit PDF reconstruction limits."""

from __future__ import annotations

import io
import re
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from docx.shared import Pt
from pypdf import PdfReader
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from core.personalized_renderer import SECTIONS
from core.profile_import import HEADINGS


def source_layout(path: Path) -> dict:
    if path.suffix.lower() == ".docx":
        doc = Document(str(path))
        s = doc.sections[0]
        font = doc.styles["Normal"].font
        return {
            "width": (s.page_width.pt if s.page_width is not None else 612),
            "height": (s.page_height.pt if s.page_height is not None else 792),
            "left": (s.left_margin.pt if s.left_margin is not None else 54),
            "right": (s.right_margin.pt if s.right_margin is not None else 54),
            "top": (s.top_margin.pt if s.top_margin is not None else 54),
            "bottom": (s.bottom_margin.pt if s.bottom_margin is not None else 54),
            "font": font.name or "Arial",
            "size": font.size.pt if font.size else 10,
            "source_pages": None,
            "source_type": "docx",
        }
    if path.suffix.lower() != ".pdf":
        raise ValueError("Original template requires a source PDF or DOCX")
    reader = PdfReader(path)
    fonts: Counter[str] = Counter()
    sizes: Counter[float] = Counter()
    xs: list[float] = []
    for page in reader.pages:

        def visit(text, cm, tm, font, size):
            if text.strip() and size > 0:
                fonts[str((font or {}).get("/BaseFont", "Arial"))] += len(text)
                sizes[round(size, 2)] += len(text)
                if 0 < tm[4] < float(page.mediabox.width) / 3:
                    xs.append(tm[4])

        page.extract_text(visitor_text=visit)
    size = sizes.most_common(1)[0][0] if sizes else 10
    face = fonts.most_common(1)[0][0] if fonts else "Arial"
    margin = min(xs) if xs else 54
    return {
        "width": float(reader.pages[0].mediabox.width),
        "height": float(reader.pages[0].mediabox.height),
        "left": margin,
        "right": margin,
        "top": 40,
        "bottom": 40,
        "font": "Arial" if "Arial" in face else "Times New Roman" if "Times" in face else "Arial",
        "size": size,
        "source_pages": len(reader.pages),
        "source_type": "pdf",
        "source_font": face,
    }


def render_original(profile, facts, output, settings) -> dict:
    source = Path(settings.original_template_path or profile.fallback_resume_path or "")
    if str(source).startswith(("\\\\", "//")):
        raise ValueError("Network template paths are not permitted")
    if not source.is_file():
        raise ValueError("Select an existing original template; no silent ATS fallback")
    layout = source_layout(source)
    output.mkdir(parents=True, exist_ok=True)
    from core.document_parser import extract_text

    source_text = extract_text(source)
    source_sections = []
    source_labels = {}
    for line in source_text.splitlines():
        heading = re.sub(r"\s+\(\d+\s+TOTAL\)$", "", " ".join(line.upper().split()))
        key = HEADINGS.get(heading)
        if key and key not in source_sections:
            source_sections.append(key)
            source_labels[key] = heading
    layout["section_order"] = source_sections
    layout["section_labels"] = source_labels
    lines = [
        "# " + profile.full_name,
        " | ".join(v for v in (profile.email, profile.phone_full, profile.location) if v),
    ]
    for key in list(dict.fromkeys(source_sections + list(SECTIONS))):
        rows = [f for f in facts if f["section"] == key]
        if rows:
            lines += ["", "## " + source_labels.get(key, SECTIONS[key]).upper()]
            lines += [f["text"] for f in rows]
    text = "\n".join(lines)
    (output / "resume.md").write_text(text, encoding="utf-8")
    if source.suffix.lower() == ".docx":
        from core.docx_patch import export_pdf, mapped_replacements, patch_template

        preservation = patch_template(source, output / "resume.docx", mapped_replacements(profile, facts))
        pages = export_pdf(output / "resume.docx", settings.docx_converter_path, settings.max_pages)
        return {"pages": pages, "markdown": text, "formatting": {
            "mode": "original_docx_patch", "layout": layout,
            "docx_preservation": preservation, "pages": pages,
            "exact_template_copy": False,
            "limitations": ["Text edits can alter wrapping; rendered comparison required", "PDF exported from edited DOCX using LibreOffice; native Word pagination may differ"],
        }}
    # Use actual Windows Arial metrics for both formats when available.
    family = layout["font"]
    pdf_font = "Helvetica"
    fontpath = Path("C:/Windows/Fonts/arial.ttf")
    if family == "Arial" and fontpath.exists():
        if "SourceArial" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("SourceArial", str(fontpath)))
        pdf_font = "SourceArial"
    document = Document(str(source)) if source.suffix.lower() == ".docx" else Document()
    # Clone styles/sections for DOCX sources, replace body content, retain sectPr.
    if source.suffix.lower() == ".docx":
        body = document._element.body
        for child in list(body):
            if not child.tag.endswith("}sectPr"):
                body.remove(child)
    section = document.sections[0]
    for name in [
        "page_width",
        "page_height",
        "left_margin",
        "right_margin",
        "top_margin",
        "bottom_margin",
    ]:
        key = {"page_width": "width", "page_height": "height"}.get(
            name, name.replace("_margin", "")
        )
        setattr(section, name, Pt(layout[key]))
    normal = document.styles["Normal"]
    normal.font.name = family
    normal.font.size = Pt(layout["size"])
    normal.paragraph_format.space_after = Pt(2)
    normal.paragraph_format.line_spacing = 1.05
    for name in ["Heading 1", "Heading 2"]:
        style = document.styles[name]
        style.font.name = family
        style.font.size = Pt(11.04)
        from docx.shared import RGBColor

        style.font.color.rgb = RGBColor(0, 0, 0)
        style.paragraph_format.space_before = Pt(6)
        style.paragraph_format.space_after = Pt(3)
    body_style = ParagraphStyle(
        "sourcebody",
        fontName=pdf_font,
        fontSize=layout["size"],
        leading=layout["size"] * 1.05,
        spaceAfter=2,
    )
    head_style = ParagraphStyle(
        "sourcehead", parent=body_style, fontSize=11.04, leading=12, spaceBefore=6, spaceAfter=3
    )
    role_style = ParagraphStyle("sourcerole", parent=body_style, keepWithNext=True)
    head_style.keepWithNext = True
    story = []
    for line in text.splitlines():
        if not line.strip():
            continue
        level = 1 if line.startswith("# ") else 2 if line.startswith("## ") else 0
        clean = line[level + 1 :] if level else line
        if level == 2:
            clean = clean.upper()
        para = document.add_paragraph(clean, style=f"Heading {level}" if level else "Normal")
        is_role = (
            not level
            and not clean.startswith(("-", "\u2022"))
            and bool(
                re.search(
                    r"(?:19|20)\d{2}.*[\u2013\u2014-].*(?:19|20)\d{2}|(?:19|20)\d{2}.*Present",
                    clean,
                )
            )
        )
        para.paragraph_format.keep_with_next = bool(level or is_role)
        story.append(
            Paragraph(escape(clean), head_style if level else role_style if is_role else body_style)
        )
        if level == 1:
            story.append(Spacer(1, 2))
    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=(layout["width"], layout["height"]),
        leftMargin=layout["left"],
        rightMargin=layout["right"],
        topMargin=layout["top"],
        bottomMargin=layout["bottom"],
    ).build(story)
    pdf = buffer.getvalue()
    pages = len(PdfReader(io.BytesIO(pdf)).pages)
    if pages > settings.max_pages:
        raise ValueError("Original-template content exceeds page limit; manual editing required")
    (output / "resume.pdf").write_bytes(pdf)
    document.save(output / "resume.docx")
    docx_preservation = (
        preserve_docx_runs(source, output / "resume.docx", profile, facts)
        if source.suffix.lower() == ".docx"
        else None
    )
    return {
        "pages": pages,
        "markdown": text,
        "formatting": {
            "mode": "original",
            "docx_preservation": docx_preservation,
            "layout": layout,
            "pages": pages,
            "exact_template_copy": False,
            "limitations": [
                "PDF source typography is reconstructed; top/bottom margins and spacing are approximated",
                "DOCX pagination must be verified in Word",
                "Source headings and section order require comparison with the original",
            ],
            "embedded_source_font": pdf_font == "SourceArial",
        },
    }


def preserve_docx_runs(source, target, profile, facts):
    """Patch supported single-run paragraphs; fail closed on ambiguous templates."""
    doc = Document(str(source))
    originals = {f.id: f.model_dump() for f in profile.master_facts if f.verified}

    def normalize(text):
        return " ".join(text.split())

    allowed = [normalize(f["text"]) for f in originals.values()]
    contact = " ".join([profile.full_name, profile.email, profile.phone_full, profile.location])
    for paragraph in doc.paragraphs:
        text = normalize(paragraph.text)
        if not text or text.upper() in HEADINGS or text in contact:
            continue
        if not any(text in value for value in allowed):
            raise ValueError("Original DOCX contains text outside verified facts; review template")
    changed = 0
    for fact in facts:
        original = originals.get(fact["id"])
        if fact["id"] == "tailored_summary":
            original = next((f for f in originals.values() if f["section"] == "summary"), None)
        if not original or normalize(original["text"]) == normalize(fact["text"]):
            continue
        matches = [p for p in doc.paragraphs if normalize(p.text) == normalize(original["text"])]
        if len(matches) != 1 or len(matches[0].runs) != 1:
            raise ValueError(
                "Original DOCX needs manual mapping for multi-run or split source paragraphs"
            )
        matches[0].runs[0].text = fact["text"]
        changed += 1
    doc.save(str(target))
    return {
        "changed_paragraphs": changed,
        "run_properties_preserved": True,
        "section_properties_preserved": True,
    }
