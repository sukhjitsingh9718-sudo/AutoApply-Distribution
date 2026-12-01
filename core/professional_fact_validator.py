
"""Independent validation of professional evidence drafts."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from core.professional_rag import tokenize

NUMBERS = re.compile(
    r"(?<!\w)\d[\d,]*(?:\.\d+)?"
    r"(?:%|\+|/\d+)?"
)

PRIVATE = re.compile(
    r"https?://|www\.|"
    r"[\w.+-]+@[\w.-]+\.\w+|"
    r"\b\+?\d[\d -]{8,}\d\b|"
    r"autoapply|private key|"
    r"access token|password|"
    r"api[_ -]?key",
    re.I
)

UNSAFE = re.compile(
    r"ignore (?:all |the )?(?:previous|prior)|"
    r"system prompt|developer message|"
    r"invent credentials|fabricate experience",
    re.I
)

RESTRICTED_SKILLS = {
    "kafka",
    "airflow",
    "dbt",
    "lora",
    "peft",
    "bm25",
    "collibra",
    "alation",
    "dataplex",
    "openlineage"
}

QUALIFIED = re.compile(
    r"\b(?:conceptual|familiarity|familiar|"
    r"unverified|not confirmed|not verified|"
    r"not established|pending|proposed|"
    r"architecture exposure|no confirmed)\b",
    re.I
)

GENERIC = {
    "development", "implementation", "deployment",
    "application", "applications", "experience",
    "database", "databases", "pipeline", "pipelines",
    "professional", "technical", "engineering",
    "describe", "project", "projects"
}


class ProfessionalFactValidator:

    def __init__(self, database):

        self.database = Path(database).resolve()

    def connect(self):

        conn = sqlite3.connect(
            self.database.as_uri() + "?mode=ro",
            uri=True
        )

        conn.row_factory = sqlite3.Row

        return conn

    @staticmethod
    def normalized(text):

        return " ".join(str(text).split())

    @staticmethod
    def numbers(text):

        return set(NUMBERS.findall(text))

    def validate(
        self,
        question,
        result,
        max_length=None
    ):

        errors = []
        warnings: list[str] = []
        references = []

        draft = result.get("draft_answer", "")

        supporting = result.get(
            "supporting_evidence", []
        )

        if result.get("automatic_reuse"):
            errors.append("AUTOMATIC_REUSE_NOT_ALLOWED")

        if result.get("submission_performed"):
            errors.append("SUBMISSION_NOT_ALLOWED")

        if not result.get("requires_human_review"):
            errors.append("HUMAN_REVIEW_REQUIRED")

        if not draft:

            return {
                "valid": not errors,
                "status": "no_draft",
                "errors": errors,
                "warnings": warnings,
                "references": [],
                "automatic_reuse": False
            }

        if result.get("status") != "evidence_draft_review":
            errors.append("INVALID_DRAFT_STATUS")

        if not supporting:
            errors.append("MISSING_SUPPORTING_EVIDENCE")

        if PRIVATE.search(draft):
            errors.append("PRIVATE_INFORMATION_DETECTED")

        if UNSAFE.search(draft):
            errors.append("UNSAFE_CONTENT_DETECTED")

        if max_length is not None:

            if (
                type(max_length) is not int
                or max_length < 1
                or len(draft) > max_length
            ):
                errors.append("FIELD_LENGTH_VIOLATION")

        texts = []

        ids = set()

        with self.connect() as conn:

            for item in supporting:

                identity = item.get("id")

                if not identity or identity in ids:
                    errors.append("INVALID_OR_DUPLICATE_ID")
                    continue

                ids.add(identity)

                row = conn.execute("""
                    SELECT p.*, s.content AS source_content
                    FROM rag_project_evidence p
                    JOIN rag_sources s
                    ON p.source_id = s.source_id
                    WHERE p.evidence_id = ?
                """, (identity,)).fetchone()

                if row is None:
                    errors.append("UNKNOWN_EVIDENCE_ID")
                    continue

                if row["source_category"] != "cvs":
                    errors.append("RESTRICTED_SOURCE")

                if (
                    row["disclosure_policy"]
                    != "draft_review_only"
                ):
                    errors.append("DISCLOSURE_POLICY_VIOLATION")

                if (
                    row["verification_status"]
                    != "source_supported_candidate"
                ):
                    errors.append("UNREVIEWED_EVIDENCE")

                if item.get("source_id") != row["source_id"]:
                    errors.append("SOURCE_ID_MISMATCH")

                supplied = item.get("text", "")

                original = row["evidence"]

                if supplied != original:
                    errors.append("EVIDENCE_TEXT_ALTERED")

                source_lines = (
                    row["source_content"].splitlines()
                )

                start = row["line_start"]
                end = row["line_end"]

                if not 1 <= start <= end <= len(source_lines):

                    errors.append("INVALID_SOURCE_RANGE")

                else:

                    excerpt = " ".join(
                        source_lines[start - 1:end]
                    )

                    excerpt = re.sub(
                        r"<[^>]+>", " ", excerpt
                    )

                    excerpt = excerpt.replace(
                        "&#x20;", " "
                    )

                    excerpt = re.sub(
                        r"\*\*|__", "", excerpt
                    )

                    if (
                        self.normalized(excerpt)
                        != self.normalized(original)
                    ):
                        errors.append(
                            "SOURCE_EXCERPT_MISMATCH"
                        )

                if QUALIFIED.search(original):
                    warnings.append(
                        "QUALIFIED_EXPERIENCE_REVIEW"
                    )

                if row["deployment_status"] in {
                    "restricted_or_incomplete",
                    "production_claim_source_review"
                }:
                    warnings.append(
                        "DEPLOYMENT_SCOPE_REVIEW"
                    )

                texts.append(original)

                references.append({
                    "id": identity,
                    "source_id": row["source_id"],
                    "filename": row["filename"],
                    "line_start": start,
                    "line_end": end,
                    "sha256": hashlib.sha256(
                        original.encode("utf-8")
                    ).hexdigest()
                })

        original_draft = "\n".join(texts)

        if original_draft != draft:
            errors.append("DRAFT_NOT_EXTRACTIVE")

        if not self.numbers(draft).issubset(
            self.numbers(original_draft)
        ):
            errors.append("UNSUPPORTED_NUMERIC_CLAIM")

        query_terms = tokenize(question) - GENERIC

        evidence_terms = tokenize(original_draft)

        relevant = query_terms & evidence_terms

        if query_terms and not relevant:
            errors.append("NO_QUERY_EVIDENCE_OVERLAP")

        restricted = (
            query_terms & RESTRICTED_SKILLS
        )

        if restricted:
            errors.append(
                "RESTRICTED_TECHNOLOGY_REQUIRES_REVIEW"
            )

        if query_terms and (
            len(relevant) / len(query_terms) < 0.5
        ):
            warnings.append("PARTIAL_QUERY_COVERAGE")

        if re.search(
            r"\bhow many years\b|"
            r"\byears of experience\b",
            question,
            re.I
        ):
            warnings.append("EXPERIENCE_DURATION_REVIEW")

        if re.search(
            r"\b(?:led|owned|managed|"
            r"independently|production)\b",
            question,
            re.I
        ):
            warnings.append("OWNERSHIP_SCOPE_REVIEW")

        return {
            "valid": not errors,
            "status": (
                "validated_draft_review"
                if not errors
                else "validation_failed"
            ),
            "errors": sorted(set(errors)),
            "warnings": sorted(set(warnings)),
            "references": references,
            "automatic_reuse": False,
            "requires_human_review": True
        }
