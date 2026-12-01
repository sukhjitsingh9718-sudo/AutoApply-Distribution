"""Configuration, setup status, and AI provider routes.

Implements: FR-009 (configuration API), FR-010 (setup status), FR-074 (AI provider validation).
"""

from __future__ import annotations

import logging
from pathlib import Path

from flask import Blueprint, jsonify, request
from pydantic import ValidationError

from config.settings import AppConfig, get_data_dir, is_first_run, load_config, save_config
from core.ai_engine import validate_api_key as _validate_api_key
from core.i18n import t
from core.secret_store import SecretStorageError
from routes.bot import check_ai_available

logger = logging.getLogger(__name__)

config_bp = Blueprint("config", __name__)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@config_bp.route("/api/config", methods=["GET"])
def get_config():
    config = load_config()
    if config is None:
        return jsonify({})
    data = config.model_dump()
    data["llm"]["api_key_configured"] = bool(config.llm.api_key)
    data["llm"]["api_key"] = ""
    from config.settings import _sensitive_answer
    for key in data['profile']['screening_answers']:
        if _sensitive_answer(key):
            data['profile']['screening_answers'][key] = ""
    return jsonify(data)


@config_bp.route("/api/config", methods=["PUT"])
def update_config():
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify({"error": t("errors.request_body_json")}), 400
    from core.standalone import local_only

    llm = data.get("llm", {})
    if local_only() and isinstance(llm, dict) and (llm.get("api_key") or llm.get("provider") not in (None, "", "ollama")):
        return jsonify(error="Standalone mode uses local Ollama and free deterministic fallback only"), 400
    try:
        existing = load_config()
        if existing:
            merged = existing.model_dump()
            for key, value in data.items():
                if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
                    merged[key].update(value)
                else:
                    merged[key] = value
            from config.settings import _sensitive_answer
            profile_data = merged.get("profile")
            answers = profile_data.get("screening_answers", {}) if isinstance(profile_data, dict) else {}
            for key, value in existing.profile.screening_answers.items():
                if isinstance(answers, dict) and _sensitive_answer(key) and key in answers and not answers[key]:
                    answers[key] = value
            llm_update = data.get("llm", {})
            if (isinstance(llm_update, dict) and not llm_update.get("api_key")
                    and llm_update.get("provider", existing.llm.provider) == existing.llm.provider
                    and not llm_update.get("clear_api_key", False)):
                merged["llm"]["api_key"] = existing.llm.api_key
            config = AppConfig(**merged)
        else:
            config = AppConfig(**data)
    except ValidationError as e:
        return jsonify({"error": t("errors.invalid_config", count=e.error_count())}), 400
    trigger_fields = ("daily_time", "distributed", "daily_end", "batch_interval_minutes")
    new_plan = config.discovery_plan
    if local_only() and existing and any(
        getattr(new_plan, key) != getattr(existing.discovery_plan, key) for key in trigger_fields
    ):
        from core.standalone import sync_daily_time

        try:
            if new_plan.distributed:
                sync_daily_time(new_plan.daily_time, daily_end=new_plan.daily_end, interval=new_plan.batch_interval_minutes)
            else:
                sync_daily_time(new_plan.daily_time)
        except (ValueError, OSError, TimeoutError) as exc:
            return jsonify(error=str(exc)), 409
    save_config(config)
    return jsonify({"success": True})


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

@config_bp.route("/api/setup/status", methods=["GET"])
def setup_status():
    return jsonify({
        "is_first_run": is_first_run(),
        "ai_available": check_ai_available(),
    })


# ---------------------------------------------------------------------------
# AI Provider
# ---------------------------------------------------------------------------

@config_bp.route("/api/ai/validate", methods=["POST"])
def validate_ai_key():
    data = request.get_json(force=True) or {}
    provider = data.get("provider", "")
    api_key = data.get("api_key", "")
    model = data.get("model", "")
    if provider == "ollama":
        from core.ollama import health, local_model
        try:
            return jsonify(valid=local_model(model or "qwen3:8b") in health()["models"])
        except ValueError:
            return jsonify(valid=False)
    if not provider or not api_key:
        return jsonify({"error": t("errors.provider_key_required")}), 400
    if provider not in ("anthropic", "openai", "google", "deepseek"):
        return jsonify({"error": t("errors.unsupported_provider", provider=provider)}), 400
    valid = _validate_api_key(provider, api_key, model or None)
    return jsonify({"valid": valid})


# ---------------------------------------------------------------------------
# Default Resume
# ---------------------------------------------------------------------------

_ALLOWED_RESUME_EXT = {".pdf", ".docx"}
_MAX_RESUME_SIZE = 5 * 1024 * 1024  # 5 MB


@config_bp.route("/api/config/default-resume", methods=["POST"])
def upload_default_resume():
    """Upload a default resume file (PDF or DOCX, max 5 MB)."""
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "No file provided"}), 400

    ext = Path(f.filename).suffix.lower()
    if ext not in _ALLOWED_RESUME_EXT:
        return jsonify({"error": f"Unsupported format. Allowed: {', '.join(_ALLOWED_RESUME_EXT)}"}), 400

    data = f.read()
    if len(data) > _MAX_RESUME_SIZE:
        return jsonify({"error": "File too large (max 5 MB)"}), 400

    dest = get_data_dir() / f"default_resume{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)

    # Save path in config
    config = load_config()
    if config:
        config.profile.fallback_resume_path = str(dest)
        save_config(config)

    logger.info("Default resume saved: %s", dest)
    return jsonify({"success": True, "filename": f.filename, "path": str(dest)})


