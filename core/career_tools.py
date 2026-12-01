"""Local-only preparation helpers. These functions never send communications."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re

OFFER_FIELDS = {"amount", "currency", "period", "hours_per_week", "weeks", "work_arrangement", "benefits", "accept_by", "notes"}
DOCUMENTS = {"cover_letter", "introduction", "follow_up", "availability", "thank_you", "status", "role", "compensation", "withdrawal"}


def _number(value, maximum):
    if type(value) not in (str, int, float) or len(str(value)) > 40:
        raise ValueError("Enter a supported number")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Enter a supported number") from None
    if not number.is_finite() or not 0 < number <= maximum or number.as_tuple().exponent < -8:
        raise ValueError("Enter a positive value within range")
    return number


def normalize_offer(data):
    if not isinstance(data, dict) or set(data) - OFFER_FIELDS:
        raise ValueError("Provide supported offer fields")
    if not isinstance(data.get("currency"), str) or not re.fullmatch("[A-Z]{3}", data["currency"]):
        raise ValueError("Enter a three-letter currency code")
    if data.get("period") not in ("hourly", "annual", "contract"):
        raise ValueError("Choose hourly, annual or contract")
    result = {"currency": data["currency"], "period": data["period"]}
    amount = _number(data.get("amount"), Decimal("1000000000000"))
    result["amount"] = format(amount, "f")
    hours = _number(data["hours_per_week"], Decimal("168")) if data.get("hours_per_week") not in (None, "") else None
    weeks = _number(data["weeks"], Decimal("260")) if data.get("weeks") not in (None, "") else None
    result.update(hours_per_week=format(hours, "f") if hours else None, weeks=format(weeks, "f") if weeks else None)
    for key in ("work_arrangement", "benefits", "notes", "accept_by"):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > 2000:
            raise ValueError("Offer notes must be text under 2,000 characters")
        result[key] = value.strip()
    if result["accept_by"]:
        from datetime import date

        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", result["accept_by"]):
            raise ValueError("Use a calendar date for the acceptance deadline")
        date.fromisoformat(result["accept_by"])
    result["estimated_gross_contract"] = (
        format(amount * hours * weeks, "f") if data["period"] == "hourly" and hours and weeks else None
    )
    return result


def communication_draft(kind, application, *, short=False, formal=False, verified_line=None):
    if not isinstance(kind, str) or kind not in DOCUMENTS:
        raise ValueError("Choose a supported draft type")
    confirmed_application = {"applied", "submitted", "interview", "interviewing", "interviewed", "offer", "accepted", "rejected", "employer_response", "assessment_requested"}
    if kind in {"follow_up", "status", "withdrawal"} and application.status not in confirmed_application:
        raise ValueError("This draft needs a recorded application outcome")
    title = " ".join(application.job_title.split())[:160]
    company = " ".join(application.company.split())[:160]
    role = f"the {title} role at {company}"
    content = {
        "cover_letter": f"I would like to be considered for {role}.",
        "introduction": f"I am reaching out to learn more about {role}.",
        "follow_up": f"I am following up on my application for {role}. Please let me know if any additional information would help.",
        "availability": f"Thank you for the invitation to discuss {role}. I am available at [confirm dates, times and timezone].",
        "thank_you": f"Thank you for taking the time to discuss {role}. I appreciated learning about [specific topic you discussed].",
        "status": f"Could you share an update on the status of my application for {role}?",
        "role": f"Could you clarify [specific role question] for {role}?",
        "compensation": f"Could you confirm the compensation range, currency and pay period for {role}?",
        "withdrawal": f"Thank you for considering me for {role}. I would like to withdraw my application.",
    }[kind]
    if kind == "cover_letter" and verified_line:
        content += "\n\nRelevant experience from my reviewed evidence: " + verified_line
    if not short:
        content += "\n\nThank you for your time."
    greeting = "Dear hiring team," if formal else "Hello,"
    signoff = "Sincerely," if formal else "Best,"
    return {"subject": f"{title} at {company}", "body": f"{greeting}\n\n{content}\n\n{signoff}\n[Your name]",
            "state": "draft", "sent": False}


def interview_plan(description, bullets):
    from core.requirement_relevance import assess_requirements

    evidence = assess_requirements(description, bullets)
    by_id = {item["id"]: item for item in bullets}
    questions = []
    for requirement in evidence["requirements"][:8]:
        anchors = requirement["technical_anchors"]
        topic = ", ".join(anchors[:3])
        supported = by_id.get(requirement["bullet_id"])
        questions.append({
            "kind": "Predicted practice question",
            "question": f"How would you approach a task involving {topic}?" if topic else "How would you approach this responsibility?",
            "requirement": requirement["requirement"],
            "verified_example": supported["text"] if supported else None,
            "structure": "Explain the context, your own actions and the measurable result. Clearly separate experience from a proposed approach.",
        })
    return {"questions": questions, "coverage": {"matched": evidence["evidenced"], "total": evidence["count"]},
            "note": "Practice predictions based on the vacancy. No employer interview process was verified.",
            "behavioral_prompt": "Describe a verified example of a setback, the action you owned and what you learned."}
