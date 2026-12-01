
"""Independent checks for deterministic structured drafts."""

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path


class ProfessionalStructuredValidator:

    def __init__(self, database):

        self.database = Path(database).resolve()

    @staticmethod
    def result(errors, references=None):

        return {
            "valid": not errors,
            "errors": errors,
            "references": references or [],
            "warnings": [
                "Candidate-confirmed facts require final human review."
            ],
            "automatic_reuse": False,
            "requires_human_review": True
        }

    def validate(self, question, result, max_length=None):

        errors = []

        if result.get("status") != "structured_draft_review":

            return self.result([
                "UNSUPPORTED_DRAFT_TYPE"
            ])

        if (
            result.get("requires_human_review") is not True
            or result.get("automatic_reuse") is not False
            or result.get("submission_performed") is not False
        ):

            return self.result([
                "UNSAFE_REVIEW_FLAGS"
            ])

        draft = result.get("draft_answer")

        if not isinstance(draft, str) or not draft.strip():

            return self.result([
                "MISSING_DRAFT"
            ])

        references = result.get("references")

        if not isinstance(references, list) or len(references) != 1:

            return self.result([
                "INVALID_REFERENCE_COUNT"
            ])

        reference = references[0]

        if not isinstance(reference, dict):

            return self.result([
                "INVALID_REFERENCE"
            ])

        if max_length is not None:

            if (
                type(max_length) is not int
                or max_length < 1
                or len(draft) > max_length
            ):

                return self.result([
                    "FIELD_LENGTH_REVIEW"
                ])

        with closing(sqlite3.connect(
            self.database.as_uri() + "?mode=ro",
            uri=True
        )) as conn:

            conn.row_factory = sqlite3.Row

            row = conn.execute("""
                SELECT *
                FROM rag_facts
                WHERE fact_id=?
                AND superseded=0
                AND verification_status='candidate_reported'
                AND disclosure_policy='draft_review'
            """, (
                reference.get("fact_id"),
            )).fetchone()

        if row is None:

            return self.result([
                "UNKNOWN_OR_RESTRICTED_FACT"
            ])

        if row["field"] != reference.get("field"):

            errors.append("FACT_FIELD_MISMATCH")

        if (
            row["source_reference"]
            != reference.get("source_reference")
        ):

            errors.append("SOURCE_REFERENCE_MISMATCH")

        match = re.fullmatch(
            r"technical_experience\.approximate_years\.(.+)",
            row["field"],
            re.I
        )

        if not match:

            return self.result(
                errors + ["UNSUPPORTED_FACT_SCOPE"]
            )

        technology = match.group(1)

        supported = {
            "python": "Python",
            "sql": "SQL",
            "javascript": "JavaScript",
            "typescript": "TypeScript"
        }

        canonical = supported.get(
            technology.lower()
        )

        if canonical is None:

            return self.result(
                errors + ["UNSUPPORTED_TECHNOLOGY"]
            )

        value = json.loads(row["value_json"])

        if type(value) in {int, float}:

            if not 0 <= value <= 50:

                return self.result([
                    "INVALID_EXPERIENCE_VALUE"
                ])

            duration = str(value)

        elif isinstance(value, str):

            duration = value.strip()

            if not re.fullmatch(
                r"\d+(?:\.\d+)?"
                r"(?:\s*[-\u2013]\s*\d+(?:\.\d+)?)?",
                duration
            ):

                return self.result([
                    "INVALID_EXPERIENCE_VALUE"
                ])

            numbers = [
                float(x)
                for x in re.findall(
                    r"\d+(?:\.\d+)?",
                    duration
                )
            ]

            if (
                any(x > 50 for x in numbers)
                or numbers != sorted(numbers)
            ):

                return self.result([
                    "INVALID_EXPERIENCE_VALUE"
                ])

        else:

            return self.result([
                "INVALID_EXPERIENCE_VALUE"
            ])

        expected = (
            f"Approximately {duration} years "
            f"of experience with {canonical}."
        )

        if draft != expected:

            errors.append("DRAFT_FACT_MISMATCH")

        if not re.search(
            r"(?<![\w+#])"
            + re.escape(canonical)
            + r"(?![\w+#])",
            question,
            re.I
        ):

            errors.append("QUESTION_TECHNOLOGY_MISMATCH")

        if not re.search(
            r"how many years|years of experience|"
            r"years in|how long have",
            question,
            re.I
        ):

            errors.append("QUESTION_SCOPE_MISMATCH")

        if re.search(
            r"production|enterprise|commercial|"
            r"senior engineer|backend engineer|"
            r"frontend engineer|data engineer|"
            r"team lead|schema design|query optimization",
            question,
            re.I
        ):

            errors.append("SPECIALIZED_SCOPE_REVIEW")

        return self.result(
            errors,
            [{
                "fact_id": row["fact_id"],
                "field": row["field"],
                "source_reference": row["source_reference"],
                "kind": "structured_candidate_fact"
            }] if not errors else []
        )
