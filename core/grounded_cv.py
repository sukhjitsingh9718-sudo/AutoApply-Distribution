"""Evidence-constrained, job-specific CV composition without invented claims.

The model ranks retrieved evidence; the writer can only select, order and
recombine verbatim source clauses. No generated claim enters the CV unchecked.
"""

from __future__ import annotations

import hashlib
import json
import re

from core.jd_analyzer import analyze_jd

VERSION = 1
LOCKED = {"education", "certification", "achievement"}
BULLET = re.compile(r"^\s*[-*\u2022\u25cf\u2023]\s*")


def claim_parts(text):
    return [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])|;\s+(?=[A-Z])", text)
        if part.strip()
    ]


def equivalent_claims(source, output):
    return sorted(claim_parts(source)) == sorted(claim_parts(output))


def rewrite_evidence(text, keywords):
    """Lead with a relevant independent source sentence, retaining every claim."""
    parts = claim_parts(text)
    verbs = r"^(?:Built|Implemented|Created|Developed|Designed|Reduced|Improved|Automated|Delivered|Maintained|Analyzed|Deployed|Led|Supported|Optimized|Integrated)\b"
    if len(parts) < 2 or not all(re.match(verbs, part) for part in parts):
        return text
    # Semicolon boundaries carry punctuation; retain them rather than re-punctuate.
    if ";" in text:
        return text
    ordered = sorted(parts, key=lambda part: len(tokens(part) & keywords), reverse=True)
    result = " ".join(ordered)
    return result if equivalent_claims(text, result) else text


def tokens(text):
    return set(re.findall(r"[a-z][a-z0-9+#.-]{1,}", text.lower()))


def evidence_units(facts):
    """Unwrap PDF line wraps, retaining complete bullet and employment context."""
    units: list[dict] = []
    for fact in facts:
        lines = [line.strip() for line in fact["text"].splitlines() if line.strip()]
        if fact["section"] == "skills" and sum(len(line) > 95 for line in lines) >= 3:
            # PDF skill-table rows wrap across extraction lines. Keep category
            # labels and continuations together before applying relevance order.
            grouped: list[str] = []
            pending_label = False
            for line in lines:
                if not grouped or (len(line) > 80 and not pending_label) or line.endswith("&"):
                    grouped.append(line)
                else:
                    grouped[-1] += " " + line
                pending_label = line.endswith("&")
            lines = grouped
        chunks: list[str] = []
        for line in lines:
            if BULLET.match(line) or not chunks:
                chunks.append(BULLET.sub("", line))
            elif fact["section"] == "skills" or fact["section"] in LOCKED:
                chunks.append(line)
            elif (
                re.search(r"(?:19|20)\d{2}|\bPresent\b", line)
                and len(chunks) == 1
                and fact["section"] == "experience"
            ):
                chunks[-1] += " " + line
            else:
                chunks[-1] += " " + line
        # Source blocks without bullet markers are split only on sentence ends.
        if len(chunks) == 1 and fact["section"] in {"summary", "project"}:
            chunks = re.split(r"(?<=[.!?])\s+(?=[A-Z])", chunks[0])
        for index, text in enumerate(chunks):
            text = " ".join(text.split())
            units.append(
                {
                    "id": f"u{len(units)}",
                    "source_id": fact["id"],
                    "section": fact["section"],
                    "text": text,
                    "header": fact["section"] == "experience" and index == 0,
                }
            )
    return units


def retrieve(facts, description, budget=8500):
    """Relevance-ranked whole statements; never silently cut an evidence claim."""
    analysis = analyze_jd(description)
    keywords = tokens(" ".join(analysis["tech_terms"] + analysis["keywords"]))
    units = evidence_units(facts)

    def relevance(unit):
        return len(tokens(unit["text"]) & keywords)

    ranked = sorted(
        (u for u in units if not u["header"] and u["section"] not in LOCKED),
        key=relevance,
        reverse=True,
    )
    chosen: list[dict] = []
    used = 0
    for unit in ranked:
        size = len(json.dumps(unit, ensure_ascii=True))
        if relevance(unit) and used + size <= budget and len(chosen) < 12:
            chosen.append(unit)
            used += size
    return units, chosen, analysis


