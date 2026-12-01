"""Knowledge Base routes — upload, CRUD, search, preview, presets.

Implements: TASK-030 M5 — Upload API, KB entry management, resume preview.
Implements: TASK-030 M7 — Resume presets CRUD.
Implements: TASK-030 M8 — Async document processing with status polling.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
import threading
import uuid
from pathlib import Path

from flask import Blueprint, abort, jsonify, request

import app_state
from config.settings import get_data_dir, load_config
from core.i18n import t

logger = logging.getLogger(__name__)

kb_bp = Blueprint("knowledge_base", __name__)


@kb_bp.route('/api/kb/application', methods=['GET', 'POST'])
def application_knowledge():
    """Extend the existing KB: explicit verification, never implicit AI facts."""
    from core.knowledge_base import ApplicationKnowledge

    bank = ApplicationKnowledge(_get_db())
    config = load_config()
    if config is None:
        return jsonify(error='Profile unavailable'), 409
    if request.method == 'GET':
        result = bank.snapshot(config.profile, request.args.get('q', '')[:200])
        from routes.personalization import REQUEST_SCHEMA

        with _get_db()._connect() as conn:
            conn.executescript(REQUEST_SCHEMA)
            result['progress'] = [dict(r) for r in conn.execute("SELECT state,COUNT(*) AS count FROM cv_requests WHERE id LIKE 'collect:%' OR id LIKE 'prepare:%' GROUP BY state")]
        return jsonify(result)
    data = request.get_json(silent=True)
    try:
        if not isinstance(data, dict):
            raise ValueError('Provide a knowledge action')
        action = data.get('action')
        if action == 'context':
            key = bank.save_context(data.get('text'), data.get('category', 'professional'), key=data.get('id'), confirmed=data.get('confirmed') is True)
            return jsonify(id=key, verified=data.get('confirmed') is True)
        if action == 'approve_answer':
            field = data.get('field')
            if not isinstance(field, dict) or not isinstance(field.get('label'), str):
                raise ValueError('Choose an observed question')
            with _get_db()._connect() as conn:
                match = conn.execute('SELECT field_json,authored FROM employer_questions WHERE group_key=?', (bank.group_identity(field),)).fetchall()
            if not match or any(r['authored'] for r in match):
                raise ValueError('Question unavailable or employer requires applicant-authored content')
            original = next((json.loads(r['field_json']) for r in match if bank.identity(json.loads(r['field_json'])) == bank.identity(field)), None)
            if original is None:
                raise ValueError('Employer field options changed; refresh before approval')
            return jsonify(id=bank.approve(original, data.get('answer'), config.profile, data.get('evidence'), confirmed=data.get('confirmed') is True))
        if action == 'policy':
            target, cap = data.get('target'), data.get('inspect_limit')
            if type(target) is not int or not 1 <= target <= 50 or type(cap) is not int or not 1 <= cap <= 200:
                raise ValueError('Preparation target 1–50; form limit 1–200')
            with _get_db()._connect() as conn:
                conn.execute('UPDATE answer_policy SET target=?,inspect_limit=?,semantic=? WHERE id=1', (target, cap, int(data.get('semantic') is True)))
            return jsonify(saved=True, active_cv_limit_unchanged=True, schedule_unchanged=True)
        if action in {'collect', 'reprocess', 'cluster'}:
            if action == 'collect':
                result = bank.queue_collection(get_data_dir())
            elif action == 'cluster':
                import time

                from routes.personalization import connection

                with connection() as conn:
                    existing = conn.execute("SELECT state FROM cv_requests WHERE id='cluster:questions'").fetchone()
                    if existing and existing['state'] in {'queued', 'running'}:
                        return jsonify(queued=0), 202
                    conn.execute("INSERT INTO cv_requests(id,job_json,updated) VALUES('cluster:questions','{}',?) ON CONFLICT(id) DO UPDATE SET state='queued',updated=excluded.updated", (time.time(),))
                result = {'queued': 1}
            else:
                from core.operations import read_queue
                from routes.personalization import queue_preparation

                result = {'queued': sum(queue_preparation(p['id'], retry=True) for p in read_queue(get_data_dir())['jobs'][:50])}
            from routes.personalization import _work

            threading.Thread(target=_work, daemon=True, name='existing-knowledge-worker').start()
            return jsonify(result), 202
        raise ValueError('Unknown knowledge action')
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify(error=str(exc)), 400

# Allowed upload extensions
_ALLOWED_EXTENSIONS = {"pdf", "docx", "txt", "md"}
_MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10 MB


def _get_db():
    db = app_state.db
    if db is None:
        abort(503, description=t("errors.database_not_initialized"))
    return db


def _allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in _ALLOWED_EXTENSIONS


def _safe_filename(filename: str) -> str:
    """Sanitize filename — allow only alphanumeric, dash, underscore, dot."""
    return re.sub(r"[^a-zA-Z0-9._-]", "_", filename)[:100]


# ---------------------------------------------------------------------------
# Async upload tracking (TASK-030 M8)
# ---------------------------------------------------------------------------

_upload_tasks: dict[str, dict] = {}
_upload_lock = threading.Lock()


def _run_upload_async(
    task_id: str,
    tmp_path: Path,
    llm_cfg: object | None,
    upload_dir: Path,
) -> None:
    """Background thread: process uploaded document and update task status."""
    try:
        from core.knowledge_base import KnowledgeBase

        db = app_state.db
        if db is None:
            with _upload_lock:
                _upload_tasks[task_id]["status"] = "failed"
                _upload_tasks[task_id]["error"] = "Database not initialized"
            return

        kb = KnowledgeBase(db)
        count = kb.process_upload(tmp_path, llm_config=llm_cfg, upload_dir=upload_dir)

        with _upload_lock:
            _upload_tasks[task_id]["status"] = "completed"
            _upload_tasks[task_id]["entries_created"] = count
            _upload_tasks[task_id]["message"] = t(
                "kb.upload_success", count=count,
            )

    except Exception as e:
        logger.error("Async upload failed (task %s): %s", task_id, e)
        with _upload_lock:
            _upload_tasks[task_id]["status"] = "failed"
            _upload_tasks[task_id]["error"] = str(e)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Upload endpoint
# ---------------------------------------------------------------------------


@kb_bp.route("/api/kb/upload", methods=["POST"])
def upload_document():
    """Upload a document (PDF/DOCX/TXT/MD) and extract KB entries via LLM."""
    db = _get_db()

    if "file" not in request.files:
        abort(400, description=t("kb.upload_error", error="No file provided"))

    file = request.files["file"]
    if not file.filename:
        abort(400, description=t("kb.upload_error", error="Empty filename"))

    if not _allowed_file(file.filename):
        abort(400, description=t("kb.upload_error", error="Unsupported file type"))

    # Check file size
    file.seek(0, 2)
    size = file.tell()
    file.seek(0)
    if size > _MAX_UPLOAD_SIZE:
        abort(413, description=t("kb.upload_error", error="File exceeds 10 MB limit"))

    # Save to temp file then process
    safe_name = _safe_filename(file.filename)
    suffix = Path(safe_name).suffix

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            file.save(tmp)
            tmp_path = Path(tmp.name)

        # Get LLM config from saved config file
        app_config = load_config()
        llm_cfg = app_config.llm if app_config else None

        from core.knowledge_base import KnowledgeBase

        kb = KnowledgeBase(db)

        # Upload dir for permanent storage
        upload_dir = get_data_dir() / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)

        count = kb.process_upload(tmp_path, llm_config=llm_cfg, upload_dir=upload_dir)

        return jsonify({
            "success": True,
            "entries_created": count,
            "message": t("kb.upload_success", count=count),
        }), 201

    except Exception as e:
        logger.error("Upload processing failed: %s", e)
        abort(500, description=t("kb.upload_error", error=str(e)))
    finally:
        # Cleanup temp file
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Async upload endpoint (TASK-030 M8)
# ---------------------------------------------------------------------------


@kb_bp.route("/api/kb/upload/async", methods=["POST"])
def upload_document_async():
    """Upload a document for async background processing.

    Returns immediately with a task_id. Poll /api/kb/upload/status/<task_id>.
    """
    if "file" not in request.files:
        abort(400, description=t("kb.upload_error", error="No file provided"))

    file = request.files["file"]
    if not file.filename:
        abort(400, description=t("kb.upload_error", error="Empty filename"))

    if not _allowed_file(file.filename):
        abort(400, description=t("kb.upload_error", error="Unsupported file type"))

    file.seek(0, 2)
    size = file.tell()
    file.seek(0)
    if size > _MAX_UPLOAD_SIZE:
        abort(413, description=t("kb.upload_error", error="File exceeds 10 MB limit"))

    safe_name = _safe_filename(file.filename)
    suffix = Path(safe_name).suffix

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            file.save(tmp)
            tmp_path = Path(tmp.name)
    except Exception as e:
        logger.error("Failed to save upload: %s", e)
        abort(500, description=t("kb.upload_error", error=str(e)))

    app_config = load_config()
    llm_cfg = app_config.llm if app_config else None

    upload_dir = get_data_dir() / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    task_id = uuid.uuid4().hex[:12]
    with _upload_lock:
        _upload_tasks[task_id] = {
            "status": "processing",
            "filename": safe_name,
            "entries_created": 0,
            "error": None,
            "message": None,
        }

    thread = threading.Thread(
        target=_run_upload_async,
        args=(task_id, tmp_path, llm_cfg, upload_dir),
        daemon=True,
        name=f"upload-{task_id}",
    )
    thread.start()

    return jsonify({
        "task_id": task_id,
        "status": "processing",
    }), 202


@kb_bp.route("/api/kb/upload/status/<task_id>", methods=["GET"])
def upload_status(task_id: str):
    """Poll async upload task status."""
    with _upload_lock:
        task = _upload_tasks.get(task_id)

    if task is None:
        abort(404, description=t("errors.not_found"))

    return jsonify({
        "task_id": task_id,
        **task,
    })


# ---------------------------------------------------------------------------
# KB Feedback + Effectiveness (TASK-030 M9)
# ---------------------------------------------------------------------------


@kb_bp.route("/api/kb/feedback", methods=["POST"])
def update_feedback():
    """Update outcome feedback for KB entries used in an application.

    Request body:
        application_id: int (required)
        outcome: str (required) — "interview", "rejected", or "no_response"
    """
    db = _get_db()
    data = request.get_json(silent=True)
    if not data:
        abort(400, description=t("errors.invalid_request"))

    app_id = data.get("application_id")
    outcome = data.get("outcome")

    if not app_id or not isinstance(app_id, int):
        abort(400, description=t("errors.invalid_request"))

    valid_outcomes = {"interview", "rejected", "no_response"}
    if outcome not in valid_outcomes:
        abort(400, description=t("errors.invalid_request"))

    updated = db.update_kb_outcome(app_id, outcome)

    return jsonify({
        "success": True,
        "updated": updated,
    })


@kb_bp.route("/api/kb/effectiveness", methods=["GET"])
def kb_effectiveness():
    """Return KB entries ranked by effectiveness score."""
    db = _get_db()
    limit = request.args.get("limit", 50, type=int)
    entries = db.get_kb_effectiveness(limit=limit)
    return jsonify(entries)


# ---------------------------------------------------------------------------
# ATS Scoring
# ---------------------------------------------------------------------------


@kb_bp.route("/api/kb/ats-score", methods=["POST"])
def ats_score():
    """Score KB entries against a JD for ATS compatibility.

    Request body:
        jd_text: str (required)
        platform: str (optional — greenhouse/lever/workday/ashby/icims/taleo)
        entry_ids: list[int] (optional — if omitted, uses all active entries)
    """
    db = _get_db()
    data = request.get_json(silent=True)
    if not data or not data.get("jd_text"):
        abort(400, description=t("errors.invalid_request"))

    jd_text = data["jd_text"]
    platform = data.get("platform", "default")
    entry_ids = data.get("entry_ids")

    from core.ats_profiles import get_weights
    from core.ats_scorer import score_ats

    # Get entries
    if entry_ids:
        entries = db.get_kb_entries_by_ids(entry_ids)
    else:
        entries = db.get_kb_entries(active_only=True, limit=2000)

    if not entries:
        abort(400, description=t("kb.entries_empty"))

    weights = get_weights(platform)
    result = score_ats(jd_text, entries, weights)
    result["platform"] = platform

    return jsonify(result)


@kb_bp.route("/api/kb/ats-profiles", methods=["GET"])
def ats_profiles():
    """List available ATS platform profiles."""
    from core.ats_profiles import list_profiles

    return jsonify({"profiles": list_profiles()})


# ---------------------------------------------------------------------------
# KB entries CRUD
# ---------------------------------------------------------------------------


@kb_bp.route("/api/kb/stats", methods=["GET"])
def get_stats():
    """Return KB statistics (counts by category)."""
    db = _get_db()
    stats = db.get_kb_stats()
    return jsonify(stats)


@kb_bp.route("/api/kb", methods=["GET"])
def list_entries():
    """List KB entries with optional filtering."""
    db = _get_db()

    category = request.args.get("category")
    search = request.args.get("search")
    limit = min(int(request.args.get("limit", 100)), 500)
    offset = int(request.args.get("offset", 0))

    entries = db.get_kb_entries(
        category=category,
        active_only=True,
        search=search,
        limit=limit,
        offset=offset,
    )

    return jsonify({"entries": entries, "count": len(entries)})


@kb_bp.route("/api/kb/<int:entry_id>", methods=["GET"])
def get_entry(entry_id: int):
    """Get a single KB entry."""
    db = _get_db()
    entry = db.get_kb_entry(entry_id)
    if entry is None:
        abort(404, description=t("errors.not_found"))
    return jsonify(entry)


@kb_bp.route("/api/kb/<int:entry_id>", methods=["PUT"])
def update_entry(entry_id: int):
    """Update a KB entry's text, subsection, job_types, or tags."""
    db = _get_db()
    data = request.get_json(silent=True)
    if not data:
        abort(400, description=t("errors.invalid_request"))

    updated = db.update_kb_entry(
        entry_id=entry_id,
        text=data.get("text"),
        subsection=data.get("subsection"),
        role_id=data.get("role_id"),
        job_types=data.get("job_types"),
        tags=data.get("tags"),
    )

    if not updated:
        abort(404, description=t("errors.not_found"))

    return jsonify({"success": True})


