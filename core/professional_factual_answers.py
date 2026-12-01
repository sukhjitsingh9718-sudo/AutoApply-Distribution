
"""Deterministic factual answers with mandatory candidate review."""

import re
import sqlite3
from pathlib import Path

from core.professional_structured_answers import StructuredProfessionalAnswers


class ProfessionalFactualAnswers:

    def __init__(self, database):

        self.database = Path(database).resolve()

        self.structured = StructuredProfessionalAnswers(
            self.database
        )

    @staticmethod
    def result(status, draft="", references=None, reason=""):

        return {
            "status": status,
            "draft_answer": draft,
            "references": references or [],
            "reason": reason,
            "requires_human_review": True,
            "automatic_reuse": False,
            "submission_performed": False,
            "method": "deterministic_factual_answer"
        }

    def facts(self):

        with sqlite3.connect(
            self.database.as_uri() + "?mode=ro",
            uri=True
        ) as conn:

            conn.row_factory = sqlite3.Row

            return [
                dict(row)
                for row in conn.execute("""
                    SELECT *
                    FROM rag_facts
                    WHERE superseded = 0
                    AND verification_status IN (
                        'candidate_reported',
                        'limiting_evidence',
                        'partial_evidence'
                    )
                    AND disclosure_policy IN (
                        'draft_review',
                        'restricted_level',
                        'constraint_only'
                    )
                """)
            ]

    @staticmethod
    def reference(row):

        return {
            "fact_id": row["fact_id"],
            "field": row["field"],
            "source_reference": row["source_reference"]
        }

    def matching(self, field_pattern, value_pattern=None):

        output = []

        for row in self.facts():

            if not re.search(
                field_pattern, row["field"], re.I
            ):
                continue

            if value_pattern and not re.search(
                value_pattern, row["statement"], re.I
            ):
                continue

            output.append(row)

        return output

    def prepare(
        self,
        question,
        employer_policy="unknown",
        applicant_authored=False,
        max_length=None
    ):

        if not isinstance(question, str):
            return self.result("invalid_question")

        question = question.strip()

        if not question:
            return self.result("invalid_question")

        gate = self.structured.prepare(
            question,
            employer_policy=employer_policy,
            applicant_authored=applicant_authored
        )

        if gate["status"] != "route_to_professional_rag":
            return gate

        draft = ""
        evidence = []

        if re.fullmatch(
            r"(?:current company|current employer|"
            r"current employment status|"
            r"what is your current employer)[\s?*:\u2731]*",
            question,
            re.I
        ):

            evidence = self.matching(
                r"employment|availability",
                r"unemployed|not currently employed|"
                r"not employed|currently seeking"
            )

            if evidence:
                draft = "Not currently employed."

        elif re.fullmatch(
            r"(?:notice period|official notice period|"
            r"notice period / availability details|"
            r"current notice period|"
            r"what is your notice period|"
            r"availability to start|"
            r"when can you start|"
            r"earliest start date)[\s?*:\u2731]*",
            question,
            re.I
        ):

            evidence = self.matching(
                r"notice|availability|start|employment",
                r"immediate|immediately"
            )

            if evidence:
                draft = "Available to start immediately."

        elif re.fullmatch(
            r"(?:preferred working hours|"
            r"hours per week|"
            r"weekly availability|"
            r"how many hours per week can you work)"
            r"[\s?*:\u2731]*",
            question,
            re.I
        ):

            evidence = self.matching(
                r"hours|availability",
                r"\b40\b"
            )

            if evidence:
                draft = "Available for 40 hours per week."

        elif re.search(
            r"\bkubernetes\b", question, re.I
        ):

            technologies = self.structured.technologies(
                question
            )

            if len(technologies) != 1:
                return self.result(
                    "multiple_technology_review"
                )

            evidence = self.matching(
                r"technical_experience",
                r"kubernetes"
            )

            familiar = [
                row for row in evidence
                if re.search(
                    r"familiar|conceptual",
                    row["statement"],
                    re.I
                )
            ]

            limited = [
                row for row in evidence
                if re.search(
                    r"cluster administration",
                    row["statement"],
                    re.I
                )
            ]

            if familiar and limited:

                evidence = familiar + limited

                draft = (
                    "I have familiarity with Kubernetes, "
                    "but I do not have confirmed hands-on "
                    "experience administering Kubernetes clusters."
                )

        elif re.search(
            r"\bterraform\b", question, re.I
        ):

            technologies = self.structured.technologies(
                question
            )

            if len(technologies) != 1:
                return self.result(
                    "multiple_technology_review"
                )

            evidence = self.matching(
                r"technical_experience",
                r"terraform"
            )

            exposure = [
                row for row in evidence
                if re.search(
                    r"architecture|exposure|conceptual",
                    row["statement"],
                    re.I
                )
            ]

            limited = [
                row for row in evidence
                if re.search(
                    r"resource deployment",
                    row["statement"],
                    re.I
                )
            ]

            if exposure and limited:

                evidence = exposure + limited

                draft = (
                    "My Terraform experience is limited "
                    "to architectural exposure. I do not "
                    "have confirmed hands-on experience "
                    "deploying infrastructure with Terraform."
                )

        elif re.search(
            r"\b(?:lora|peft)\b", question, re.I
        ):

            evidence = self.matching(
                r"technical_experience",
                r"\b(?:lora|peft)\b"
            )

            conceptual = [
                row for row in evidence
                if re.search(
                    r"conceptual|theoretical",
                    row["statement"],
                    re.I
                )
            ]

            limited = [
                row for row in evidence
                if re.search(
                    r"not|no confirmed|do not claim",
                    row["statement"],
                    re.I
                )
            ]

            if conceptual and limited:

                evidence = conceptual + limited

                draft = (
                    "I understand PEFT and LoRA at a "
                    "conceptual level, but I do not have "
                    "confirmed hands-on fine-tuning experience "
                    "using these methods."
                )

        elif re.search(
            r"\b(?:kafka|airflow|dbt)\b",
            question,
            re.I
        ):

            technologies = self.structured.technologies(
                question
            )

            if len(technologies) != 1:
                return self.result(
                    "multiple_technology_review"
                )

            technology = technologies[0]

            evidence = self.matching(
                r"no_confirmed|special_constraints",
                r"\b" + re.escape(technology) + r"\b"
            )

            if evidence:

                draft = (
                    f"I do not have confirmed hands-on "
                    f"professional experience with {technology}."
                )

        else:
            return self.result(
                "route_to_professional_rag"
            )

        if not draft or not evidence:

            return self.result(
                "candidate_confirmation_required"
            )

        if max_length is not None:

            if (
                type(max_length) is not int
                or max_length < 1
                or len(draft) > max_length
            ):

                return self.result(
                    "field_length_review"
                )

        references = {
            row["fact_id"]: self.reference(row)
            for row in evidence
        }

        return self.result(
            "factual_draft_review",
            draft,
            list(references.values()),
            "Source-backed factual draft; verify before use"
        )