def job_excerpt(description, analysis, budget=2600):
    """Retrieve relevant JD sentences across the full text, including its middle."""
    keys = tokens(" ".join(analysis["tech_terms"] + analysis["required_keywords"]))
    lines = re.split(r"[\n]+|(?<=[.!?])\s+", description)
    ranked = sorted(enumerate(lines), key=lambda row: len(tokens(row[1]) & keys), reverse=True)
    selected, used = [], 0
    for index, line in ranked:
        if line.strip() and used + len(line) <= budget:
            selected.append((index, line))
            used += len(line)
    return "\n".join(line for _, line in sorted(selected))


def compose(facts, description, settings, stopped=lambda: False):
    units, candidates, analysis = retrieve(facts, description, min(settings.context_chars, 1800))
    if not candidates:
        raise ValueError("No relevant verified evidence; manual CV review required")
    by_id = {u["id"]: u for u in candidates}
    ids = list(by_id)
    engine = "grounded_rules"
    fallback = None
    metrics: dict = {}
    excerpt = job_excerpt(description, analysis, 1000)
    if settings.mode == "local_ai":
        try:
            from core.ollama import rank_facts

            ids, metrics = rank_facts(
                [{"id": u["id"], "section": u["section"], "text": u["text"]} for u in candidates],
                excerpt,
                settings.model,
                settings.timeout_seconds,
                True,
            )
            if not ids or len(ids) != len(set(ids)) or any(i not in by_id for i in ids):
                raise ValueError("Invalid evidence references")
            engine = "ollama_evidence_composition"
        except (ValueError, RuntimeError, TypeError, KeyError):
            ids = list(by_id)
            fallback = "Local evidence ranking failed; deterministic source composition used"
    if stopped():
        raise ValueError("Generation stopped during evidence composition")
    # Model omissions do not erase mandatory facts; only ranking is authoritative.
    ordered = list(dict.fromkeys(ids + list(by_id)))
    priority = {key: index for index, key in enumerate(ordered)}

    def rank(u):
        return priority.get(u["id"], len(priority) + units.index(u))

    contextual_projects = {
        f["id"]
        for f in facts
        if f["section"] == "project"
        and sum(
            bool(re.search(r"(?:19|20)\d{2}", line)) and not BULLET.match(line)
            for line in f["text"].splitlines()
        )
        > 1
    }
    summary = sorted(
        (
            u
            for u in candidates
            if u["section"] in {"summary", "experience", "project"}
            and u["source_id"] not in contextual_projects
        ),
        key=rank,
    )[:2]

    def rewritten(unit):
        return (
            rewrite_evidence(unit["text"], tokens(" ".join(analysis["keywords"])))
            if unit["section"] in {"experience", "project"} and not unit["header"]
            else unit["text"]
        )

    output = []
    provenance: list[dict] = []
    if summary:
        text = " ".join(u["text"] for u in summary)
        output.append({"id": "tailored_summary", "section": "summary", "text": text})
        provenance.extend(
            {
                "section": "summary",
                "source_id": u["source_id"],
                "evidence": u["text"],
                "output": u["text"],
            }
            for u in summary
        )
    for fact in facts:
        section = fact["section"]
        own = [u for u in units if u["source_id"] == fact["id"]]
        if section == "summary":
            continue
        if section in LOCKED:
            output.append(dict(fact))
            continue
        if section == "experience":
            headers = [u for u in own if u["header"]]
            bullets = [u for u in own if not u["header"]]
            # Numeric achievements stay; relevant responsibilities lead each role.
            selected = sorted(bullets, key=rank)
            if not selected:  # no safe bullet boundaries: preserve the source block
                output.append(dict(fact))
                continue
            text = "\n".join([u["text"] for u in headers] + ["- " + rewritten(u) for u in selected])
        elif section == "skills":
            # Reorder complete skill categories; do not add target-job keywords.
            selected = sorted(own, key=rank)
            text = "\n".join(u["text"] for u in selected)
        elif section == "project" and fact["id"] in contextual_projects:
            # Preserve complete source project boundaries where PDF extraction
            # combines multiple dated project headings in one fact block.
            selected = own
            text = fact["text"]
        elif section == "project":
            selected = sorted(own, key=rank)[:4]
            text = "\n".join("- " + u["text"] for u in selected)
        else:
            selected = own
            text = fact["text"]
        output.append({**fact, "text": text})
        provenance.extend(
            {
                "section": section,
                "source_id": u["source_id"],
                "evidence": u["text"],
                "output": rewritten(u),
            }
            for u in selected
        )
    validate(facts, output, provenance)
    baseline = "\n".join(f["text"] for f in facts)
    personalized = "\n".join(f["text"] for f in output)
    tech = analysis["tech_terms"]

    def coverage(text):
        return [word for word in tech if word in text.lower()]

    def leading(text):
        return sum(word in text[:1800].lower() for word in tech)

    changed = (
        hashlib.sha256(baseline.encode()).hexdigest()
        != hashlib.sha256(personalized.encode()).hexdigest()
    )
    return output, {
        "engine": engine,
        "fallback": fallback,
        "metrics": metrics,
        "selected_evidence_ids": ids,
        "stages": [
            "job_analysis",
            "fact_retrieval",
            "experience_selection",
            "evidence_clause_composition",
            "keyword_ordering",
            "factual_validation",
        ],
        "retrieval": {
            "total_units": len(units),
            "retrieved_units": len(candidates),
            "evidence_chars": len(json.dumps(candidates)),
            "budget_chars": min(settings.context_chars, 1800),
            "job_chars": len(description),
            "job_excerpt_chars": len(excerpt),
            "truncated_claims": 0,
        },
        "provenance": provenance,
        "facts_validated": True,
        "comparison": {
            "content_changed": changed,
            "meaningful_evidence_focus": bool(summary)
            and any(u["section"] in {"experience", "project"} for u in candidates),
            "rewritten_statement_count": sum(
                row["output"] != row["evidence"] for row in provenance
            ),
            "baseline_covered": coverage(baseline),
            "personalized_covered": coverage(personalized),
            "unmet_tech_keywords": [w for w in tech if w not in baseline.lower()],
            "baseline_leading_keyword_count": leading(baseline),
            "personalized_leading_keyword_count": leading(personalized),
        },
        "why_customized": "Relevant verified statements lead the summary and each role; skills and project evidence are ordered for this vacancy. Employment, dates and numerical achievements are locked.",
        "rewrite_policy": "Evidence-backed selection and independent-sentence rewriting; unrestricted paraphrases are not certified",
    }


