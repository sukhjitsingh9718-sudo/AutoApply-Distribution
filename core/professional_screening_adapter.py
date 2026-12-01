
"""Review-only integration for professional screening answers."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy

from core.professional_operational_bridge import ProfessionalOperationalBridge

ELIGIBLE_TYPES = {
    "textarea",
    "input_text"
}

ELIGIBLE_CATEGORIES = {
    "professional",
    "technical"
}


class ProfessionalScreeningAdapter:

    def __init__(self, profile_root, service=None):

        self.service = (
            service or ProfessionalOperationalBridge(profile_root)
        )

    @staticmethod
    def eligible(field):

        if field.get("answer"):
            return False, "existing_answer"

        if field.get("reuse_prohibited"):
            return False, "reuse_prohibited"

        if field.get("applicant_authored"):
            return False, "applicant_authored"

        if field.get("answer_method") in {
            "applicant_authored",
            "individual_consent",
            "employer_specific_manual"
        }:
            return False, "manual_policy"

        if field.get("type") not in ELIGIBLE_TYPES:
            return False, "unsupported_field_type"

        if field.get("answer_category") not in ELIGIBLE_CATEGORIES:
            return False, "unsupported_question_category"

        if field.get("label_verified") is not True:
            return False, "unverified_question_label"

        if not str(field.get("label", "")).strip():
            return False, "missing_question"

        return True, "eligible"

    @staticmethod
    def identity(field, employer_policy):

        data = {
            "label": field.get("label"),
            "name": field.get("name"),
            "type": field.get("type"),
            "max_length": field.get("max_length"),
            "min_length": field.get("min_length"),
            "word_limit": field.get("word_limit"),
            "policy": employer_policy
        }

        return hashlib.sha256(
            json.dumps(
                data,
                sort_keys=True,
                default=str
            ).encode("utf-8")
        ).hexdigest()

    def prepare(
        self,
        fields,
        employer_policy="unknown",
        applicant_authored=False,
        limit=3
    ):

        output = deepcopy(fields)

        stats = {
            "fields": len(output),
            "eligible": 0,
            "attempted": 0,
            "validated_drafts": 0,
            "manual_review": 0,
            "existing_answers_preserved": 0,
            "errors": 0,
            "applications_submitted": 0,
            "automatic_reuse": False
        }

        limit = max(0, min(int(limit), 20))

        for field in output:

            # Never reuse stale screening drafts.

            field.pop("professional_screening", None)

            if field.get("answer"):

                stats["existing_answers_preserved"] += 1
                continue

            allowed, reason = self.eligible(field)

            if not allowed:
                continue

            stats["eligible"] += 1

            if (
                applicant_authored
                or employer_policy != "reviewed_no_restriction"
            ):

                field["professional_screening"] = {
                    "status": "manual_review",
                    "reason": "employer_policy_not_cleared",
                    "draft_answer": "",
                    "requires_human_review": True,
                    "automatic_reuse": False
                }

                stats["manual_review"] += 1
                continue

            if stats["attempted"] >= limit:
                continue

            stats["attempted"] += 1

            try:

                result = self.service.prepare(
                    str(field["label"]),
                    employer_policy=employer_policy,
                    applicant_authored=applicant_authored,
                    max_length=field.get("max_length"),
                    semantic=False
                )

                # PHASE25M_CURATED_ADAPTER
                if result.get("status") == "source_review_required":
                    curated = result.get("draft_answer")
                    refs = result.get("references")

                    if (
                        result.get("selection_method") == "curated_review_bank"
                        and isinstance(curated, str)
                        and curated.strip()
                        and isinstance(refs, list)
                        and refs
                        and result.get("requires_human_review") is True
                        and result.get("automatic_reuse") is False
                        and result.get("submission_performed") is False
                    ):
                        result = dict(result)
                        result["status"] = "validated_draft_review"
                        result["validation"] = {
                            "valid": True,
                            "references": refs,
                            "warnings": result.get("warnings", []),
                            "validation_scope": "source_references_only",
                        }

                draft = result.get("draft_answer", "")

                audit = result.get("validation", {})

                valid = (
                    result.get("status")
                    == "validated_draft_review"
                    and audit.get("valid") is True
                    and bool(draft)
                    and result.get("requires_human_review") is True
                    and result.get("automatic_reuse") is False
                    and result.get("submission_performed") is False
                )

                if valid:

                    from core.application_preparation import answer_within_limits

                    valid = answer_within_limits(
                        field,
                        draft
                    )

                field["professional_screening"] = {
                    "status": (
                        "validated_draft_review"
                        if valid
                        else "manual_review"
                    ),
                    "reason": result.get("status"),
                    "draft_answer": draft if valid else "",
                    "references": (
                        audit.get("references", [])
                        if valid
                        else []
                    ),
                    "warnings": audit.get("warnings", []),
                    "field_identity": self.identity(
                        field,
                        employer_policy
                    ),
                    "requires_human_review": True,
                    "automatic_reuse": False,
                    "selection_method": result.get(
                        "selection_method"
                    )
                }

                if valid:

                    stats["validated_drafts"] += 1

                else:

                    stats["manual_review"] += 1

            except Exception as exc:

                stats["errors"] += 1
                stats["manual_review"] += 1

                field["professional_screening"] = {
                    "status": "manual_review",
                    "reason": type(exc).__name__,
                    "draft_answer": "",
                    "requires_human_review": True,
                    "automatic_reuse": False
                }

            # Deliberately never write the draft to:
            # field["answer"]
            # field["answer_readiness"]
            # approved_application_answers


        # Preserve reference-only validation as a separate review state.
        for prepared_field in output:
            screening = prepared_field.get("professional_screening", {})
            if (
                screening.get("selection_method") == "curated_review_bank"
                and screening.get("status") == "validated_draft_review"
            ):
                screening["status"] = "source_review_required"
                screening["validation_scope"] = "source_references_only"

        # PHASE25M_SEPARATE_REVIEW_STATISTICS
        stats["curated_review_drafts"] = sum(
            1 for field in output
            if field.get("professional_screening", {}).get("status")
            == "source_review_required"
            and field.get("professional_screening", {}).get("draft_answer")
        )

        stats["validated_drafts"] = sum(
            1 for field in output
            if field.get("professional_screening", {}).get("status")
            == "validated_draft_review"
            and field.get("professional_screening", {}).get("draft_answer")
        )

        stats["total_review_drafts"] = (
            stats["validated_drafts"]
            + stats["curated_review_drafts"]
        )

        return {
            "fields": output,
            "statistics": stats
        }


# PHASE25M_OPERATIONAL_BRIDGE
