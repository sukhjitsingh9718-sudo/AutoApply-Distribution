"""Bounded CPU-only local embeddings; no public endpoint or silent AI fallback."""

from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path

import requests


def cosine(left, right):
    if len(left) != len(right) or not left:
        raise ValueError("Incompatible embedding dimensions")
    norm = math.sqrt(sum(x * x for x in left) * sum(x * x for x in right))
    return sum(a * b for a, b in zip(left, right)) / norm if norm else 0.0


def validate_vectors(vectors, count):
    if not isinstance(vectors, list) or len(vectors) != count or not vectors:
        raise ValueError("Missing embedding vectors")
    size = len(vectors[0]) if isinstance(vectors[0], list) else 0
    if not 32 <= size <= 4096:
        raise ValueError("Unexpected embedding dimensions")
    for vector in vectors:
        if not isinstance(vector, list) or len(vector) != size or not all(
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
            for x in vector
        ) or sum(x * x for x in vector) <= 0:
            raise ValueError("Invalid embedding vector")
    return vectors


def embed(texts, cache: Path, query=False, stopped=lambda: False):
    if not texts or len(texts) > 200 or any(not t.strip() or len(t) > 6000 for t in texts):
        raise ValueError("Embedding input outside complete-statement bounds")
    cache.mkdir(parents=True, exist_ok=True)
    prefix = "search_query: " if query else "search_document: "
    model = "nomic-embed-text:v1.5"
    result = [None] * len(texts)
    missing, positions = [], []
    started = time.monotonic()
    with requests.Session() as session:
        session.trust_env = False
        identity = session.get("http://127.0.0.1:11434/api/tags", timeout=(3, 10), allow_redirects=False)
        identity.raise_for_status()
        # Actual installed weight digest prevents stale vectors after replacement.
        inventory = identity.json()
        if not isinstance(inventory, dict) or not isinstance(inventory.get("models"), list) or any(not isinstance(m, dict) for m in inventory["models"]):
            raise ValueError("Invalid local embedding inventory")
        model_key = next((m.get("digest") for m in inventory["models"] if m.get("name") == model), None)
        if not isinstance(model_key, str) or len(model_key) != 64:
            raise ValueError("Installed embedding weight identity unavailable")
        for index, text in enumerate(texts):
            key = hashlib.sha256((model + model_key + prefix + text).encode()).hexdigest()
            path = cache / (key + ".json")
            try:
                result[index] = validate_vectors([json.loads(path.read_text())], 1)[0]
            except (OSError, ValueError, TypeError):
                missing.append(prefix + text)
                positions.append((index, path))
        # Small sequential batches bound CPU/RAM and permit cancellation.
        for start in range(0, len(missing), 8):
            if stopped() or time.monotonic() - started > 110:
                raise ValueError("Semantic retrieval cancelled or total budget exceeded")
            batch = missing[start:start + 8]
            response = session.post(
                "http://127.0.0.1:11434/api/embed",
                json={"model": model, "input": batch, "truncate": False, "keep_alive": "2m", "options": {"num_gpu": 0, "num_thread": 4, "num_ctx": 2048}},
                timeout=(3, 45),
                allow_redirects=False,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Invalid local embedding response")
            vectors = validate_vectors(payload.get("embeddings"), len(batch))
            for (index, path), vector in zip(positions[start:start + 8], vectors):
                result[index] = vector
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(vector), encoding="utf-8")
                temporary.replace(path)
    return validate_vectors(result, len(texts)), {"model": model, "model_identity": model_key, "cpu_only": True, "cache_hits": len(texts) - len(missing), "requests": math.ceil(len(missing) / 8), "seconds": round(time.monotonic() - started, 3)}
