import re
from collections import Counter
from urllib.parse import urlsplit


def normalize(value):
    return re.sub(
        r"\s+", " ",
        str(value or "").strip().lower()
    )


def remote_status(record):
    location = normalize(record.get("location"))
    title = normalize(record.get("title"))
    description = normalize(record.get("description"))

    if re.search(
        r"\b(hybrid|on.site|office.based|in.office)\b",
        location + " " + title
    ):
        return "REMOTE_CONFLICT_REVIEW"

    if re.search(
        r"\b(not remote|no remote work|"
        r"must work from the office|"
        r"mandatory office attendance)\b",
        description
    ):
        return "REMOTE_CONFLICT_REVIEW"

    if re.search(
        r"\b(remote|home.based|work from anywhere)\b",
        location + " " + title
    ):
        return "REMOTE_MENTIONED"

    if re.search(
        r"\b(fully remote|100% remote|remote.first)\b",
        description
    ):
        return "REMOTE_DESCRIPTION_EVIDENCE"

    return "REMOTE_UNVERIFIED"


def compensation_status(record):
    text = " ".join(
        str(record.get(key) or "")
        for key in ("salary", "compensation")
    )

    upper = text.upper()
    currency = str(record.get("currency") or "").strip().upper()

    foreign_codes = {
        "USD", "EUR", "GBP", "CAD",
        "AUD", "CHF", "SGD"
    }

    words = set(re.findall(r"[A-Z]+", upper))

    foreign_symbols = (
        "US" + chr(36),
        "C" + chr(36),
        "A" + chr(36),
        "S" + chr(36),
        chr(8364),
        chr(163),
    )

    foreign = (
        currency in foreign_codes
        or bool(words & foreign_codes)
        or any(symbol in upper for symbol in foreign_symbols)
    )

    domestic = (
        currency == "INR"
        or bool(words & {"INR", "LPA", "LAKH", "LAKHS"})
        or chr(8377) in text
    )

    if foreign and domestic:
        return "MIXED_CURRENCY_REVIEW"

    if foreign:
        return "FOREIGN_CURRENCY_MENTIONED"

    if domestic:
        return "INR_COMPENSATION"

    if chr(36) in text:
        return "DOLLAR_CURRENCY_UNVERIFIED"

    return "COMPENSATION_UNVERIFIED"


def experience_status(record):
    title = normalize(record.get("title"))
    description = normalize(record.get("description"))

    specialist = (
        ".net", "sharepoint", "kernel", "firmware",
        "embedded", "android", "golang", "c++",
        "ruby", "silicon", "hardware integration",
        "kubernetes software engineer", "sap developer",
    )

    matches = [
        term for term in specialist
        if term in title
    ]

    requirements = []

    for match in re.finditer(
        r"(?:minimum\s+|at least\s+)?"
        r"(\d{1,2})\s*\+?\s*years?"
        r"(?:\s+of)?\s+"
        r"(?:professional\s+|relevant\s+|"
        r"software\s+|commercial\s+)?experience",
        description
    ):
        requirements.append(int(match.group(1)))

    maximum = max(requirements, default=0)

    if matches:
        state = "SPECIALIST_REQUIREMENTS_REVIEW"
    elif maximum >= 5:
        state = "EXPERIENCE_REQUIREMENTS_REVIEW"
    elif re.search(r"\b(senior|sr\.?)\b", title):
        state = "SENIOR_ROLE_REVIEW"
    else:
        state = "NO_TITLE_LEVEL_CONFLICT"

    return state, matches, requirements


def role_identity(record):
    company = normalize(record.get("company"))
    title = normalize(record.get("title"))

    title = re.sub(r"[^\w\s]", " ", title)
    title = re.sub(r"\bsr\b", "senior", title)
    title = re.sub(r"\s+", " ", title).strip()

    return company, title


