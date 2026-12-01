"""Job filter and scoring engine.

Implements: FR-044 (job scoring), FR-045 (ATS detection).

Scores jobs 0-100 based on title match, salary match, location match,
and keyword match. Applies hard disqualifiers for excluded keywords,
blacklisted companies, and duplicate jobs.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from core.job_policy import policy_rejection

if TYPE_CHECKING:
    from bot.search.base import RawJob
    from config.settings import AppConfig
    from db.database import Database


@dataclass
class ScoredJob:
    """A job after scoring — includes match score and pass/fail verdict."""

    id: str  # UUID for filename generation
    raw: "RawJob"
    score: int
    pass_filter: bool
    skip_reason: str | None


# ATS fingerprints for URL-based detection
ATS_FINGERPRINTS = {
    "greenhouse.io": "greenhouse",
    "lever.co": "lever",
    "myworkdayjobs.com": "workday",
    "ashbyhq.com": "ashby",
    "taleo.net": "taleo",
    "icims.com": "icims",
    "linkedin.com/jobs": "linkedin",
    "linkedin.com": "linkedin",
    "indeed.com": "indeed",
}


def detect_ats(url: str) -> str | None:
    """Detect ATS platform from a job URL.

    Args:
        url: The apply URL to check.

    Returns:
        ATS name string or None if unrecognized.
    """
    host = (urlsplit(url).hostname or "").lower()
    for domain, ats in ATS_FINGERPRINTS.items():
        domain = domain.split("/")[0]
        if host == domain or host.endswith("." + domain):
            return ats
    return None


def score_job(
    raw_job: "RawJob",
    config: "AppConfig",
    db: "Database | None" = None,
    *,
    policy_checks: bool = True,
) -> ScoredJob:
    """Score a job against user criteria and return a ScoredJob.

    Scoring breakdown (0-100):
      - Title match: 0-35 points
      - Salary match: 0-20 points
      - Location match: 0-20 points
      - Keyword match: 0-25 points

    Hard disqualifiers (score=0):
      - Exclude keyword found in title or description
      - Company in blacklist
      - Job already in database (deduplication)

    Args:
        raw_job: The unscored job listing.
        config: Application configuration with search criteria.
        db: Optional database for deduplication check.

    Returns:
        ScoredJob with score, pass/fail, and skip reason.
    """
    if getattr(config.search_criteria, "matching_mode", "strict") == "broad":
        from core.discovery_policy import assess_job

        assessment = assess_job(raw_job, config, db)
        allowed = assessment["category"] in {"strong_match", "potential_match"}
        return ScoredJob(
            str(uuid.uuid4()),
            raw_job,
            assessment["score"],
            allowed,
            None if allowed else "; ".join(assessment["reasons"]),
        )

    job_id = str(uuid.uuid4())
    criteria = config.search_criteria

    title_lower = raw_job.title.lower()
    desc_lower = raw_job.description.lower()
    combined_lower = f"{title_lower} {desc_lower}"

    reason = policy_rejection(raw_job, criteria) if policy_checks else None
    if policy_checks and not reason and getattr(criteria, "require_profile_match", False) is True:
        from core.job_policy import candidate_rejection

        reason = candidate_rejection(raw_job, config.profile)
    if reason:
        return ScoredJob(id=job_id, raw=raw_job, score=0, pass_filter=False, skip_reason=reason)
    if db is not None and hasattr(db, "exists_url") and db.exists_url(raw_job.apply_url) is True:
        return ScoredJob(
            id=job_id,
            raw=raw_job,
            score=0,
            pass_filter=False,
            skip_reason="Duplicate application URL",
        )

    # --- Hard disqualifiers ---

    # Deduplication
    if db is not None and db.exists(raw_job.external_id, raw_job.platform):
        return ScoredJob(
            id=job_id,
            raw=raw_job,
            score=0,
            pass_filter=False,
            skip_reason="Already applied",
        )

    # Blacklisted company
    company_lower = raw_job.company.lower()
    for blacklisted in config.company_blacklist:
        if blacklisted.lower() in company_lower:
            return ScoredJob(
                id=job_id,
                raw=raw_job,
                score=0,
                pass_filter=False,
                skip_reason=f"Blacklisted company: {blacklisted}",
            )

    # Exclude keywords
    for kw in criteria.keywords_exclude:
        if kw.lower() in combined_lower:
            return ScoredJob(
                id=job_id,
                raw=raw_job,
                score=0,
                pass_filter=False,
                skip_reason=f"Excluded keyword: {kw}",
            )

    # --- Scoring ---

    score = 0

    # Evaluate every alias before choosing the best title match.
    title_score = 0
    for target_title in criteria.job_titles:
        target_lower = target_title.lower()
        if target_lower in title_lower:
            title_score = 35
            break
        target_words = set(target_lower.split())
        if target_words and len(target_words & set(title_lower.split())) >= len(target_words) * 0.5:
            title_score = max(title_score, 20)
    score += title_score

    # Salary match (0-20)
    if criteria.salary_min is None:
        score += 20  # No salary requirement — full points
    elif raw_job.salary is None:
        score += 10  # Unknown salary — partial credit
    else:
        salary_num = _extract_salary_number(raw_job.salary)
        if salary_num is not None and salary_num >= criteria.salary_min:
            score += 20
        elif salary_num is None:
            score += 10  # Couldn't parse — give benefit of doubt

    # Location match (0-20)
    job_location_lower = raw_job.location.lower()
    if criteria.remote_only and "remote" in job_location_lower:
        score += 20
    elif not criteria.remote_only:
        for loc in criteria.locations:
            if loc.lower() in job_location_lower:
                score += 20
                break
        else:
            # Check for same country (rough heuristic)
            if any(
                loc.lower().split(",")[-1].strip() in job_location_lower
                for loc in criteria.locations
                if "," in loc
            ):
                score += 10

    # Keyword match (0-25, +5 per keyword, max 25)
    kw_score = 0
    for kw in criteria.keywords_include:
        if kw.lower() in combined_lower:
            kw_score += 5
    score += min(kw_score, 25)

    # Candidate skills add evidence-based relevance without inventing skills.
    skills = getattr(config.profile, "skills", [])
    if isinstance(skills, list) and skills:
        import re

        matched = sum(
            bool(re.search(r"(?<!\w)" + re.escape(skill.lower()) + r"(?!\w)", combined_lower))
            for skill in skills
        )
        score = round(score * 0.8 + 20 * matched / len(skills))
    score = min(score, 100)

    # --- Threshold check ---
    min_score = config.bot.min_match_score
    pass_filter = score >= min_score

    skip_reason = None if pass_filter else f"Score {score} below threshold {min_score}"

    return ScoredJob(
        id=job_id,
        raw=raw_job,
        score=score,
        pass_filter=pass_filter,
        skip_reason=skip_reason,
    )


def _extract_salary_number(salary_str: str) -> int | None:
    """Extract an annual salary number from a salary string.

    Handles formats like "$120,000", "$120K", "$60/hr", "120000-150000".
    Returns the lower bound as an annual integer, or None if unparsable.
    """
    import re

    cleaned = salary_str.replace(",", "").replace("$", "").strip().lower()

    # Try to find numbers
    numbers = re.findall(r"[\d.]+", cleaned)
    if not numbers:
        return None

    try:
        value = float(numbers[0])
    except ValueError:
        return None

    if "crore" in cleaned:
        value *= 10_000_000
    elif "lpa" in cleaned or "lakh" in cleaned or "lac" in cleaned:
        value *= 100_000
    # K suffix
    elif re.search(r"\d\s*k\b", cleaned):
        value *= 1000

    # Hourly -> annual (assume 2080 hours/year)
    if "/hr" in cleaned or "per hour" in cleaned or "hourly" in cleaned:
        value *= 2080

    if "/month" in cleaned or "per month" in cleaned or "monthly" in cleaned:
        value *= 12
    return int(value)
