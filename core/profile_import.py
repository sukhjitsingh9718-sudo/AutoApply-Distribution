"""Conservative local resume imports with stable fact IDs and source provenance."""
from __future__ import annotations

import hashlib
import re

HEADINGS = {
    "PROFESSIONAL SUMMARY": "summary", "PROFILE SUMMARY": "summary", "SUMMARY": "summary",
    "TECHNICAL SKILLS": "skills", "CORE SKILLS": "skills", "SKILLS": "skills",
    "PROFESSIONAL EXPERIENCE": "experience", "WORK EXPERIENCE": "experience",
    "EDUCATION": "education", "PROJECTS": "project", "KEY PROJECTS": "project", "CERTIFICATIONS": "certification",
    "APPLIED RESEARCH & PUBLICATIONS": "achievement", "PUBLICATIONS": "achievement",
    "KEY ACHIEVEMENTS": "achievement", "SELECTED PUBLICATIONS": "achievement",
}


def resume_facts(text: str, filename: str, digest: str) -> list[dict]:
    matches = list(re.finditer(r"(?m)^\s*(" + "|".join(re.escape(h).replace(r"\ ", r"\s+") for h in HEADINGS) + r")(?:\s+\(\d+\s+TOTAL\))?[ \t]*$", text, re.I))
    facts = []
    for index, match in enumerate(matches):
        section = HEADINGS[" ".join(match.group(1).upper().split())]
        content = text[match.end():matches[index + 1].start() if index + 1 < len(matches) else len(text)].strip()
        if section == "certification" and re.search(r"no .{0,30}certifications|do not claim", content, re.I):
            continue
        blocks = [content]
        if section == "experience":
            starts = list(re.finditer(r"(?m)^(?!\s*[-*\u25cf])[^\n]*\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+20\d{2}[^\n]*$", content))
            if starts:
                blocks = [content[m.start(): starts[i + 1].start() if i + 1 < len(starts) else len(content)].strip() for i, m in enumerate(starts)]
        for block in blocks:
            # Oversized blocks need human splitting; never truncate a career fact.
            if not block or len(block) > 4000:
                continue
            key = hashlib.sha256((digest + section + block).encode()).hexdigest()[:32]
            facts.append(dict(id="src"+key, section=section, text=block, verified=False, source_document=filename, source_sha256=digest))
    return facts