def qualify(record):
    remote = remote_status(record)
    currency = compensation_status(record)
    experience, specialist, years = experience_status(record)

    result = {
        **record,
        "remote_status": remote,
        "compensation_status": currency,
        "experience_status": experience,
        "specialist_requirements": specialist,
        "recorded_experience_requirements": years,
        "qualification": "MANUAL_REVIEW",
        "qualification_score": 0,
        "live_job_verified": False,
        "submission_authorized": False,
        "automatic_cv_approval": False,
    }

    if record.get("eligibility") != "PREPARATION_CANDIDATE":
        result["qualification"] = "ELIGIBILITY_REVIEW"
        return result

    if remote == "REMOTE_CONFLICT_REVIEW":
        result["qualification"] = "REMOTE_CONFLICT_REVIEW"
        return result

    if remote == "REMOTE_UNVERIFIED":
        result["qualification"] = "REMOTE_REVIEW"
        return result

    if currency == "INR_COMPENSATION":
        result["qualification"] = "CURRENCY_PREFERENCE_MISMATCH"
        return result

    if experience in {
        "SPECIALIST_REQUIREMENTS_REVIEW",
        "EXPERIENCE_REQUIREMENTS_REVIEW",
    }:
        result["qualification"] = experience
        return result

    score = int(record.get("eligibility_score") or 0)

    if currency == "FOREIGN_CURRENCY_MENTIONED":
        score += 30
    elif currency == "MIXED_CURRENCY_REVIEW":
        score -= 10

    if experience == "SENIOR_ROLE_REVIEW":
        score -= 15

    if record.get("route") == "CV_AVAILABLE_REVIEW_REQUIRED":
        score += 10

    result["qualification_score"] = score

    result["qualification"] = (
        "FOREIGN_CURRENCY_REVIEW"
        if currency == "FOREIGN_CURRENCY_MENTIONED"
        else "COMPENSATION_REVIEW"
    )

    return result


def build_qualified_queue(records, target=50):
    if type(target) is not int or not 1 <= target <= 200:
        raise ValueError("Invalid target")

    assessed = [qualify(record) for record in records]

    assessed.sort(key=lambda item: (
        -item["qualification_score"],
        str(item.get("request_id", ""))
    ))

    allowed_routes = {
        "CV_AVAILABLE_REVIEW_REQUIRED",
        "CV_EVIDENCE_REVIEW",
        "CV_GENERATION_DIAGNOSTIC",
        "VERIFY_BROWSER_FORM",
        "RESOLVE_EMPLOYER_FORM",
    }

    candidates = []
    identities = set()
    urls = set()
    duplicate_candidates = 0

    for item in assessed:
        if item["qualification"] not in {
            "FOREIGN_CURRENCY_REVIEW",
            "COMPENSATION_REVIEW",
        }:
            continue

        if item.get("route") not in allowed_routes:
            continue

        identity = role_identity(item)
        url = str(item.get("url") or "")

        try:
            parsed = urlsplit(url)
        except ValueError:
            continue

        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            continue

        if url in urls or identity in identities:
            duplicate_candidates += 1
            continue

        urls.add(url)
        identities.add(identity)
        candidates.append(item)

    return {
        "inventory_count": len(assessed),
        "qualification_counts": dict(Counter(
            item["qualification"] for item in assessed
        )),
        "compensation_counts": dict(Counter(
            item["compensation_status"] for item in assessed
        )),
        "remote_counts": dict(Counter(
            item["remote_status"] for item in assessed
        )),
        "duplicate_candidates_excluded": duplicate_candidates,
        "unique_preparation_candidates": len(candidates),
        "foreign_currency_candidates": sum(
            item["compensation_status"]
            == "FOREIGN_CURRENCY_MENTIONED"
            for item in candidates
        ),
        "daily_preparation_queue": candidates[:target],
        "inventory": assessed,
        "applications_submitted": 0,
        "submission_authorized": False,
    }
