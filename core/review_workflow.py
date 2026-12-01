"""Discovery-to-CV-review orchestration; this module never submits applications."""

from __future__ import annotations

import json
import math
import shutil
import time
import uuid
from datetime import datetime, timedelta

from bot.search.base import RawJob
from config.settings import get_data_dir
from core.discovery_service import INDIA
from core.filter import score_job
from core.job_policy import canonical_job_url
from core.system_resources import windows_memory_status


def daily_cv_settings(settings, plan=None):
    if settings.daily_use_verified_hybrid:
        settings = settings.model_copy(update={
            "mode": "local_ai", "pipeline": "hybrid",
            "retrieval_mode": "semantic", "template": "reconstructed",
        })
    if plan and plan.distributed:
        settings = settings.model_copy(update={
            "daily_limit": plan.max_cvs_per_day, "model": "llama3.2:1b", "hybrid_local_rank": True,
        })
    return settings


TIMING_SCHEMA = """CREATE TABLE IF NOT EXISTS daily_cv_timings (
    request_id TEXT PRIMARY KEY, settings TEXT NOT NULL, seconds REAL NOT NULL,
    recorded_at REAL NOT NULL
);"""


def adaptive_cv_capacity(conn, config, pending, root):
    """Size one handoff from recent measured CV work, reserving time for overhead."""
    plan = config.discovery_plan
    if plan.cv_batch_budget_seconds is None:
        return plan.max_cvs_per_run
    if shutil.disk_usage(root).free < 512 * 1024 * 1024:
        return 0
    settings = daily_cv_settings(config.personalization)
    samples = sorted(row[0] for row in conn.execute(
        "SELECT seconds FROM daily_cv_timings WHERE settings=? ORDER BY recorded_at DESC LIMIT 20",
        (settings.model_dump_json(),),
    ) if math.isfinite(row[0]) and row[0] > 0)
    if len(samples) < 3:
        capacity = 3
    else:
        p75 = samples[math.ceil(len(samples) * 0.75) - 1]
        capacity = max(1, int(plan.cv_batch_budget_seconds * 0.8 / max(1, p75)))
    memory = windows_memory_status()
    if memory and memory[1] < 1024**3:
        capacity = 1
    # The caller initializes the generation table before taking its write lock.
    used = conn.execute(
        "SELECT COUNT(*) FROM cv_generation WHERE state IN ('complete','failed') "
        "AND date(created_at,'localtime')=date('now','localtime')"
    ).fetchone()[0]
    return max(0, min(plan.max_cvs_per_run, capacity, settings.daily_limit - used) - pending)


