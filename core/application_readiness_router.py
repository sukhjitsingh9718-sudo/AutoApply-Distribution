import json
from collections import Counter, defaultdict
from urllib.parse import urlsplit, urlunsplit


def normalize_url(value):
    if not isinstance(value, str):
        return ""

    try:
        parsed = urlsplit(value.strip())

        if (
            parsed.scheme.lower() != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return ""

        return urlunsplit((
            "https",
            parsed.netloc.lower(),
            parsed.path.rstrip("/") or "/",
            parsed.query,
            ""
        ))
    except ValueError:
        return ""


def parse_note(value):
    raw = str(value or "")

    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return (
                str(obj.get("reason", "")),
                obj.get("questions", 0)
            )
    except (ValueError, TypeError):
        pass

    return raw, 0


def classify_request(record):
    state = record.get("state", "")
    reason, questions = parse_note(record.get("note"))
    text = reason.lower()

    result = {
        "route": "MANUAL_REVIEW",
        "priority": 90,
        "reason": reason,
        "questions": questions,
        "submission_authorized": False,
        "automatic_answer_approval": False,
    }

    def assign(route, priority):
        result["route"] = route
        result["priority"] = priority
        return result

    if not normalize_url(record.get("url")):
        return assign("INVALID_APPLICATION_URL", 100)

    if any(x in text for x in (
        "captcha",
        "anti-bot",
        "automation prohibited",
        "ai prohibited",
        "applicant authored",
        "must be your own",
        "access denied",
        "login required",
    )):
        return assign("PROTECTED_MANUAL_APPLICATION", 100)

    if any(x in text for x in (
        "expired",
        "job closed",
        "no longer accepting",
        "position filled",
        "job not found",
    )):
        return assign("CLOSED_OR_EXPIRED", 100)

    if any(x in text for x in (
        "already applied",
        "already submitted",
        "duplicate application",
    )):
        return assign("DUPLICATE_APPLICATION", 100)

    if (
        "final application step not exposed" in text
        or "custom or unlabelled controls" in text
    ):
        return assign("MANUAL_FORM_HANDLING", 70)

    if "application form not exposed" in text:
        return assign("RESOLVE_EMPLOYER_FORM", 40)

    if "public question schema collected" in text:
        return assign("VERIFY_BROWSER_FORM", 30)

    if (
        "requirement evidence" in text
        or "manual approval" in text
        or "selected achievements" in text
    ):
        return assign("CV_EVIDENCE_REVIEW", 20)

    if (
        "generation could not complete" in text
        or "valueerror" in text
    ):
        return assign("CV_GENERATION_DIAGNOSTIC", 25)

    if state == "complete" and record.get("cv_id"):
        return assign("CV_AVAILABLE_REVIEW_REQUIRED", 10)

    return result


def plan_requests(records, target=50):
    if not isinstance(target, int) or not 1 <= target <= 200:
        raise ValueError("Invalid preparation target")

    groups = defaultdict(list)
    invalid = []

    for record in records:
        url = normalize_url(record.get("url"))

        if not url:
            invalid.append({
                **record,
                **classify_request(record)
            })
            continue

        groups[url].append(record)

    planned = []

    blocking = {
        "PROTECTED_MANUAL_APPLICATION",
        "CLOSED_OR_EXPIRED",
        "DUPLICATE_APPLICATION",
    }

    for url, entries in groups.items():
        classified = [
            {**entry, **classify_request(entry)}
            for entry in entries
        ]

        protected = [
            entry for entry in classified
            if entry["route"] in blocking
        ]

        candidates = protected or classified

        selected = min(
            candidates,
            key=lambda item: (
                item["priority"],
                str(item.get("request_id", ""))
            )
        )

        planned.append({
            **selected,
            "url": url,
            "request_count": len(entries)
        })

    planned.extend(invalid)

    planned.sort(key=lambda item: (
        item["priority"],
        str(item.get("request_id", ""))
    ))

    actionable_routes = {
        "CV_AVAILABLE_REVIEW_REQUIRED",
        "CV_EVIDENCE_REVIEW",
        "CV_GENERATION_DIAGNOSTIC",
        "VERIFY_BROWSER_FORM",
        "RESOLVE_EMPLOYER_FORM",
    }

    actionable = [
        item for item in planned
        if item["route"] in actionable_routes
    ]

    return {
        "inventory_records": len(records),
        "unique_valid_urls": len(groups),
        "invalid_urls": len(invalid),
        "duplicate_request_records": sum(
            len(items) - 1 for items in groups.values()
        ),
        "route_counts": dict(Counter(
            item["route"] for item in planned
        )),
        "actionable_candidates": len(actionable),
        "daily_preparation_target": target,
        "daily_review_queue": actionable[:target],
        "inventory": planned,
        "applications_submitted": 0,
        "submission_authorized": False,
    }
