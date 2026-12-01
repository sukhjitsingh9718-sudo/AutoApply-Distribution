
"""Validate narrowly scoped, qualified technical experience drafts."""

import sqlite3
from contextlib import closing
from pathlib import Path

TEMPLATES = {
    "kubernetes": (
        "I have familiarity with Kubernetes, but I do not have confirmed "
        "hands-on experience administering Kubernetes clusters.",
        (
            ("FACT-c4ad5d39b79a6e723c52",
             "conceptual_or_familiarity[2]", "Kubernetes"),
            ("FACT-854b41c4a80fd4555cc0",
             "no_confirmed_hands_on_implementation[13]",
             "Kubernetes cluster administration"),
        ),
    ),
    "terraform": (
        "My Terraform experience is limited to architectural exposure. "
        "I do not have confirmed hands-on experience deploying "
        "infrastructure with Terraform.",
        (
            ("FACT-d95240e7c93d6f536f8a",
             "architecture_exposure_only[0]", "Terraform"),
            ("FACT-3eabb7321d43dbb09bef",
             "no_confirmed_hands_on_implementation[12]",
             "Terraform resource deployment"),
        ),
    ),
    "peft_lora": (
        "I understand PEFT and LoRA at a conceptual level, but I do not "
        "have confirmed hands-on fine-tuning experience using these methods.",
        (
            ("FACT-e36007c7c3c08c6cf2da",
             "conceptual_or_familiarity[0]", "PEFT"),
            ("FACT-77968b95a2a7c69c6754",
             "conceptual_or_familiarity[1]", "LoRA"),
            ("FACT-6c293983ffdd449716a3",
             "special_constraints[0]",
             "Do not claim practical PEFT/LoRA fine-tuning."),
        ),
    ),
    "kafka": (
        "I do not have confirmed hands-on professional experience with Kafka.",
        (
            ("FACT-b1fb48da33ab8eb81d4a",
             "no_confirmed_hands_on_implementation[1]", "Kafka"),
        ),
    ),
    "airflow": (
        "I do not have confirmed hands-on professional experience with Airflow.",
        (
            ("FACT-bc6e8bdf953c683da395",
             "no_confirmed_hands_on_implementation[0]", "Airflow"),
        ),
    ),
    "dbt": (
        "I do not have confirmed hands-on professional experience with dbt.",
        (
            ("FACT-0df1385a7d2631a6a95e",
             "no_confirmed_hands_on_implementation[2]", "dbt"),
        ),
    ),
}


class ProfessionalQualifiedValidator:

    def __init__(self, database):
        self.database = Path(database).resolve()

    @staticmethod
    def result(errors, references=None):
        return {
            "valid": not errors,
            "errors": errors,
            "references": references or [],
            "warnings": [
                "Qualified experience statement; candidate review required.",
                "Limiting evidence must not be presented as practical experience.",
            ],
            "requires_human_review": True,
            "automatic_reuse": False,
        }

    def validate(self, question, result, max_length=None):

        if result.get("status") != "factual_draft_review":
            return self.result(["UNSUPPORTED_DRAFT_TYPE"])

        if (
            result.get("requires_human_review") is not True
            or result.get("automatic_reuse") is not False
            or result.get("submission_performed") is not False
        ):
            return self.result(["UNSAFE_REVIEW_FLAGS"])

        question = " ".join(question.lower().split()).rstrip("?.")

        allowed_questions = {
            "what is your experience with kubernetes": "kubernetes",
            "have you deployed infrastructure using terraform": "terraform",
            "what practical experience do you have with lora": "peft_lora",
            "have you used peft for model fine-tuning": "peft_lora",
            "what is your experience with apache kafka": "kafka",
            "have you implemented apache airflow pipelines": "airflow",
            "what is your experience with dbt": "dbt",
        }

        topic = allowed_questions.get(question)

        if topic is None:
            return self.result(["QUESTION_SCOPE_REVIEW_REQUIRED"])

        expected, evidence = TEMPLATES[topic]

        draft = result.get("draft_answer")

        if draft != expected:
            return self.result(["QUALIFIED_STATEMENT_MISMATCH"])

        if max_length is not None:
            if type(max_length) is not int or len(draft) > max_length:
                return self.result(["FIELD_LENGTH_REVIEW"])

        refs = result.get("references")

        if not isinstance(refs, list) or len(refs) != len(evidence):
            return self.result(["INVALID_REFERENCE_COUNT"])

        if not all(isinstance(ref, dict) for ref in refs):
            return self.result(["INVALID_REFERENCE"])

        expected_ids = {item[0] for item in evidence}
        actual_ids = {ref.get("fact_id") for ref in refs}

        if actual_ids != expected_ids:
            return self.result(["REFERENCE_SCOPE_MISMATCH"])

        ref_map = {ref["fact_id"]: ref for ref in refs}

        references = []

        with closing(sqlite3.connect(
            self.database.as_uri() + "?mode=ro",
            uri=True
        )) as conn:

            conn.row_factory = sqlite3.Row

            for fact_id, suffix, value in evidence:

                row = conn.execute("""
                    SELECT * FROM rag_facts
                    WHERE fact_id=? AND superseded=0
                """, (fact_id,)).fetchone()

                if row is None:
                    return self.result(["MISSING_OR_SUPERSEDED_FACT"])

                field = "technical_experience." + suffix

                if (
                    row["field"] != field
                    or row["statement"] != field + ": " + value
                    or row["source_reference"] != "candidate-confirmed-facts.json"
                ):
                    return self.result(["FACT_CONTENT_CHANGED"])

                ref = ref_map[fact_id]

                if (
                    ref.get("field") != field
                    or ref.get("source_reference") != row["source_reference"]
                ):
                    return self.result(["REFERENCE_METADATA_MISMATCH"])

                limiting = suffix.startswith((
                    "no_confirmed_hands_on_implementation",
                    "special_constraints",
                ))

                expected_status = (
                    "limiting_evidence" if limiting
                    else "candidate_reported"
                )

                expected_policy = (
                    "constraint_only" if limiting
                    else "restricted_level"
                )

                if (
                    row["verification_status"] != expected_status
                    or row["disclosure_policy"] != expected_policy
                ):
                    return self.result(["EVIDENCE_POLICY_CHANGED"])

                references.append({
                    "fact_id": fact_id,
                    "field": field,
                    "source_reference": row["source_reference"],
                    "kind": (
                        "limiting_constraint"
                        if limiting else "qualified_candidate_fact"
                    ),
                })

        return self.result([], references)
