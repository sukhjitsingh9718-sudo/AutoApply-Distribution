"""Standalone operational controls; submissions require exact packet consent."""

from __future__ import annotations

import threading

from flask import Blueprint, jsonify, request

import app_state
from config.settings import get_data_dir, load_config

standalone_bp = Blueprint("standalone", __name__)
_PREPARING = threading.Lock()


@standalone_bp.post("/api/operations/<key>/prepare")
def prepare_existing_adapter(key):
    """Expose existing inspection/adapters without granting submission consent."""
    from core.application_preparation import preparation_digest
    from core.daily_operations import stopped
    from core.operations import LOCK, attachment_valid, blockers, read_queue, save_queue
    from routes.personalization import _work, queue_preparation

    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Choose public inspection or authorized browser preparation"), 400
    if stopped() or app_state.db is None:
        return jsonify(error="Resume local work and ensure the database is available"), 409
    root, config = get_data_dir(), load_config()
    packet = next((j for j in read_queue(root)["jobs"] if j["id"] == key), None)
    if not packet or config is None:
        return jsonify(error="Unknown packet or profile unavailable"), 404
    if data.get("mode", "inspect") == "inspect":
        try:
            queued = queue_preparation(key, retry=True)
            threading.Thread(target=_work, daemon=True, name="review-workflow-cvs").start()
            return jsonify(queued=queued, submission_performed=False, applicant_data_transmitted=False), 202
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
    phrase = f"PREPARE {packet['job']['title']} @ {packet['job']['company']}"
    if data.get("mode") != "fill" or data.get("confirmation") != phrase or data.get("allow_data_transfer") is not True or data.get("policy_permits") is not True:
        return jsonify(error="Explicitly authorize data transfer and platform permission for this exact job"), 400
    preparation_blockers = [r for r in blockers(root, packet) if r not in {"Required screening answers remain unanswered", "Generated screening answers require your review"}]
    if not packet.get("cv_approved") or not attachment_valid(root, packet) or preparation_blockers:
        return jsonify(error="Review the CV and resolve recorded application blockers first"), 409
    if not _PREPARING.acquire(blocking=False):
        return jsonify(error="A preparation browser is already open; close it first"), 409
    identity = preparation_digest(packet)

    def record(result):
        with LOCK:
            queue = read_queue(root)
            current = next(j for j in queue["jobs"] if j["id"] == key)
            current["browser_preparation"] = result if preparation_digest(current) == identity else {"submission_performed": False, "reason": "Packet changed; prepare the newly reviewed version"}
            save_queue(root, queue)

    def work():
        from dataclasses import replace

        from bot.search.base import RawJob
        from scripts.submit_approved import hosted_performer

        try:
            job = RawJob(**packet["job"])
            url = packet.get("automatic_inspection", {}).get("url") or job.apply_url
            pdf = root / "profile/resumes/personalized" / packet["cv_id"] / "resume.pdf"
            hosted_performer(config, mode="prepare", on_prepared=record)(replace(job, apply_url=url), pdf, packet, lambda: (_ for _ in ()).throw(ValueError("Preparation cannot submit")))
        except Exception as exc:
            record({"submission_performed": False, "reason": "Existing adapter requires manual handling: " + type(exc).__name__})
        finally:
            _PREPARING.release()
    threading.Thread(target=work, daemon=True, name="existing-adapter-preparation").start()
    return jsonify(opening=True, submission_performed=False), 202


