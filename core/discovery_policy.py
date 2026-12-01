"""Explain eligibility independently from unchanged numeric search relevance."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from core.job_policy import infer_experience, required_experience


def assess_job(job, config, db=None) -> dict:
    from core.filter import _extract_salary_number, score_job

    criteria = config.search_criteria
    scoring = config.model_copy(deep=True)
    scoring.search_criteria.matching_mode = "strict"
    scored = score_job(job, scoring, None, policy_checks=False)
    hard, review, preferences, unknown = [], [], [], []
    loc = job.location.lower()
    body = job.description.lower()
    combined = f"{job.title} {job.company} {job.location} {job.description}".lower()
    remote = bool(
        re.search(r"\bremote\b|home[- ]based|work from (?:home|anywhere)", loc)
        or re.search(
            r"\b(?:fully remote|100% remote|all (?:of our |our )?roles are remote|remote[- ]first|remote (?:position|role|job)|work from (?:home|anywhere))\b",
            body,
        )
    )
    evidence = job.eligibility_evidence or {}
    remote = remote or evidence.get("remote") is True
    onsite = bool(re.search(r"\b(?:on[- ]?site|hybrid|office based)\b", loc))
    location_worldwide = bool(
        re.search(
            r"worldwide|world-wide|anywhere in the world|work from anywhere|global remote", loc
        )
    )
    worldwide = location_worldwide or bool(
        re.search(
            r"(?:this (?:role|position)|candidates? (?:may|can))[^.\n]{0,50}(?:worldwide|work from anywhere|anywhere in the world)",
            body,
        )
    )
    worldwide = worldwide or evidence.get("status") == "worldwide"
    india = bool(
        re.search(r"\bindia\b", loc)
        or re.search(
            r"\b(?:remote (?:in|from)|based in|hiring in|open to (?:applicants|candidates) (?:in|from)) india\b",
            body,
        )
    )
    india = india or evidence.get("status") == "india"
    explicit = bool(
        re.search(
            r"\b(?:us|usa|united states|canada|uk|united kingdom|europe|eu|emea|australia)[ -]*(?:only|residents only)\b|\b(?:must|need to|required to) (?:be |reside |live )?(?:based |located |resident )?(?:in |within )?(?:the )?(?:us|usa|united states|canada|uk|europe|eu|australia)\b|\bnot (?:available|open) (?:in|to) india\b",
            combined,
        )
    )
    explicit = explicit or evidence.get("status") == "restricted"
    foreign = (
        bool(
            re.search(
                r"\b(?:us|usa|united states|canada|uk|united kingdom|europe|eu|emea|australia)\b",
                loc,
            )
        )
        and not india
    )
    if not job.is_active:
        hard.append("Expired or closed job")
    if job.valid_through:
        try:
            expiry = datetime.fromisoformat(job.valid_through.replace("Z", "+00:00"))
            if expiry.replace(tzinfo=expiry.tzinfo or timezone.utc) <= datetime.now(timezone.utc):
                hard.append("Expired job")
        except (ValueError, TypeError):
            review.append("Invalid expiry metadata")
    if re.search(
        r"\b(?:position (?:has been |is )?closed|job (?:is )?no longer available|no longer accepting applications)\b",
        combined,
    ):
        hard.append("Expired or closed job")
    if criteria.remote_only or criteria.remote_scope in {"india", "worldwide"}:
        if onsite and not re.search(r"remote|home based", loc):
            hard.append("Explicit on-site/hybrid location")
        elif onsite:
            review.append("Conflicting remote and on-site metadata")
        elif not remote:
            review.append("Remote work unconfirmed")
    if criteria.remote_scope in {"india", "worldwide"}:
        if explicit:
            hard.append("Explicit geographical restriction")
        elif foreign and not worldwide:
            hard.append("Listed hiring geography excludes India")
        elif foreign and worldwide:
            review.append("Conflicting worldwide and regional metadata")
        elif (
            not india
            and not location_worldwide
            and loc.strip() not in {"", "remote", "global", "home based"}
        ):
            review.append("Listed geography needs India eligibility review")
        elif not worldwide and (criteria.remote_scope == "worldwide" or not india):
            review.append("Geographical eligibility unconfirmed")
    if not remote and not onsite:
        unknown.append("remote")
    if not (worldwide or india or explicit or foreign):
        unknown.append("india_eligibility")
    for name in config.company_blacklist:
        if name.lower() in job.company.lower():
            hard.append("Excluded employer: " + name)
    for word in criteria.keywords_exclude:
        if word.lower() in combined:
            hard.append("Excluded keyword: " + word)
    if db is not None:
        if db.exists_url(job.apply_url) or db.exists(job.external_id, job.platform):
            hard.append("Duplicate application")
    # Separate explicitly preferred years from stated requirements.
    requirements: list[float] = []
    preferred: list[float] = []
    for phrase in re.split(r"[\n;!?]+|(?<!\d)\.(?!\d)", job.description):
        years = required_experience(phrase)
        if years is not None:
            (
                preferred
                if re.search(
                    r"\b(?:preferred|preferably|nice.to.have|bonus|ideally|desirable)\b",
                    phrase,
                    re.I,
                )
                else requirements
            ).append(years)
    minimum = max(requirements) if requirements else None
    supplied = config.profile.years_experience
    if minimum is not None and criteria.require_profile_match:
        if supplied is None:
            review.append("Candidate experience unconfirmed")
        elif supplied < minimum:
            hard.append("Stated required experience exceeds profile")
    if preferred and supplied is not None and supplied < max(preferred):
        preferences.append("Preferred experience exceeds profile")
    if minimum is None:
        unknown.append("required_experience")
        preferences.append("Required experience undisclosed or ambiguous")
    level = job.experience_level or infer_experience(job.title)
    if criteria.enforce_experience_levels and level and level not in criteria.experience_levels:
        preferences.append("Experience level outside preferences")
        review.append("Experience level preference needs approval")
    salary = _extract_salary_number(job.salary or "")
    if salary is None:
        unknown.append("salary")
        preferences.append("Salary undisclosed or unparseable")
    elif criteria.strict_salary and criteria.salary_min is not None:
        currency = None
        for code, symbols in [
            ("INR", ("inr", "₹", "lpa", "lakh", "crore")),
            ("EUR", ("eur", "€")),
            ("GBP", ("gbp", "£")),
            ("USD", ("usd", "$")),
        ]:
            if any(symbol in (job.salary or "").lower() for symbol in symbols):
                currency = code
                break
        if currency != criteria.salary_currency:
            review.append("Salary currency requires manual comparison")
        elif salary < criteria.salary_min:
            hard.append("Disclosed salary below required minimum")
    title_match = any(t.lower() in job.title.lower() for t in criteria.job_titles)
    if not title_match:
        preferences.append("Title requires relevance review")
    if criteria.job_categories and not any(
        c.lower() in (job.title + " " + (job.category or "")).lower()
        for c in criteria.job_categories
    ):
        preferences.append("Category outside preferences")
    score = scored.score
    if hard:
        category = "rejected"
    elif review:
        category = "manual_review"
    elif score < criteria.potential_match_score:
        salary_uncertainty = (
            (8 if config.profile.skills else 10)
            if salary is None and criteria.salary_min is not None
            else 0
        )
        if title_match and score + salary_uncertainty >= criteria.potential_match_score:
            category = "manual_review"
            review.append("Missing salary may affect relevance threshold; score unchanged")
        else:
            category = "rejected"
            preferences.append("Relevance below potential threshold")
    elif score >= criteria.strong_match_score and not any(
        x != "Salary undisclosed or unparseable" for x in preferences
    ):
        category = "strong_match"
    else:
        category = "potential_match"
    reasons = list(dict.fromkeys(hard + review + preferences)) or [
        "Meets configured discovery criteria"
    ]
    return {
        "eligibility_status": "restricted"
        if explicit or foreign
        else "worldwide"
        if worldwide and remote and not onsite
        else "india"
        if india and remote and not onsite
        else "unknown",
        "eligibility_evidence": evidence,
        "category": category,
        "score": score,
        "reasons": reasons,
        "hard_reasons": hard,
        "review_reasons": review,
        "preference_notes": preferences,
        "missing_metadata": unknown,
        "remote_confirmed": remote,
        "geography_confirmed": not explicit and not foreign and (worldwide or india),
        "eligibility": "Worldwide remote"
        if worldwide
        else "India remote"
        if india
        else "Geography requires review",
        "required_years": minimum,
        "preferred_years": max(preferred) if preferred else None,
        "inferred_level": level,
        "title_match": title_match,
    }