@kb_bp.route("/api/kb/<int:entry_id>", methods=["DELETE"])
def delete_entry(entry_id: int):
    """Soft-delete a KB entry."""
    db = _get_db()
    deleted = db.soft_delete_kb_entry(entry_id)
    if not deleted:
        abort(404, description=t("errors.not_found"))

    return jsonify({"success": True})


# ---------------------------------------------------------------------------
# Documents list
# ---------------------------------------------------------------------------


@kb_bp.route("/api/kb/documents", methods=["GET"])
def list_documents():
    """List all uploaded documents."""
    db = _get_db()
    docs = db.get_uploaded_documents()
    return jsonify({"documents": docs})


# ---------------------------------------------------------------------------
# Resume presets (TASK-030 M7)
# ---------------------------------------------------------------------------


@kb_bp.route("/api/kb/presets", methods=["GET"])
def list_presets():
    """List all saved resume presets."""
    db = _get_db()
    presets = db.get_presets()
    return jsonify({"presets": presets})


@kb_bp.route("/api/kb/presets", methods=["POST"])
def create_preset():
    """Create a new resume preset.

    Request body:
        name: str (required)
        entry_ids: list[int] (required)
        template: str (optional — classic/modern/academic/minimal)
    """
    db = _get_db()
    data = request.get_json(silent=True)
    if not data or not data.get("name") or not data.get("entry_ids"):
        abort(400, description=t("errors.invalid_request"))

    name = str(data["name"]).strip()
    entry_ids = data["entry_ids"]
    if not isinstance(entry_ids, list) or not all(isinstance(i, int) for i in entry_ids):
        abort(400, description=t("errors.invalid_request"))

    template = data.get("template", "classic")
    entry_ids_json = json.dumps(entry_ids)

    preset_id = db.save_preset(name=name, entry_ids=entry_ids_json, template=template)
    preset = db.get_preset(preset_id)

    return jsonify(preset), 201


