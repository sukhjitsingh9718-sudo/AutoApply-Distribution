"""Durable, source-referenced local CV generation used by the existing pipeline."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

from core.ats_scorer import score_ats
from core.jd_analyzer import analyze_jd
from core.personalized_renderer import markdown, render
from core.resume_parser import parse_resume_md

_GATE = threading.Lock()
SCHEMA = """CREATE TABLE IF NOT EXISTS cv_generation (
 id TEXT PRIMARY KEY, job_url TEXT NOT NULL, state TEXT NOT NULL,
 started REAL NOT NULL, note TEXT, directory TEXT, application_id INTEGER,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"""


class GenerationBusy(RuntimeError):
    pass


def _connect(db):
    connection = db._connect()
    connection.executescript(SCHEMA)
    return connection


def verified_facts(profile) -> list[dict]:
    facts = [fact.model_dump() for fact in profile.master_facts if fact.verified]
    if not facts:
        raise ValueError("Verify source facts in Personal setup before personalization")
    if len({fact["id"] for fact in facts}) != len(facts):
        raise ValueError("Source fact IDs must be unique")
    return facts


def select_facts(facts: list[dict], ids: list[str]) -> list[dict]:
    mapping = {fact["id"]: fact for fact in facts}
    if not ids or len(ids) != len(set(ids)) or any(i not in mapping for i in ids):
        raise ValueError("Unsupported source-fact selection")
    # Complete employment blocks retain employers, dates and verified achievements.
    mandatory = [
        fact["id"]
        for fact in facts
        if fact["section"] in ("experience", "education", "certification")
    ]
    ordered = list(dict.fromkeys(mandatory + ids))
    return [mapping[i] for i in ordered]


def rules(facts: list[dict], description: str) -> list[str]:
    analysis = analyze_jd(description)
    words = set(analysis.get("keywords", []) + analysis.get("tech_terms", []))
    return [
        fact["id"]
        for fact in sorted(
            facts,
            key=lambda fact: sum(word.lower() in fact["text"].lower() for word in words),
            reverse=True,
        )
    ]


def list_queue(db) -> list[dict]:
    with _connect(db) as conn:
        rows = conn.execute(
            "SELECT * FROM cv_generation ORDER BY started DESC LIMIT 100"
        ).fetchall()
    return [dict(row) for row in rows]


def personalization_quality(text, composition, db, job_url):
    """Do not certify unchanged or cross-job duplicate drafts as personalization."""
    if composition is None:
        return {"mode": "legacy_selection", "ready_for_preparation": True, "reasons": []}
    comparison = composition["comparison"]
    meaningful = comparison.get("meaningful_evidence_focus", bool(composition.get("provenance")))
    duplicates = []
    from core.job_policy import canonical_job_url

    digest = hashlib.sha256(text.encode()).hexdigest()
    for previous in list_queue(db):
        if (
            previous["state"] != "complete"
            or canonical_job_url(previous["job_url"]) == canonical_job_url(job_url)
            or not previous["directory"]
        ):
            continue
        path = Path(previous["directory"]) / "resume.md"
        if (
            path.is_file()
            and hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest() == digest
        ):
            duplicates.append(previous["id"])
    reasons = []
    if composition.get("review_required"):
        reasons.append("Requirement evidence and selected achievements require manual approval")
    if composition.get("facts_validated") is not True:
        reasons.append("Factual validation did not pass")
    if not meaningful or not comparison.get("content_changed"):
        reasons.append("Meaningful job-specific evidence focus was not demonstrated")
    if duplicates:
        reasons.append(
            "Identical factual CV exists for a different listing; role-specific review required"
        )
    return {
        "mode": "grounded",
        "ready_for_preparation": not reasons,
        "reasons": reasons,
        "duplicate_generation_ids": duplicates,
        "factual_validation_passed": composition.get("facts_validated") is True,
    }


def generate_cv(scored, config, db, stopped=lambda: False, ordered_ids=None) -> dict:
    if not scored.pass_filter:
        raise ValueError("Job must pass suitability and eligibility before generation")
    if stopped():
        raise ValueError("Generation stopped")
    facts = verified_facts(config.profile)
    settings = config.personalization
    identity = {
        "version": 8,
        "job": vars(scored.raw),
        "profile": config.profile.model_dump(),
        "settings": settings.model_dump(),
        "selection": ordered_ids,
    }
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    from config.settings import get_data_dir
    from core.filesystem import native_path

    directory = Path(native_path(get_data_dir() / "profile/resumes/personalized" / key))
    with _connect(db) as conn:
        row = conn.execute("SELECT * FROM cv_generation WHERE id=?", (key,)).fetchone()
        if row and row["state"] == "complete":
            try:
                report = json.loads((directory / "generation.json").read_text(encoding="utf-8"))
                if all(
                    hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest
                    for name, digest in report["sha256"].items()
                ):
                    return dict(report, directory=str(directory), cached=True)
            except (OSError, ValueError, KeyError):
                raise ValueError(
                    "Cached artifacts changed; restore the exact backup or revise source facts"
                ) from None
            raise ValueError("Cached artifact integrity failed; manual recovery required")
        conn.execute(
            "INSERT OR IGNORE INTO cv_generation(id,job_url,state,started) VALUES (?,?,'queued',?)",
            (key, scored.raw.apply_url, time.time()),
        )
    if not _GATE.acquire(blocking=False):
        raise GenerationBusy("Generation queued; another CV is running. Retry when complete")
    try:
        with _connect(db) as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = time.time()
            # An abandoned lease can be recovered after the bounded request timeout.
            conn.execute(
                "UPDATE cv_generation SET state='interrupted',note='Expired generation lease; retry permitted' WHERE state='running' AND started<?",
                (now - 360,),
            )
            if conn.execute("SELECT COUNT(*) FROM cv_generation WHERE state='running'").fetchone()[
                0
            ]:
                raise GenerationBusy("Another generation process is active")
            used = conn.execute(
                "SELECT COUNT(*) FROM cv_generation WHERE state IN ('running','complete','failed') "
                "AND date(started,'unixepoch','+05:30')=date('now','+05:30')"
            ).fetchone()[0]
            if used >= settings.daily_limit:
                raise ValueError("Daily CV generation limit reached")
            conn.execute(
                "UPDATE cv_generation SET state='running',started=?,note=NULL WHERE id=?",
                (now, key),
            )
        start = time.perf_counter()
        ids = rules(facts, scored.raw.description)
        method = "rules"
        fallback = None
        metrics: dict = {}
        composition = None
        composed = None
        if settings.pipeline in {"grounded", "sections", "hybrid"} and ordered_ids is None:
            if settings.pipeline == "hybrid":
                from core.hybrid_cv import compose as compose_hybrid

                composed, composition = compose_hybrid(
                    facts, scored.raw.description, settings, stopped,
                    get_data_dir() / "profile/resumes/retrieval-cache/embeddings",
                )
            elif settings.pipeline == "sections":
                from core.section_rewrite import compose as compose_sections

                composed, composition = compose_sections(
                    facts, scored.raw.description, settings, stopped,
                    get_data_dir() / "profile/resumes/section-cache",
                )
            else:
                from core.grounded_cv import compose

                composed, composition = compose(facts, scored.raw.description, settings, stopped)
            method = composition["engine"]
            fallback = composition["fallback"]
            metrics = composition["metrics"]
        elif ordered_ids is not None:
            ids = ordered_ids
            method = "reviewed_selection"
        elif settings.mode == "local_ai":
            from core.ollama import LocalModelMemoryPressure, rank_facts

            try:
                by_id = {fact["id"]: fact for fact in facts}
                # Complete career/education/certifications are mandatory below;
                # do not spend model time ranking facts it cannot omit or rewrite.
                optional = [
                    i
                    for i in ids
                    if by_id[i]["section"] not in ("experience", "education", "certification")
                ]
                chosen = (optional or ids)[:6]
                # Long source hashes waste output tokens. Keep immutable IDs in
                # storage, but give the local model short, request-scoped aliases.
                aliases = {f"f{index}": i for index, i in enumerate(chosen)}
                candidates = [
                    {"id": alias, "section": by_id[i]["section"], "text": by_id[i]["text"][:120]}
                    for alias, i in aliases.items()
                ]
                ids, metrics = rank_facts(
                    candidates,
                    scored.raw.description[:700],
                    settings.model,
                    settings.timeout_seconds,
                    compact=True,
                )
                ids = [aliases[i] for i in ids]
                select_facts(facts, ids)  # deterministic validation before trusting model output
                method = "ollama"
            except LocalModelMemoryPressure:
                ids = rules(facts, scored.raw.description)
                fallback = "Cold local model exceeds available RAM; verified rule selection used"
            except (ValueError, RuntimeError, TypeError, KeyError):
                ids = rules(facts, scored.raw.description)
                fallback = "Local model unavailable or invalid output; verified rule selection used"
        if stopped():
            raise ValueError("Generation stopped before rendering")
        selected = composed if composed is not None else select_facts(facts, ids)
        rendered = render(config.profile, selected, directory, settings)
        if stopped():
            raise ValueError("Generation stopped; result not queued for applications")
        # Reuse the existing parser and ATS scorer; generated content never auto-enters the KB.
        ats = score_ats(scored.raw.description, parse_resume_md(rendered["markdown"]))
        original = markdown(config.profile, facts)
        report = {
            "id": key,
            "job_url": scored.raw.apply_url,
            "job_title": scored.raw.title,
            "company": scored.raw.company,
            "method": method,
            "fallback": fallback,
            "source_ids": list(
                dict.fromkeys(
                    [row["source_id"] for row in composition["provenance"]]
                    + [f["id"] for f in selected if f["id"] != "tailored_summary"]
                )
            )
            if composition
            else [f["id"] for f in selected],
            "facts": selected,
            "original": original,
            "personalized": rendered["markdown"],
            "analysis": analyze_jd(scored.raw.description),
            "ats": ats,
            "pages": rendered["pages"],
            "model_metrics": metrics,
            "composition": composition,
            "quality": personalization_quality(
                rendered["markdown"], composition, db, scored.raw.apply_url
            ),
            "engine": {
                "requested": settings.mode,
                "writer": "verified_source_selection"
                if settings.pipeline == "hybrid" and composition
                else "validated_section_writer"
                if settings.pipeline == "sections"
                else "deterministic_evidence_writer"
                if composition
                else "source_fact_renderer",
                "actual": method,
                "model": "nomic-embed-text:v1.5" if method == "semantic_source_retrieval" else settings.model if "ollama" in method else None,
                "attempted_model": "nomic-embed-text:v1.5" if settings.pipeline == "hybrid" and settings.retrieval_mode == "semantic" else settings.model if settings.mode == "local_ai" and settings.pipeline != "hybrid" else None,
                "fallback": fallback,
            },
            "formatting": rendered.get("formatting"),
            "baseline_ats": score_ats(scored.raw.description, parse_resume_md(original)),
            "seconds": round(time.perf_counter() - start, 3),
            "review_required": True,
            "submission_performed": False,
            "sha256": {
                name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
                for name in ("resume.pdf", "resume.docx", "resume.md")
            },
        }
        temporary = directory / "generation.tmp"
        temporary.write_text(json.dumps(report, indent=2), encoding="utf-8")
        from core.filesystem import atomic_replace

        atomic_replace(temporary, directory / "generation.json")
        with _connect(db) as conn:
            conn.execute(
                "UPDATE cv_generation SET state='complete',directory=?,note=? WHERE id=?",
                (str(directory), fallback, key),
            )
        return dict(report, directory=str(directory), cached=False)
    except GenerationBusy:
        # This lease belongs to another process; never alter its state.
        raise
    except Exception as exc:
        with _connect(db) as conn:
            # Never persist exception text containing candidate data or a model response.
            conn.execute(
                "UPDATE cv_generation SET state='failed',note=? WHERE id=? AND state='running'",
                (type(exc).__name__, key),
            )
        raise
    finally:
        _GATE.release()
