"""Conservative review of candidate-entered facts without modifying their evidence."""
import re
from collections import defaultdict

DATES = re.compile(r"\b(?:19|20)\d\d\b|\b(?:present|current)\b", re.I)


def audit_facts(facts):
    normalized = defaultdict(list)
    timelines = defaultdict(lambda: defaultdict(list))
    provenance = 0
    for fact in facts:
        normalized[(fact.section, " ".join(fact.text.casefold().split()))].append(fact.id)
        provenance += bool(fact.source_document and fact.source_sha256)
        if fact.section == "experience":
            first_line = fact.text.splitlines()[0]
            pieces = [piece.strip() for piece in first_line.split("|")]
            if len(pieces) >= 3 and (dates := DATES.findall("|".join(pieces[2:]))):
                role = tuple(" ".join(part.casefold().split()) for part in pieces[:2])
                signature = tuple(date.casefold().replace("current", "present") for date in dates)
                timelines[role][signature].append(fact.id)
    return {
        "facts": len(facts),
        "document_provenance": provenance,
        "duplicate_groups": [ids for ids in normalized.values() if len(ids) > 1],
        "possible_timeline_conflicts": [list(group.values()) for group in timelines.values() if len(group) > 1],
        "verified": sum(fact.verified for fact in facts),
        "note": "Date differences can be legitimate separate roles or rehires. Review the originals before changing facts.",
    }
