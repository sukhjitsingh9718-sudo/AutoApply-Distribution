import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from core.application_eligibility import prioritize_inventory
from core.application_final_qualification import build_qualified_queue
from core.application_readiness_router import normalize_url, plan_requests
from core.job_policy import canonical_job_url


def build_preparation_plan(profile_root, target=50):
    root = Path(profile_root).resolve()
    database = root / "autoapply.db"

    if not database.is_file():
        raise FileNotFoundError("Profile database missing")

    records = []
    metadata = {}
    history = set()
    invalid_metadata = 0

    with closing(sqlite3.connect(
        database.as_uri() + "?mode=ro", uri=True
    )) as conn:

        for url, status in conn.execute(
            "SELECT apply_url, status FROM applications"
        ):
            if str(status).lower() in {
                "applied", "submitted", "uncertain",
                "rejected", "interview", "offer",
            }:
                normalized = normalize_url(url)
                if normalized:
                    history.add(canonical_job_url(normalized))

        for request_id, raw, state, cv_id, note in conn.execute(
            "SELECT id, job_json, state, cv_id, note FROM cv_requests"
        ):
            try:
                job = json.loads(raw)
            except (ValueError, TypeError):
                invalid_metadata += 1
                continue

            if not isinstance(job, dict):
                invalid_metadata += 1
                continue

            url = (
                job.get("original_employer_url")
                or job.get("apply_url")
                or job.get("url")
                or ""
            )

            normalized = normalize_url(url)

            record = {
                "request_id": request_id,
                "title": job.get("title") or job.get("job_title"),
                "company": job.get("company"),
                "url": url,
                "state": state,
                "cv_id": cv_id,
                "note": note,
            }

            if normalized and canonical_job_url(normalized) in history:
                record["note"] = "Already submitted or uncertain prior application"

            records.append(record)
            metadata[str(request_id)] = job

    routing = plan_requests(records, target=target)

    enriched = []

    for item in routing["inventory"]:
        job = metadata.get(str(item.get("request_id")), {})

        enriched.append({
            **item,
            "location": (
                job.get("location")
                or job.get("job_location")
                or ""
            ),
            "description": str(
                job.get("description")
                or job.get("job_description")
                or ""
            ),
            "salary": job.get("salary") or "",
            "currency": job.get("currency") or "",
            "compensation": job.get("compensation") or "",
        })

    eligibility = prioritize_inventory(
        enriched, target=target
    )

    qualification = build_qualified_queue(
        eligibility["inventory"],
        target=target
    )

    actions = {
        "CV_AVAILABLE_REVIEW_REQUIRED": "REVIEW_EXISTING_CV",
        "CV_EVIDENCE_REVIEW": "REVIEW_REQUIREMENT_EVIDENCE",
        "CV_GENERATION_DIAGNOSTIC": "DIAGNOSE_CV_FAILURE",
        "VERIFY_BROWSER_FORM": "INSPECT_PUBLIC_FORM",
        "RESOLVE_EMPLOYER_FORM": "LOCATE_PUBLIC_EMPLOYER_FORM",
    }

    queue = []

    for item in qualification["daily_preparation_queue"]:
        queue.append({
            "request_id": item.get("request_id"),
            "title": item.get("title"),
            "company": item.get("company"),
            "url": item.get("url"),
            "location": item.get("location"),
            "route": item["route"],
            "next_action": actions[item["route"]],
            "compensation_status": item["compensation_status"],
            "experience_status": item["experience_status"],
            "remote_status": item["remote_status"],
            "qualification_score": item["qualification_score"],
            "cv_id": item.get("cv_id"),
            "requires_live_job_verification": True,
            "requires_employer_policy_review": True,
            "requires_individual_approval": True,
            "submission_authorized": False,
            "automatic_answer_approval": False,
        })

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "inventory_records": len(records),
        "invalid_metadata": invalid_metadata,
        "unique_valid_urls": routing["unique_valid_urls"],
        "route_counts": routing["route_counts"],
        "eligibility_counts": eligibility["eligibility_counts"],
        "qualification_counts": qualification["qualification_counts"],
        "preparation_candidates": qualification[
            "unique_preparation_candidates"
        ],
        "foreign_currency_candidates": qualification[
            "foreign_currency_candidates"
        ],
        "target": target,
        "queue_size": len(queue),
        "capacity_shortfall": max(0, target - len(queue)),
        "action_counts": dict(Counter(
            item["next_action"] for item in queue
        )),
        "queue": queue,
        "live_job_verification_performed": False,
        "submission_authorized": False,
        "applications_submitted": 0,
        "scheduler_activated": False,
    }
