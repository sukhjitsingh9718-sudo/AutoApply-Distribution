"""Local CV configuration, persistent work queue, source review and file previews."""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_file

import app_state
from bot.search.base import RawJob
from config.settings import get_data_dir, load_config
from core.filter import score_job
from core.personalization import generate_cv, list_queue

personalization_bp = Blueprint("personalization", __name__)
STOP = threading.Event()
_WORKER = threading.Lock()


@personalization_bp.route("/operations")
def operations_page():
    from flask import render_template

    return render_template("index.html", api_token=app_state.api_token)


@personalization_bp.route("/api/operations", methods=["GET", "POST"])
def operations_queue():
    from core.operations import review_action, save_answers, save_shared_answer, summary

    if request.method == "GET":
        result = summary(get_data_dir())
        if app_state.db is not None:
            from core.controlled_submission import reporting

            result["execution"] = reporting(app_state.db)
        return jsonify(result)
    data = request.get_json(silent=True) or {}
    try:
        if not isinstance(data, dict):
            raise ValueError("Provide an operational review action")
        if data.get("action") == "answers":
            return jsonify(save_answers(get_data_dir(), data.get("id"), data.get("answers")))
        if data.get("action") == "shared_factual_answer":
            return jsonify(save_shared_answer(get_data_dir(), data.get("group_id"), data.get("answer"), data.get("confirmed")))
        result = review_action(get_data_dir(), data.get("id"), data.get("action"), data.get("note", ""))
        if data.get("action") == "approve_cv" and app_state.db is not None:
            queue_preparation(data["id"])
            threading.Thread(target=_work, daemon=True, name="review-workflow-cvs").start()
        return jsonify(result)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@personalization_bp.route("/api/operations/schedule", methods=["POST"])
def operations_schedule():
    from config.settings import DiscoveryPlan
    from core.operations import LOCK, read_queue, save_queue

    data = request.get_json(silent=True) or {}
    try:
        if not isinstance(data, dict):
            raise ValueError("Invalid schedule draft")
        if data.get("enabled") or data.get("generate_shortlist"):
            raise ValueError("This screen saves disabled drafts only; activation requires separate approval")
        plan = DiscoveryPlan(**data)
        with LOCK:
            queue = read_queue(get_data_dir())
            queue["schedule_draft"] = plan.model_dump()
            save_queue(get_data_dir(), queue)
        return jsonify(saved=True, enabled=False, weekly_unchanged=True)
    except ValueError:
        return jsonify(error="Provide a valid disabled daily schedule draft"), 400


@personalization_bp.route("/api/operations/regenerate", methods=["POST"])
def operations_regenerate():
    from core.daily_operations import stopped
    from core.operations import LOCK, read_queue, save_queue

    if STOP.is_set() or stopped():
        return jsonify(error="Emergency stop is active; explicitly resume local work first"), 409
    data = request.get_json(silent=True) or {}
    try:
        key, count = data["id"], data["bullets_per_role"]
        if type(count) is not int or not 1 <= count <= 8:
            raise ValueError("Choose one to eight bullets per role")
        with LOCK:
            root = get_data_dir()
            queue = read_queue(root)
            item = next((r for r in queue["jobs"] if r["id"] == key), None)
            if item is None:
                raise ValueError("Unknown operational review item")
            if any(r.get("regeneration_started", 0) > time.time() - 360 for r in queue["jobs"]):
                raise ValueError("Another operational CV is regenerating; wait before retrying")
            item["regeneration_started"] = time.time()
            item["regeneration_note"] = "Source-only regeneration running; refresh for completion"
            save_queue(root, queue)
            job = dict(item["job"])
        threading.Thread(target=_regenerate_operation, args=(root, key, job, count), daemon=True, name="operations-cv-review").start()
        return jsonify(queued=True, submission_performed=False), 202
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify(error=str(exc) if isinstance(exc, ValueError) else "Provide a review item and bullet count"), 400


