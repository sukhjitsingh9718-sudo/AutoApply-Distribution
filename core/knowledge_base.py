"""Knowledge Base — CRUD, LLM extraction, and resume ingestion.

Implements: TASK-030 M1 — core KB class for the smart resume reuse pipeline.
Processes uploaded documents via cloud LLM, stores categorized entries in SQLite,
and provides query/management operations.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from core.document_parser import extract_text

if TYPE_CHECKING:
    from db.database import Database

logger = logging.getLogger(__name__)

# Employer questions and explicit user verification are separate from legacy
# document extraction: generated prose must never become verified evidence.
class ApplicationKnowledge:
    """Profile-local question observations, verified context and approved answers."""

    def __init__(self, db):
        self.db = db
        with db._connect() as conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS employer_questions(
                    id TEXT PRIMARY KEY, group_key TEXT NOT NULL, source_url TEXT NOT NULL,
                    employer TEXT, role TEXT, observed TEXT NOT NULL, field_json TEXT NOT NULL,
                    authored INTEGER NOT NULL DEFAULT 0, category TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS question_groups ON employer_questions(group_key);
                CREATE TABLE IF NOT EXISTS personal_context(
                    id TEXT PRIMARY KEY, text TEXT NOT NULL, category TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS approved_application_answers(
                    id TEXT PRIMARY KEY, question TEXT NOT NULL, identity TEXT NOT NULL,
                    answer TEXT NOT NULL, profile_digest TEXT NOT NULL, evidence TEXT NOT NULL,
                    approved INTEGER NOT NULL DEFAULT 0, updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS answer_policy(
                    id INTEGER PRIMARY KEY CHECK(id=1), target INTEGER NOT NULL DEFAULT 3,
                    inspect_limit INTEGER NOT NULL DEFAULT 200, semantic INTEGER NOT NULL DEFAULT 0);
                INSERT OR IGNORE INTO answer_policy(id) VALUES(1);
                CREATE TABLE IF NOT EXISTS question_semantic_links(
                    left_id TEXT NOT NULL, right_id TEXT NOT NULL, score REAL NOT NULL,
                    PRIMARY KEY(left_id,right_id));
            ''')

    @staticmethod
    def normalize(text):
        import re
        import unicodedata

        text = unicodedata.normalize('NFKC', str(text)).casefold()
        text = re.sub(r'\b(?:please|your|you|the|a|an|what is|what are|provide|enter)\b', ' ', text)
        return ' '.join(re.findall(r'[\w]+', text))

    @staticmethod
    def category(label):
        import re

        for category, pattern in [
            ('sensitive', r'gender|ethnic|race\b|disabil|veteran|religion|birth'),
            ('legal', r'consent|agree|privacy|declar|certify|restrictions|criminal'),
            ('eligibility', r'visa|sponsor|authoriz|eligible|relocat|based in|located in|country|travel'),
            ('compensation', r'salary|compensation|pay expectation'),
            ('employer-specific', r'why.{0,60}(?:company|join|us\b|this role)|what attracts'),
            ('academic', r'grade|gpa|cgpa|school|degree|university'),
            ('personal', r'name|email|phone|address|city|linkedin|portfolio'),
            ('behavioural', r'challenge|conflict|problem|leadership|customer'),
            ('technical', r'python|sql|technical|technology|programming|framework'),
            ('professional', r'experience|employment|company|notice|project|achievement'),
        ]:
            if re.search(pattern, label, re.I):
                return category
        return 'employer-specific'

    @classmethod
    def identity(cls, field):
        import hashlib

        return hashlib.sha256(json.dumps([cls.normalize(field.get('label', '')), field.get('type'), field.get('options', [])], sort_keys=True).encode()).hexdigest()

    @classmethod
    def group_identity(cls, field):
        """Same question meaning may use different employer-specific option IDs."""
        import hashlib

        kind = {'combobox': 'select', 'multi_value_single_select': 'select', 'radio_group': 'select'}.get(field.get('type'), field.get('type'))
        label = cls.normalize(field.get('label', ''))
        options = sorted(cls.normalize(o.get('label', '')) for o in field.get('options', []))
        return hashlib.sha256(json.dumps([label, kind, options], sort_keys=True).encode()).hexdigest()

    @staticmethod
    def now():
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()

    def collect(self, job, observation):
        """Persist only public metadata. Never save browser values or draft answers."""
        import hashlib

        allowed = {'name', 'label', 'type', 'required', 'options', 'max_length', 'min_length', 'word_limit', 'label_verified'}
        count = 0
        with self.db._connect() as conn:
            for raw in observation.get('fields', [])[:200]:
                if not raw.get('label'):
                    continue
                field = {k: v for k, v in raw.items() if k in allowed}
                identity = self.identity(field)
                url = observation.get('url') or job.apply_url
                key = hashlib.sha256((url + identity + raw.get('name', '')).encode()).hexdigest()
                conn.execute('INSERT INTO employer_questions VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET group_key=excluded.group_key,observed=excluded.observed,field_json=excluded.field_json,authored=excluded.authored', (key, self.group_identity(field), url, job.company, job.title, self.now(), json.dumps(field), int(bool(observation.get('applicant_authored'))), self.category(field['label'])))
                count += 1
        return count

    def context(self):
        with self.db._connect() as conn:
            return [dict(r) for r in conn.execute('SELECT * FROM personal_context ORDER BY updated DESC')]

    def effective_profile(self, profile):
        from config.settings import CandidateFact

        result = profile.model_copy(deep=True)
        for fact in self.context():
            if fact['verified']:
                section = {'professional': 'experience', 'technical': 'skills', 'academic': 'education', 'behavioural': 'project'}.get(fact['category'], 'summary')
                result.master_facts.append(CandidateFact.model_validate(dict(id='context_' + fact['id'], section=section, text=fact['text'], verified=True)))
        return result

    def digest(self, profile):
        import hashlib

        return hashlib.sha256(json.dumps(self.effective_profile(profile).model_dump(), sort_keys=True).encode()).hexdigest()

    def save_context(self, text, category='professional', *, key=None, confirmed=False):
        import re
        import uuid

        if not isinstance(text, str) or not 3 <= len(text.strip()) <= 6000:
            raise ValueError('Enter 3–6000 characters of source context')
        if category not in {'professional', 'technical', 'academic', 'behavioural', 'personal', 'eligibility', 'compensation', 'sensitive', 'legal', 'employer-specific'}:
            raise ValueError('Unknown knowledge category')
        key = key or uuid.uuid4().hex
        if not isinstance(key, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,60}', key):
            raise ValueError('Invalid context identifier')
        with self.db._connect() as conn:
            conn.execute('INSERT INTO personal_context VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET text=excluded.text,category=excluded.category,verified=excluded.verified,source=excluded.source,updated=excluded.updated', (key, text.strip(), category, int(confirmed is True), 'explicit_user_confirmation' if confirmed else 'user_context_unverified', self.now()))
        return key

    def approve(self, field, answer, profile, evidence, *, confirmed=False):
        import uuid

        if confirmed is not True or self.category(field.get('label', '')) in {'sensitive', 'legal', 'eligibility', 'employer-specific'} or field.get('applicant_authored'):
            raise ValueError('Declarations, eligibility, employer-specific and applicant-authored answers cannot be approved for cross-job reuse')
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 6000 or not isinstance(evidence, str) or len(evidence.strip()) < 5:
            raise ValueError('Provide the answer and supporting source; explicitly approve reuse')
        from core.application_preparation import answer_within_limits

        if not answer_within_limits(field, answer):
            raise ValueError('Answer exceeds field limits or allowed options')
        key = uuid.uuid4().hex
        with self.db._connect() as conn:
            conn.execute('INSERT INTO approved_application_answers VALUES(?,?,?,?,?,?,?,?)', (key, field['label'], self.identity(field), answer.strip(), self.digest(profile), evidence, 1, self.now()))
        return key

    def answers(self, profile):
        current = self.digest(profile)
        with self.db._connect() as conn:
            return [{**dict(r), 'stale': r['profile_digest'] != current} for r in conn.execute('SELECT * FROM approved_application_answers ORDER BY updated DESC')]

    def route(self, fields, profile, *, authored=False, cache=None, allow_reuse=True):
        """Safe deterministic first, explicit approved reuse next, then draft-only RAG."""
        from core.application_preparation import answer_within_limits

        approved = [r for r in self.answers(profile) if r['approved'] and not r['stale']] if allow_reuse else []
        for field in fields:
            category = self.category(field.get('label', ''))
            field['answer_category'] = category
            if authored:
                field.update(answer_method='applicant_authored', answer_readiness='manual', reuse_prohibited=True)
                continue
            if category in {'sensitive', 'legal'}:
                field.update(answer_method='individual_consent', answer_readiness='manual', reuse_prohibited=True)
                continue
            if field.get('answer'):
                if not answer_within_limits(field, field['answer']):
                    field.update(answer='', answer_method='missing_information', answer_readiness='manual', answer_note='Mapped answer does not fit current employer constraints')
                    continue
                field.update(answer_method=field.get('source', 'verified_profile'), answer_readiness='review' if field.get('answer_review_required') else 'supported')
                continue
            if category in {'eligibility', 'employer-specific'} or field.get('type') == 'input_file':
                field.update(answer_method='employer_specific_manual', answer_readiness='manual')
                continue
            reusable = category in {"professional", "technical", "academic"} and not any(
                field.get(key) for key in ("help_text", "description", "instructions", "reuse_prohibited", "applicant_authored")
            )
            found = next((r for r in approved if r['identity'] == self.identity(field)), None) if reusable else None
            method = 'exact_approved_reuse'
            # Semantic results are suggestions only. Different negation, company,
            # tenure or options can invert the meaning despite high similarity.
            if found and answer_within_limits(field, found['answer']):
                field.update(answer=found['answer'], source=method, answer_method=method, evidence=found['evidence'], answer_readiness='supported', approved_answer_id=found['id'])
            else:
                field.update(answer_method='missing_information', answer_readiness='missing')

    def snapshot(self, profile, search=''):
        from core.application_preparation import map_observed_fields

        with self.db._connect() as conn:
            observations = [dict(r) for r in conn.execute('SELECT * FROM employer_questions ORDER BY observed DESC')]
            policy = dict(conn.execute('SELECT * FROM answer_policy WHERE id=1').fetchone())
            links = [dict(r) for r in conn.execute('SELECT * FROM question_semantic_links ORDER BY score DESC')]
        groups: dict[str, dict] = {}
        for row in observations:
            if search and search.casefold() not in (row['field_json'] + row['employer'] + row['role']).casefold():
                continue
            field = json.loads(row['field_json'])
            group = groups.setdefault(row['group_key'], {'id': row['group_key'], 'question': field['label'], 'category': row['category'], 'count': 0, 'contexts': [], 'field': field, 'authored': False})
            group['count'] += 1
            group['contexts'].append({k: row[k] for k in ('source_url', 'employer', 'role', 'observed', 'authored')})
            group['authored'] |= bool(row['authored'])
        items = sorted(groups.values(), key=lambda g: (-int(bool(g['field'].get('required'))), -g['count'], g['question']))
        for group in items:
            fields = map_observed_fields([group['field']], profile, [])
            self.route(fields, profile, authored=group['authored'])
            group['answer'] = fields[0]
        inbox = [g for g in items if g['field'].get('required') and not g['answer'].get('answer') and g['field'].get('type') != 'input_file']
        questionnaire = []
        for category in dict.fromkeys(g['category'] for g in inbox):
            subset = [g for g in inbox if g['category'] == category]
            questionnaire.append({'category': category, 'questions': subset, 'frequency': sum(g['count'] for g in subset)})
        return {'forms': len({r['source_url'] for r in observations}), 'observations': len(observations), 'groups': items, 'group_count': len(items), 'semantic_links': links, 'automatically_answerable': sum(
            bool(
                g['answer'].get('answer')
                and g['answer'].get('answer_readiness') == 'supported'
                and not g['answer'].get('reuse_prohibited')
                and not g['answer'].get('answer_review_required')
            )
            for g in items
        ), 'questionnaire': questionnaire, 'context': self.context(), 'answers': self.answers(profile), 'policy': policy, 'verified_facts': [f.model_dump() for f in profile.master_facts if f.verified], 'semantic_note': 'Normalized groups are safe equivalence groups; embedding similarity is advisory and never certifies equivalent meaning.'}

    def cluster_questions(self, cache):
        """Local CPU semantic links retain every original wording and restriction."""
        from core.daily_operations import stopped
        from core.semantic_retrieval import cosine, embed

        with self.db._connect() as conn:
            rows = [dict(r) for r in conn.execute('SELECT group_key,category,field_json FROM employer_questions GROUP BY group_key ORDER BY group_key')]
        vectors, timings = [], []
        for start in range(0, len(rows), 100):
            batch = rows[start:start + 100]
            vector, metrics = embed([json.loads(r['field_json'])['label'] for r in batch], cache, stopped=stopped)
            vectors.extend(vector)
            timings.append(metrics)
        links = []
        for i, row in enumerate(rows):
            if stopped():
                raise ValueError('Semantic clustering stopped')
            field = json.loads(row['field_json'])
            for j in range(i):
                other = rows[j]
                other_field = json.loads(other['field_json'])
                if row['category'] != other['category'] or field.get('type') != other_field.get('type') or field.get('options', []) != other_field.get('options', []):
                    continue
                similarity = cosine(vectors[i], vectors[j])
                if similarity >= .9:
                    links.append((row['group_key'], other['group_key'], round(similarity, 4)))
        with self.db._connect() as conn:
            conn.execute('DELETE FROM question_semantic_links')
            conn.executemany('INSERT INTO question_semantic_links VALUES(?,?,?)', links)
        return {'groups': len(rows), 'advisory_links': len(links), 'embedding_batches': timings, 'automatic_equivalence_claimed': False}

    def semantic_suggestions(self, fields, profile, cache):
        """Retrieve local approved answers; similar wording still needs review."""
        from core.semantic_retrieval import cosine, embed

        answers = [a for a in self.answers(profile) if not a['stale'] and a['approved']][:100]
        eligible = [f for f in fields if not f.get('answer') and self.category(f.get('label', '')) not in {'legal', 'sensitive', 'eligibility', 'employer-specific'} and not f.get('reuse_prohibited') and f.get('type') in {'input_text', 'textarea'}][:100]
        if not answers or not eligible:
            return {'requests': 0, 'suggestions': 0}
        vectors, metrics = embed([a['question'] for a in answers] + [f['label'] for f in eligible], cache)
        suggestions = 0
        for field, vector in zip(eligible, vectors[len(answers):]):
            ranked = sorted(((cosine(vector, v), a) for v, a in zip(vectors[:len(answers)], answers)), key=lambda x: -x[0])
            score, answer = ranked[0]
            if score >= .90 and (len(ranked) == 1 or score - ranked[1][0] >= .05):
                field.update(suggested_answer=answer['answer'], suggested_answer_id=answer['id'], semantic_similarity=round(score, 4), answer_method='semantic_approved_suggestion', answer_readiness='review', evidence=answer['evidence'])
                suggestions += 1
        return {**metrics, 'suggestions': suggestions}

    def retrieve_facts(self, fields, profile, cache):
        """Rank complete verified experience with the existing local embeddings."""
        from core.experience_library import build_library
        from core.semantic_retrieval import cosine, embed

        source = [f.model_dump() for f in self.effective_profile(profile).master_facts if f.verified]
        bullets = build_library(source)['bullets'] if source else []
        facts = [{'id': b['id'], 'text': b['text'], 'source_id': b['source_id']} for b in bullets if not b['header'] and b['section'] in {'experience', 'project'} and len(b['text']) <= 1000][:100]
        questions = [f for f in fields if not f.get('answer') and not f.get('reuse_prohibited') and f.get('type') in {'textarea', 'input_text'} and self.category(f['label']) in {'technical', 'professional', 'behavioural'}][:3]
        if not facts or not questions:
            return {'retrieved': 0}
        documents, dm = embed([f['text'] for f in facts], cache)
        queries, qm = embed([f['label'] for f in questions], cache, query=True)
        for field, vector in zip(questions, queries):
            ranked = sorted(((cosine(vector, v), f) for v, f in zip(documents, facts)), key=lambda x: -x[0])
            field['retrieved_facts'] = [f for score, f in ranked[:2] if score >= .35]
            field['retrieval_method'] = 'local_cpu_nomic_embedding'
            field['retrieval_metrics'] = {'documents': dm, 'queries': qm}
        return {'retrieved': len(questions), 'documents': dm, 'queries': qm}

    def queue_collection(self, root, *, limit=None):
        """Use the existing durable worker for public-only inspection, no CVs."""
        import hashlib
        import time

        from core.daily_operations import stopped
        from core.job_policy import canonical_job_url
        from core.operations import read_queue
        from routes.personalization import REQUEST_SCHEMA

        if stopped():
            raise ValueError('Local work is stopped or paused')
        with self.db._connect() as conn:
            policy = dict(conn.execute('SELECT * FROM answer_policy WHERE id=1').fetchone())
        cap = min(200, limit if isinstance(limit, int) else policy['inspect_limit'])
        if cap < 1:
            raise ValueError('Choose 1–200 forms')
        jobs = [p['job'] for p in read_queue(root)['jobs']]
        latest = Path(root) / 'profile/discovery/latest.json'
        if latest.is_file():
            report = json.loads(latest.read_text(encoding='utf-8'))
            # Public question research is independent of application eligibility.
            # This queue performs inspection only and cannot submit applications.
            research_jobs = [
                r['job']
                for r in report.get('decisions', [])
                if isinstance(r.get('job'), dict)
                and isinstance(r['job'].get('apply_url'), str)
                and r['job']['apply_url'].startswith('https://')
            ]

            # Rotate employers to improve question diversity.
            from collections import defaultdict, deque

            employer_groups: dict = defaultdict(deque)
            for job in research_jobs:
                employer = str(
                    job.get('company')
                    or job.get('employer')
                    or 'unknown'
                ).strip().casefold()
                employer_groups[employer].append(job)

            while employer_groups:
                for employer in list(employer_groups):
                    jobs.append(employer_groups[employer].popleft())
                    if not employer_groups[employer]:
                        del employer_groups[employer]
        queued, seen = 0, set()
        with self.db._connect() as conn:
            conn.executescript(REQUEST_SCHEMA)
            conn.execute('BEGIN IMMEDIATE')
            pending = conn.execute("SELECT COUNT(*) FROM cv_requests WHERE id LIKE 'collect:%' AND state IN ('queued','running')").fetchone()[0]
            for job in jobs:
                if queued + pending >= cap:
                    break
                url = canonical_job_url(job['apply_url'])
                if url in seen:
                    continue
                seen.add(url)
                key = 'collect:' + hashlib.sha256(url.encode()).hexdigest()
                old = conn.execute('SELECT updated,state FROM cv_requests WHERE id=?', (key,)).fetchone()
                if old and (old['state'] in {'queued', 'running'} or old['updated'] > time.time() - 86400):
                    continue
                conn.execute("INSERT INTO cv_requests(id,job_json,updated) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET state='queued',updated=excluded.updated,note=NULL", (key, json.dumps(job), time.time()))
                queued += 1
        return {'queued': queued, 'distinct_candidates': len(seen), 'limit': cap, 'candidate_data_transmitted': False}

    def queue_daily_preparation(self, root, *, current_jobs=None, observed=None):
        """Existing eligible packets can reuse CVs, independently of the CV cap."""
        from core.job_policy import canonical_job_url
        from core.operations import attachment_valid, read_queue
        from routes.personalization import queue_preparation

        with self.db._connect() as conn:
            target = conn.execute('SELECT target FROM answer_policy WHERE id=1').fetchone()[0]
        candidates = [p for p in read_queue(root)['jobs'] if not p.get('application_approved') and p.get('eligibility', {}).get('status') in {'india', 'worldwide'} and not p.get('automatic_inspection', {}).get('applicant_authored')]
        queued = 0
        for packet in candidates:
            if queued >= (min(target, 5) if current_jobs is not None else target):
                break
            if current_jobs is None:
                if packet.get('live_status') in {'active_public_feed', 'active_manual_review'}:
                    queued += bool(queue_preparation(packet['id']))
                continue
            job = packet["job"]
            fresh = current_jobs.get(canonical_job_url(job["apply_url"]))
            if fresh and all(job.get(k) == fresh.get(k) for k in ("description", "title", "company", "location")) and attachment_valid(root, packet):
                queued += bool(queue_preparation(packet['id'], observed=observed))
        return queued

# Valid KB entry categories
VALID_CATEGORIES = frozenset({
    "experience", "skill", "education", "project", "summary",
    "certification", "award", "volunteer", "contact",
})

EXTRACTION_PROMPT = """
You are an expert career consultant. Parse this document into structured resume components.

