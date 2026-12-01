"""Small read models and optional tracking metadata for the local workspace UI."""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_file

import app_state
from config.settings import load_config

workspace_bp = Blueprint("workspace", __name__)
TRACKING = """CREATE TABLE IF NOT EXISTS workspace_tracking (
 application_id INTEGER PRIMARY KEY, follow_up TEXT NOT NULL DEFAULT '',
 interview_at TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0,
 events TEXT NOT NULL DEFAULT '[]');"""
_TASK_CACHE: tuple[float, dict] = (0, {})


def database():
    if app_state.db is None:
        abort(503)
    return app_state.db


def originals():
    config = load_config()
    if config is None:
        return []
    paths = [r.path for r in config.resumes]
    if config.profile.fallback_resume_path:
        paths.append(config.profile.fallback_resume_path)
    return list(dict.fromkeys(paths))


@workspace_bp.get("/api/workspace/originals")
def original_library():
    return jsonify([{"index": i, "name": Path(path).name,
                     "available": Path(path).is_file(), "format": Path(path).suffix.lstrip(".").upper()}
                    for i, path in enumerate(originals())])


@workspace_bp.get("/api/workspace/originals/<int:index>/file")
def original_file(index):
    paths = originals()
    if index >= len(paths):
        abort(404)
    path = Path(paths[index])
    if path.suffix.lower() not in {".pdf", ".docx"} or not path.is_file():
        abort(404)
    return send_file(path.resolve(), as_attachment=False)


@workspace_bp.route("/api/workspace/tracking/<int:application_id>", methods=["GET", "PATCH"])
def tracking(application_id):
    db = database()
    application = db.get_application(application_id)
    if application is None:
        abort(404)
    with db._connect() as conn:
        conn.executescript(TRACKING)
        if request.method == "PATCH":
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM workspace_tracking WHERE application_id=?", (application_id,)).fetchone()
        result = dict(row) if row else {"application_id": application_id, "follow_up": "", "interview_at": "", "archived": 0, "events": "[]"}
        result["events"] = json.loads(result["events"])
        if request.method == "PATCH":
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or set(data) - {"follow_up", "interview_at", "archived"}:
                return jsonify(error="Choose follow-up, interview date or archive state"), 400
            for key in ("follow_up", "interview_at"):
                if key in data:
                    value = data[key]
                    try:
                        if not isinstance(value, str) or len(value) > 32:
                            raise ValueError()
                        if value:
                            datetime.fromisoformat(value)
                    except ValueError:
                        return jsonify(error="Use a valid calendar date"), 400
                    result[key] = value
            if "archived" in data:
                if type(data["archived"]) is not bool:
                    return jsonify(error="Archive state must be a checkbox value"), 400
                result["archived"] = int(data["archived"])
            result["events"].append({"at": datetime.now().astimezone().isoformat(), "status": application.status, "action": "tracking_updated", "fields": sorted(data)})
            result["events"] = result["events"][-100:]
            conn.execute("INSERT INTO workspace_tracking VALUES(?,?,?,?,?) ON CONFLICT(application_id) DO UPDATE SET follow_up=excluded.follow_up,interview_at=excluded.interview_at,archived=excluded.archived,events=excluded.events", (application_id, result["follow_up"], result["interview_at"], result["archived"], json.dumps(result["events"])))
    result["archived"] = bool(result["archived"])
    return jsonify(result)


@workspace_bp.get("/api/workspace/tracking")
def tracking_list():
    with database()._connect() as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_tracking'").fetchone():
            return jsonify([])
        rows = conn.execute("SELECT application_id,follow_up,interview_at,archived FROM workspace_tracking ORDER BY application_id DESC LIMIT 1000").fetchall()
        return jsonify([{**dict(row), "archived": bool(row["archived"])} for row in rows])