def _regenerate_operation(root, key, job, count):
    from core.daily_operations import stopped
    from core.operations import LOCK, read_queue, save_queue

    try:
        config = load_config()
        if config is None:
            raise ValueError("Profile unavailable")
        config = config.model_copy(deep=True)
        config.personalization = config.personalization.model_copy(update={"pipeline": "hybrid", "retrieval_mode": "deterministic", "template": "reconstructed", "retrieval_bullets_per_role": count})
        report = generate_cv(score_job(RawJob(**job), config, app_state.db), config, app_state.db, lambda: STOP.is_set() or stopped())
        with LOCK:
            queue = read_queue(root)
            item = next(r for r in queue["jobs"] if r["id"] == key)
            changed = item.get("attachment_sha256") != report["sha256"]["resume.pdf"]
            item.update(cv_id=report["id"], attachment_sha256=report["sha256"]["resume.pdf"], cv_approved=False if changed else item.get("cv_approved", False), application_approved=False if changed else item.get("application_approved", False), regeneration_started=0, regeneration_note="New source selection ready for review" if changed else "Source selection unchanged; approvals retained", comparison_text="ORIGINAL\n" + report["original"] + "\nPERSONALIZED\n" + report["personalized"] + "\nSOURCE FACTS\n" + json.dumps(report["composition"]["provenance"], indent=2))
            item["unmet_requirements"] = [r for r in report["composition"]["requirement_review"]["requirements"] if r["status"] != "evidence_found"]
            item["generation_engine"] = report.get("engine", {})
            item["blocking_reasons"] = list(dict.fromkeys(item.get("blocking_reasons", []) + report.get("quality", {}).get("reasons", [])))
            save_queue(root, queue)
    except Exception as exc:
        with LOCK:
            queue = read_queue(root)
            item = next((r for r in queue["jobs"] if r["id"] == key), None)
            if item:
                item.update(regeneration_started=0, regeneration_note="Regeneration could not complete: " + type(exc).__name__ + ". Check generation limits and converter; previous draft preserved.")
                save_queue(root, queue)
REQUEST_SCHEMA = """CREATE TABLE IF NOT EXISTS cv_requests (
 id TEXT PRIMARY KEY, job_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
 cv_id TEXT, note TEXT, updated REAL NOT NULL);
 CREATE TABLE IF NOT EXISTS cv_request_priority (request_id TEXT PRIMARY KEY, promoted REAL NOT NULL);"""
RETRYABLE_ERRORS = {"OSError", "OperationalError", "ConnectionError", "TimeoutError"}


def retryable_request(row):
    return not row["cv_id"] and (
        row["state"] == "cancelled"
        or (
            row["state"] == "review_required"
            and (row["note"] or "").removeprefix("Generation could not complete: ") in RETRYABLE_ERRORS
        )
    )


def connection():
    if app_state.db is None:
        abort(503)
    conn = app_state.db._connect()
    conn.executescript(REQUEST_SCHEMA)
    return conn


def queue_preparation(key, *, retry=False, observed=None):
    """Reuse the durable CV worker rather than create another application engine."""
    from core.daily_operations import stopped
    from core.operations import LOCK, read_queue, save_queue

    if stopped():
        raise ValueError("Local work is stopped or paused")
    with LOCK:
        queue = read_queue(get_data_dir())
        packet = next((j for j in queue["jobs"] if j["id"] == key), None)
        if packet is None:
            raise ValueError("Unknown packet")
        with connection() as conn:
            if observed is not None:
                from core.distributed_operations import SCHEMA

                conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT state,updated FROM cv_requests WHERE id=?", ("prepare:" + key,)).fetchone()
            if existing and ((existing["state"] in {"queued", "running"} and existing["updated"] > time.time()-360) or (not retry and existing["updated"] > time.time()-86400)):
                return False
            conn.execute("INSERT INTO cv_requests(id,job_json,updated) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET state='queued',updated=excluded.updated,note=NULL", ("prepare:" + key, json.dumps(packet["job"]), time.time()))
            if observed is not None:
                conn.execute(
                    "INSERT INTO distributed_preparation(request_id,observed,admitted) VALUES (?,?,?) "
                    "ON CONFLICT(request_id) DO UPDATE SET observed=excluded.observed,attempts=0,retry_after=0",
                    ("prepare:" + key, observed, time.time()),
                )
            elif retry:
                if conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='distributed_preparation'"
                ).fetchone():
                    conn.execute("DELETE FROM distributed_preparation WHERE request_id=?", ("prepare:" + key,))
        packet.update(preparation_state="queued", preparation_note="Public inspection queued; no candidate data transmitted")
        save_queue(get_data_dir(), queue)
    return True