@kb_bp.route("/api/kb/presets/<int:preset_id>", methods=["PUT"])
def update_preset(preset_id: int):
    """Update a resume preset."""
    db = _get_db()
    data = request.get_json(silent=True)
    if not data:
        abort(400, description=t("errors.invalid_request"))

    entry_ids = data.get("entry_ids")
    entry_ids_json = None
    if entry_ids is not None:
        if not isinstance(entry_ids, list) or not all(isinstance(i, int) for i in entry_ids):
            abort(400, description=t("errors.invalid_request"))
        entry_ids_json = json.dumps(entry_ids)

    updated = db.update_preset(
        preset_id=preset_id,
        name=data.get("name"),
        entry_ids=entry_ids_json,
        template=data.get("template"),
    )
    if not updated:
        abort(404, description=t("errors.not_found"))

    return jsonify({"success": True})


@kb_bp.route("/api/kb/presets/<int:preset_id>", methods=["DELETE"])
def delete_preset(preset_id: int):
    """Delete a resume preset."""
    db = _get_db()
    deleted = db.delete_preset(preset_id)
    if not deleted:
        abort(404, description=t("errors.not_found"))

    return jsonify({"success": True})


# ---------------------------------------------------------------------------
# Resume preview
# ---------------------------------------------------------------------------