@workspace_bp.get("/api/workspace/metrics")
def metrics():
    trend: defaultdict[str, dict[str, set[str]]] = defaultdict(lambda: {"urls": set(), "shortlist": set()})
    runs: list[dict] = []
    engines: Counter[str] = Counter()
    durations: list[float] = []
    with database()._connect() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "discovery_runs" in tables:
            for row in conn.execute("SELECT state,started,report FROM discovery_runs ORDER BY started DESC LIMIT 60"):
                runs.append({"state": row["state"], "started": row["started"]})
                if row["state"] != "complete":
                    continue
                try:
                    report = json.loads(row["report"] or "{}")
                    day = datetime.fromtimestamp(row["started"]).astimezone().date().isoformat()
                    trend[day]["urls"].update(r["job"]["apply_url"] for r in report.get("decisions", []))
                    trend[day]["shortlist"].update(r["job"]["apply_url"] for r in report.get("shortlist", []))
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue
        if "cv_generation" in tables:
            for row in conn.execute("SELECT directory FROM cv_generation WHERE state='complete' ORDER BY started DESC LIMIT 100"):
                try:
                    report = json.loads((Path(row["directory"]) / "generation.json").read_text(encoding="utf-8"))
                    engines[report.get("engine", {}).get("actual") or report.get("method") or "not_recorded"] += 1
                    value = report.get("seconds")
                    if isinstance(value, (int, float)) and value >= 0:
                        durations.append(value)
                except (ValueError, TypeError, OSError, AttributeError):
                    engines["not_recorded"] += 1
    weeks: defaultdict[str, dict[str, set[str]]] = defaultdict(lambda: {"urls": set(), "shortlist": set()})
    for day, values in trend.items():
        year, week, _ = datetime.fromisoformat(day).isocalendar()
        key = f"{year}-W{week:02d}"
        weeks[key]["urls"].update(values["urls"])
        weeks[key]["shortlist"].update(values["shortlist"])
    return jsonify(discovery_trend=[{"date": day, "discovered": len(v["urls"]), "shortlisted": len(v["shortlist"])} for day, v in sorted(trend.items())], weekly_discovery=[{"week": week, "discovered": len(v["urls"]), "shortlisted": len(v["shortlist"])} for week, v in sorted(weeks.items())], execution_history=runs, cv_engines=dict(engines), cv_average_seconds=round(sum(durations) / len(durations), 2) if durations else None, cv_timed_samples=len(durations), scope="Latest 60 stored runs and 100 completed CV records; cached URLs deduplicated within each day/week")


@workspace_bp.get("/api/workspace/windows-task")
def windows_task():
    global _TASK_CACHE
    now = time.monotonic()
    if _TASK_CACHE[0] > now - 60:
        return jsonify(_TASK_CACHE[1])
    result = {"available": False, "reason": "Windows task inspection unavailable"}
    if os.name == "nt":
        command = "$t=Get-ScheduledTask -TaskName AutoApply-Daily-Review -ErrorAction Stop; $i=Get-ScheduledTaskInfo -TaskName AutoApply-Daily-Review; @{available=$true;enabled=$t.Settings.Enabled;next_run=$i.NextRunTime.ToString('o');last_run=$i.LastRunTime.ToString('o');last_result=$i.LastTaskResult;ac_required=$t.Settings.DisallowStartIfOnBatteries;missed_start=$t.Settings.StartWhenAvailable;ignore_new=([int]$t.Settings.MultipleInstances -eq 2)} | ConvertTo-Json -Compress"
        try:
            process = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], check=True, capture_output=True, text=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
            result = json.loads(process.stdout)
        except (subprocess.SubprocessError, OSError, ValueError):
            pass
    _TASK_CACHE = (now, result)
    return jsonify(result)

CAREER_OFFERS = """CREATE TABLE IF NOT EXISTS workspace_offers (
 application_id INTEGER PRIMARY KEY, offer_json TEXT NOT NULL, updated TEXT NOT NULL
);"""


@workspace_bp.get("/api/workspace/offers")
def list_offers():
    with database()._connect() as conn:
        conn.executescript(CAREER_OFFERS)
        rows = conn.execute(
            "SELECT o.application_id,o.offer_json,o.updated,a.company,a.job_title "
            "FROM workspace_offers o JOIN applications a ON a.id=o.application_id "
            "ORDER BY o.updated DESC LIMIT 200"
        ).fetchall()
    return jsonify([{**dict(row), "offer_json": json.loads(row["offer_json"])} for row in rows])