def _job(data):
    job = RawJob(**data)
    from urllib.parse import urlparse

    url = urlparse(job.apply_url)
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError("Invalid application URL")
    if not all(
        isinstance(getattr(job, k), str)
        for k in (
            "title",
            "company",
            "description",
            "apply_url",
            "location",
            "external_id",
            "platform",
        )
    ):
        raise ValueError("Invalid job")
    if len(job.description) > 100000:
        raise ValueError("Job description too long")
    return job


def _work(*, scheduled_only=False):
    from core.system_resources import profile_worker_lock

    with profile_worker_lock(get_data_dir()) as acquired:
        if acquired:
            _drain_work(scheduled_only=scheduled_only)


def _drain_work(*, scheduled_only=False):
    import sqlite3

    from core.daily_operations import SCHEMA as DAILY_SCHEMA
    from core.daily_operations import publish_packet, stopped
    from core.personalization import GenerationBusy
    from core.review_workflow import TIMING_SCHEMA, daily_cv_settings
    from core.distributed_operations import SCHEMA as DISTRIBUTED_SCHEMA
    from core.distributed_operations import fresh_after, window_slot
    from core.discovery_service import background_power_available
    from core.system_resources import preparation_intensity

    if not _WORKER.acquire(blocking=False):
        return
    try:
        with connection() as conn:
            conn.executescript(DISTRIBUTED_SCHEMA)
            conn.execute(
                "UPDATE cv_requests SET state='queued',note='Recovered interrupted preparation',updated=? "
                "WHERE state='running' AND id IN (SELECT request_id FROM distributed_preparation)",
                (time.time(),),
            )
        while not STOP.is_set() and not stopped():
            config = load_config()
            if config is None:
                return
            now = time.time()
            plan = config.discovery_plan
            intensity = 0
            if plan.distributed and window_slot(plan) is not None and background_power_available():
                intensity = preparation_intensity(get_data_dir())
            with connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT r.*,p.observed,p.attempts FROM cv_requests r LEFT JOIN distributed_preparation p "
                    "ON p.request_id=r.id LEFT JOIN cv_request_priority priority ON priority.request_id=r.id "
                    "WHERE r.state='queued' AND (NOT ? OR p.request_id IS NOT NULL) "
                    "AND (p.request_id IS NULL OR (? AND p.observed>=? AND p.retry_after<=?)) "
                    "ORDER BY CASE WHEN r.id LIKE 'prepare:%' THEN 0 WHEN r.id LIKE 'collect:%' THEN 2 ELSE 1 END, "
                    "priority.promoted DESC, r.updated LIMIT 1",
                    (scheduled_only, bool(intensity), fresh_after(now), now),
                ).fetchone()
                if row is None:
                    return
                conn.execute(
                    "UPDATE cv_requests SET state='running',updated=? WHERE id=?",
                    (time.time(), row["id"]),
                )
            try:
                if row["observed"] is not None:
                    from core.discovery_policy import assess_job

                    settings = daily_cv_settings(config.personalization, plan)
                    if intensity == 1:
                        settings = settings.model_copy(update={"hybrid_local_rank": False})
                    config = config.model_copy(update={"personalization": settings})
                    assessment = assess_job(_job(json.loads(row["job_json"])), config, app_state.db)
                    if assessment["eligibility_status"] not in {"india", "worldwide"} or assessment["category"] not in {"strong_match", "potential_match"}:
                        with connection() as conn:
                            conn.execute(
                                "UPDATE cv_requests SET state='review_required',note=?,updated=? WHERE id=?",
                                ("Revalidation held: " + "; ".join(assessment["reasons"]), time.time(), row["id"]),
                            )
                        continue
                if row['id'].startswith('cluster:'):
                    from core.knowledge_base import ApplicationKnowledge

                    result = ApplicationKnowledge(app_state.db).cluster_questions(get_data_dir() / 'cache/question-embeddings')
                    with connection() as conn:
                        conn.execute("UPDATE cv_requests SET state='complete',note=?,updated=? WHERE id=?", (json.dumps(result), time.time(), row['id']))
                    continue
                if row["id"].startswith("collect:"):
                    from core.application_preparation import collect_public_questions
                    from core.knowledge_base import ApplicationKnowledge
                    from scripts.submit_approved import hosted_performer

                    job = _job(json.loads(row['job_json']))
                    observed = collect_public_questions(job) or hosted_performer(config, mode='inspect')(job, None, {}, lambda: (_ for _ in ()).throw(ValueError('Public collection cannot submit')))
                    count = ApplicationKnowledge(app_state.db).collect(job, observed)
                    with connection() as conn:
                        conn.execute('UPDATE cv_requests SET state=?,note=?,updated=? WHERE id=?', ('complete' if observed.get('complete') else 'review_required', json.dumps({'questions': count, 'reason': observed.get('reason'), 'candidate_data_transmitted': False}), time.time(), row['id']))
                    continue
                if row["id"].startswith("prepare:"):
                    from core.application_preparation import inspect_packet
                    from core.operations import LOCK, read_queue, save_queue

                    packet_id = row["id"][8:]
                    with LOCK:
                        packets = read_queue(get_data_dir())
                        packet = next(j for j in packets["jobs"] if j["id"] == packet_id)
                        packet.update(preparation_state="running", preparation_started=time.time(), preparation_note="Inspecting public form with the existing browser infrastructure")
                        save_queue(get_data_dir(), packets)
                    inspection = inspect_packet(get_data_dir(), config, packet_id)
                    with connection() as conn:
                        conn.execute("UPDATE cv_requests SET state=?,note=?,updated=? WHERE id=?", ("complete" if inspection.get("complete") else "review_required", inspection.get("reason") or "Public form inspected; review required", time.time(), row["id"]))
                    continue
                with connection() as conn:
                    conn.executescript(DAILY_SCHEMA)
                    daily = conn.execute("SELECT 1 FROM daily_cv_requests WHERE request_id=?", (row["id"],)).fetchone()
                if daily and row["observed"] is None:
                    config = config.model_copy(update={
                        "personalization": daily_cv_settings(config.personalization),
                    })
                job = _job(json.loads(row["job_json"]))
                from core.opportunity_intelligence import listing_warnings

                if listing_warnings(vars(job)):
                    with connection() as conn:
                        conn.execute("UPDATE cv_requests SET state='review_required',note=?,updated=? WHERE id=?",
                                     ("Review the listing safety warnings before preparation", time.time(), row["id"]))
                    continue
                scored = score_job(job, config, app_state.db)
                report = generate_cv(scored, config, app_state.db, lambda: STOP.is_set() or stopped())
                if daily and not report.get("cached") and report.get("seconds", 0) > 0:
                    with connection() as conn:
                        conn.executescript(TIMING_SCHEMA)
                        conn.execute(
                            "INSERT OR REPLACE INTO daily_cv_timings VALUES (?,?,?,?)",
                            (row["id"], config.personalization.model_dump_json(), report["seconds"], time.time()),
                        )
                if not STOP.is_set() and not stopped():
                    if row["observed"] is None:
                        publish_packet(job, report, config)
                    else:
                        publish_packet(job, report, config, observed=row["observed"])
                if not report.get("quality", {}).get("ready_for_preparation", True):
                    with connection() as conn:
                        conn.execute(
                            "UPDATE cv_requests SET state='review_required',cv_id=?,note=?,updated=? WHERE id=?",
                            (
                                report["id"],
                                "; ".join(report["quality"]["reasons"]),
                                time.time(),
                                row["id"],
                            ),
                        )
                    continue
                from core.checkpoints import Checkpoints

                journal = Checkpoints(app_state.db)
                journal.prepare(job, Path(report["directory"]) / "resume.pdf")
                journal.stage(job.apply_url, "review")
                with connection() as conn:
                    conn.execute(
                        "UPDATE cv_requests SET state='complete',cv_id=?,updated=? WHERE id=?",
                        (report["id"], time.time(), row["id"]),
                    )
            except GenerationBusy:
                with connection() as conn:
                    conn.execute(
                        "UPDATE cv_requests SET state='queued',updated=? WHERE id=?",
                        (time.time(), row["id"]),
                    )
                return
            except Exception as exc:
                if not row["id"].startswith(("prepare:", "collect:", "cluster:")) and (STOP.is_set() or stopped()):
                    with connection() as conn:
                        conn.execute(
                            "UPDATE cv_requests SET state='queued',note=?,updated=? WHERE id=?",
                            ("Stopped during CV generation; resume explicitly", time.time(), row["id"]),
                        )
                    return
                if row["observed"] is not None and row["attempts"] < 3 and isinstance(exc, (OSError, sqlite3.OperationalError)):
                    with connection() as conn:
                        conn.execute(
                            "UPDATE distributed_preparation SET attempts=attempts+1,retry_after=? WHERE request_id=?",
                            (time.time() + 60 * 2 ** row["attempts"], row["id"]),
                        )
                        conn.execute(
                            "UPDATE cv_requests SET state='queued',note='Temporary failure; automatic retry scheduled',updated=? WHERE id=?",
                            (time.time(), row["id"]),
                        )
                    continue
                if row["id"].startswith("prepare:"):
                    from core.operations import LOCK, read_queue, save_queue

                    with LOCK:
                        packets = read_queue(get_data_dir())
                        packet = next((j for j in packets["jobs"] if j["id"] == row["id"][8:]), None)
                        if packet:
                            packet.update(preparation_state="blocked", preparation_started=0, preparation_note="Inspection blocked: " + (str(exc)[:200] if isinstance(exc, ValueError) else type(exc).__name__) + "; retry or inspect the employer manually")
                            save_queue(get_data_dir(), packets)
                with connection() as conn:
                    conn.execute(
                        "UPDATE cv_requests SET state='review_required',note=?,updated=? WHERE id=?",
                        (
                            "Generation could not complete: " + type(exc).__name__,
                            time.time(),
                            row["id"],
                        ),
                    )
    finally:
        _WORKER.release()


