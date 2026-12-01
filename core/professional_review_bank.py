
"""Read-only access to curated, unapproved professional drafts."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path


class ProfessionalReviewBank:

    def __init__(self, root):
        self.root = Path(root)
        self.path = (
            self.root / "rag-validation"
            / "phase25m-reviewed-draft-bank.json"
        )

    @staticmethod
    def normalize(text):
        return " ".join(text.lower().split()).rstrip("?.")

    def prepare(
        self,
        question,
        employer_policy="unknown",
        applicant_authored=False,
        max_length=None,
    ):
        if (
            employer_policy != "reviewed_no_restriction"
            or applicant_authored
            or not self.path.is_file()
        ):
            return None

        try:
            rows = json.loads(
                self.path.read_text(encoding="utf-8")
            )

            if not isinstance(rows, list):
                return None

            matches = [
                row for row in rows
                if isinstance(row, dict)
                and isinstance(row.get("question"), str)
                and self.normalize(row["question"])
                == self.normalize(question)
            ]

            if len(matches) != 1:
                return None

            row = matches[0]

            if (
                row.get("status") != "source_review_required"
                or row.get("approved") is not False
                or row.get("requires_human_review") is not True
                or row.get("automatic_reuse") is not False
                or row.get("employer_policy_authorized") is not False
                or row.get("submission_performed") is not False
            ):
                return None

            draft = row.get("draft_answer")
            refs = row.get("references")

            if (
                not isinstance(draft, str)
                or not draft.strip()
                or len(draft) > 4000
                or not isinstance(refs, list)
                or not refs
            ):
                return None

            if max_length is not None:
                if (
                    type(max_length) is not int
                    or len(draft) > max_length
                ):
                    return None

            database = (self.root / "autoapply.db").resolve()
            verified = []

            with closing(sqlite3.connect(
                database.as_uri() + "?mode=ro",
                uri=True,
            )) as conn:

                conn.row_factory = sqlite3.Row

                for ref in refs:

                    if not isinstance(ref, dict):
                        return None

                    evidence = conn.execute("""
                        SELECT *
                        FROM rag_project_evidence
                        WHERE evidence_id=?
                          AND source_category='cvs'
                          AND verification_status='source_supported_candidate'
                          AND disclosure_policy='draft_review_only'
                          AND automatic_reuse=0
                    """, (ref.get("id"),)).fetchone()

                    if evidence is None:
                        return None

                    expected = {
                        "text": "evidence",
                        "source_id": "source_id",
                        "filename": "filename",
                        "line_start": "line_start",
                        "line_end": "line_end",
                    }

                    if any(
                        ref.get(key) != evidence[column]
                        for key, column in expected.items()
                    ):
                        return None

                    verified.append(dict(ref))

            return {
                "status": "source_review_required",
                "draft_answer": draft,
                "references": verified,
                "warnings": [
                    "Curated draft, not an approved answer.",
                    "Source references checked; claims require human review.",
                    *row.get("review_notes", []),
                ],
                "requires_human_review": True,
                "automatic_reuse": False,
                "submission_performed": False,
                "selection_method": "curated_review_bank",
            }

        except (
            OSError, ValueError, TypeError,
            KeyError, sqlite3.Error
        ):
            return None
