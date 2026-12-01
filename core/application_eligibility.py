import re
from collections import Counter

RESTRICTED_LOCATIONS = (
    "usa", "united states", "canada", "germany",
    "ireland", "united kingdom", "uk", "australia",
    "new zealand", "toronto", "us only", "europe",
    "emea", "north america"
)

GLOBAL_LOCATIONS = (
    "worldwide", "anywhere in the world",
    "work from anywhere", "globally remote",
    "global remote", "remote worldwide"
)

INDIA_LOCATIONS = (
    "india", "remote india", "india remote"
)

SENIORITY_BLOCKERS = (
    "staff", "principal", "director",
    "head of", "vice president", "vp of",
    "engineering manager", "senior manager",
    "chief technology officer", "cto"
)

ROLE_PATTERNS = {
    "Data Engineer": (
        "data engineer", "data platform",
        "etl developer", "analytics engineer"
    ),
    "Python Developer": (
        "python developer", "python engineer",
        "backend engineer", "backend developer"
    ),
    "Full Stack Developer": (
        "full stack", "fullstack", "full-stack"
    ),
    "Software Developer": (
        "software engineer", "software developer",
        "application developer"
    ),
    "Data Analyst": (
        "data analyst", "business intelligence",
        "bi developer", "analytics analyst"
    ),
    "AI Automation Engineer": (
        "ai engineer", "automation engineer",
        "machine learning", "ml engineer",
        "llm engineer", "applied ai", "agentic"
    ),
    "Cloud Engineer": (
        "cloud engineer", "cloud developer",
        "devops engineer", "platform engineer"
    ),
    "QA Automation Engineer": (
        "qa automation", "test automation",
        "quality assurance", "sdet"
    )
}

SPECIALIST_BLOCKERS = (
    "android", "ios developer", "kernel",
    "embedded systems", "firmware",
    "automotive", "cross-platform c++",
    "next-gen silicon", "ruby developer"
)


def contains(text, phrase):
    return bool(re.search(
        r"(?<!\w)" + re.escape(phrase) + r"(?!\w)",
        text, flags=re.IGNORECASE
    ))


def assess_eligibility(record):
    title = str(record.get("title") or "").strip()
    location = str(record.get("location") or "").strip()
    description = str(record.get("description") or "")

    title_lower = title.lower()
    geography = (title + " " + location).lower()

    roles = [
        role for role, patterns in ROLE_PATTERNS.items()
        if any(contains(title_lower, x) for x in patterns)
    ]

    seniority = [
        term for term in SENIORITY_BLOCKERS
        if contains(title_lower, term)
    ]

    specialist = [
        term for term in SPECIALIST_BLOCKERS
        if contains(title_lower, term)
    ]

    restricted = [
        term for term in RESTRICTED_LOCATIONS
        if contains(geography, term)
    ]

    india = any(
        contains(geography, term)
        for term in INDIA_LOCATIONS
    )

    worldwide = any(
        contains(geography, term)
        for term in GLOBAL_LOCATIONS
    )

    result = {
        "matched_roles": roles,
        "seniority_warnings": seniority,
        "specialist_warnings": specialist,
        "geography_restrictions": restricted,
        "geography_status": "UNVERIFIED",
        "eligibility": "REVIEW_REQUIRED",
        "eligibility_score": 0,
        "submission_authorized": False,
        "automatic_cv_approval": False,
    }

    if restricted and not india and not worldwide:
        result["geography_status"] = "RESTRICTED_LOCATION"
        result["eligibility"] = "GEOGRAPHY_BLOCKED"
        return result

    if restricted and (india or worldwide):
        result["geography_status"] = "AMBIGUOUS_LOCATION"
        result["eligibility"] = "GEOGRAPHY_REVIEW"
        return result

    if india:
        result["geography_status"] = "INDIA_MENTIONED"
    elif worldwide:
        result["geography_status"] = "WORLDWIDE_MENTIONED"

    if seniority:
        result["eligibility"] = "SENIORITY_REVIEW"
        return result

    if specialist:
        result["eligibility"] = "SPECIALIST_REVIEW"
        return result

    if not roles:
        result["eligibility"] = "ROLE_ALIGNMENT_REVIEW"
        return result

    score = 40

    if india or worldwide:
        score += 25

    if contains(title_lower, "senior"):
        score -= 15

    if contains(title_lower, "graduate"):
        score -= 5

    skill_terms = (
        "python", "sql", "postgresql", "react",
        "typescript", "javascript", "fastapi",
        "docker", "gcp", "etl", "rag", "langchain"
    )

    skills = [
        skill for skill in skill_terms
        if contains(description.lower(), skill)
    ]

    score += min(len(skills) * 3, 25)

    result["skill_keywords"] = skills
    result["eligibility_score"] = score

    if result["geography_status"] == "UNVERIFIED":
        result["eligibility"] = "GEOGRAPHY_REVIEW"
    else:
        result["eligibility"] = "PREPARATION_CANDIDATE"

    return result


def prioritize_inventory(records, target=50):

    if (
        type(target) is not int
        or not 1 <= target <= 200
    ):
        raise ValueError("Invalid daily target")

    assessed = []

    for record in records:
        assessed.append({
            **record,
            **assess_eligibility(record)
        })

    assessed.sort(key=lambda item: (
        -item["eligibility_score"],
        str(item.get("request_id", ""))
    ))

    allowed_routes = {
        "CV_AVAILABLE_REVIEW_REQUIRED",
        "CV_EVIDENCE_REVIEW",
        "CV_GENERATION_DIAGNOSTIC",
        "VERIFY_BROWSER_FORM",
        "RESOLVE_EMPLOYER_FORM",
    }

    eligible = [
        item for item in assessed
        if item["eligibility"] == "PREPARATION_CANDIDATE"
        and item.get("route") in allowed_routes
    ]

    review = [
        item for item in assessed
        if item["eligibility"] == "GEOGRAPHY_REVIEW"
        and item.get("route") in allowed_routes
    ]

    return {
        "inventory_count": len(assessed),
        "eligibility_counts": dict(Counter(
            item["eligibility"] for item in assessed
        )),
        "preparation_candidates": len(eligible),
        "geography_review_candidates": len(review),
        "daily_preparation_queue": eligible[:target],
        "geography_review_queue": review[:target],
        "inventory": assessed,
        "submission_authorized": False,
        "applications_submitted": 0,
    }