def enqueue_shortlist(config, db, report, *, schedule_key=None, observed=None, now=None):
    from core.daily_operations import SCHEMA, stopped
    from core.operations import read_queue
    from core.personalization import SCHEMA as CV_SCHEMA
    from routes.personalization import REQUEST_SCHEMA
    from core.distributed_operations import SCHEMA as DISTRIBUTED_SCHEMA
    from core.distributed_operations import fresh_after, refresh_pending, slot_capacity

    queued: list[str] = []
    plan = config.discovery_plan
    distributed = plan.distributed and schedule_key is not None and observed is not None
    now = now if now is not None else time.time()
    if stopped():
        return {"queued": queued, "review_required": True, "submission_performed": False}
    with db._connect() as conn:
        conn.executescript(REQUEST_SCHEMA)
        conn.executescript(SCHEMA)
        if plan.cv_batch_budget_seconds is not None or distributed:
            conn.executescript(TIMING_SCHEMA)
            conn.executescript(CV_SCHEMA)
        if distributed:
            conn.executescript(DISTRIBUTED_SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        if distributed:
            conn.execute(
                "INSERT OR IGNORE INTO distributed_preparation(request_id,observed,admitted) "
                "SELECT r.id,0,0 FROM cv_requests r JOIN daily_cv_requests d ON d.request_id=r.id "
                "WHERE r.state IN ('queued','running')"
            )
            refresh_pending(conn, report, observed)
        if schedule_key:
            if conn.execute("SELECT 1 FROM daily_handoffs WHERE day=?", (schedule_key,)).fetchone():
                return {"queued": [], "review_required": True, "submission_performed": False}
        previous = {
            canonical_job_url(json.loads(r[0])["apply_url"])
            for r in conn.execute(
                "SELECT job_json FROM cv_requests WHERE state IN ('queued','running','complete','review_required','cancelled') AND id NOT LIKE 'collect:%' AND id NOT LIKE 'cluster:%'"
            )
        }
        previous.update(canonical_job_url(r["job"]["apply_url"]) for r in read_queue(get_data_dir())["jobs"])
        previous.update(canonical_job_url(r[0]) for r in conn.execute(
            "SELECT apply_url FROM applications WHERE status IN "
            "('applied','submitted','uncertain','rejected','interview','offer')"
        ) if r[0])
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "cv_generation" in tables:
            previous.update(canonical_job_url(r[0]) for r in conn.execute("SELECT job_url FROM cv_generation WHERE state='complete'"))
        pending = conn.execute(
            "SELECT COUNT(*) FROM cv_requests WHERE state IN ('queued','running') AND id NOT LIKE 'prepare:%' AND id NOT LIKE 'collect:%' AND id NOT LIKE 'cluster:%'"
            + (" AND NOT EXISTS (SELECT 1 FROM distributed_preparation p WHERE p.request_id=cv_requests.id AND p.observed<? AND cv_requests.state='queued')" if distributed else ""),
            (fresh_after(now),) if distributed else (),
        ).fetchone()[0]
        if distributed:
            settings = daily_cv_settings(config.personalization, plan)
            samples = sorted(row[0] for row in conn.execute(
                "SELECT seconds FROM daily_cv_timings WHERE settings=? ORDER BY recorded_at DESC LIMIT 20",
                (settings.model_dump_json(),),
            ))
            estimate = plan.initial_batch_size
            if len(samples) >= 3:
                p75 = samples[math.ceil(len(samples) * 0.75) - 1]
                seconds = min(plan.cv_batch_budget_seconds or 1200, plan.batch_interval_minutes * 60)
                estimate = min(8, max(1, int(seconds * 0.8 / max(1, p75))))
            capacity = slot_capacity(conn, config, get_data_dir(), now, pending, estimate)
        else:
            capacity = adaptive_cv_capacity(conn, config, pending, get_data_dir())
        if capacity == 0 or stopped():
            return {"queued": queued, "review_required": True, "submission_performed": False}
        from core.application_final_qualification import compensation_status, remote_status
        from core.application_feasibility import assess
        from core.filter import _extract_salary_number
        from core.experience_library import build_library
        from core.operations import experience_review
        from core.requirement_relevance import assess_requirements

        facts = [f.model_dump() for f in config.profile.master_facts if f.verified]
        library = build_library(facts) if facts else {"bullets": []}
        candidates = []
        for item in report.get("shortlist", []):
            row = dict(item)
            experience = experience_review(row["job"]["description"], config.profile.years_experience)
            if experience["hard_gap"]:
                continue
            relevance = assess_requirements(row["job"]["description"], library["bullets"])
            row["verified_requirement_coverage"] = relevance["evidenced"] / max(1, relevance["count"])
            remote = remote_status(row["job"])
            evidence = row["job"].get("eligibility_evidence") or {}
            paid_remote = (
                row.get("eligibility_status") == "worldwide"
                and remote != "REMOTE_CONFLICT_REVIEW"
                and (remote in {"REMOTE_MENTIONED", "REMOTE_DESCRIPTION_EVIDENCE"} or evidence.get("remote") is True)
                and compensation_status(row["job"]) == "FOREIGN_CURRENCY_MENTIONED"
                and _extract_salary_number(row["job"].get("salary") or "") is not None
            )
            employer_feed = row.get("listing_quality", {}).get("source_reliability") == "employer_public_feed"
            row["international_priority"] = (2 if employer_feed else 1) if paid_remote else 0
            feasibility = assess(row["job"], row.get("eligibility_status"), lifecycle=row.get("lifecycle"))
            if distributed and (not feasibility["supported_destination"] or feasibility["score"] < 75 or remote == "REMOTE_CONFLICT_REVIEW"):
                continue
            row["application_feasibility"] = feasibility["score"]
            row["supported_destination"] = feasibility["supported_destination"]
            candidates.append(row)
        candidates.sort(key=lambda r: (
            -r["application_feasibility"],
            r["international_priority"] != 2,
            not r["supported_destination"],
            -r["international_priority"],
            -r["verified_requirement_coverage"],
            r["age_days"] if r.get("age_days") is not None else 100000,
        ))
        for row in candidates:
            if row.get("lifecycle") in {"expired", "duplicate", "previously_reviewed"}:
                continue
            if len(queued) >= capacity or pending >= 50 or stopped():
                break
            if row.get("category") not in {"strong_match", "potential_match"} or row.get(
                "eligibility_status", "unknown"
            ) not in {"india", "worldwide"}:
                continue
            job = RawJob(**row["job"])
            identity = canonical_job_url(job.apply_url)
            if identity in previous or not score_job(job, config, db).pass_filter:
                continue
            key = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO cv_requests(id,job_json,updated) VALUES (?,?,?)",
                (key, json.dumps(vars(job)), time.time()),
            )
            conn.execute("INSERT INTO daily_cv_requests VALUES (?)", (key,))
            if distributed:
                conn.execute("INSERT INTO distributed_preparation(request_id,observed,admitted) VALUES (?,?,?)", (key, observed, now))
            queued.append(key)
            previous.add(identity)
            pending += 1
        if schedule_key and (queued or not stopped()):
            conn.execute("INSERT INTO daily_handoffs VALUES (?)", (schedule_key,))
    return {"queued": queued, "review_required": True, "submission_performed": False}