@kb_bp.route("/api/kb/preview", methods=["POST"])
def preview_resume():
    """Preview a resume assembled from KB entries via LLM generation.

    The LLM is strictly instructed to use ONLY the provided KB data.

    Request body:
        template: str (ignored for LLM generation, kept for compatibility)
        entry_ids: list[int] (optional — if omitted, auto-select from JD)
        jd_text: str (required — for tailoring and auto-selection scoring)
    """
    db = _get_db()
    data = request.get_json(silent=True)
    if not data:
        abort(400, description=t("errors.invalid_request"))

    entry_ids = data.get("entry_ids")
    jd_text = data.get("jd_text", "")

    if not jd_text:
        abort(400, description=t("errors.invalid_request"))

    from core.ai_engine import check_ai_available, generate_resume_from_kb
    from core.knowledge_base import KnowledgeBase
    from core.resume_assembler import _build_context, _select_entries
    from core.resume_renderer import render_resume_to_pdf
    from core.resume_scorer import score_kb_entries

    kb = KnowledgeBase(db)

    # Get profile and LLM config
    app_config = load_config()
    llm_config = app_config.llm if app_config else None
    if not check_ai_available(llm_config):
        abort(400, description="No AI provider configured. Add an API key in Settings.")

    profile_cfg = app_config.profile if app_config else None
    profile = {
        "name": getattr(profile_cfg, "full_name", "") or "",
        "email": getattr(profile_cfg, "email", "") or "",
        "phone": getattr(profile_cfg, "phone_full", "") or "",
        "location": getattr(profile_cfg, "location", "") or "",
        "linkedin_url": getattr(profile_cfg, "linkedin_url", "") or "",
    }

    if entry_ids:
        # Use specific entries
        entries = db.get_kb_entries_by_ids(entry_ids)
        selected: dict[str, list[dict]] = {}
        for e in entries:
            cat = e.get("category", "experience")
            selected.setdefault(cat, []).append(e)
    else:
        # Auto-select via scoring
        all_entries = kb.get_all_entries(active_only=True, limit=2000)
        if not all_entries:
            abort(400, description=t("kb.entries_empty"))
        reuse_cfg = app_config.resume_reuse if app_config else None
        scored = score_kb_entries(jd_text, all_entries, reuse_cfg)
        if not scored:
            abort(400, description=t("kb.entries_empty"))
        from config.settings import ResumeReuseConfig
        selected_result = _select_entries(scored, reuse_cfg or ResumeReuseConfig())
        if selected_result is None:
            abort(400, description=t("kb.entries_empty"))
        selected = selected_result

    # Build structured context and generate via LLM
    context = _build_context(profile, selected)

    try:
        resume_md = generate_resume_from_kb(context, jd_text, llm_config)
    except RuntimeError as e:
        logger.error("LLM generation failed in preview: %s", e)
        abort(500, description=f"AI generation failed: {e}")

    # Render markdown to PDF via ReportLab
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        render_resume_to_pdf(resume_md, tmp_path)
        pdf_bytes = tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)

    from flask import Response

    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": "inline; filename=preview_resume.pdf"},
    )