@personalization_bp.route("/api/local-ai/health")
def health():
    from core.ollama import health as local_health

    config = load_config()
    result = local_health()
    result["model_ready"] = bool(config and config.personalization.model in result["models"])
    return jsonify(result)


@personalization_bp.route("/api/personalization/drafts", methods=["POST"])
def import_drafts():
    import hashlib

    from core.document_parser import extract_text
    from core.profile_import import resume_facts
    from core.resume_parser import parse_resume_md

    config = load_config()
    if config is None:
        return jsonify(error="Complete personal setup first"), 400
    data = request.get_json(silent=True) or {}
    drafts = []
    if data.get("source") == "resume":
        paths = [option.path for option in config.resumes if option.enabled]
        if config.profile.fallback_resume_path:
            paths.append(config.profile.fallback_resume_path)
        imported = []
        for value in dict.fromkeys(paths):
            path = Path(value)
            if path.is_file():
                text = extract_text(path)
                source = resume_facts(
                    text, path.name, hashlib.sha256(path.read_bytes()).hexdigest()
                )
                if source:
                    imported.extend(source)
                    continue
                entries = parse_resume_md(text)
                if not entries:
                    entries = [
                        {"category": "experience", "text": text[i : i + 3500]}
                        for i in range(0, min(len(text), 35000), 3500)
                    ]
                drafts.extend(entries)
        if imported:
            unique = {fact["id"]: fact for fact in imported}
            return jsonify(
                facts=list(unique.values()),
                review_required=True,
                note="Review sections against originals; unrecognized/oversized content needs manual review",
            )
    elif data.get("source") == "kb" and app_state.db:
        drafts = app_state.db.get_kb_entries(limit=200)
    else:
        return jsonify(error="Choose resume or kb"), 400
    aliases = {"skill": "skills", "award": "achievement"}
    allowed = {
        "summary",
        "experience",
        "skills",
        "education",
        "certification",
        "project",
        "achievement",
    }
    result = []
    for entry in drafts[:200]:
        section = aliases.get(entry.get("category", ""), entry.get("category", ""))
        if section not in allowed or not entry.get("text", "").strip():
            continue
        context = " | ".join(
            str(entry[k])
            for k in ("role_title", "role_company", "role_start_date", "role_end_date")
            if entry.get(k)
        )
        result.append(
            {
                "id": "f" + uuid.uuid4().hex,
                "section": section,
                "text": (context + "\n" + entry["text"]).strip()[:4000],
                "verified": False,
            }
        )
    return jsonify(facts=result, review_required=True)