def validate(facts, output, provenance):
    sources = {f["id"]: f for f in facts}
    unit_text = {(u["source_id"], u["text"]) for u in evidence_units(facts)}
    for row in provenance:
        if (row["source_id"], row["evidence"]) not in unit_text or not equivalent_claims(
            row["evidence"], row["output"]
        ):
            raise ValueError("Unsupported rewritten claim")
    for fact in facts:
        matches = [f for f in output if f["id"] == fact["id"]]
        if fact["section"] in LOCKED and (not matches or matches[0]["text"] != fact["text"]):
            raise ValueError("Locked qualification changed")
        if fact["section"] == "experience":
            if not matches:
                raise ValueError("Employment omitted")
            original = [u for u in evidence_units([fact])]
            for unit in original:
                if unit["text"] not in matches[0]["text"] and not any(
                    equivalent_claims(unit["text"], BULLET.sub("", line))
                    for line in matches[0]["text"].splitlines()
                ):
                    raise ValueError("Employment or achievement changed")
    # Every rendered statement must be traceable, including the synthesized summary.
    permitted = {u["text"] for u in evidence_units(facts)}
    for fact in output:
        if fact["id"] == "tailored_summary":
            expected = " ".join(row["output"] for row in provenance if row["section"] == "summary")
            if fact["text"] != expected:
                raise ValueError("Uncited summary")
        elif fact["id"] not in sources:
            raise ValueError("Unknown output source")
        elif fact["text"] == sources[fact["id"]]["text"]:
            continue  # The complete verified source block is already authoritative.
        elif fact["section"] not in LOCKED:
            for line in fact["text"].splitlines():
                if BULLET.sub("", line) not in permitted and not any(
                    equivalent_claims(value, BULLET.sub("", line)) for value in permitted
                ):
                    raise ValueError("Uncited output statement")
