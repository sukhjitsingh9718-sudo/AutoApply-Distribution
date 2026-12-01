"""Editable reconstruction of the supplied PDF design, never a source overwrite."""

from __future__ import annotations

import json
import re
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from core.docx_patch import export_pdf
from core.personalized_renderer import markdown

BLUE = "1D4F91"
LABELS = {"summary": "PROFESSIONAL SUMMARY", "skills": "CORE SKILLS", "experience": "PROFESSIONAL EXPERIENCE", "project": "KEY PROJECTS", "achievement": "SELECTED PUBLICATIONS", "education": "EDUCATION", "certification": "CERTIFICATIONS"}
SKILL_LABELS = ["Generative AI", "Fine-tuning & Optim.", "LLM Observability", "ML & Deep Learning", "MLOps & Deployment", "Cloud & Databases", "Data & Compliance", "Mathematics", "Collaboration"]


def document_base():
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Pt(612), Pt(792)
    section.left_margin = section.right_margin = Pt(54)
    section.top_margin = Pt(38)
    section.bottom_margin = Pt(38)
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Arial", Pt(9.5)
    style.paragraph_format.line_spacing = Pt(10.8)
    style.paragraph_format.space_after = Pt(2)
    style.paragraph_format.widow_control = True
    return doc


def reconstruct_master(layout_path, output):
    """Editable source line/run reconstruction with measured spacing and tabs."""
    layout = json.loads(Path(layout_path).read_text(encoding="utf-8"))
    doc = document_base()
    doc.sections[0].top_margin = Pt(layout["pages"][0]["lines"][0]["top"])
    for page_index, page in enumerate(layout["pages"]):
        if page_index:
            doc.add_page_break()
        lines = page["lines"]
        for index, line in enumerate(lines):
            p = doc.add_paragraph()
            f = p.paragraph_format
            f.space_before = Pt(0)
            f.space_after = Pt(0)
            next_top = lines[index + 1]["top"] if index + 1 < len(lines) else line["bottom"]
            f.line_spacing = Pt(11.4)
            f.space_after = Pt(max(0, next_top - line["top"] - 11.4))
            previous = None
            for char in line["chars"]:
                gap = char["x0"] - previous["x1"] if previous else char["x0"] - 54
                if gap > 7:
                    pos = char["x0"] - 54
                    if pos > 0:
                        f.tab_stops.add_tab_stop(Pt(pos))
                        p.add_run("\t")
                run = p.add_run(char["text"])
                run.font.name = "Arial"
                run.font.size = Pt(char["size"])
                run.bold = "Bold" in char["fontname"]
                run.italic = "Italic" in char["fontname"]
                color = char.get("non_stroking_color")
                if isinstance(color, list) and len(color) == 3:
                    run.font.color.rgb = RGBColor(*[max(0, min(255, round(x * 255))) for x in color])
                previous = char
            line_text = "".join(c["text"] for c in line["chars"])
            if line_text in LABELS.values() or line_text.startswith("SELECTED PUBLICATIONS") or any(abs(rule["top"] - line["bottom"]) < 6 for rule in page["rules"]):
                border(p)
    output = Path(output)
    if output.suffix.lower() != ".docx":
        raise ValueError("Editable master requires a separate DOCX output")
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output))
    return output


def border(paragraph):
    props = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for key, value in {"val": "single", "sz": "4", "color": BLUE, "space": "1"}.items():
        bottom.set(qn("w:" + key), value)
    borders.append(bottom)
    props.append(borders)


def heading(doc, label):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(9)
    p.paragraph_format.space_after = Pt(5)
    p.paragraph_format.keep_with_next = True
    run = p.add_run(label)
    run.bold = True
    run.font.size = Pt(11)
    run.font.color.rgb = RGBColor.from_string(BLUE)
    border(p)


