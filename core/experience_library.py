"""Private, reproducible experience library: verified source text is authoritative."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from core.grounded_cv import BULLET, evidence_units


def build_library(facts):
    if not facts or any(f.get("verified") is not True for f in facts):
        raise ValueError("Only explicitly verified master facts may enter the library")
    if len({f["id"] for f in facts}) != len(facts):
        raise ValueError("Duplicate master fact identifiers")
    rows = []
    for fact in facts:
        units = evidence_units([fact])
        context = ""
        for index, unit in enumerate(units):
            text = unit["text"]
            header = unit["header"]
            if fact["section"] == "project":
                # Reparse complete project boundaries rather than detach dates.
                continue
            if header:
                context = text
            rows.append(_row(fact, text, index, context, header))
        if fact["section"] == "project":
            chunks: list[list] = []
            for line in fact["text"].splitlines():
                line = line.strip()
                if not line:
                    continue
                if BULLET.match(line):
                    chunks.append([BULLET.sub("", line), context, False])
                elif re.search(r"(?:19|20)\d{2}|\bPresent\b", line):
                    context = line
                    chunks.append([line, context, True])
                elif chunks:
                    chunks[-1][0] += " " + line
                else:
                    chunks.append([line, context, False])
            for index, (text, context, header) in enumerate(chunks):
                rows.append(_row(fact, text, index, context, header))
    payload = json.dumps(rows, sort_keys=True, ensure_ascii=False)
    return {
        "version": 1,
        "verification": "Inherited explicit source-fact verification; not independently checked employment",
        "fingerprint": hashlib.sha256(payload.encode()).hexdigest(),
        "facts": facts,
        "bullets": rows,
    }


def _row(fact, text, index, context, header):
    digest = hashlib.sha256((fact["id"] + "\0" + str(index) + "\0" + text).encode()).hexdigest()
    return {
        "id": "b" + digest[:20],
        "source_id": fact["id"],
        "section": fact["section"],
        "text": text,
        "context": context,
        "header": header,
        "source_document": fact.get("source_document"),
        "source_sha256": fact.get("source_sha256"),
        "verified": True,
    }


def save_library(library, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "experience-library.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(library, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    return path