@personalization_bp.route("/api/personalization/queue", methods=["GET", "POST"])
def queue():
    if request.method == "GET":
        with connection() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    "SELECT id,state,cv_id,note,updated,job_json FROM cv_requests "
                    "ORDER BY CASE WHEN state IN ('queued','running') THEN 0 ELSE 1 END, updated DESC LIMIT 100"
                )
            ]
        for row in rows:
            job_data = json.loads(row.pop("job_json"))
            row.update(job_title=job_data.get("title", "Question clustering"), company=job_data.get("company", "Local knowledge"))
            row["can_retry"] = retryable_request(row)
        return jsonify(requests=[r for r in rows if not r["id"].startswith(("prepare:", "collect:", "cluster:"))], preparations=[r for r in rows if r["id"].startswith("prepare:")], knowledge_tasks=[r for r in rows if r['id'].startswith(('collect:', 'cluster:'))], generations=list_queue(app_state.db), stopped=STOP.is_set())
    return enqueue_personalized_cv(request.get_json(silent=True) or {})


@personalization_bp.post("/api/personalization/requests/<key>/<action>")
def manage_cv_request(key, action):
    import re

    if not re.fullmatch(r"[a-f0-9]{32}", key) or action not in {"cancel", "prioritize", "retry"}:
        abort(404)
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM cv_requests WHERE id=?", (key,)).fetchone()
        if row is None:
            abort(404)
        if action == "retry":
            if not retryable_request(row):
                return jsonify(error="This request needs review before retry"), 409
            conn.execute("UPDATE cv_requests SET state='queued',note=NULL,updated=? WHERE id=?", (time.time(), key))
        elif row["state"] != "queued":
            return jsonify(error="Only queued requests can be changed"), 409
        elif action == "cancel":
            conn.execute("UPDATE cv_requests SET state='cancelled',note='Cancelled by user',updated=? WHERE id=?", (time.time(), key))
            conn.execute("DELETE FROM cv_request_priority WHERE request_id=?", (key,))
        else:
            conn.execute(
                "INSERT INTO cv_request_priority VALUES (?,?) ON CONFLICT(request_id) DO UPDATE SET promoted=excluded.promoted",
                (key, time.time()),
            )
    if action == "retry":
        threading.Thread(target=_work, daemon=True, name="retry-local-cv").start()
    return jsonify(updated=True, submission_performed=False)