# ---------------------------------------------------------------------------
# Custom LaTeX Template Management
# ---------------------------------------------------------------------------


@kb_bp.route("/api/templates", methods=["GET"])
def list_templates():
    """List all templates — built-in + custom."""
    db = _get_db()
    from core.latex_compiler import AVAILABLE_TEMPLATES

    built_in = [
        {"name": name, "type": "built-in", "is_default": False}
        for name in AVAILABLE_TEMPLATES
    ]
    custom = db.get_custom_templates()
    custom_list = [
        {
            "id": t["id"],
            "name": t["name"],
            "description": t.get("description", ""),
            "type": "custom",
            "is_default": bool(t["is_default"]),
            "created_at": t["created_at"],
        }
        for t in custom
    ]
    # Check if any custom is default; if so, mark built-in accordingly
    has_custom_default = any(c["is_default"] for c in custom_list)
    if not has_custom_default:
        # Mark "classic" as implicit default
        for b in built_in:
            if b["name"] == "classic":
                b["is_default"] = True
    return jsonify({"templates": built_in + custom_list})


@kb_bp.route("/api/templates", methods=["POST"])
def upload_template():
    """Upload a custom LaTeX template (.tex file or raw text)."""
    db = _get_db()

    # Accept either file upload or JSON body
    if request.content_type and "multipart/form-data" in request.content_type:
        file = request.files.get("file")
        if not file or not file.filename:
            abort(400, description=t("errors.invalid_request"))
        name = request.form.get("name", "").strip()
        if not name:
            name = Path(file.filename).stem
        description = request.form.get("description", "").strip()
        is_default = request.form.get("is_default", "false").lower() == "true"
        tex_content = file.read().decode("utf-8", errors="replace")
    else:
        data = request.get_json(silent=True)
        if not data or not data.get("tex_content"):
            abort(400, description=t("errors.invalid_request"))
        name = data.get("name", "").strip()
        if not name:
            abort(400, description=t("errors.invalid_request"))
        description = data.get("description", "").strip()
        is_default = bool(data.get("is_default", False))
        tex_content = data["tex_content"]

    # Validate it's actually LaTeX
    if "\\documentclass" not in tex_content and "\\begin{document}" not in tex_content:
        abort(400, description="Invalid LaTeX template — must contain \\documentclass or \\begin{document}")

    template_id = db.save_custom_template(
        name=name,
        tex_content=tex_content,
        description=description,
        is_default=is_default,
    )
    return jsonify({"id": template_id, "name": name, "message": "Template saved"}), 201