@config_bp.route("/api/config/default-resume", methods=["GET"])
def get_default_resume():
    """Get current default resume info."""
    config = load_config()
    path = config.profile.fallback_resume_path if config else None
    if path and Path(path).exists():
        return jsonify({"filename": Path(path).name, "path": path})
    return jsonify({"filename": None, "path": None})


@config_bp.route("/api/config/default-resume", methods=["DELETE"])
def delete_default_resume():
    """Remove the default resume."""
    config = load_config()
    if config and config.profile.fallback_resume_path:
        p = Path(config.profile.fallback_resume_path)
        if p.exists():
            p.unlink()
        config.profile.fallback_resume_path = None
        save_config(config)
    return jsonify({"success": True})


@config_bp.route("/api/config/resumes", methods=["POST"])
def upload_resume_option():
    """Add a candidate-provided resume to the automatic selection library."""
    import uuid

    from config.settings import ResumeOption

    config = load_config()
    if config is None:
        return jsonify({"error": "Save your profile first"}), 400
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify({"error": "No file provided"}), 400
    suffix = Path(upload.filename).suffix.lower()
    content = upload.read(_MAX_RESUME_SIZE + 1)
    if suffix not in _ALLOWED_RESUME_EXT or len(content) > _MAX_RESUME_SIZE:
        return jsonify({"error": "Use a PDF or DOCX file up to 5 MB"}), 400
    if not content or (suffix == ".pdf" and not content.startswith(b"%PDF-")) or (suffix == ".docx" and not content.startswith(b"PK")):
        return jsonify({"error": "File content does not match its format"}), 400
    directory = get_data_dir() / "profile" / "resumes" / "library"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid.uuid4().hex}{suffix}"
    path.write_bytes(content)
    config.resumes.append(ResumeOption(
        name=Path(upload.filename).name, path=str(path),
        keywords=[v.strip() for v in request.form.get("keywords", "").split(",") if v.strip()],
        job_categories=[v.strip() for v in request.form.get("categories", "").split(",") if v.strip()],
    ))
    save_config(config)
    return jsonify({"success": True, "count": len(config.resumes)})


@config_bp.errorhandler(SecretStorageError)
def storage_unavailable(error):
    return jsonify({"error": "Secure storage unavailable; credential was not saved"}), 503


@config_bp.route("/api/setup/quick", methods=["POST"])
def quick_setup():
    import re

    data = request.get_json(silent=True) or {}
    profile = data.get("profile", {})
    if not isinstance(profile, dict) or not all(str(profile.get(k, "")).strip() for k in ("first_name", "last_name", "email", "city", "country")):
        return jsonify({"error": "Enter your name, email, city and country"}), 400
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", str(profile["email"])):
        return jsonify({"error": "Enter a valid email address"}), 400
    try:
        existing = load_config()
        payload: dict = existing.model_dump() if existing else {
            "profile": {"first_name":"", "last_name":"", "email":"", "phone":"", "city":"", "state":"", "bio":""},
            "search_criteria": {"job_titles":[], "locations":[]},
        }
        payload["profile"].update(profile)
        preferences = data.get("search_criteria", {})
        if not isinstance(preferences, dict) or not preferences.get("job_titles"):
            return jsonify({"error": "Enter at least one target job title"}), 400
        payload["search_criteria"].update(preferences)
        config = AppConfig(**payload)
        config.bot.dry_run = True
        config.bot.apply_mode = "review"
        config.bot.schedule.enabled = False
        save_config(config)
        return jsonify({"success": True, "dry_run": True, "review_required": True,
                        "resume_count": len(config.resumes), "next_step": "Upload resumes, then review a dry-run batch"})
    except (ValueError, TypeError):
        return jsonify({"error": "Check profile, salary and experience values"}), 400


@config_bp.route("/api/config/resumes/<int:index>", methods=["PATCH"])
def update_resume_metadata(index):
    from config.settings import ResumeOption

    config = load_config()
    if config is None or index >= len(config.resumes):
        return jsonify({"error": "Resume not found"}), 404
    data = request.get_json(silent=True) or {}
    allowed = {"name", "keywords", "job_categories", "enabled", "experience_years", "required_keywords"}
    if not isinstance(data, dict) or set(data) - allowed:
        return jsonify({"error": "Only resume metadata can be changed"}), 400
    try:
        config.resumes[index] = ResumeOption(**(config.resumes[index].model_dump() | data))
    except ValidationError:
        return jsonify({"error": "Invalid resume metadata"}), 400
    save_config(config)
    return jsonify({"success": True})


@config_bp.route("/api/preparation/plan", methods=["POST"])
def plan_application():
    from bot.search.base import RawJob
    from core.preparation import preparation_plan

    config = load_config()
    if config is None:
        return jsonify({"error": "Complete personal setup first"}), 400
    try:
        data = request.get_json(silent=True) or {}
        job = RawJob(**data)
        if not all(isinstance(getattr(job, field), str) for field in ("title","company","description","location","apply_url","external_id","platform")):
            raise ValueError("Invalid job")
        return jsonify(preparation_plan(job, config))
    except (TypeError, ValueError):
        return jsonify({"error": "Provide a valid public job snapshot"}), 400
