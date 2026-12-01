
"""Combined review-only professional screening engine."""

import re
from pathlib import Path

from core.professional_answer_service import ProfessionalAnswerService
from core.professional_factual_answers import ProfessionalFactualAnswers
from core.professional_synthesis import ProfessionalSynthesis

MANUAL_SCOPE = re.compile(
    r"open.source.*(?:links?|leading|maintain|contribut)|"
    r"share.*links?|"
    r"engineering management|"
    r"kernel.level|kernel development|"
    r"hardware design|hardware devices|"
    r"device drivers|firmware|"
    r"bios|board bringup|"
    r"consensus algorithms|"
    r"vulnerability management|"
    r"accessibility adjustments|"
    r"interview accommodations",
    re.I
)

CONCEPTUAL = re.compile(
    r"^(?:explain|define|what is|"
    r"what are|how would you|"
    r"what is the difference)",
    re.I
)


class CombinedProfessionalAnswers:

    def __init__(self, profile_root):

        self.root = Path(profile_root).resolve()
        self.database = self.root / "autoapply.db"

        self.factual = ProfessionalFactualAnswers(
            self.database
        )

        self.extractive = ProfessionalAnswerService(
            self.root
        )

        self.synthesis = ProfessionalSynthesis(
            self.database
        )

    @staticmethod
    def result(status, reason=""):

        return {
            "status": status,
            "reason": reason,
            "draft_answer": "",
            "references": [],
            "requires_human_review": True,
            "automatic_reuse": False,
            "submission_performed": False,
            "method": "manual_review"
        }

    def finalize(self, result, max_length):

        result = dict(result)

        draft = result.get("draft_answer", "")

        if max_length is not None:

            if (
                type(max_length) is not int
                or max_length < 1
                or len(draft) > max_length
            ):
                return self.result("field_length_review")

        if draft and not result.get("references"):

            result["references"] = (
                result.get("validation", {})
                .get("references", [])
            )

        if draft and not result.get("references"):
            return self.result("missing_source_references")

        if (
            result.get("automatic_reuse") is not False
            or result.get("requires_human_review") is not True
            or result.get("submission_performed") is not False
        ):
            return self.result("unsafe_result_rejected")

        return result

    def prepare(
        self,
        question,
        employer_policy="unknown",
        applicant_authored=False,
        max_length=None,
        allow_synthesis=False,
        model_call=None,
        extractive_model_call=None
    ):


        # PHASE25M_EMPLOYMENT_PRIORITY
        employment_question = " ".join(
            question.lower().split()
        ).rstrip("?.")

        if (
            employer_policy == "reviewed_no_restriction"
            and not applicant_authored
            and employment_question in {
                "what is your current employment status",
                "what is your notice period",
                "when can you start",
                "can you work 40 hours per week",
                "are you currently employed",
                "what is your availability",
                "when are you available to start",
            }
        ):
            return {
                "status": "candidate_confirmation_required",
                "reason": (
                    "Confirm current employment and availability."
                ),
                "draft_answer": "",
                "references": [],
                "requires_human_review": True,
                "automatic_reuse": False,
                "submission_performed": False,
                "method": "employment_confirmation",
            }

        if not isinstance(question, str):
            return self.result("invalid_question")

        question = question.strip()

        if not question:
            return self.result("invalid_question")

        if applicant_authored:
            return self.result("applicant_authored")

        if employer_policy != "reviewed_no_restriction":
            return self.result("employer_policy_review")

        # Evaluate personal and professional scope before
        # retrieving project evidence.

        gate = self.factual.structured.prepare(
            question,
            employer_policy=employer_policy,
            applicant_authored=applicant_authored
        )

        if gate["status"] != "route_to_professional_rag":
            gate["route"] = "structured"
            return self.finalize(gate, max_length)

        if MANUAL_SCOPE.search(question):

            return self.result(
                "scope_confirmation_required",
                "Question requires specific unverified experience"
            )

        if CONCEPTUAL.search(question) and not re.search(
            r"your experience|have you|your primary",
            question,
            re.I
        ):

            return self.result(
                "technical_knowledge_review",
                "Conceptual knowledge requires separate validation"
            )

        factual = self.factual.prepare(
            question,
            employer_policy=employer_policy,
            applicant_authored=applicant_authored,
            max_length=max_length
        )

        if factual["status"] != "route_to_professional_rag":

            factual["route"] = "factual"

            return self.finalize(
                factual,
                max_length
            )

        extracted = self.extractive.prepare(
            question,
            employer_policy=employer_policy,
            applicant_authored=applicant_authored,
            max_length=max_length,
            semantic=False,
            model_call=extractive_model_call
        )

        if extracted["status"] == "validated_draft_review":

            extracted["route"] = "extractive"

            return self.finalize(
                extracted,
                max_length
            )

        if extracted["status"] not in {
            "insufficient_evidence",
            "model_unavailable"
        }:

            extracted["route"] = "manual"

            return self.finalize(
                extracted,
                max_length
            )

        if not allow_synthesis:

            candidates = self.synthesis.retrieve(question)

            return self.result(
                "synthesis_review_available"
                if candidates
                else "insufficient_evidence",
                "Optional local synthesis requires review"
            )

        generated = self.synthesis.prepare(
            question,
            employer_policy=employer_policy,
            applicant_authored=applicant_authored,
            max_length=max_length,
            model_call=model_call
        )

        generated["route"] = "synthesis"

        return self.finalize(
            generated,
            max_length
        )