@kb_bp.route("/api/templates/<int:template_id>", methods=["GET"])
def get_template(template_id: int):
    """Get a custom template's full content."""
    db = _get_db()
    tmpl = db.get_custom_template(template_id)
    if not tmpl:
        abort(404, description=t("errors.template_not_found"))
    return jsonify(tmpl)


@kb_bp.route("/api/templates/<int:template_id>", methods=["PUT"])
def update_template(template_id: int):
    """Update a custom template."""
    db = _get_db()
    data = request.get_json(silent=True)
    if not data:
        abort(400, description=t("errors.invalid_request"))

    existing = db.get_custom_template(template_id)
    if not existing:
        abort(404, description=t("errors.template_not_found"))

    tex_content = data.get("tex_content", existing["tex_content"])
    name = data.get("name", existing["name"]).strip()
    description = data.get("description", existing.get("description", "")).strip()
    is_default = data.get("is_default", existing["is_default"])

    db.save_custom_template(
        name=name,
        tex_content=tex_content,
        description=description,
        is_default=bool(is_default),
    )
    return jsonify({"message": "Template updated"})


@kb_bp.route("/api/templates/<int:template_id>/default", methods=["PUT"])
def set_template_default(template_id: int):
    """Set a custom template as default."""
    db = _get_db()
    if not db.set_default_template(template_id):
        abort(404, description=t("errors.template_not_found"))
    return jsonify({"message": "Default template updated"})


@kb_bp.route("/api/templates/<int:template_id>", methods=["DELETE"])
def delete_template(template_id: int):
    """Delete a custom template."""
    db = _get_db()
    if not db.delete_custom_template(template_id):
        abort(404, description=t("errors.template_not_found"))
    return jsonify({"message": "Template deleted"})