def enqueue_personalized_cv(job_data):
    """Apply the standard generation guards to a local CV request."""
    from core.daily_operations import stopped

    try:
        if STOP.is_set() or stopped():
            return jsonify(error="Generation stopped. Resume explicitly before adding work."), 409
        config = load_config()
        if config is None:
            return jsonify(error="Complete personal setup first"), 400
        job = _job(job_data)
        from core.opportunity_intelligence import listing_warnings

        if listing_warnings(vars(job)):
            return jsonify(error="Review the listing safety warnings before preparing an application"), 409
        scored = score_job(job, config, app_state.db)
        if not scored.pass_filter:
            return jsonify(error=scored.skip_reason), 400
        from core.personalization import verified_facts

        verified_facts(config.profile)
        key = uuid.uuid4().hex
        with connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if (
                conn.execute(
                    "SELECT COUNT(*) FROM cv_requests WHERE state IN ('queued','running') AND id NOT LIKE 'collect:%' AND id NOT LIKE 'cluster:%' AND id NOT LIKE 'prepare:%'"
                ).fetchone()[0]
                >= 20
            ):
                return jsonify(error="Generation queue is full"), 429
            from core.job_policy import canonical_job_url

            for pending in conn.execute(
                "SELECT id,job_json,state FROM cv_requests WHERE state IN ('queued','running') AND id NOT LIKE 'prepare:%' AND id NOT LIKE 'collect:%' AND id NOT LIKE 'cluster:%'"
            ):
                if canonical_job_url(
                    json.loads(pending["job_json"])["apply_url"]
                ) == canonical_job_url(job.apply_url):
                    return jsonify(
                        id=pending["id"],
                        state=pending["state"],
                        duplicate=True,
                        submission_performed=False,
                    ), 202
            conn.execute(
                "INSERT INTO cv_requests(id,job_json,updated) VALUES (?,?,?)",
                (key, json.dumps(vars(job)), time.time()),
            )
        threading.Thread(target=_work, daemon=True, name="local-cv-worker").start()
        return jsonify(id=key, state="queued", submission_performed=False), 202
    except (ValueError, TypeError):
        return jsonify(error="Provide a suitable job and verified source facts"), 400