@workspace_bp.route("/api/workspace/career/<int:application_id>", methods=["GET", "POST"])
def career_record(application_id):
    from core.career_tools import communication_draft, normalize_offer
    from core.job_policy import canonical_job_url
    from core.operations import read_queue
    from core.professional_employer_policy import EmployerPolicyRegistry, POLICY_ALLOWED
    from config.settings import get_data_dir

    database_handle = database()
    application = database_handle.get_application(application_id)
    if application is None:
        abort(404)
    root = get_data_dir()
    identity = canonical_job_url(application.apply_url)
    packet = next(
        (item for item in read_queue(root)["jobs"] if canonical_job_url(item["job"]["apply_url"]) == identity),
        None,
    )
    if request.method == "POST":
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="Provide a career action"), 400
        try:
            action = data.get("action")
            if action == "offer":
                record = normalize_offer(data.get("offer"))
                with database_handle._connect() as conn:
                    conn.executescript(CAREER_OFFERS)
                    conn.execute(
                        "INSERT INTO workspace_offers VALUES (?,?,?) ON CONFLICT(application_id) "
                        "DO UPDATE SET offer_json=excluded.offer_json,updated=excluded.updated",
                        (application_id, json.dumps(record), datetime.now().astimezone().isoformat()),
                    )
                return jsonify(offer=record)
            if action != "draft":
                raise ValueError("Choose an offer or communication draft")
            observed = (packet or {}).get("automatic_inspection") or {}
            policy = EmployerPolicyRegistry(root)
            if observed.get("applicant_authored") or policy.explicit_restriction(observed):
                return jsonify(error="The employer requires applicant-authored material"), 409
            if data.get("kind") == "cover_letter" and policy.resolve(application.apply_url, observed) != POLICY_ALLOWED:
                return jsonify(error="Review the employer's policy before preparing a cover letter"), 409
            verified_line = None
            if data.get("kind") == "cover_letter" and packet:
                plan = recorded_interview_plan(packet, load_config())
                verified_line = next((item["verified_example"] for item in plan["questions"] if item.get("verified_example")), None)
            return jsonify(communication_draft(data.get("kind"), application, short=data.get("short") is True,
                                               formal=data.get("formal") is True, verified_line=verified_line))
        except ValueError as error:
            return jsonify(error=str(error)), 400
    with database_handle._connect() as conn:
        conn.executescript(CAREER_OFFERS)
        record = conn.execute("SELECT offer_json FROM workspace_offers WHERE application_id=?", (application_id,)).fetchone()
    return jsonify(offer=json.loads(record[0]) if record else None,
                   interview=recorded_interview_plan(packet, load_config()))


def recorded_interview_plan(packet, config):
    from core.career_tools import interview_plan
    from core.experience_library import build_library

    facts = [item.model_dump() for item in config.profile.master_facts if item.verified] if config else []
    try:
        bullets = build_library(facts)["bullets"] if facts else []
    except ValueError:
        bullets = []
    description = (packet or {}).get("job", {}).get("description") or ""
    return interview_plan(description, bullets)


@workspace_bp.get("/api/workspace/career-insights")
def career_insights():
    from datetime import timedelta, timezone
    from core.jd_analyzer import analyze_jd
    from core.job_policy import canonical_job_url
    from core.requirement_relevance import term_present

    requested_days = request.args.get("days", "30")
    if requested_days not in {"7", "30", "90"}:
        return jsonify(error="Choose 7, 30 or 90 days"), 400
    days = int(requested_days)
    threshold = datetime.now(timezone.utc) - timedelta(days=days)
    observed = {}
    with database()._connect() as conn:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='discovery_runs'").fetchone()
        if exists:
            for row in conn.execute(
                "SELECT report FROM discovery_runs WHERE state='complete' AND started>=? ORDER BY started DESC LIMIT 60",
                (threshold.timestamp(),),
            ):
                try:
                    report = json.loads(row[0] or "{}")
                    for item in report.get("decisions", []):
                        job = item["job"]
                        observed.setdefault(canonical_job_url(job["apply_url"]), item)
                except (ValueError, AttributeError, KeyError, TypeError):
                    continue
        statuses = Counter(dict(conn.execute(
            "SELECT status,COUNT(*) FROM applications WHERE datetime(applied_at)>=datetime(?) GROUP BY status",
            (threshold.isoformat(),),
        ).fetchall()))
    terms, employers, qualified = Counter(), Counter(), 0
    for row in observed.values():
        job = row["job"]
        terms.update(set(analyze_jd(job["description"])["tech_terms"]))
        key = " ".join(job["company"].lower().split())
        if key:
            employers[key] += 1
        qualified += row.get("category") in {"strong_match", "potential_match"}
    config = load_config()
    verified = [fact for fact in config.profile.master_facts if fact.verified] if config else []
    experience = "\n".join(fact.text for fact in verified if fact.section == "experience")
    other = "\n".join(fact.text for fact in verified if fact.section != "experience")
    return jsonify(days=days, distinct_vacancies=len(observed), qualified=qualified, recorded_statuses=dict(statuses),
                   skill_demand=[{"skill": term, "postings": count,
                                  "evidence": "employment evidence" if term_present(term, experience) else
                                  "other verified context" if term_present(term, other) else "unverified"}
                                 for term, count in terms.most_common(15)],
                   observed_employers=[{"employer": name, "postings": count} for name, count in employers.most_common(15)],
                   note="Latest 60 stored discovery runs within the period, deduplicated by posting URL. Observations do not establish hiring intent or response rates.")

@workspace_bp.get("/api/workspace/evidence-audit")
def review_evidence():
    from core.evidence_audit import audit_facts

    config = load_config()
    return jsonify(audit_facts(config.profile.master_facts if config else []))
