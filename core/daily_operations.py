"""Durable listing observations and review packets; never external form writes."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone

from config.settings import get_data_dir
from core.job_policy import canonical_job_url

SCHEMA = """CREATE TABLE IF NOT EXISTS listing_observations (
 url TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, first_seen REAL NOT NULL,
 last_seen REAL NOT NULL, status TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS listing_first_seen (url TEXT PRIMARY KEY, status TEXT NOT NULL);
 INSERT OR IGNORE INTO listing_first_seen SELECT url,status FROM listing_observations;
 CREATE TABLE IF NOT EXISTS daily_cv_requests (request_id TEXT PRIMARY KEY);
 CREATE TABLE IF NOT EXISTS daily_handoffs (day TEXT PRIMARY KEY);"""


def stopped():
    directory = get_data_dir() / "profile/operations"
    return (directory / "STOP").exists() or (directory / "PAUSE").exists()


def set_paused(value):
    path = get_data_dir() / "profile/operations/PAUSE"
    if value:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Paused; schedules preserved. Resume explicitly.\n", encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def set_stopped(value):
    path = get_data_dir() / "profile/operations/STOP"
    if value:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Emergency stop. Explicit resume required.\n", encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def observe(db, report):
    """Absence from a bounded feed is never evidence that a listing expired."""
    from core.operations import read_queue

    reviewed = {canonical_job_url(r["job"]["apply_url"]) for r in read_queue(get_data_dir())["jobs"]}
    counts: dict[str, int] = {}
    seen = set()
    now = time.time()
    with db._connect() as conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "cv_generation" in tables:
            reviewed.update(canonical_job_url(r[0]) for r in conn.execute("SELECT job_url FROM cv_generation"))
        for row in report.get("decisions", []):
            job = row["job"]
            url = canonical_job_url(job["apply_url"])
            fingerprint = hashlib.sha256(json.dumps({k: job.get(k) for k in ("title", "company", "description", "location", "valid_through")}, sort_keys=True).encode()).hexdigest()
            old = conn.execute("SELECT fingerprint FROM listing_observations WHERE url=?", (url,)).fetchone()
            expired = job.get("is_active") is False
            try:
                expiry = datetime.fromisoformat((job.get("valid_through") or "").replace("Z", "+00:00"))
                expired = expiry.replace(tzinfo=expiry.tzinfo or timezone.utc).timestamp() < now
            except ValueError:
                pass
            state = "duplicate" if url in seen else "expired" if expired else "previously_reviewed" if url in reviewed else "new" if old is None else "updated" if old[0] != fingerprint else "seen"
            conn.execute("INSERT OR IGNORE INTO listing_first_seen VALUES (?,?)", (url, state))
            row["lifecycle"] = state
            counts[state] = counts.get(state, 0) + 1
            seen.add(url)
            conn.execute("INSERT INTO listing_observations VALUES (?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET fingerprint=excluded.fingerprint,last_seen=excluded.last_seen,status=excluded.status", (url, fingerprint, now, now, state))
    report["lifecycle"] = counts
    return report


def publish_packet(job, report, config, *, observed=None):
    """Publish exact attachments and supported identity answers, always unapproved."""
    from core.operations import LOCK, experience_review, read_queue, save_queue

    root = get_data_dir()
    with LOCK:
        queue = read_queue(root)
        identity = canonical_job_url(job.apply_url)
        # Existing human reviews are never overwritten by a background cycle.
        if any(canonical_job_url(r["job"]["apply_url"]) == identity for r in queue["jobs"]):
            return
        composition = report.get("composition") or {}
        requirements = composition.get("requirement_review", {}).get("requirements", [])
        reasons = list(report.get("quality", {}).get("reasons", []))
        reasons.append("Employer form and current eligibility require manual verification")
        experience = experience_review(job.description, config.profile.years_experience)
        if experience["hard_gap"]:
            reasons.append("Explicit minimum experience exceeds supplied profile")
        queue["jobs"].append({
            "id": report["id"], "cv_id": report["id"], "job": vars(job),
            "rank": len(queue["jobs"]) + 1, "operational_category": "manual_review",
            "live_status": "unconfirmed", "checked_at": datetime.now(timezone.utc).isoformat(),
            "eligibility": job.eligibility_evidence or {"status": "unknown"},
            "ranking_reason": f"Discovery shortlist ranked using verified requirement evidence: {composition.get('requirement_review', {}).get('evidenced', 0)} fully evidenced and {composition.get('requirement_review', {}).get('partial', 0)} partially evidenced requirements. Similarity does not establish technology-specific tenure; review unresolved requirements.",
            "blocking_reasons": list(dict.fromkeys(reasons)), "form_verified": False, "fields": [],
            "profile_answers": {"first_name": config.profile.first_name, "last_name": config.profile.last_name, "email": config.profile.email, "phone": config.profile.phone_full},
            "attachment_sha256": report["sha256"]["resume.pdf"],
            "unmet_requirements": [r for r in requirements if r["status"] != "evidence_found"],
            "comparison_text": "ORIGINAL\n" + report.get("original", "") + "\nPERSONALIZED\n" + report.get("personalized", "") + "\nSOURCE FACTS\n" + json.dumps(composition.get("provenance", []), indent=2),
            "generation_engine": report.get("engine", {}), "experience_review": experience,
            "cv_approved": False, "application_approved": False, "submission_performed": False,
        })
        save_queue(root, queue)
    import app_state

    if app_state.db is not None:
        from routes.personalization import queue_preparation

        if observed is None:
            queue_preparation(report["id"])
        else:
            queue_preparation(report["id"], observed=observed)
