
"""Operational bridge for validated extractive review drafts."""

from pathlib import Path

from core.professional_combined_answers import CombinedProfessionalAnswers


def abstain(*args, **kwargs):

    return {
        "status": "insufficient_evidence",
        "selected_ids": []
    }


class ProfessionalOperationalBridge:

    def __init__(self, profile_root):

        self.root = Path(profile_root).resolve()
        self.engine = CombinedProfessionalAnswers(
            self.root
        )

        # Disable local generation on this instance.
        setattr(self.engine.extractive.engine, "call_model", abstain)

    def available(self):

        return self.engine.extractive.available()

    @staticmethod
    def blocked(reason):

        return {
            "status": "manual_review",
            "reason": reason,
            "draft_answer": "",
            "references": [],
            "requires_human_review": True,
            "automatic_reuse": False,
            "submission_performed": False,
            "validation": {
                "references": [],
                "warnings": []
            }
        }

    def prepare(
        self,
        question,
        employer_policy="unknown",
        applicant_authored=False,
        max_length=None,
        **kwargs
    ):

        if applicant_authored:
            return self.blocked("applicant_authored")

        if employer_policy != "reviewed_no_restriction":
            return self.blocked("employer_policy_review")

        try:

            result = self.engine.prepare(
                question,
                employer_policy=employer_policy,
                applicant_authored=applicant_authored,
                max_length=max_length,
                allow_synthesis=False,
                extractive_model_call=None
            )

        except Exception as exc:

            return self.blocked(
                "engine_error:" +
                type(exc).__name__ +
                ":" + str(exc)[:200]
            )

        if (
            result.get("requires_human_review") is not True
            or result.get("automatic_reuse") is not False
            or result.get("submission_performed") is not False
        ):

            return self.blocked("unsafe_engine_result")


        # PHASE25M_STRUCTURED_VALIDATION
        if result.get("status") == "structured_draft_review":

            from core.professional_structured_validator import ProfessionalStructuredValidator

            audit = ProfessionalStructuredValidator(
                self.root / "autoapply.db"
            ).validate(
                question,
                result,
                max_length=max_length
            )

            if audit.get("valid") is not True:

                return self.blocked(
                    "structured_validation_failed"
                )

            result = dict(result)
            result["status"] = "validated_draft_review"
            result["validation"] = audit
            result["references"] = audit["references"]
            result["selection_method"] = (
                "structured_candidate_fact_review"
            )

            return result


        # PHASE25M_QUALIFIED_FACT_VALIDATION
        if result.get("status") == "factual_draft_review":

            from core.professional_qualified_validator import (
                ProfessionalQualifiedValidator,
            )

            audit = ProfessionalQualifiedValidator(
                self.root / "autoapply.db"
            ).validate(question, result, max_length=max_length)

            if audit.get("valid") is not True:
                return self.blocked("qualified_fact_validation_failed")

            result = dict(result)
            result["status"] = "validated_draft_review"
            result["validation"] = audit
            result["references"] = audit["references"]
            result["selection_method"] = "qualified_fact_review"

            return result


        # PHASE25M_DETERMINISTIC_RECOVERY

        # PHASE25M_CURATED_REVIEW_BANK
        if result.get("status") in {
            "insufficient_evidence",
            "validation_failed",
            "synthesis_review_available",
            "model_unavailable",
            "technical_knowledge_review",
        }:

            from core.professional_review_bank import (
                ProfessionalReviewBank,
            )

            curated = ProfessionalReviewBank(self.root).prepare(
                question,
                employer_policy=employer_policy,
                applicant_authored=applicant_authored,
                max_length=max_length,
            )

            if curated is not None:
                return curated

        if result.get("status") in {
            "insufficient_evidence",
            "validation_failed",
            "synthesis_review_available",
            "model_unavailable",
        }:

            from core.professional_deterministic_fallback import (
                ProfessionalDeterministicFallback,
            )

            recovered = ProfessionalDeterministicFallback(
                self.root
            ).prepare(
                question,
                employer_policy=employer_policy,
                applicant_authored=applicant_authored,
                max_length=max_length,
            )

            if recovered.get("status") == "validated_draft_review":
                return recovered

        if result.get("status") != "validated_draft_review":

            return self.blocked(
                result.get("status", "unknown_result")
            )

        result = dict(result)

        validation = dict(
            result.get("validation") or {}
        )

        references = (
            validation.get("references")
            or result.get("references")
            or []
        )

        if not references:
            return self.blocked("missing_source_references")

        if not result.get("draft_answer"):
            return self.blocked("missing_draft")

        validation["references"] = references
        validation.setdefault("warnings", [])

        result["validation"] = validation
        result["references"] = references
        result["selection_method"] = (
            "combined_extractive_review"
        )

        return result