def resume_pending(db, *, distributed=False):
    """Recover stale workers after restart without treating a draft as approval."""
    from routes.personalization import REQUEST_SCHEMA

    with db._connect() as conn:
        conn.executescript(REQUEST_SCHEMA)
        if not distributed:
            conn.execute(
                "UPDATE cv_requests SET state='queued',note='Recovered interrupted CV work',updated=? WHERE state='running' AND updated<?",
                (time.time(), time.time() - 360),
            )
    from core.daily_operations import stopped
    from core.discovery_service import background_power_available
    from routes.personalization import STOP, _work

    if not STOP.is_set() and not stopped() and background_power_available():
        import threading

        threading.Thread(
            target=_work,
            kwargs={"scheduled_only": True} if distributed else {},
            daemon=True,
            name="review-workflow-cvs",
        ).start()


def daily_summary(db, date=None):
    from core.daily_operations import SCHEMA as DAILY_SCHEMA
    from core.daily_operations import stopped
    from core.discovery_service import SCHEMA
    from core.operations import summary
    from core.personalization import SCHEMA as CV_SCHEMA
    from routes.personalization import REQUEST_SCHEMA

    day = (
        datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=INDIA)
        if date
        else datetime.now(INDIA).replace(hour=0, minute=0, second=0, microsecond=0)
    )
    start, end = day.timestamp(), (day + timedelta(days=1)).timestamp()
    discovered: set[str] = set()
    eligible: set[str] = set()
    shortlist: set[str] = set()
    with db._connect() as conn:
        for schema in [SCHEMA, CV_SCHEMA, REQUEST_SCHEMA, DAILY_SCHEMA]:
            conn.executescript(schema)
        for row in conn.execute(
            "SELECT report FROM discovery_runs WHERE state='complete' AND started>=? AND started<?",
            (start, end),
        ):
            report = json.loads(row[0] or "{}")
            for decision in report.get("decisions", []):
                url = canonical_job_url(decision["job"]["apply_url"])
                discovered.add(url)
                if decision.get("eligibility_status") in {
                    "india",
                    "worldwide",
                } and not decision.get("hard_reasons"):
                    eligible.add(url)
            shortlist.update(
                canonical_job_url(r["job"]["apply_url"]) for r in report.get("shortlist", [])
            )
        generated = conn.execute(
            "SELECT COUNT(*) FROM cv_generation WHERE state='complete' AND started>=? AND started<?",
            (start, end),
        ).fetchone()[0]
        waiting = conn.execute(
            "SELECT COUNT(*) FROM cv_requests WHERE state IN ('queued','running') AND id NOT LIKE 'prepare:%' AND id NOT LIKE 'collect:%' AND id NOT LIKE 'cluster:%'"
        ).fetchone()[0]
        review = conn.execute(
            "SELECT COUNT(*) FROM cv_requests WHERE state IN ('complete','review_required') AND id NOT LIKE 'prepare:%' AND id NOT LIKE 'collect:%' AND id NOT LIKE 'cluster:%' AND updated>=? AND updated<?",
            (start, end),
        ).fetchone()[0]
        new = conn.execute("SELECT COUNT(*) FROM listing_observations o JOIN listing_first_seen f USING(url) WHERE o.first_seen>=? AND o.first_seen<? AND f.status='new'", (start, end)).fetchone()[0]
        lifecycle = dict(conn.execute("SELECT status,COUNT(*) FROM listing_observations GROUP BY status").fetchall())
    queue = summary(get_data_dir())
    queue_counts = queue["counts"]
    return {
        "date": day.strftime("%Y-%m-%d"),
        "timezone": "Asia/Kolkata",
        "discovered_jobs": len(discovered),
        "new_jobs": new,
        "listing_status_counts": lifecycle,
        "queue_counts": queue_counts,
        "emergency_stopped": stopped(),
        "eligible_jobs": len(eligible),
        "shortlisted_jobs": len(shortlist),
        "generated_cvs": generated,
        "applications_requiring_approval": sum(not r.get("application_approved") for r in queue["jobs"]),
        "cv_requests_requiring_review_today": review,
        "pending_cvs": waiting,
        "submission_performed": False,
        "approval_note": "Generated drafts and unresolved items require human review; no approval authorizes submission automatically",
    }
