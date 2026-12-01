
"""Validated professional screening preparation service."""

from pathlib import Path

from core.professional_answer_engine import ProfessionalAnswerEngine
from core.professional_fact_validator import ProfessionalFactValidator


class ProfessionalAnswerService:

    def __init__(self, profile_root):

        self.root = Path(profile_root).resolve()
        self.database = self.root / "autoapply.db"

        if not self.database.is_file():
            raise FileNotFoundError(
                "Knowledge database missing"
            )

        self.engine = ProfessionalAnswerEngine(
            self.database,
            self.root / "rag-cache/professional-embeddings.db"
        )

        self.validator = ProfessionalFactValidator(
            self.database
        )

    def available(self):
        return self.engine.rag.lexical.available()

    def prepare(
        self,
        question,
        employer_policy="unknown",
        applicant_authored=False,
        max_length=None,
        semantic=False,
        index=None,
        model_call=None
    ):

        result = self.engine.prepare(
            question,
            employer_policy=employer_policy,
            applicant_authored=applicant_authored,
            max_length=max_length,
            semantic=semantic,
            index=index,
            model_call=model_call
        )

        audit = self.validator.validate(
            question,
            result,
            max_length=max_length
        )

        result["validation"] = audit

        if not audit["valid"]:

            result["status"] = "validation_failed"
            result["draft_answer"] = ""
            result["supporting_evidence"] = []

        elif result["draft_answer"]:

            result["status"] = "validated_draft_review"

        result["automatic_reuse"] = False
        result["requires_human_review"] = True
        result["submission_performed"] = False

        return result
