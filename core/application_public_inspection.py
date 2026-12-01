import re
from collections import Counter
from types import SimpleNamespace
from urllib.parse import urlsplit

SUPPORTED_HOSTS = {
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
}

ALLOWED_ACTIONS = {
    "INSPECT_PUBLIC_FORM",
    "LOCATE_PUBLIC_EMPLOYER_FORM",
}


def supported_public_schema(url):
    try:
        parsed = urlsplit(str(url or ""))

        if (
            parsed.scheme != "https"
            or parsed.hostname not in SUPPORTED_HOSTS
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            return False

        parts = parsed.path.strip("/").split("/")

        return (
            len(parts) == 3
            and parts[1] == "jobs"
            and bool(re.fullmatch(r"[\w-]+", parts[0]))
            and parts[2].isdigit()
        )

    except ValueError:
        return False


def inspect_candidate(item, collector):
    result = {
        "request_id": item.get("request_id"),
        "title": item.get("title"),
        "company": item.get("company"),
        "url": item.get("url"),
        "next_action": item.get("next_action"),
        "status": "MANUAL_REVIEW",
        "question_count": 0,
        "applicant_authored": None,
        "employer_policy_verified": False,
        "form_verified": False,
        "submission_authorized": False,
        "candidate_data_transmitted": False,
        "applications_submitted": 0,
    }

    if item.get("submission_authorized") is not False:
        result["status"] = "UNSAFE_INPUT_BLOCKED"
        return result

    if item.get("next_action") not in ALLOWED_ACTIONS:
        result["status"] = "NON_INSPECTION_ACTION"
        return result

    if not supported_public_schema(item.get("url")):
        result["status"] = "MANUAL_BROWSER_INSPECTION_REQUIRED"
        return result

    job = SimpleNamespace(
        apply_url=item["url"],
        description=str(item.get("description") or ""),
    )

    try:
        observed = collector(job)

    except Exception as exc:
        response = getattr(exc, "response", None)
        code = getattr(response, "status_code", None)

        result["http_status"] = code
        result["error_type"] = type(exc).__name__

        if code in {404, 410}:
            result["status"] = "PUBLIC_SCHEMA_UNAVAILABLE"

        elif code in {401, 403, 429}:
            result["status"] = "ACCESS_RESTRICTED_STOP"

        else:
            result["status"] = "PUBLIC_INSPECTION_FAILED"

        return result

    if not isinstance(observed, dict):
        result["status"] = "NO_PUBLIC_SCHEMA"
        return result

    if observed.get("submission_performed") is not False:
        result["status"] = "UNSAFE_COLLECTOR_RESULT"
        return result

    if observed.get("url") != item["url"]:
        result["status"] = "EMPLOYER_IDENTITY_MISMATCH"
        return result

    fields = observed.get("fields")

    if not isinstance(fields, list):
        result["status"] = "INVALID_PUBLIC_SCHEMA"
        return result

    if not all(isinstance(field, dict) for field in fields):
        result["status"] = "INVALID_PUBLIC_SCHEMA"
        return result

    result.update(
        question_count=len(fields),
        applicant_authored=bool(
            observed.get("applicant_authored")
        ),
        http_status=observed.get("status"),
        fields=fields,
        inspection_method=observed.get("method"),
    )

    if result["applicant_authored"]:
        result["status"] = "APPLICANT_AUTHORED_MANUAL_ONLY"
    elif fields:
        result["status"] = "PUBLIC_SCHEMA_COLLECTED"
    else:
        result["status"] = "PUBLIC_SCHEMA_EMPTY"

    return result


def inspect_plan(items, collector, limit=20, delay=None):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Invalid inspection limit")

    results = []
    attempted = 0
    blocked_hosts = set()

    for item in items:
        url = item.get("url")
        host = ""

        try:
            host = urlsplit(str(url or "")).hostname or ""
        except ValueError:
            pass

        requires_request = (
            item.get("next_action") in ALLOWED_ACTIONS
            and item.get("submission_authorized") is False
            and supported_public_schema(url)
        )

        if requires_request and (
            attempted >= limit or host in blocked_hosts
        ):
            results.append({
                "request_id": item.get("request_id"),
                "status": "INSPECTION_DEFERRED",
                "submission_authorized": False,
                "applications_submitted": 0,
            })
            continue

        if requires_request:
            if attempted and delay is not None:
                delay()

            attempted += 1

        result = inspect_candidate(item, collector)
        results.append(result)

        if result["status"] == "ACCESS_RESTRICTED_STOP":
            blocked_hosts.update(SUPPORTED_HOSTS)

    return {
        "inventory_count": len(items),
        "public_requests_attempted": attempted,
        "status_counts": dict(Counter(
            item["status"] for item in results
        )),
        "results": results,
        "submission_authorized": False,
        "applications_submitted": 0,
    }