@personalization_bp.route("/api/personalization/resume", methods=["POST"])
def resume_queue():
    from core.daily_operations import set_stopped

    set_stopped(False)
    STOP.clear()
    from core.discovery_service import STOP as discovery_stop

    discovery_stop.clear()
    with connection() as conn:
        conn.execute(
            "UPDATE cv_requests SET state='queued',updated=? WHERE state='running' AND updated<?",
            (time.time(), time.time() - 360),
        )
    threading.Thread(target=_work, daemon=True, name="local-cv-worker").start()
    return jsonify(resumed=True)


def report_path(key):
    if not re.fullmatch("[0-9a-f]{64}", key):
        abort(404)
    from core.filesystem import native_path

    path = Path(native_path(get_data_dir() / "profile/resumes/personalized" / key))
    if not (path / "generation.json").is_file():
        abort(404)
    return path


@personalization_bp.route("/api/personalization/results/<key>")
def result(key):
    report = json.loads((report_path(key) / "generation.json").read_text(encoding="utf-8"))
    return jsonify(report)


@personalization_bp.route("/api/personalization/results/<key>/<extension>")
def download(key, extension):
    if extension not in ("pdf", "docx", "md"):
        abort(404)
    path = report_path(key) / ("resume." + extension)
    return send_file(path, as_attachment=request.args.get("download") == "1")


@personalization_bp.route("/api/search/roles", methods=["GET", "POST"])
def search_roles():
    from config.settings import save_config
    from core.search_profiles import ROLES, apply_roles

    if request.method == "GET":
        return jsonify(roles=ROLES)
    config = load_config()
    if config is None:
        return jsonify(error="Complete personal setup first"), 400
    try:
        data = request.get_json(silent=True) or {}
        apply_roles(config, data.get("roles"))
        save_config(config)
        return jsonify(saved=True, dry_run=True, review_required=True)
    except (ValueError, TypeError):
        return jsonify(error="Select supported role profiles"), 400


@personalization_bp.route("/api/search/discover", methods=["POST"])
def discover_jobs():
    from core.discovery_service import STOP as discovery_stop
    from core.discovery_service import DiscoveryBusy, run_discovery

    config = load_config()
    if config is None:
        return jsonify(error="Complete personal setup first"), 400
    if STOP.is_set() or discovery_stop.is_set():
        return jsonify(error="Emergency stop active; resume explicitly"), 409
    try:
        from gevent import get_hub

        # Public HTTP fetches must not block the dashboard or emergency-stop handler.
        return jsonify(get_hub().threadpool.apply(run_discovery, (config, app_state.db)))
    except DiscoveryBusy as exc:
        return jsonify(error=str(exc)), 409


@personalization_bp.route("/api/search/profiles", methods=["GET"])
def role_profiles():
    config = load_config()
    if config is None:
        return jsonify(error="Complete personal setup first"), 400
    return jsonify(
        profiles={key: value.model_dump() for key, value in config.search_profiles.items()},
        active=config.active_search_profile,
    )


@personalization_bp.route("/api/search/profiles/<role_id>", methods=["PATCH", "POST"])
def edit_role_profile(role_id):
    from config.settings import RoleSearchProfile, save_config
    from core.search_profiles import ROLES, activate_profile

    config = load_config()
    if config is None or role_id not in ROLES or role_id not in config.search_profiles:
        return jsonify(error="Create supported role profiles first"), 404
    try:
        if request.method == "POST":
            activate_profile(config, role_id)
        else:
            data = request.get_json(silent=True) or {}
            allowed = {
                "salary_min",
                "salary_currency",
                "strict_salary",
                "allow_unknown_salary",
                "experience_levels",
                "enforce_experience_levels",
                "keywords_exclude",
                "require_profile_match",
                "min_match_score",
            }
            if not isinstance(data, dict) or not data or set(data) - allowed:
                raise ValueError("Unsupported role preference")
            current = config.search_profiles[role_id].model_dump()
            current["criteria"].update(
                {key: value for key, value in data.items() if key != "min_match_score"}
            )
            if "min_match_score" in data:
                current["min_match_score"] = data["min_match_score"]
            config.search_profiles[role_id] = RoleSearchProfile(**current)
            if config.active_search_profile == role_id:
                activate_profile(config, role_id)
        save_config(config)
        return jsonify(saved=True, active=config.active_search_profile, dry_run=config.bot.dry_run)
    except (ValueError, TypeError):
        return jsonify(error="Check role preferences"), 400