@standalone_bp.route("/api/operations/<key>/verify", methods=["POST"])
def verify_form(key):
    """Human observation replaces only the generic unverified-form blocker."""
    from datetime import datetime, timezone

    from core.operations import LOCK, read_queue, save_queue

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("confirmed") is not True:
        return jsonify(error="Personally inspect the current listing and form first"), 400
    fields, evidence, status = data.get("fields"), data.get("evidence"), data.get("eligibility")
    if (
        not isinstance(fields, list)
        or not fields
        or len(fields) > 100
        or not isinstance(evidence, str)
        or not 20 <= len(evidence.strip()) <= 4000
        or status not in {"india", "worldwide"}
    ):
        return jsonify(error="Provide all observed fields and quoted eligibility evidence"), 400
    names = set()
    for field in fields:
        if (
            not isinstance(field, dict)
            or not isinstance(field.get("name"), str)
            or not field["name"]
            or field["name"] in names
            or not isinstance(field.get("label"), str)
            or not isinstance(field.get("required"), bool)
        ):
            return jsonify(
                error="Each observed field needs a unique name, label and required boolean"
            ), 400
        if field.get("type") not in {
            "input_text",
            "textarea",
            "input_file",
            "multi_value_single_select",
            "select",
            "checkbox",
        }:
            return jsonify(
                error="Unsupported form control; use the employer's manual workflow"
            ), 400
        if (
            not isinstance(field.get("answer", ""), str)
            or len(field.get("answer", "")) > 4000
            or not isinstance(field.get("options", []), list)
            or len(field.get("options", [])) > 500
        ):
            return jsonify(error="Invalid field answer or options"), 400
        if any(
            not isinstance(o, dict)
            or not isinstance(o.get("label"), str)
            or not isinstance(o.get("value"), (str, int))
            for o in field.get("options", [])
        ):
            return jsonify(error="Provide actual employer option labels and values"), 400
        names.add(field["name"])
    with LOCK:
        queue = read_queue(get_data_dir())
        packet = next((p for p in queue["jobs"] if p["id"] == key), None)
        if packet is None:
            return jsonify(error="Unknown packet"), 404
        if (
            packet.get("eligibility", {}).get("status") == "restricted"
            or (packet["job"].get("eligibility_evidence") or {}).get("status") == "restricted"
            or packet["job"].get("is_active") is False
        ):
            return jsonify(
                error="Confirmed restrictions/closure cannot be cleared by form review"
            ), 409
        # Preserve employer declarations and verified identity; an editor cannot erase them.
        supplied = {f["name"]: f for f in fields}
        for old in packet.get("fields", []):
            policy = "use only my own words" in old.get("label", "").lower()
            if (policy or old.get("source") == "verified_profile") and supplied.get(
                old["name"]
            ) != old:
                return jsonify(
                    error="Preserve existing employer declarations and verified profile fields"
                ), 409
        packet.update(
            fields=fields,
            form_verified=True,
            checked_at=datetime.now(timezone.utc).isoformat(),
            live_status="active_manual_review",
            application_approved=False,
            eligibility={
                "status": status,
                "source": packet["job"]["apply_url"],
                "reason": evidence.strip(),
                "method": "candidate_manual_review",
            },
        )
        packet["blocking_reasons"] = [
            r
            for r in packet.get("blocking_reasons", [])
            if r != "Employer form and current eligibility require manual verification"
        ]
        save_queue(get_data_dir(), queue)
    return jsonify(saved=True, submission_performed=False, application_approved=False)


@standalone_bp.route("/api/runtime/local-ai-setup", methods=["GET", "POST"])
def recipient_ai_setup():
    from core import recipient_ai

    if not recipient_ai.supported():
        return jsonify(error="Available in the packaged Windows app"), 404
    if request.method == "GET":
        return jsonify(recipient_ai.status())
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("consent") is not True:
        return jsonify(error="Confirm the optional installation and model downloads first"), 400
    if not recipient_ai.start():
        return jsonify(recipient_ai.status()), 409
    return jsonify(recipient_ai.status()), 202


@standalone_bp.route("/api/runtime", methods=["GET", "POST"])
def runtime():
    from core.daily_operations import set_paused, stopped
    from core.ollama import health
    from core.standalone import PAID_CREDENTIALS, ensure_ollama, local_only

    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        action = data.get("action") if isinstance(data, dict) else None
        if action == "pause":
            set_paused(True)
        elif action == "resume":
            set_paused(False)  # Emergency STOP is deliberately separate.
            from core.review_workflow import resume_pending

            resume_pending(app_state.db)
        elif action == "start_ollama":
            return jsonify(ensure_ollama())
        else:
            return jsonify(error="Choose pause, resume or start_ollama"), 400
    import os
    from core.recipient_ai import supported

    return jsonify(
        recipient_ai_setup=supported(),
        local_only=local_only(),
        paid_credentials_available=any(os.environ.get(k) for k in PAID_CREDENTIALS),
        ollama=health(),
        paused=(get_data_dir() / "profile/operations/PAUSE").exists(),
        stopped=stopped(),
        codex_required=False,
        vscode_required=False,
    )


@standalone_bp.route("/api/operations/<key>/submission-review", methods=["GET"])
def submission_review(key):
    from core.controlled_submission import checked_packet, packet_digest

    try:
        packet = checked_packet(get_data_dir(), key)
        return jsonify(
            packet=packet,
            digest=packet_digest(packet),
            confirmation=f"SUBMIT {packet['job']['company']} / {packet['job']['title']}",
        )
    except ValueError as exc:
        return jsonify(error=str(exc)), 409


@standalone_bp.route("/api/operations/<key>/submit", methods=["POST"])
def submit_one(key):
    from core.controlled_submission import authorize, checked_packet, execute

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Review the exact application first"), 400
    try:
        packet = checked_packet(get_data_dir(), key)
        phrase = f"SUBMIT {packet['job']['company']} / {packet['job']['title']}"
        if data.get("confirmation") != phrase or data.get("policy_permits") is not True:
            raise ValueError(
                "Explicit job-specific submission consent and platform permission are required"
            )
        root, db, config = get_data_dir(), app_state.db, load_config()
        token = authorize(
            root,
            db,
            key,
            data.get("digest", ""),
            policy_url=data.get("policy_url", ""),
            policy_permits=True,
        )
    except (ValueError, TypeError) as exc:
        return jsonify(error=str(exc)), 409

    def work():
        from scripts.submit_approved import hosted_performer

        try:
            execute(root, db, key, token, hosted_performer(config))
        except ValueError:
            pass  # Durable consent/checkpoints retain the blocker; never auto-retry.

    threading.Thread(target=work, daemon=True, name="one-approved-application").start()
    return jsonify(started=True, automatic_retry=False), 202
