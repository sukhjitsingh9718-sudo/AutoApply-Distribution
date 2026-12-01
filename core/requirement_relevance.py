"""Independent evidence rubric; never replaces or adjusts legacy ATS scores.

Reports requirement evidence, not a calibrated hiring probability. Embedding
similarity is deliberately absent from this evaluator to avoid self-grading.
"""

from __future__ import annotations

import re

from core.jd_analyzer import analyze_jd

ACTION = re.compile(r"\b(built|implemented|designed|developed|engineered|deployed|integrated|automated|reduced|cut|improved|architected|orchestrated|resolved|directed|simulated|consolidated)\b", re.I)
NEGATION = re.compile(r"\b(no|not|without|lack|lacking|unfamiliar|never)\b", re.I)


def requirements(description, limit=24):
    lines = re.split(r"[\n]+|(?<=[.!?;])\s+", description)
    result = []
    for line in lines:
        line = re.sub(r"^[\s*•\-]+", "", line).strip()
        if not 20 <= len(line) <= 900:
            continue
        tech = analyze_jd(line)["tech_terms"]
        if tech or re.search(r"\b(require|experience|responsibil|design|build|develop|must|proficien|knowledge|deploy|collaborat|test|maintain)\w*\b", line, re.I):
            if line not in result:
                result.append(line)
    return result[:limit]


def term_present(term, text):
    return bool(re.search(r"(?<![\w])" + re.escape(term) + r"(?![\w])", text, re.I))


def assess_requirements(description, bullets, prominent_ids=None):
    prominent_ids = set(prominent_ids or [])
    rows = []
    for requirement in requirements(description):
        tech = analyze_jd(requirement)["tech_terms"]
        candidates = []
        for bullet in bullets:
            if bullet.get("header") or bullet["section"] not in {"experience", "project"}:
                continue
            text = bullet["text"]
            matched = [term for term in tech if term_present(term, text)]
            if not matched or NEGATION.search(text) or not ACTION.search(text):
                continue
            candidates.append((len(matched) / max(1, len(tech)), bullet, matched))
        candidates.sort(key=lambda item: item[0], reverse=True)
        best = candidates[0] if candidates else None
        rows.append({
            "requirement": requirement,
            "technical_anchors": tech,
            "status": "evidence_found" if best and best[0] == 1 else "partial_evidence" if best else "manual_review",
            "source_id": best[1]["source_id"] if best else None,
            "bullet_id": best[1]["id"] if best else None,
            "matched_anchors": best[2] if best else [],
            "unmet_anchors": [t for t in tech if not best or t not in best[2]],
            "prominent": bool(best and best[1]["id"] in prominent_ids),
        })
    return {"method": "independent requirement-to-achievement anchor rubric v1", "limitations": "Not semantic entailment; non-technical requirements, negation scope, proficiency, years and employer meaning require human review", "requirements": rows, "count": len(rows), "evidenced": sum(r["status"] == "evidence_found" for r in rows), "partial": sum(r["status"] == "partial_evidence" for r in rows), "prominent": sum(r["prominent"] for r in rows)}