# PHASE25M_POLICY_REVIEW_API
@kb_bp.route(
    "/api/kb/application/employer-policy",
    methods=["GET", "POST"]
)
def professional_employer_policy_review():
    """Review one server-observed application; never submit."""

    from core.operations import LOCK, read_queue, save_queue
    from core.professional_employer_policy import (
        POLICY_ALLOWED,
        POLICY_RESTRICTED,
        EmployerPolicyRegistry,
    )

    root = Path(get_data_dir()).resolve()

    personal = (
        Path.home() / ".autoapply/profiles/personal"
    ).resolve()

    if root != personal:
        return jsonify(error="Personal profile required"), 403

    if request.method == "POST":

        if not request.is_json:
            return jsonify(error="JSON required"), 415

        if request.headers.get("Origin") != request.host_url.rstrip("/"):
            return jsonify(error="Same-origin request required"), 403

        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return jsonify(error="Invalid request"), 400

    else:
        data = {"packet_id": request.args.get("packet_id")}

    packet_id = data.get("packet_id")

    if not isinstance(packet_id, str) or not packet_id:
        return jsonify(error="Choose an application"), 400

    registry = EmployerPolicyRegistry(root)

    with LOCK:

        queue = read_queue(root)

        packet = next(
            (
                row for row in queue.get("jobs", [])
                if row.get("id") == packet_id
            ),
            None
        )

        if packet is None:
            return jsonify(error="Application not found"), 404

        observed = packet.get("automatic_inspection") or {}

        url = (
            packet.get("original_employer_url")
            or packet.get("public_form_inspection", {}).get("url")
            or packet.get("job", {}).get("apply_url")
        )

        if not registry.valid_url(url):
            return jsonify(error="Employer URL unverified"), 409

        try:
            digest = registry.form_digest(observed)
        except (ValueError, TypeError, AttributeError):
            return jsonify(
                error="Inspect the employer form first"
            ), 409

        inspected_url = observed.get("url")

        reviewable = (
            observed.get("complete") is True
            and observed.get("application_form") is True
            and inspected_url == url
            and not observed.get("challenge_active")
            and not observed.get("expired")
            and not registry.explicit_restriction(observed)
        )

        if request.method == "GET":

            return jsonify(
                packet_id=packet_id,
                url=url,
                form_digest=digest,
                status=registry.resolve(url, observed),
                reviewable=reviewable,
                explicitly_restricted=registry.explicit_restriction(
                    observed
                ),
                questions=[
                    str(field.get("label", ""))[:1000]
                    for field in observed.get("fields", [])
                    if isinstance(field, dict)
                ],
                application_approved=False,
                submission_performed=False
            )

        if data.get("confirmed") is not True:
            return jsonify(error="Explicit confirmation required"), 400

        if data.get("form_digest") != digest:
            return jsonify(
                error="Application changed; refresh your review"
            ), 409

        action = data.get("action")

        try:

            if action == "revoke":

                registry.revoke(url, confirmed=True)

            elif action == "record":

                decision = data.get("decision")
                evidence = data.get("policy_text")

                if decision not in {
                    POLICY_ALLOWED,
                    POLICY_RESTRICTED
                }:
                    raise ValueError("Invalid policy decision")

                if decision == POLICY_ALLOWED:

                    if not reviewable:
                        raise PermissionError(
                            "Complete exact-URL inspection required"
                        )

                    if data.get("reviewed_complete_policy") is not True:
                        raise PermissionError(
                            "Review the complete employer policy first"
                        )

                if (
                    not isinstance(evidence, str)
                    or not 20 <= len(evidence.strip()) <= 12000
                ):
                    raise ValueError(
                        "Provide the relevant employer policy evidence"
                    )

                registry.record(
                    url,
                    observed,
                    evidence,
                    decision,
                    confirmed=True
                )

            else:
                raise ValueError("Unknown policy action")

        except (ValueError, PermissionError) as exc:
            return jsonify(error=str(exc)), 400

        # A policy change requires fresh application review.
        # Preserve candidate-entered answers and the existing CV.
        for field in packet.get("fields", []):
            field.pop("professional_screening", None)

        packet["application_approved"] = False

        save_queue(root, queue)

        return jsonify(
            saved=True,
            status=registry.resolve(url, observed),
            requires_reinspection=True,
            application_approved=False,
            submission_performed=False
        )
# PHASE27H_PREPARATION_PLAN_ENDPOINT
@kb_bp.get("/api/kb/application/preparation-plan")
@kb_bp.post("/api/kb/application/preparation-plan/cv")
def application_preparation_plan():
    import json
    from pathlib import Path

    from flask import jsonify

    from core.application_preparation_planner import (
        build_preparation_plan,
    )
    from core.job_policy import canonical_job_url
    from core.operations import read_queue

    # PHASE27I_PROFILE_ISOLATION
    personal_root = (
        Path.home() / ".autoapply/profiles/personal"
    ).resolve()

    try:
        root = Path(get_data_dir()).resolve()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        return jsonify({
            "error": "Active profile unavailable",
            "submission_authorized": False,
        }), 503

    if root != personal_root:
        return jsonify({
            "error": "Preparation plan unavailable for this profile",
            "submission_authorized": False,
        }), 403

    try:
        plan = build_preparation_plan(root, target=50)

        evidence_path = (
            root / "rag-validation"
            / "phase27f-public-inspection.json"
        )

        observations = {}

        if evidence_path.is_file():
            evidence = json.loads(
                evidence_path.read_text(encoding="utf-8")
            )

            for item in evidence.get("results", []):
                identity = (
                    str(item.get("request_id")),
                    item.get("url"),
                )

                observations[identity] = item

        packets = {}
        for packet in read_queue(root)["jobs"]:
            url = canonical_job_url(packet["job"]["apply_url"])
            packets.setdefault(url, []).append(packet)
        for item in plan["queue"]:
            identity = (
                str(item.get("request_id")),
                item.get("url"),
            )

            observed = observations.get(identity, {})
            matching = packets.get(canonical_job_url(item.get("url") or ""), [])
            cv_id = item.get("cv_id")
            exact = [packet for packet in matching if not cv_id or packet.get("cv_id") == cv_id]
            item["packet_id"] = exact[0]["id"] if len(exact) == 1 else None

            item["recorded_inspection_status"] = observed.get(
                "status", "NOT_VERIFIED"
            )

            item["recorded_question_count"] = observed.get(
                "question_count", 0
            )

            item["applicant_authored_manual_only"] = (
                observed.get("applicant_authored") is True
                or observed.get("status")
                == "APPLICANT_AUTHORED_MANUAL_ONLY"
            )

            item["ai_answer_generation_allowed"] = False
            item["submission_authorized"] = False

            if item["applicant_authored_manual_only"]:
                item["next_action"] = "MANUAL_APPLICANT_ANSWERS"

            item["can_generate_cv"] = (
                item["next_action"] == "DIAGNOSE_CV_FAILURE"
                and not cv_id
                and not matching
            )

        if request.method == "POST":
            from routes.personalization import connection, enqueue_personalized_cv

            data = request.get_json(silent=True)
            key = data.get("request_id") if isinstance(data, dict) else None
            item = next(
                (row for row in plan["queue"] if row["request_id"] == key and row["can_generate_cv"]),
                None,
            ) if isinstance(key, str) else None
            if item is None:
                return jsonify(error="Choose a CV retry from the current preparation queue"), 409
            with connection() as conn:
                row = conn.execute(
                    "SELECT job_json FROM cv_requests WHERE id=? AND state='review_required' AND COALESCE(cv_id, '')=''",
                    (key,),
                ).fetchone()
            if row is None:
                return jsonify(error="This generation request changed. Refresh the plan."), 409
            job = json.loads(row["job_json"])
            if canonical_job_url(job.get("apply_url", "")) != canonical_job_url(item["url"]):
                return jsonify(error="The employer URL changed. Review the job in CV Studio."), 409
            return enqueue_personalized_cv(job)

        plan["applicant_authored_count"] = sum(
            item["applicant_authored_manual_only"]
            for item in plan["queue"]
        )

        plan["submission_authorized"] = False
        plan["scheduler_activated"] = False

        response = jsonify(plan)
        response.headers["Cache-Control"] = "no-store"
        return response

    except (OSError, ValueError, RuntimeError):
        return jsonify({
            "error": "Preparation plan unavailable",
            "submission_authorized": False,
        }), 503


