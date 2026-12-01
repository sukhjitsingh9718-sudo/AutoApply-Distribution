"""Local operational review packets. Approval never submits or fills external forms."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from core.filesystem import atomic_replace, native_path

class QueueLock:
    """Serialize packet edits across the dashboard and the scheduled worker."""

    def __init__(self):
        self.thread = threading.Lock()

    def __enter__(self):
        from config.settings import get_data_dir
        from core.system_resources import profile_worker_lock

        self.thread.acquire()
        try:
            self.file = profile_worker_lock(get_data_dir(), filename=".review-queue.lock", wait=True)
            if not self.file.__enter__():
                self.file.__exit__(None, None, None)
                raise RuntimeError("Review queue is busy")
        except BaseException:
            self.thread.release()
            raise
        return self

    def __exit__(self, *error):
        try:
            self.file.__exit__(*error)
        finally:
            self.thread.release()


LOCK = QueueLock()


def experience_review(description, available):
    """Keep verbatim year requirements, including forms missed by discovery parsing."""
    evidence = []
    for line in re.split(r"[\n\r]+", description):
        if len(line) > 1800:
            continue
        patterns = [r"\b(\d{1,2})(?:\s*[-–—]\s*\d{1,2})?\s*\+?\s*(?:years?|yrs?)\b", r"\bexperience\s*[:=]?\s*(\d{1,2})\s*\+?"]
        match = next((m for p in patterns if (m := re.search(p, line, re.I))), None)
        if not match or not re.search(r"experience|hands.on|engineering role|test automation", line, re.I):
            continue
        if re.search(r"company|founded|awards|certification.*row|best places", line, re.I):
            continue
        preference = bool(re.search(r"preferred|nice.to.have|is a plus|advantage", line, re.I))
        minimum = int(match.group(1))
        evidence.append({"source": line.strip(), "minimum_years": minimum, "preference": preference, "gap": not preference and (available is None or available < minimum)})
    return {"evidence": evidence, "hard_gap": any(e["gap"] for e in evidence), "manual_review": not evidence or any(not e["preference"] for e in evidence), "note": "Total career years do not demonstrate years in each required technology or role."}


def read_queue(root):
    path = Path(root) / "profile/operations/queue.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"jobs": [], "schedule_draft": {"enabled": False, "generate_shortlist": False, "daily_time": "09:00", "max_cvs_per_run": 3}}


def save_queue(root, value):
    path = Path(root) / "profile/operations/queue.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    atomic_replace(temp, path)


def attachment_valid(root, job):
    key = job.get("cv_id", "")
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        return False
    directory = Path(native_path(Path(root) / "profile/resumes/personalized" / key))
    expected = job.get("attachment_sha256")
    try:
        return bool(expected) and hashlib.sha256((directory / "resume.pdf").read_bytes()).hexdigest() == expected
    except OSError:
        return False


def blockers(root, job):
    from core.opportunity_intelligence import listing_warnings

    reasons = list(job.get("blocking_reasons", []))
    if listing_warnings(job.get("job", {})):
        reasons.append("Review the employer listing safety warnings before approval")
    if job.get("cv_approved"):
        reasons = [reason for reason in reasons if reason not in {"Manual CV approval required", "Requirement evidence and selected achievements require manual approval"}]
    policy = " ".join(str(field.get("label", "")) for field in job.get("fields", [])).lower()
    if "use only my own words" in policy and re.search(r"(?:use of ai|generated content).{0,100}\bwill disqualify\b", policy):
        reasons.append("Employer prohibits generated application content; applicant-authored manual application required")
    url = urlsplit(job.get("job", {}).get("apply_url", ""))
    if url.scheme != "https" or url.hostname not in {"job-boards.greenhouse.io", "boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com", "himalayas.app", "remotive.com"} or url.username or url.password:
        reasons.append("Application URL requires public origin verification")
    database = Path(root) / "autoapply.db"
    if database.is_file():
        from core.job_policy import canonical_job_url

        identity = canonical_job_url(job.get("job", {}).get("apply_url", ""))
        try:
            with sqlite3.connect(str(database), timeout=3) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "applications" in tables and any(canonical_job_url(r[0]) == identity for r in conn.execute("SELECT apply_url FROM applications WHERE status IN ('applied','interview','interviewed','interviewing','offer','accepted','rejected','withdrawn','uncertain')")):
                    reasons.append("Prior application history exists; reconcile before another application")
                if "application_checkpoints" in tables and conn.execute("SELECT 1 FROM application_checkpoints WHERE job_key=? AND submission_started=1", (identity,)).fetchone():
                    reasons.append("Prior submission attempt exists; reconcile its outcome")
        except sqlite3.Error:
            reasons.append("Application history could not be verified")
    try:
        checked = datetime.fromisoformat(job["checked_at"])
        if (datetime.now(ZoneInfo("Asia/Kolkata")) - checked).total_seconds() > 86400:
            reasons.append("Live verification is older than 24 hours; recheck the vacancy")
    except (ValueError, TypeError, KeyError):
        reasons.append("Live verification timestamp is unavailable")
    if job.get("live_status") not in {"active_public_feed", "active_manual_review"}:
        reasons.append("Vacancy is not currently confirmed active")
    if job.get("eligibility", {}).get("status") not in {"india", "worldwide"}:
        reasons.append("Geographical eligibility needs verification")
    if not job.get("form_verified"):
        reasons.append("Required application fields and final employer URL need manual verification")
    if not attachment_valid(root, job):
        reasons.append("Corresponding PDF attachment missing or changed; regenerate and review")
    fields = job.get("fields", [])
    groups: dict[str, list] = {}
    for index, field in enumerate(fields):
        groups.setdefault(field.get("group") or field.get("label") or field.get("name") or str(index), []).append(field)
    for alternatives in groups.values():
        if not any(f.get("required") for f in alternatives):
            continue
        answered = any((f.get("type") == "input_file" and (f.get("name") == "resume" or f.get("source") == "registered_attachment") and attachment_valid(root, job)) or (f.get("type") != "input_file" and str(f.get("answer", "")).strip()) for f in alternatives)
        if not answered:
            reasons.append("Required screening answers remain unanswered" if any(f.get("type") != "input_file" for f in alternatives) else "An additional required attachment needs manual preparation")
    if not job.get("cv_approved"):
        reasons.append("CV approval is pending")
    if any(f.get("answer_review_required") for f in fields):
        reasons.append("Generated screening answers require your review")
    observed = job.get("automatic_inspection") or {}
    if observed.get("applicant_authored"):
        reasons.append("Employer requires applicant-authored content; apply manually")
    if observed.get("captcha") or observed.get("challenge_active"):
        reasons.append("Complete the CAPTCHA manually on the employer site")
    if observed.get("login_required"):
        reasons.append("Employer sign-in is required")
    return list(dict.fromkeys(reasons))


def review_action(root, key, action, note=""):
    with LOCK:
        queue = read_queue(root)
        job = next((r for r in queue["jobs"] if r["id"] == key), None)
        if job is None:
            raise ValueError("Unknown operational review item")
        if action == "approve_cv":
            if not attachment_valid(root, job):
                raise ValueError("Attachment missing or changed")
            job.update(cv_approved=True, application_approved=False)
        elif action == "approve_application":
            if blockers(root, job):
                raise ValueError("Resolve application blockers before approval")
            job["application_approved"] = True
        elif action == "revoke":
            job.update(cv_approved=False, application_approved=False)
        elif action == "note":
            job["review_note"] = str(note)[:4000]
        else:
            raise ValueError("Unknown review action")
        job["reviewed_at"] = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
        history = job.setdefault("review_history", [])
        history.append({"at": job["reviewed_at"], "action": action})
        job["review_history"] = history[-100:]
        save_queue(root, queue)
        return {"cv_approved": job["cv_approved"], "application_approved": job["application_approved"], "submission_performed": False}


def save_answers(root, key, answers):
    if not isinstance(answers, dict) or len(answers) > 100:
        raise ValueError("Provide reviewed answers keyed by field name")
    with LOCK:
        queue = read_queue(root)
        job = next((r for r in queue["jobs"] if r["id"] == key), None)
        if job is None:
            raise ValueError("Unknown operational review item")
        fields = {f["name"]: f for f in job["fields"] if f.get("type") != "input_file" and f.get("source") != "verified_profile"}
        for name, answer in answers.items():
            if name not in fields or not isinstance(answer, str) or len(answer) > 4000:
                raise ValueError("Unknown field or invalid answer; profile facts cannot be overwritten here")
            from core.application_preparation import answer_within_limits

            if answer and not answer_within_limits(fields[name], answer):
                raise ValueError('Answer exceeds employer field limits or allowed options')
            options = fields[name].get("options", [])
            if fields[name].get("type") == "multi_select" and answer:
                try:
                    values = json.loads(answer)
                    valid = isinstance(values, list) and bool(values) and all(isinstance(v, str) and v in {str(o.get("value")) for o in options} for v in values) and len(values) == len(set(values))
                except (ValueError, TypeError):
                    valid = False
                if not valid:
                    raise ValueError("Choose actual employer-provided values")
                continue
            if options and answer and answer not in {str(o.get("value")) for o in options}:
                raise ValueError("Choose one of the employer-provided values")
        for name, answer in answers.items():
            fields[name].update(answer=answer.strip(), source="user_review", answer_review_required=False)
        job["application_approved"] = False
        history = job.setdefault("review_history", [])
        history.append({"at": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(), "action": "answers_saved"})
        job["review_history"] = history[-100:]
        save_queue(root, queue)
    return {"saved": True, "submission_performed": False}


def preparation_diagnostics(root, job):
    """Separate local draft readiness from employer transmission/submission gates."""
    observed = job.get('automatic_inspection', {})
    restrictions, technical, missing, review = [], [], [], []
    for reason in blockers(root, job):
        if any(word in reason.lower() for word in ('applicant-authored', 'prohibits', 'limits this position', 'bangalore', 'eligibility conflicts', 'geographical', 'minimum experience', 'required experience', 'not currently confirmed active', 'prior application', 'prior submission')):
            restrictions.append(reason)
        elif reason in {'Required screening answers remain unanswered', 'An additional required attachment needs manual preparation'}:
            continue
        elif any(word in reason.lower() for word in ('approval', 'requirement evidence', 'generated screening')):
            review.append(reason)
        else:
            technical.append(reason)
    for field in job.get('fields', []):
        if not field.get('required') or str(field.get('answer', '')).strip():
            continue
        if field.get('source') == 'registered_attachment' and attachment_valid(root, job):
            continue
        missing.append({'name': field['name'], 'label': field.get('label', field['name']), 'type': field.get('type'), 'options': field.get('options', []), 'source': field.get('source'), 'applicant_authored': bool(observed.get('applicant_authored'))})
    if observed.get('reason') and not observed.get('complete'):
        (restrictions if observed.get('applicant_authored') or observed.get('challenge_active') else technical).append(observed['reason'])
    return {'employer_or_eligibility': list(dict.fromkeys(restrictions)), 'technical_or_unverified': list(dict.fromkeys(technical)), 'missing_information': missing, 'user_review': list(dict.fromkeys(review)), 'submission_requirements': observed.get('submission_requirements', []), 'ready_for_final_review': not restrictions and not technical and not missing}


def completion_state(job):
    observed = job.get("automatic_inspection") or {}
    if any(observed.get(key) for key in ("applicant_authored", "captcha", "challenge_active", "login_required")) or job.get("eligibility", {}).get("status") == "restricted":
        return "employer_restriction"
    if not job.get("cv_approved"):
        return "awaiting_cv"
    if job["preparation_diagnostics"]["missing_information"] or any(f.get("answer_review_required") for f in job.get("fields", [])):
        return "awaiting_answers"
    if job["blockers"]:
        return "manual_form_review"
    return "awaiting_submission_consent" if job.get("application_approved") else "ready_for_authorization"


def factual_group(root, job, field):
    """Only a narrow, exact factual question may be shared, after live policy review."""
    from core.application_preparation import field_identity
    from core.professional_employer_policy import EmployerPolicyRegistry, POLICY_ALLOWED

    normalized = field_identity(field)[0].rstrip("?")
    if normalized not in {"notice period", "notice period (days)", "years of professional experience"}:
        return None
    if field.get("type") != "input_text" or field.get("input_type") not in {"text", "number"} or field.get("label_verified") is not True:
        return None
    if normalized != "notice period" and field["input_type"] != "number":
        return None
    if field.get("reuse_prohibited") or field.get("applicant_authored") or field.get("options"):
        return None
    if sum(other.get("name") == field["name"] for other in job.get("fields", [])) != 1:
        return None
    observed = job.get("automatic_inspection") or {}
    if not job.get("form_verified") or any(observed.get(flag) for flag in ("captcha", "challenge_active", "login_required", "has_next")):
        return None
    if EmployerPolicyRegistry(root).resolve(observed.get("url"), observed) != POLICY_ALLOWED:
        return None
    return json.dumps([field_identity(field), *[field.get(key) for key in (
        "input_type", "min_length", "max_length", "word_limit", "description", "min_value", "max_value", "step",
    )]], sort_keys=True)


def save_shared_answer(root, group_id, answer, confirmed):
    from core.application_preparation import answer_within_limits

    if confirmed is not True or not isinstance(group_id, str) or not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
        raise ValueError("Confirm a factual answer for the listed packets")
    answer = answer.strip()
    with LOCK:
        view = summary(root)
        group = next((g for g in view["candidate_checklist"] if g["group_id"] == group_id and g["shareable"]), None)
        if group is None:
            raise ValueError("Question or employer policy changed. Refresh and review again.")
        original = read_queue(root)
        jobs = {job["id"]: job for job in original["jobs"]}
        targets = [(jobs[ref["id"]], next(field for field in jobs[ref["id"]]["fields"] if field["name"] == ref["field_name"])) for ref in group["applications"]]
        if any(not answer_within_limits(field, answer) for _, field in targets):
            raise ValueError("Answer does not fit every reviewed control")
        for job, field in targets:
            field.update(answer=answer, source="user_review", answer_review_required=False)
            job["application_approved"] = False
            history = job.setdefault("review_history", [])
            history.append({"at": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(), "action": "confirmed_shared_factual_answer"})
            job["review_history"] = history[-100:]
        save_queue(root, original)
    return {"saved": len(targets), "submission_performed": False}


def summary(root):
    from core.application_feasibility import assess

    queue = read_queue(root)
    held_by_url = current_discovery_holds(root)
    from core.job_policy import canonical_job_url

    seen = set()
    for job in queue["jobs"]:
        job["blockers"] = blockers(root, job)
        job['preparation_diagnostics'] = preparation_diagnostics(root, job)
        if not attachment_valid(root, job):
            job["cv_approved"] = job["application_approved"] = False
    # Prefer the already-reviewed packet when legacy records share one URL.
    for job in sorted(queue["jobs"], key=lambda item: (not item.get("application_approved"), not item.get("cv_approved"))):
        listing = job.get("job", {})
        url = listing.get("apply_url")
        identity = canonical_job_url(url) if url else None
        reason = held_by_url.get(identity)
        try:
            expiry = datetime.fromisoformat(listing.get("valid_through") or "")
            expired = expiry.replace(tzinfo=expiry.tzinfo or timezone.utc) <= datetime.now(timezone.utc)
        except (TypeError, ValueError):
            expired = False
        if job.get("live_status") in {"closed", "expired"} or expired or listing.get("is_active") is False:
            reason = "The vacancy is expired or was observed closed"
        elif job.get("eligibility", {}).get("status") == "restricted":
            reason = "The employer location excludes this profile"
        elif any(text.startswith("Prior application history exists") or text.startswith("Prior submission attempt exists") for text in job["blockers"]):
            reason = "An earlier application or submission attempt needs reconciliation"
        elif identity and identity in seen:
            reason = "A review packet already exists for this vacancy"
        if reason:
            job["actionable_hold_reason"] = reason
        elif identity:
            seen.add(identity)
    jobs = queue["jobs"]
    queue["counts"] = {"opportunities": len(jobs), "strong_matches": sum(r.get("operational_category") == "strong_match" for r in jobs), "potential_matches": sum(r.get("operational_category") == "potential_match" for r in jobs), "cvs_awaiting_review": sum(not r.get("cv_approved") for r in jobs), "applications_ready_for_approval": sum(not r["blockers"] and not r.get("application_approved") for r in jobs)}
    queue["counts"]["held_opportunities"] = sum(bool(job.get("actionable_hold_reason")) for job in jobs)
    queue["submission_performed"] = False
    queue['candidate_checklist'] = []
    grouped = {}
    for job in jobs:
        if job.get("actionable_hold_reason"):
            continue
        job["completion_state"] = completion_state(job)
        job["application_feasibility"] = assess(
            job.get("job", {}), job.get("eligibility", {}).get("status"), job.get("automatic_inspection"),
        )
        missing = {item["name"]: item for item in job["preparation_diagnostics"]["missing_information"]}
        for original_field in job.get("fields", []):
            field = missing.get(original_field["name"])
            if field is None:
                continue
            shared = factual_group(root, job, original_field)
            identity = shared or json.dumps([job["id"], original_field["name"]])
            if identity not in grouped:
                grouped[identity] = {**field, "shareable": bool(shared), 'applications': []}
            grouped[identity]['applications'].append({'id': job['id'], 'field_name': field['name'], 'company': job['job']['company'], 'title': job['job']['title']})
    for identity, group in grouped.items():
        roster = sorted((row["id"], row["field_name"]) for row in group["applications"])
        group["group_id"] = hashlib.sha256(json.dumps([identity, roster]).encode()).hexdigest()
    queue['candidate_checklist'] = sorted(
        grouped.values(), key=lambda group: (not group["shareable"], -len(group["applications"]))
    )
    return queue


def current_discovery_holds(root):
    """Use recent explicit rejection evidence. An absent listing remains reviewable."""
    from core.job_policy import canonical_job_url

    path = Path(root) / "profile/discovery/latest.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        timestamp = datetime.fromisoformat(report["checked_at"])
        age = (datetime.now(ZoneInfo("Asia/Kolkata")) - timestamp).total_seconds()
        if not 0 <= age <= 86400:
            return {}
        held = {}
        for row in report["decisions"]:
            if row.get("duplicate_of"):
                held[canonical_job_url(row["job"]["apply_url"])] = "The same employer published a nearly identical vacancy"
            elif row.get("category") == "rejected" and row.get("hard_reasons"):
                held[canonical_job_url(row["job"]["apply_url"])] = row["hard_reasons"][0]
        return held
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return {}
