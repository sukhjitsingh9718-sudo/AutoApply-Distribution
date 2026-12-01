
"""Local professional fact retrieval and disclosure safeguards."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import cast

TOKEN = re.compile(
    r"[a-zA-Z][a-zA-Z0-9+#.-]*"
)

STOP_WORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "in",
    "to", "for", "with", "your", "you", "have",
    "has", "do", "did", "what", "how", "is",
    "are", "please", "describe", "experience",
    "using", "used", "can", "tell", "about",
    "years", "work", "working", "been"
})

ALIASES = {
    "gcp": {"google", "cloud", "gcp"},
    "rag": {"retrieval", "augmented", "generation", "rag"},
    "llm": {"llm", "language", "model", "generative"},
    "etl": {"etl", "elt", "pipeline", "ingestion"},
    "qa": {"qa", "testing", "quality", "regression"},
    "ci/cd": {"ci", "cd", "deployment", "automation"},
    "postgres": {"postgres", "postgresql", "prisma"},
    "javascript": {"javascript", "js"},
    "typescript": {"typescript", "ts"},
    "ml": {"ml", "machine", "learning"},
}



def tokenize(text: str) -> set[str]:
    """Normalize structured field paths and technical terms."""

    text = str(text).lower()

    text = re.sub(
        r"(?<=[a-z0-9])[_\.](?=[a-z0-9])",
        " ",
        text
    )

    words = {
        word.lower().strip(".")
        for word in TOKEN.findall(text)
    }

    return {
        word for word in words
        if word not in STOP_WORDS
        and len(word) > 1
    }


def expand(tokens: set[str]) -> set[str]:
    result = set(tokens)

    for token in tokens:
        result.update(ALIASES.get(token, set()))

    return result


def answer_is_supported(answer: dict) -> bool:
    return bool(
        answer.get("answer")
        and answer.get("answer_readiness") == "supported"
        and not answer.get("reuse_prohibited")
        and not answer.get("answer_review_required")
    )


def answer_status(answer: dict) -> str:
    if answer.get("reuse_prohibited"):
        return "restricted"

    if answer_is_supported(answer):
        return "supported"

    if answer.get("answer_readiness") == "review":
        return "review"

    if answer.get("answer_readiness") == "manual":
        return "manual"

    if not answer.get("answer"):
        return "missing"

    return "unverified"



# Generic engineering terms cannot independently trigger
# a restriction concerning a specific technology.

GENERIC_CONSTRAINT_TERMS = frozenset({
    "deployment", "implementation", "production",
    "resource", "resources", "experience",
    "model", "models", "project", "projects",
    "professional", "technical", "practical",
    "architecture", "administration",
    "management", "engineering", "development",
    "training", "processing", "confirmed",
    "evidence", "restriction", "constraints"
})


def constraint_applies(question, statement):

    query = tokenize(question)

    raw = statement.split(":", 1)[-1].strip()

    restricted = tokenize(raw)

    overlap = (
        query & restricted
    ) - GENERIC_CONSTRAINT_TERMS

    if not overlap:
        return False

    # Explicit limiting facts use their technology
    # names rather than generic prose.
    if "special_constraints" not in statement:

        distinctive = (
            restricted - GENERIC_CONSTRAINT_TERMS
        )

        if not distinctive:
            return False

        if len(distinctive) == 1:
            return distinctive.issubset(query)

        return (
            len(overlap) / len(distinctive) >= 0.5
        )

    # Preserve compound restrictions involving
    # named technologies or specific claim types.
    return bool(overlap)


class ProfessionalRAG:
    """Read-only retrieval from the professional knowledge inventory."""

    def __init__(self, database: Path | str):
        self.database = Path(database).resolve()

    def _connect(self):
        connection = sqlite3.connect(
            self.database.as_uri() + "?mode=ro",
            uri=True
        )
        connection.row_factory = sqlite3.Row
        return connection

    def available(self) -> bool:
        if not self.database.is_file():
            return False

        with self._connect() as connection:
            tables = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='table'"
                )
            }

        return {
            "rag_facts",
            "rag_chunks",
            "rag_constraints",
            "rag_conflicts"
        }.issubset(tables)

    @staticmethod
    def _score(query, text):
        words = tokenize(text)

        if not query or not words:
            return 0.0

        expanded = expand(query)

        exact = len(query & words)
        related = len(expanded & words)

        return (
            exact * 3.0
            + max(0, related - exact) * 0.5
        ) / max(1, len(query))

    def retrieve(self, question: str, limit: int = 8) -> dict:

        result = {
            "status": "insufficient_evidence",
            "facts": [],
            "constraints": [],
            "source_candidates": [],
            "requires_human_review": True,
            "automatic_reuse": False
        }

        if not self.available():
            result["status"] = "knowledge_unavailable"
            return result

        tokens = tokenize(question)

        if not tokens:
            return result

        limit = max(1, min(int(limit), 30))

        with self._connect() as connection:

            facts = connection.execute("""
                SELECT *
                FROM rag_facts
                WHERE superseded = 0
                AND disclosure_policy IN (
                    'draft_review',
                    'restricted_level'
                )
                AND verification_status IN (
                    'candidate_reported',
                    'partial_evidence',
                    'source_review_required'
                )
            """).fetchall()

            constraints = connection.execute("""
                SELECT *
                FROM rag_constraints
                WHERE active = 1
            """).fetchall()

            chunks = connection.execute("""
                SELECT *
                FROM rag_chunks
                WHERE category = 'cvs'
                AND disclosure_policy = 'source_review_only'
            """).fetchall()

        ranked = []

        for row in facts:
            item = dict(row)

            score = self._score(
                tokens,
                item["statement"]
            )

            if score > 0:
                item["retrieval_score"] = round(score, 4)
                ranked.append(item)

        ranked.sort(
            key=lambda item: (
                -item["retrieval_score"],
                item["fact_id"]
            )
        )

        result["facts"] = ranked[:limit]

        for row in constraints:
            item = dict(row)

            if constraint_applies(question, item["statement"]):
                cast(list, result["constraints"]).append(item)

        candidates = []

        for row in chunks:
            score = self._score(tokens, row["content"])

            if score > 0:
                candidates.append({
                    "chunk_id": row["chunk_id"],
                    "source_id": row["source_id"],
                    "filename": row["filename"],
                    "line_start": row["line_start"],
                    "line_end": row["line_end"],
                    "retrieval_score": round(score, 4),
                    "status": "requires_source_review"
                })

        candidates.sort(
            key=lambda item: (
                -item["retrieval_score"],
                item["chunk_id"]
            )
        )

        result["source_candidates"] = candidates[:limit]

        if result["facts"] or candidates:
            result["status"] = "evidence_review_required"

        if result["constraints"]:
            result["status"] = "limiting_evidence_present"

        return result
