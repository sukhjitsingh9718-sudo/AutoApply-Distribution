"""Independent application friction assessment based on observed evidence."""

from datetime import datetime, timezone
from urllib.parse import urlsplit


def assess(job, eligibility, inspection=None, *, lifecycle=None):
    from core.controlled_submission import PLATFORMS

    inspection = inspection or {}
    try:
        url = urlsplit(job.get("apply_url") or "")
        direct = url.scheme == "https" and not (url.username or url.password) and url.port in (None, 443) and bool(url.path.strip("/"))
    except ValueError:
        return {"score": 0, "state": "destination_unverified", "supported_destination": False}
    host = url.hostname or ""
    supported = direct and host in PLATFORMS
    workday = direct and any(host.endswith(suffix) for suffix in (".myworkdayjobs.com", ".myworkdaysite.com"))
    try:
        expiry = datetime.fromisoformat(job.get("valid_through") or "")
        expired = expiry.replace(tzinfo=expiry.tzinfo or timezone.utc) <= datetime.now(timezone.utc)
    except (TypeError, ValueError):
        expired = False
    if lifecycle in {"expired", "duplicate", "previously_reviewed", "closed"} or expired or job.get("is_active") is False or inspection.get("expired") or inspection.get("status") in {404, 410}:
        state, score = "inactive", 0
    elif eligibility == "restricted" or inspection.get("login_required") or inspection.get("status", 0) in {401, 403, 429}:
        state, score = "employer_restriction", 0
    elif inspection.get("applicant_authored"):
        state, score = "applicant_authored", 10
    elif inspection.get("challenge_active"):
        state, score = "captcha_challenge", 15
    elif inspection.get("captcha"):
        state, score = "captcha_manual", 60 if eligibility in {"india", "worldwide"} else 20
    elif eligibility not in {"india", "worldwide"}:
        state, score = "eligibility_unverified", 20
    elif not (supported or workday):
        state, score = "destination_unverified", 25
    elif workday or inspection.get("has_next") or inspection.get("unresolved_controls") or inspection.get("required_unresolved_controls") or inspection.get("optional_unresolved_controls"):
        state, score = "manual_controls", 40
    elif inspection.get("complete"):
        state, score = "public_form_verified", 100
    elif inspection:
        state, score = "form_unverified", 30
    else:
        state, score = "direct_posting", 75
    return {"score": score, "state": state, "supported_destination": supported}
