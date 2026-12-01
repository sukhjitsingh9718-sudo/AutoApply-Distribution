"""Text-node-only edits to a copied DOCX package, preserving other ZIP parts."""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
import zipfile
from difflib import SequenceMatcher
from pathlib import Path

from lxml import etree
from pypdf import PdfReader

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def patch_template(source, target, replacements):
    """Unique exact paragraph slots; distribute edits across existing run text nodes.

    Fields, hyperlinks, drawings and controls in edited paragraphs fail closed.
    Unedited package entries retain their exact uncompressed bytes.
    """
    source, target = Path(source), Path(target)
    if source.resolve() == target.resolve():
        raise ValueError("Original template must never be overwritten")
    with zipfile.ZipFile(source) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    document = etree.fromstring(parts["word/document.xml"])
    changed = 0
    for old, new in replacements:
        if old == new:
            continue
        # itertext includes only w:t text in ordinary paragraphs, but use an
        # explicit w:t inventory as the authority for controls and unusual XML.
        matches = [
            p
            for p in document.iter(W + "p")
            if "".join(t.text or "" for t in p.iter(W + "t")) == old
        ]
        if len(matches) != 1:
            raise ValueError("Template slot is missing or ambiguous")
        paragraph = matches[0]
        if any(
            list(paragraph.iter(W + tag))
            for tag in ("fldChar", "instrText", "hyperlink", "drawing", "sdt", "br", "tab")
        ):
            raise ValueError("Rich template slot requires manual editing")
        nodes = list(paragraph.iter(W + "t"))
        if not nodes:
            raise ValueError("No editable text nodes")
        offsets, offset = [], 0
        for node in nodes:
            offsets.append((offset, offset + len(node.text or "")))
            offset = offsets[-1][1]
        assigned = [""] * len(nodes)
        for operation, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if operation == "equal":
                for i, (start, end) in enumerate(offsets):
                    left, right = max(a, start), min(b, end)
                    if left < right:
                        assigned[i] += old[left:right]
            elif operation in {"replace", "insert"}:
                index = next((i for i, (_, end) in enumerate(offsets) if a < end), len(nodes) - 1)
                assigned[index] += new[c:d]
        for node, text in zip(nodes, assigned):
            node.text = text
            node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        changed += 1
    parts["word/document.xml"] = etree.tostring(
        document, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(target) as final:
        preserved = all(
            original.read(name) == final.read(name)
            for name in original.namelist()
            if name != "word/document.xml"
        )
    return {
        "changed_paragraphs": changed,
        "untouched_parts_identical": preserved,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "text_node_edits_only": True,
    }


def _converter_path(path):
    """LibreOffice accepts normal Windows paths, not Python's device-path URIs."""
    text = str(Path(path).resolve())
    if text.startswith("\\\\?\\UNC\\"):
        text = "\\\\" + text[8:]
    elif text.startswith("\\\\?\\"):
        text = text[4:]
    return Path(text)


def export_pdf(docx, executable, max_pages=2, profile_path=None):
    """Export the edited DOCX, never a separately reconstructed PDF."""
    executable = Path(executable or "")
    if executable.name.lower() not in {"soffice", "soffice.exe", "soffice.com"} or not executable.is_file():
        raise ValueError("Configure an installed local soffice executable for DOCX PDF export")
    # Windows' console launcher waits for conversion and captures its diagnostics.
    # The GUI launcher can return/spawn independently of the conversion process.
    if executable.name.lower() == "soffice.exe" and executable.with_suffix(".com").is_file():
        executable = executable.with_suffix(".com")
    docx = Path(docx).resolve()
    from contextlib import nullcontext

    if profile_path is not None:
        Path(profile_path).mkdir(parents=True, exist_ok=True)
    context = nullcontext(str(profile_path)) if profile_path is not None else tempfile.TemporaryDirectory(prefix="lo-profile-", dir=docx.parent)
    with context as profile:
        command = [
            str(executable.resolve()),
            "-env:UserInstallation=" + _converter_path(profile).as_uri(),
            "--headless",
            "--invisible",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(_converter_path(docx.parent)),
            str(_converter_path(docx)),
        ]
        # A pre-existing PDF must never certify a failed or skipped conversion.
        pdf = docx.with_suffix(".pdf")
        pdf.unlink(missing_ok=True)
        result = subprocess.run(
            command,
            capture_output=True,
            timeout=120 if profile_path is not None else 60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if result.returncode or not pdf.is_file():
        raise ValueError(f"DOCX export failed (exit {result.returncode}); no reconstructed PDF fallback")
    pages = len(PdfReader(pdf).pages)
    if pages > max_pages:
        raise ValueError("Edited template exceeds page limit; manual text editing required")
    return pages


def mapped_replacements(profile, facts):
    originals = {f.id: f.model_dump() for f in profile.master_facts if f.verified}
    replacements: list[tuple[str, str]] = []
    for fact in facts:
        original = originals.get(fact["id"])
        if fact["id"] == "tailored_summary":
            original = next((f for f in originals.values() if f["section"] == "summary"), None)
        if not original or original["text"] == fact["text"]:
            continue
        old_lines = [s.strip() for s in original["text"].splitlines() if s.strip()]
        new_lines = [s.strip() for s in fact["text"].splitlines() if s.strip()]
        if len(old_lines) != len(new_lines):
            raise ValueError("Split template paragraphs need an explicit editable slot map")
        replacements.extend(zip(old_lines, new_lines))
    return replacements
