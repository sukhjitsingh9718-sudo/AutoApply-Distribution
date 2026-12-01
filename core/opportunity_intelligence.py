"""Explainable opportunity evidence and conservative listing warnings."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from core.application_final_qualification import compensation_status, remote_status
from core.filter import _extract_salary_number
from core.requirement_relevance import assess_requirements

WEIGHTS = {
    "qualification": 4, "skills": 4, "experience": 3, "geography": 4, "remote": 2,
    "compensation": 2, "credibility": 0, "freshness": 1, "feasibility": 3,
    "effort": 0, "response": 0,
}
PAYMENT = re.compile(r"\b(?:pay|send|transfer|deposit)\b.{0,45}\b(?:upfront fee|application fee|processing fee|refundable deposit|gift cards?|cryptocurrency)\b", re.I)
DOCUMENT = re.compile(r"\b(?:send|email|upload|provide)\b.{0,45}\b(?:bank account (?:details|number)|passport scan|social security number|aadhaar(?: number)?)\b", re.I)


def listing_warnings(job):
    """Describe observable evidence. Never infer an employer's motives."""
    findings = []
    try:
        url = urlsplit(job.get("apply_url") or "")
        destination_ok = bool(url.hostname) and url.scheme == "https" and not (url.username or url.password) and url.port in (None, 443)
    except ValueError:
        destination_ok = False
    if not destination_ok:
        findings.append({"kind": "destination", "evidence": "The listing does not provide a valid public HTTPS application address."})
    for line in re.split(r"[\r\n.!?]+", job.get("description") or ""):
        if re.search(r"\b(?:never|do not|don't|don't have to|not required|no fees?|NO payment)\b", line, re.I):
            continue
        for kind, pattern in (("payment_request", PAYMENT), ("sensitive_request", DOCUMENT)):
            if match := pattern.search(line):
                if not any(item["kind"] == kind for item in findings):
                    findings.append({"kind": kind, "evidence": match.group(0)[:120]})
    return findings


def evaluate(row, profile, criteria, evidence, warnings):
    job = row["job"]
    report = assess_requirements(job["description"], evidence) if evidence else None
    checks = {}

    def add(key, score, status, reason):
        checks[key] = {"score": score, "status": status, "reason": reason, "weight": criteria.opportunity_weights.get(key, WEIGHTS[key])}

    add("qualification", row.get("score"), "inferred", "Existing job-search relevance estimate")
    scored_requirements = [item for item in (report or {}).get("requirements", []) if item["technical_anchors"]]
    coverage = None
    if scored_requirements:
        coverage = round(100 * sum(item["status"] == "evidence_found" for item in scored_requirements) / len(scored_requirements))
    add("skills", coverage, "inferred" if coverage is not None else "unknown", "Technical requirements matched against verified achievements")
    minimum = row.get("required_years")
    actual = profile.years_experience
    if actual is not None and minimum is not None:
        add("experience", 100 if actual >= minimum else 0, "observed", "Declared overall years versus a stated minimum")
    else:
        add("experience", None, "unknown", "Overall experience or minimum not established")
    geo = row.get("eligibility_status")
    add("geography", 100 if geo in {"india", "worldwide"} else 0 if geo == "restricted" else None, "inferred" if geo not in {None, "unknown"} else "unknown", "Existing location eligibility assessment")
    remote = remote_status(job)
    add("remote", 0 if remote == "REMOTE_CONFLICT_REVIEW" else 100 if remote != "REMOTE_UNVERIFIED" else None, "inferred" if remote != "REMOTE_UNVERIFIED" else "unknown", "Role location and explicit remote language")
    pay_status = compensation_status(job)
    salary = job.get("salary") or ""
    amount = _extract_salary_number(salary)
    comparable = criteria.salary_min and amount and re.search(r"\b(?:annual|annually|per year|yearly)\b|/yr\b", salary, re.I) and re.search(r"\b" + re.escape(criteria.salary_currency) + r"\b", salary, re.I)
    add("compensation", min(100, round(100 * amount / criteria.salary_min)) if comparable else None, "observed" if comparable else "unknown", "Advertised pay compared only with an annual target in the same explicit currency")
    add("credibility", None, "review" if warnings else "unknown", "Listing warnings require review" if warnings else "No independent employer credibility evidence")
    age = row.get("age_days")
    add("freshness", max(0, 100 - age * 2) if age is not None else None, "observed" if age is not None else "unknown", "Based on the source publication date")
    feasibility = row["application_feasibility"]
    add("feasibility", feasibility["score"], "inferred", feasibility["state"].replace("_", " "))
    add("effort", None, "unknown", "Measure only after inspecting the actual employer form")
    add("response", None, "unknown", "No sufficiently scoped employer response sample")
    experience_ok = minimum is None or (actual is not None and actual >= minimum)
    eligible = (
        row["category"] in {"strong_match", "potential_match"}
        and not row.get("hard_reasons") and geo in {"india", "worldwide"}
        and not warnings and experience_ok
    )
    weighted = [item for item in checks.values() if item["score"] is not None and item["weight"]]
    total = sum(item["weight"] for item in weighted)
    priority = round(sum(item["weight"] * item["score"] for item in weighted) / total) if total and eligible else None
    return {"priority": priority, "dimensions": checks, "compensation_status": pay_status,
            "warnings": warnings, "needs_review": bool(warnings),
            "technical_gaps": sorted({term for item in scored_requirements for term in item["unmet_anchors"]})[:15]}