# PHASE29A_EXTERNAL_REVIEW_API
@kb_bp.get("/api/kb/application/external-review")
def application_external_review():
    import json
    from pathlib import Path
    from urllib.parse import urlsplit

    from flask import jsonify

    from config.settings import get_data_dir
    from core.operations import attachment_valid, read_queue

    try:
        root = Path(get_data_dir()).resolve()
        personal = (
            Path.home() / ".autoapply/profiles/personal"
        ).resolve()

        if root != personal:
            return jsonify({"error": "Profile restricted"}), 403

        report = json.loads(
            (
                root / "rag-validation"
                / "phase28m-external-review-queue.json"
            ).read_text(encoding="utf-8")
        )

        if (
            report.get("phase") != "28M"
            or report.get("applications_submitted") != 0
        ):
            raise ValueError("Invalid review report")

        packets = {
            item["id"]: item
            for item in read_queue(root)["jobs"]
        }

        results = []

        for item in report["results"]:

            url = item["listing_url"]
            parsed = urlsplit(url)

            if (
                parsed.scheme != "https"
                or parsed.hostname not in {
                    "himalayas.app",
                    "www.himalayas.app",
                    "remotive.com",
                    "www.remotive.com",
                }
                or parsed.username
                or parsed.password
                or parsed.port not in (None, 443)
            ):
                continue

            packet = packets.get(item.get("packet_id"))

            results.append({
                "request_id": str(item["request_id"]),
                "title": str(item["title"]),
                "company": str(item["company"]),
                "listing_url": url,
                "resolution_status": item["resolution_status"],
                "next_action": item["next_action"],
                "possible_duplicate": bool(
                    item["possible_duplicate"]
                ),
                "packet_id": packet["id"] if packet else None,
                "cv_attachment_valid": bool(
                    packet and attachment_valid(root, packet)
                ),
                "employer_destination_verified": False,
                "automatic_retry_allowed": False,
                "submission_authorized": False,
            })

        response = jsonify({
            "total_candidates": len(results),
            "possible_duplicates": sum(
                item["possible_duplicate"] for item in results
            ),
            "valid_cv_attachments": sum(
                item["cv_attachment_valid"] for item in results
            ),
            "results": results,
            "submission_authorized": False,
            "automatic_retry_allowed": False,
            "generated_at": report.get("generated_at"),
        })

        response.headers["Cache-Control"] = "no-store"
        return response

    except (OSError, ValueError, KeyError, TypeError):
        return jsonify({
            "error": "External review unavailable"
        }), 503
