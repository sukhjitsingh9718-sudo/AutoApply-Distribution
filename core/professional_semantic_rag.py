
"""Local hybrid professional evidence retrieval."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import urllib.request
from pathlib import Path

from core.professional_rag import (
    ProfessionalRAG,
    tokenize,
)

MODEL = "nomic-embed-text:v1.5"

ENDPOINT = "http://127.0.0.1:11434/api/embed"

RETRIEVAL_VERSION = "phase25f-v1"


def cosine(a, b):

    if not a or not b or len(a) != len(b):
        return 0.0

    dot = sum(x * y for x, y in zip(a, b))

    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))

    return dot / (na * nb) if na and nb else 0.0


class LocalEmbeddingCache:

    def __init__(self, path):

        self.path = Path(path)

        self.path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        self.hits = 0
        self.misses = 0
        self.errors = 0

        with sqlite3.connect(self.path) as conn:

            conn.execute("""
                CREATE TABLE IF NOT EXISTS embeddings (
                    cache_key TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    vector_json TEXT NOT NULL
                )
            """)

    @staticmethod
    def key(text):

        value = (
            MODEL + "|" +
            RETRIEVAL_VERSION + "|" + text
        )

        return hashlib.sha256(
            value.encode("utf-8")
        ).hexdigest()

    def embed(self, texts, query=False):

        prefix = (
            "search_query: "
            if query else
            "search_document: "
        )

        prepared = [prefix + str(t) for t in texts]

        vectors: list[list[float] | None] = [None] * len(prepared)

        pending = []

        with sqlite3.connect(self.path) as conn:

            for index, text in enumerate(prepared):

                key = self.key(text)

                found = conn.execute(
                    "SELECT vector_json FROM embeddings "
                    "WHERE cache_key = ?",
                    (key,)
                ).fetchone()

                if found:

                    try:
                        vector = json.loads(found[0])

                        if (
                            isinstance(vector, list)
                            and vector
                            and all(
                                isinstance(v, (int, float))
                                and math.isfinite(v)
                                for v in vector
                            )
                        ):
                            vectors[index] = vector
                            self.hits += 1
                            continue

                    except (ValueError, TypeError):
                        pass

                self.misses += 1
                pending.append((index, key, text))

            for start in range(0, len(pending), 16):

                batch = pending[start:start + 16]

                payload = json.dumps({
                    "model": MODEL,
                    "input": [
                        item[2] for item in batch
                    ]
                }).encode("utf-8")

                request = urllib.request.Request(
                    ENDPOINT,
                    data=payload,
                    headers={
                        "Content-Type": "application/json"
                    },
                    method="POST"
                )

                try:

                    opener = urllib.request.build_opener(
                        urllib.request.ProxyHandler({})
                    )

                    with opener.open(
                        request,
                        timeout=60
                    ) as response:

                        result = json.loads(
                            response.read()
                        )

                    embeddings = result.get("embeddings", [])

                    if len(embeddings) != len(batch):
                        raise ValueError(
                            "Embedding count mismatch"
                        )

                    for item, vector in zip(
                        batch, embeddings
                    ):

                        if not (
                            isinstance(vector, list)
                            and vector
                            and all(
                                isinstance(v, (int, float))
                                and math.isfinite(v)
                                for v in vector
                            )
                        ):
                            raise ValueError(
                                "Invalid embedding"
                            )

                        index, key, _ = item

                        vectors[index] = vector

                        conn.execute("""
                            INSERT INTO embeddings
                            VALUES (?, ?, ?)
                            ON CONFLICT(cache_key)
                            DO UPDATE SET
                                vector_json =
                                    excluded.vector_json
                        """, (
                            key,
                            MODEL,
                            json.dumps(vector)
                        ))

                    conn.commit()

                except Exception:

                    self.errors += 1

                    # Preserve deterministic fallback.
                    # Never manufacture an embedding.
                    break

        return vectors

    def metrics(self):

        return {
            "cache_hits": self.hits,
            "cache_misses": self.misses,
            "embedding_errors": self.errors
        }


class HybridProfessionalRAG:

    def __init__(self, database, cache):

        self.database = Path(database)

        self.lexical = ProfessionalRAG(
            self.database
        )

        self.cache = LocalEmbeddingCache(
            cache
        )

    def evidence_inventory(self):

        with sqlite3.connect(
            self.database.resolve().as_uri()
            + "?mode=ro",
            uri=True
        ) as conn:

            conn.row_factory = sqlite3.Row

            rows = conn.execute("""
                SELECT *
                FROM rag_project_evidence
                WHERE source_category = 'cvs'
                AND disclosure_policy =
                    'draft_review_only'
                AND verification_status =
                    'source_supported_candidate'
                AND automatic_reuse = 0
            """).fetchall()

        evidence = []

        for row in rows:

            item = dict(row)

            text = item["evidence"]

            # Restrict contact information and links.
            if re.search(
                r"https?://|www\.|"
                r"[\w.+-]+@[\w.-]+\.\w+",
                text,
                re.I
            ):
                continue

            if re.search(
                r"autoapply|github\.com|"
                r"api[_ -]?key|password|"
                r"private key|access token",
                text,
                re.I
            ):
                continue

            if len(text) > 1800:
                continue

            evidence.append({
                "id": item["evidence_id"],
                "source_id": item["source_id"],
                "source": item["filename"],
                "text": text,
                "employer_candidate":
                    item["employer_candidate"],
                "projects": json.loads(
                    item["project_candidates_json"]
                ),
                "technologies": json.loads(
                    item["technologies_json"]
                ),
                "deployment_status":
                    item["deployment_status"],
                "status": "source_review_required",
                "automatic_reuse": False
            })

        return evidence

    def prepare_index(self):

        records = self.evidence_inventory()

        vectors = self.cache.embed([
            item["text"]
            for item in records
        ])

        return records, vectors

    def retrieve(
        self,
        question,
        limit=6,
        semantic=True,
        index=None
    ):

        limit = max(1, min(int(limit), 20))

        result = self.lexical.retrieve(
            question,
            limit=limit
        )

        result["project_evidence"] = []
        result["retrieval_method"] = "deterministic"
        result["automatic_reuse"] = False
        result["requires_human_review"] = True

        tokens = tokenize(question)

        if not tokens:
            return result

        if re.search(
            r"salary|compensation|security clearance|"
            r"visa|sponsorship|work authorization|"
            r"ethnicity|religion|disability|"
            r"criminal history|gender",
            question,
            re.I
        ):
            result["status"] = "individual_review"
            result["facts"] = []
            result["source_candidates"] = []
            return result

        if index is None:

            if semantic:
                records, vectors = self.prepare_index()
            else:
                records = self.evidence_inventory()
                vectors = [None] * len(records)

        else:
            records, vectors = index

        query_vector = None

        if semantic:

            query_vector = self.cache.embed(
                [question],
                query=True
            )[0]

        ranked = []

        for item, vector in zip(records, vectors):

            exact = len(
                tokens & tokenize(item["text"])
            ) / max(1, len(tokens))

            similarity = (
                cosine(query_vector, vector)
                if query_vector and vector
                else 0.0
            )

            if exact == 0 and similarity < 0.50:
                continue

            score = (
                0.65 * similarity + 0.35 * exact
                if query_vector and vector
                else exact
            )

            ranked.append({
                **item,
                "keyword_score": round(exact, 4),
                "semantic_score": round(similarity, 4),
                "combined_score": round(score, 4)
            })

        ranked.sort(
            key=lambda item: (
                -item["combined_score"],
                item["id"]
            )
        )

        seen = set()

        for item in ranked:

            canonical = " ".join(
                item["text"].lower().split()
            )

            if canonical in seen:
                continue

            seen.add(canonical)

            result["project_evidence"].append(item)

            if len(result["project_evidence"]) >= limit:
                break

        if query_vector and any(vectors):
            result["retrieval_method"] = (
                "local_nomic_hybrid"
            )

        if result["project_evidence"]:
            result["status"] = (
                "evidence_review_required"
            )

        if result["constraints"]:
            result["status"] = (
                "limiting_evidence_present"
            )

        result["embedding_metrics"] = (
            self.cache.metrics()
        )

        return result