For EACH item you extract, output it as a JSON object with these fields:
- "category": one of "experience", "skill", "education", "project", "summary", "certification", "award", "volunteer"
- "text": the polished, professional bullet point or entry. Use strong action verbs, quantify with metrics where present. Keep concise (1-2 lines max).
- "job_title": the role/degree title (e.g., "Software Engineer", "Master of Science in ECE"). Null for skills/certs/summary.
- "company": the company or institution name (e.g., "Robert Bosch LLC", "University of Washington"). Null for skills/certs/summary.
- "start_date": start date if applicable (e.g., "September 2022", "2020", "Jan 2019"). Null if not time-bound.
- "end_date": end date if applicable (e.g., "June 2024", "Present", "2023"). Null if not time-bound.
- "location": city/state/country if mentioned (e.g., "Seattle, WA", "Remote"). Null if not specified.
- "job_types": array of job categories this entry is relevant to. Choose from: ["backend", "frontend", "fullstack", "data_engineer", "data_scientist", "devops", "cloud", "ml_engineer", "mobile", "security", "management", "product", "qa", "embedded", "general"]

Rules:
- Extract EVERY distinct achievement, skill, education entry, project, and certification
- Make bullet points professional and ATS-optimized: "Verb + What + Metric + Context"
- Do NOT invent metrics or facts not present in the source
- DO improve grammar, tense consistency, and professional tone
- Extract EACH skill as its OWN separate entry (e.g., "Python" is one entry, "Flask" is another, "Django" is another). Do NOT group multiple skills into a single entry.
- For experience/education entries, ALWAYS provide "job_title" and "company" as separate fields
- NEVER embed dates, location, company, or job title in the "text" field
- Create 2-3 summary sentences that capture the person's overall profile, tagged by job type

