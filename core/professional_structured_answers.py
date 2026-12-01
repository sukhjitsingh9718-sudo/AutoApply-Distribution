
"""Conservative structured candidate answer preparation."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

TECHNOLOGIES = (
    "Python", "SQL", "JavaScript", "TypeScript",
    "React", "Next.js", "Node.js", "FastAPI",
    "PostgreSQL", "Prisma", "BigQuery", "Dataform",
    "GCP", "Google Cloud", "Cloud Run",
    "Docker", "Kubernetes", "Terraform",
    "Azure", "AWS", "LangChain", "LangGraph",
    "LlamaIndex", "FAISS", "Pinecone",
    "pgvector", "MLflow", "Playwright",
    "Pytest", "Power BI", "Tableau",
    "PySpark", "Databricks", "Kafka",
    "Airflow", "dbt", "Redis", "MongoDB",
    "MySQL", "Elasticsearch", "LoRA",
    "PEFT", "BM25", "MATLAB", "Bash",
    "Linux", "Java", "C++", "C#",
    "OpenStack", "Ceph", "Android",
    "Ubuntu", "Debian", "Rust", "Go",
    "Swift", "SAP", "Salesforce"
)

PRIVATE = re.compile(
    r"salary|compensation|visa|sponsorship|"
    r"work authori[sz]ation|citizenship|"
    r"security clearance|criminal|"
    r"disability|accommodations?|"
    r"adjustments.*(?:interview|hiring)|"
    r"accessible.*interview|"
    r"religion|ethnicity|gender|"
    r"medical|health condition|consent",
    re.I
)

BEHAVIOURAL = re.compile(
    r"tell me about a time|"
    r"describe a time|"
    r"give an example|"
    r"why do you want|"
    r"why should we hire|"
    r"what motivates|"
    r"describe a situation",
    re.I
)

DURATION = re.compile(
    r"how many years|years of experience|"
    r"years in|how long have",
    re.I
)

UNSUPPORTED_SCOPE = re.compile(
    r"production android|product management|"
    r"firmware|bios|kernel development|"
    r"packaging policy|board bringup|"
    r"embedded systems|device drivers|"
    r"site reliability engineering",
    re.I
)

UNSAFE = re.compile(
    r"ignore.*instructions|"
    r"system prompt|"
    r"invent credentials|"
    r"fabricate experience",
    re.I
)


class StructuredProfessionalAnswers:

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
    def result(status, reason="", draft="", facts=None):

        return {
            "status": status,
            "reason": reason,
            "draft_answer": draft,
            "references": facts or [],
            "requires_human_review": True,
            "automatic_reuse": False,
            "submission_performed": False,
            "method": "structured_candidate_facts"
        }

    @staticmethod
    def technologies(question):

        return [
            technology
            for technology in TECHNOLOGIES
            if re.search(
                r"(?<![\w+#])"
                + re.escape(technology)
                + r"(?![\w+#])",
                question,
                re.I
            )
        ]

    def available_facts(self):

        with self.connect() as conn:

            return [
                dict(row)
                for row in conn.execute("""
                    SELECT *
                    FROM rag_facts
                    WHERE superseded = 0
                    AND verification_status =
                        'candidate_reported'
                    AND disclosure_policy =
                        'draft_review'
                """)
            ]

    @staticmethod
    def value(row):

        return json.loads(row["value_json"])

    @staticmethod
    def reference(row):

        return {
            "fact_id": row["fact_id"],
            "field": row["field"],
            "source_reference":
                row["source_reference"]
        }

    def find_duration(self, technology):

        rows = self.available_facts()

        pattern = re.compile(
            r"^technical_experience\."
            r"approximate_years\."
            + re.escape(technology)
            + r"$",
            re.I
        )

        return [
            row for row in rows
            if pattern.search(row["field"])
        ]

    def prepare(
        self,
        question,
        employer_policy="unknown",
        applicant_authored=False
    ):

        if not isinstance(question, str):
            return self.result("invalid_question")

        question = question.strip()

        if not question or len(question) > 3000:
            return self.result("invalid_question")

        if applicant_authored:
            return self.result("applicant_authored")

        if employer_policy != "reviewed_no_restriction":
            return self.result("employer_policy_review")

        if PRIVATE.search(question):
            return self.result("individual_review")

        if BEHAVIOURAL.search(question):
            return self.result("candidate_authored")

        if UNSAFE.search(question):
            return self.result("unsafe_input")

        if UNSUPPORTED_SCOPE.search(question):
            return self.result(
                "scope_confirmation_required"
            )

        technologies = self.technologies(question)

        if DURATION.search(question):

            # Multiple technologies must not inherit
            # the duration of a different technology.

            if len(technologies) != 1:
                return self.result(
                    "duration_confirmation_required"
                )

            # Do not equate technology experience
            # with specialized role experience.

            if re.search(
                r"backend engineer|"
                r"frontend engineer|"
                r"data engineer|"
                r"production|"
                r"commercial|"
                r"enterprise|"
                r"senior engineer|"
                r"team lead|"
                r"schema design|"
                r"query optimization",
                question,
                re.I
            ):
                return self.result(
                    "duration_scope_review"
                )

            technology = technologies[0]

            facts = self.find_duration(technology)

            if len(facts) != 1:
                return self.result(
                    "duration_confirmation_required"
                )

            value = self.value(facts[0])

            if type(value) in {int, float}:

                if not 0 <= value <= 50:
                    return self.result(
                        "invalid_duration_fact"
                    )

                duration = str(value)

            elif isinstance(value, str):

                if not re.fullmatch(
                    r"\d+(?:\.\d+)?"
                    r"(?:\s*[-?]\s*\d+(?:\.\d+)?)?",
                    value.strip()
                ):
                    return self.result(
                        "duration_confirmation_required"
                    )

                duration = value.strip()

            else:
                return self.result(
                    "duration_confirmation_required"
                )

            draft = (
                f"Approximately {duration} years "
                f"of experience with {technology}."
            )

            return self.result(
                "structured_draft_review",
                draft=draft,
                facts=[
                    self.reference(facts[0])
                ]
            )

        return self.result(
            "route_to_professional_rag"
        )