def add_text(p, text, emphasize=True):
    # PDF extraction split-word repairs are explicit typography-only edits.
    text = text.replace("Tablea u", "Tableau").replace("inter vention", "intervention").replace("hallu cination", "hallucination").replace("a utomated", "automated")
    if emphasize and ": " in text and len(text.split(": ", 1)[0]) < 55:
        label, rest = text.split(": ", 1)
        p.add_run(label + ": ").bold = True
        p.add_run(rest)
    else:
        p.add_run(text)


def render_reconstructed(profile, facts, output, settings, convert=True) -> dict:
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    doc = document_base()
    name = doc.add_paragraph()
    # The body uses fixed 10.8-point leading, which clips the 16-point name.
    name.paragraph_format.line_spacing = 1.0
    name.paragraph_format.space_after = Pt(3)
    run = name.add_run(profile.full_name)
    run.bold = True
    run.font.size = Pt(16)
    contact = doc.add_paragraph(" | ".join(v for v in (profile.email, profile.phone_full, profile.location) if v))
    contact.paragraph_format.space_after = Pt(4)
    for section in LABELS:
        own = [f for f in facts if f["section"] == section]
        if not own:
            continue
        heading(doc, LABELS[section])
        if section == "project":
            doc.paragraphs[-1].paragraph_format.page_break_before = True
        for fact in own:
            if section == "skills":
                table = doc.add_table(rows=0, cols=2)
                table.alignment = WD_TABLE_ALIGNMENT.CENTER
                table.autofit = False
                table.columns[0].width, table.columns[1].width = Pt(102), Pt(402)
                for line in fact["text"].splitlines():
                    label = next((s for s in SKILL_LABELS if line.lower().startswith(s.lower())), None)
                    cells = table.add_row().cells
                    cells[0].width, cells[1].width = Pt(102), Pt(402)
                    left, right = cells[0].paragraphs[0], cells[1].paragraphs[0]
                    left.paragraph_format.space_after = right.paragraph_format.space_after = Pt(2)
                    run = left.add_run(label or "Skills")
                    run.bold = True
                    run.font.color.rgb = RGBColor.from_string(BLUE)
                    add_text(right, line[len(label):].strip() if label else line, False)
                continue
            for line in fact["text"].splitlines():
                if not line.strip():
                    continue
                bullet = line.startswith("- ") or line.startswith("• ")
                p = doc.add_paragraph()
                if bullet:
                    p.paragraph_format.left_indent = Pt(12)
                    p.paragraph_format.first_line_indent = Pt(-8)
                    p.add_run("• ")
                    add_text(p, line[2:])
                elif section in {"experience", "project"} and re.search(r"(?:19|20)\d{2}|Present", line):
                    p.paragraph_format.keep_with_next = True
                    p.paragraph_format.space_before = Pt(4)
                    date = re.search(r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{4}\s*[–—-].*|\b20\d{2}\s*[–—-]\s*Present)\.?$", line)
                    text = line[:date.start()].strip() if date else line
                    p.add_run(text).bold = True
                    if date:
                        from docx.enum.text import WD_TAB_ALIGNMENT
                        p.paragraph_format.tab_stops.add_tab_stop(Pt(504), WD_TAB_ALIGNMENT.RIGHT)
                        p.add_run("\t" + date.group().strip()).font.color.rgb = RGBColor(100, 100, 100)
                else:
                    add_text(p, line, section not in {"summary", "education", "certification"})
    doc.save(str(output / "resume.docx"))
    pages = export_pdf(output / "resume.docx", settings.docx_converter_path, settings.max_pages, output.parent / ".renderer-profile") if convert else None
    if convert and pages != 2:
        raise ValueError("Reconstructed design must render to two pages")
    text = markdown(profile, facts)
    (output / "resume.md").write_text(text, encoding="utf-8")
    return {"pages": pages, "markdown": text, "formatting": {"mode": "reconstructed_editable_pdf_design", "font": "Arial", "margins_pt": [54, 54, 38, 38], "limitations": ["Reconstructed design, not original editable source", "Intentional content-dependent line wrapping and page breaks", "Native Word pagination not certified", "Known PDF split-word typography repaired without changing claims"]}}
