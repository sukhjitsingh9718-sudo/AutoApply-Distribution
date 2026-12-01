"""Rank candidate-provided originals without changing their source documents."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

WORDS = re.compile(r"[a-z][a-z+#]{2,}")
STOPWORDS = {"the", "and", "for", "with", "you", "our", "your", "will", "are", "this", "that", "from", "have", "years", "experience"}


@lru_cache(maxsize=64)
def _source_terms(path, modified, size):
    from core.document_parser import extract_text

    content = extract_text(path)
    return frozenset(WORDS.findall(content.lower()[:100000]))


def rank_resumes(job, config):
    """Return stable scores and summaries for the current posting's eligible originals."""
    from core.job_policy import required_experience

    options = getattr(config, "resumes", [])
    if not isinstance(options, list):
        return []
    title = job.title.lower()
    text = f"{title} {job.description}".lower()
    title_terms = set(WORDS.findall(title)) - {"the", "and", "for"}
    required_terms = set(WORDS.findall(job.description.lower())) - STOPWORDS
    minimum = required_experience(job.description)
    ranked = []
    for option in options:
        path = Path(option.path).expanduser()
        if not option.enabled or not path.is_file() or path.suffix.lower() not in {".pdf", ".docx"}:
            continue
        if option.job_categories and not any(category.lower() in title for category in option.job_categories):
            continue
        years = getattr(option, "experience_years", None)
        if minimum is not None and years is not None and years < minimum:
            continue
        if any(keyword.lower() not in text for keyword in getattr(option, "required_keywords", [])):
            continue
        tag_score = 0
        for keyword in option.keywords:
            term = r"\b" + re.escape(keyword.lower()) + r"\b"
            tag_score += 3 if re.search(term, title) else 1 if re.search(term, text) else 0
        try:
            stat = path.stat()
            seen = _source_terms(path, stat.st_mtime_ns, stat.st_size)
        except Exception:
            seen = None  # Configured metadata still applies if extraction is unavailable.
        title_matches = len(title_terms & seen) if seen else 0
        requirement_matches = len(required_terms & seen) if seen else 0
        ranked.append({"name": option.name, "path": path, "score": tag_score + 4 * title_matches + min(20, requirement_matches),
                       "tag_score": tag_score, "title_terms": title_matches, "requirement_terms": requirement_matches,
                       "content_available": bool(seen)})
    return sorted(ranked, key=lambda option: -option["score"])


def select_resume(job, config) -> Path | None:
    ranked = rank_resumes(job, config)
    return ranked[0]["path"] if ranked else None
