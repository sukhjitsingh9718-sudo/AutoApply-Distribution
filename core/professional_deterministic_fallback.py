
"""Narrow, evidence-validated deterministic screening recovery."""

from pathlib import Path

from core.professional_combined_answers import (
    CombinedProfessionalAnswers,
)

RECOVERY_EVIDENCE = {
    "describe your experience with retrieval augmented generation": (
        "PROJ-cd439652b2e13d7c8792ad7d",
        "PROJ-121abeb96225174b87792328",
    ),
    "describe your experience deploying docker applications": (
        "PROJ-adfcd873ff29d7ec99b87fce",
        "PROJ-e46b6ccc7bebc2553c3ffe80",
    ),
    "describe your experience building employee onboarding applications": (
        "PROJ-18d4437483e53153ceeee44c",
        "PROJ-70d44fba43084f0cf30d5fb2",
    ),
}


class ProfessionalDeterministicFallback:

    def __init__(self, root):
        self.root = Path(root)

    @staticmethod
    def blocked(reason):
        return {
            "status": reason,
            "draft_answer": "",
            "references": [],
            "requires_human_review": True,
            "automatic_reuse": False,
            "submission_performed": False,
        }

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
        ):
            return self.blocked("employer_policy_review")

        normalized = " ".join(
            question.lower().split()
        ).rstrip("?.")

        candidates = RECOVERY_EVIDENCE.get(normalized, ())

        if not candidates:
            return self.blocked("no_curated_fallback")

        # Use an isolated engine instance.
        # Never change the global model callback.
        engine = CombinedProfessionalAnswers(self.root)

        for evidence_id in candidates:

            def select(*args, selected=evidence_id, **kwargs):
                return {
                    "status": "evidence_selected",
                    "selected_ids": [selected],
                }

            setattr(
                engine.extractive.engine,
                "call_model",
                select,
            )

            result = engine.extractive.prepare(
                question,
                employer_policy=employer_policy,
                applicant_authored=applicant_authored,
                max_length=max_length,
                semantic=False,
            )

            audit = result.get("validation", {})

            if (
                result.get("status") == "validated_draft_review"
                and audit.get("valid") is True
                and audit.get("references")
                and result.get("draft_answer")
                and result.get("requires_human_review") is True
                and result.get("automatic_reuse") is False
                and result.get("submission_performed") is False
            ):

                output = dict(result)

                output["selection_method"] = (
                    "deterministic_evidence_recovery"
                )

                output["references"] = audit["references"]

                return output

        return self.blocked("fallback_validation_failed")
