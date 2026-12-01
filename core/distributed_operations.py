"""IST scheduling and durable admission for automatic preparation work."""

import json
from datetime import datetime

from core.discovery_service import INDIA
from core.job_policy import canonical_job_url
from core.system_resources import preparation_intensity

SCHEMA = """CREATE TABLE IF NOT EXISTS distributed_preparation (
    request_id TEXT PRIMARY KEY, observed REAL NOT NULL, admitted REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, retry_after REAL NOT NULL DEFAULT 0
);"""
DAY = "date(?, 'unixepoch', '+05:30')"


def window_slot(plan, now=None):
    now = now or datetime.now(INDIA)
    now = now.astimezone(INDIA) if now.tzinfo else now.replace(tzinfo=INDIA)
    if not plan.enabled or not plan.daily_time <= now.strftime("%H:%M") < plan.daily_end:
        return None
    hour, minute = map(int, plan.daily_time.split(":"))
    minutes = now.hour * 60 + now.minute - hour * 60 - minute
    return f"{now.date()}:{minutes // plan.batch_interval_minutes}"


def fresh_after(now):
    today = datetime.fromtimestamp(now, INDIA).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(today.timestamp(), now - 3600)


def eligible_jobs(report):
    return {
        canonical_job_url(row["job"]["apply_url"]): row["job"]
        for row in report.get("shortlist", [])
        if row.get("eligibility_status") in {"india", "worldwide"}
        and row.get("category") in {"strong_match", "potential_match"}
        and row.get("lifecycle") != "expired"
        and row["job"].get("is_active", True)
    }


def refresh_pending(conn, report, observed):
    jobs = eligible_jobs(report)
    for row in conn.execute(
        "SELECT r.id,r.job_json,r.cv_id FROM cv_requests r JOIN distributed_preparation p ON p.request_id=r.id "
        "WHERE r.state='queued' AND abs(p.observed)<?",
        (observed,),
    ).fetchall():
        old = json.loads(row["job_json"])
        current = jobs.get(canonical_job_url(old["apply_url"]))
        if not current:
            conn.execute(
                "UPDATE distributed_preparation SET observed=? WHERE request_id=?",
                (-observed, row["id"]),
            )
            continue
        # A review packet remains bound to its exact original vacancy and CV.
        if row["id"].startswith("prepare:") or row["cv_id"]:
            if any(old.get(key) != current.get(key) for key in ("description", "title", "company", "location")):
                conn.execute("UPDATE distributed_preparation SET observed=? WHERE request_id=?", (-observed, row["id"]))
                continue
        else:
            conn.execute("UPDATE cv_requests SET job_json=? WHERE id=?", (json.dumps(current), row["id"]))
        conn.execute("UPDATE distributed_preparation SET observed=? WHERE request_id=?", (observed, row["id"]))


def slot_capacity(conn, config, root, now, pending, estimate):
    plan = config.discovery_plan
    intensity = preparation_intensity(root)
    if not intensity:
        return 0
    admitted = conn.execute(
        f"SELECT COUNT(*) FROM distributed_preparation WHERE request_id NOT LIKE 'prepare:%' "
        f"AND date(admitted, 'unixepoch', '+05:30')={DAY}",
        (now,),
    ).fetchone()[0]
    completed = conn.execute(
        f"SELECT COUNT(*) FROM cv_generation WHERE state IN ('running','complete','failed') "
        f"AND date(started, 'unixepoch', '+05:30')={DAY}",
        (now,),
    ).fetchone()[0]
    return max(0, min(1 if intensity == 1 else estimate, plan.max_cvs_per_day - max(admitted, completed)) - pending)