Output ONLY a JSON array of objects. No preamble, no explanation.

---
DOCUMENT CONTENT:
{document_text}
"""


class KnowledgeBase:
    """Manages the resume knowledge base: upload processing, CRUD, and queries."""

    def __init__(self, db: "Database") -> None:
        self.db = db

    def process_upload(
        self,
        file_path: Path,
        llm_config,
        upload_dir: Path | None = None,
    ) -> int:
        """Full pipeline: extract text -> LLM -> insert entries.

        Args:
            file_path: Path to the uploaded document.
            llm_config: LLMConfig with provider, api_key, model.
            upload_dir: Optional directory to copy file to for storage.

        Returns:
            Number of entries inserted.
        """
        # 1. Extract raw text
        raw_text = extract_text(file_path)
        if not raw_text.strip():
            logger.warning("Empty text extracted from %s", file_path.name)
            return 0

        # 2. Store upload record
        file_type = file_path.suffix.lstrip(".").lower()
        stored_path = str(file_path)
        if upload_dir:
            upload_dir.mkdir(parents=True, exist_ok=True)
            dest = upload_dir / file_path.name
            if not dest.exists():
                import shutil
                shutil.copy2(str(file_path), str(dest))
            stored_path = str(dest)

        llm_provider = getattr(llm_config, "provider", None) if llm_config else None
        llm_model = getattr(llm_config, "model", None) if llm_config else None

        doc_id = self.db.save_uploaded_document(
            filename=file_path.name,
            file_type=file_type,
            file_path=stored_path,
            raw_text=raw_text,
            llm_provider=llm_provider,
            llm_model=llm_model,
        )

        # 3. Extract entries via LLM
        entries = self._extract_via_llm(raw_text, llm_config)

        # 4. Insert entries with dedup
        inserted = self._insert_entries(entries, doc_id)
        logger.info(
            "Processed upload %s: %d entries extracted, %d inserted (deduped)",
            file_path.name, len(entries), inserted,
        )
        return inserted

    def _extract_via_llm(self, text: str, llm_config) -> list[dict]:
        """Call cloud LLM to extract structured entries from raw text."""
        from core.ai_engine import invoke_llm

        # Truncate very long documents to avoid token limits
        truncated = text[:12000]
        prompt = EXTRACTION_PROMPT.format(document_text=truncated)

        response = invoke_llm(prompt, llm_config)

        # Parse JSON response — handle potential markdown fences
        cleaned = response.strip()
        if cleaned.startswith("```"):
            # Strip markdown code block
            lines = cleaned.split("\n")
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines)

        try:
            entries = json.loads(cleaned)
        except json.JSONDecodeError as e:
            logger.error("Failed to parse LLM extraction response: %s", e)
            return []

        if not isinstance(entries, list):
            logger.error("LLM extraction response is not a JSON array")
            return []

        # Validate entries
        valid = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            category = entry.get("category", "").strip().lower()
            text = entry.get("text", "").strip()
            if category not in VALID_CATEGORIES or not text:
                continue
            valid.append({
                "category": category,
                "text": text,
                "job_title": entry.get("job_title"),
                "company": entry.get("company"),
                "start_date": entry.get("start_date"),
                "end_date": entry.get("end_date"),
                "location": entry.get("location"),
                "job_types": json.dumps(entry.get("job_types", ["general"])),
            })

        return valid

    def _insert_entries(self, entries: list[dict], doc_id: int) -> int:
        """Insert entries into KB with dedup. Returns count of new entries."""
        inserted = 0
        for entry in entries:
            # Create/find role for entries with job_title + company
            role_id = None
            job_title = entry.get("job_title")
            company = entry.get("company")
            if job_title and company:
                role_id = self.db.save_role(
                    title=job_title.strip(),
                    company=company.strip(),
                    start_date=entry.get("start_date"),
                    end_date=entry.get("end_date"),
                    location=entry.get("location"),
                    source_doc_id=doc_id,
                )

            # Build subsection fallback for entries without a role
            subsection = entry.get("subsection")
            if not role_id and not subsection and job_title:
                subsection = f"{job_title} — {company}" if company else job_title

            result = self.db.save_kb_entry(
                category=entry["category"],
                text=entry["text"],
                subsection=subsection,
                role_id=role_id,
                job_types=entry.get("job_types"),
                tags=entry.get("tags"),
                source_doc_id=doc_id,
            )
            if result is not None:
                inserted += 1
        return inserted

    def ingest_entries(self, entries: list[dict], doc_id: int | None = None) -> int:
        """Insert pre-parsed entries (from resume_parser or manual add).

        Args:
            entries: List of dicts with category, text, subsection, job_types, tags.
            doc_id: Optional source document id.

        Returns:
            Number of entries inserted.
        """
        inserted = 0
        for entry in entries:
            category = entry.get("category", "").strip().lower()
            text = entry.get("text", "").strip()
            if category not in VALID_CATEGORIES or not text:
                continue
            result = self.db.save_kb_entry(
                category=category,
                text=text,
                subsection=entry.get("subsection"),
                role_id=entry.get("role_id"),
                job_types=entry.get("job_types"),
                tags=entry.get("tags"),
                source_doc_id=doc_id,
            )
            if result is not None:
                inserted += 1
        return inserted

    def ingest_generated_resume(self, resume_md_path: Path) -> int:
        """Parse an LLM-generated resume and ingest its entries into KB.

        Args:
            resume_md_path: Path to the markdown resume file.

        Returns:
            Number of entries inserted.
        """
        from core.resume_parser import parse_resume_md

        if not resume_md_path.exists():
            logger.warning("Resume file not found for ingestion: %s", resume_md_path)
            return 0

        md_text = resume_md_path.read_text(encoding="utf-8")
        entries = parse_resume_md(md_text)
        return self.ingest_entries(entries)

    def get_all_entries(
        self,
        category: str | None = None,
        active_only: bool = True,
        search: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict]:
        """Return KB entries with optional filtering."""
        return self.db.get_kb_entries(
            category=category,
            active_only=active_only,
            search=search,
            limit=limit,
            offset=offset,
        )

    def get_entry(self, entry_id: int) -> dict | None:
        """Return a single KB entry."""
        return self.db.get_kb_entry(entry_id)

    def get_entries_by_ids(self, entry_ids: list[int]) -> list[dict]:
        """Fetch specific entries by IDs."""
        return self.db.get_kb_entries_by_ids(entry_ids)

    def update_entry(
        self,
        entry_id: int,
        text: str | None = None,
        subsection: str | None = None,
        job_types: str | None = None,
        tags: str | None = None,
    ) -> bool:
        """Update an entry. Returns True if found and updated."""
        return self.db.update_kb_entry(
            entry_id=entry_id,
            text=text,
            subsection=subsection,
            job_types=job_types,
            tags=tags,
        )

    def soft_delete_entry(self, entry_id: int) -> bool:
        """Soft-delete an entry. Returns True if found."""
        return self.db.soft_delete_kb_entry(entry_id)

    def get_stats(self) -> dict:
        """Return KB statistics."""
        return self.db.get_kb_stats()