@personalization_bp.route("/api/search/latest")
def latest_discovery():
    path = get_data_dir() / "profile/discovery/latest.json"
    return jsonify(
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {"shortlist": [], "manual_review": []}
    )


@personalization_bp.route("/api/search/preferences", methods=["GET", "PATCH"])
def discovery_preferences():
    from config.settings import DiscoveryPlan, SearchCriteria, save_config
    from core.search_profiles import expand_sources_and_aliases

    config = load_config()
    if config is None:
        return jsonify(error="Complete setup first"), 400
    if request.method == "PATCH":
        data = request.get_json(silent=True)
        try:
            if not isinstance(data, dict) or set(data) - {
                "matching_mode",
                "strong_match_score",
                "potential_match_score",
                "expand_sources",
                "daily_plan",
                "enrich_eligibility",
                "public_remote_boards",
            }:
                raise ValueError("Unsupported preference")
            current = config.search_criteria.model_dump()
            current.update(
                {
                    k: v
                    for k, v in data.items()
                    if k
                    in {
                        "matching_mode",
                        "strong_match_score",
                        "potential_match_score",
                        "enrich_eligibility",
                        "public_remote_boards",
                    }
                }
            )
            config.search_criteria = SearchCriteria(**current)
            if data.get("expand_sources") is True:
                expand_sources_and_aliases(config)
            if "daily_plan" in data:
                plan = data["daily_plan"]
                if not isinstance(plan, dict) or set(plan) - {
                    "enabled",
                    "daily_time",
                    "cooldown_minutes",
                    "generate_shortlist",
                    "max_cvs_per_run",
                    "cv_batch_budget_seconds",
                    "distributed",
                    "daily_end",
                    "batch_interval_minutes",
                    "max_cvs_per_day",
                    "initial_batch_size",
                }:
                    raise ValueError("Invalid daily plan")
                config.discovery_plan = DiscoveryPlan(
                    **{**config.discovery_plan.model_dump(), **plan}
                )
            save_config(config)
        except (ValueError, TypeError):
            return jsonify(error="Check discovery thresholds or daily plan"), 400
    return jsonify(
        matching_mode=config.search_criteria.matching_mode,
        strong_match_score=config.search_criteria.strong_match_score,
        potential_match_score=config.search_criteria.potential_match_score,
        daily_plan=config.discovery_plan.model_dump(),
        weekly_schedule=config.bot.schedule.model_dump(),
        enrich_eligibility=config.search_criteria.enrich_eligibility,
        public_remote_boards=config.search_criteria.public_remote_boards,
    )


@personalization_bp.route("/api/workflow/summary")
def workflow_summary():
    from core.review_workflow import daily_summary

    try:
        return jsonify(daily_summary(app_state.db, request.args.get("date")))
    except ValueError:
        return jsonify(error="Use YYYY-MM-DD for the summary date"), 400


@personalization_bp.route("/api/workflow/run", methods=["POST"])
def workflow_run():
    from gevent import get_hub

    from core.discovery_service import STOP as discovery_stop
    from core.discovery_service import DiscoveryBusy, run_discovery
    from core.review_workflow import enqueue_shortlist, resume_pending

    config = load_config()
    if config is None:
        return jsonify(error="Complete setup first"), 400
    if STOP.is_set() or discovery_stop.is_set():
        return jsonify(error="Emergency stop active"), 409
    try:
        report = get_hub().threadpool.apply(run_discovery, (config, app_state.db))
        result = enqueue_shortlist(config, app_state.db, report)
        resume_pending(app_state.db)
        return jsonify(**result, discovered=report.get("unique_candidates", 0))
    except DiscoveryBusy as exc:
        return jsonify(error=str(exc)), 409
