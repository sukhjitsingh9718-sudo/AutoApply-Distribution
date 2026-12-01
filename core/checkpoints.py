"""Durable application journal. Uncertain submissions can never auto-resume."""
from __future__ import annotations

import json
from dataclasses import asdict

from core.job_policy import canonical_job_url

SCHEMA = '''
CREATE TABLE IF NOT EXISTS application_checkpoints (
 job_key TEXT PRIMARY KEY, job_json TEXT NOT NULL, stage TEXT NOT NULL,
 resume_path TEXT, cover_letter TEXT, description_path TEXT,
 submission_started INTEGER NOT NULL DEFAULT 0,
 note TEXT, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
'''


class Checkpoints:
    def __init__(self, db):
        self.db = db
        with db._connect() as connection:
            connection.executescript(SCHEMA)

    def prepare(self, job, resume_path=None, cover_letter='', description_path=None):
        key = canonical_job_url(job.apply_url)
        with self.db._connect() as conn:
            conn.execute('''INSERT INTO application_checkpoints
                (job_key,job_json,stage,resume_path,cover_letter,description_path)
                VALUES (?,?,'prepared',?,?,?) ON CONFLICT(job_key) DO UPDATE SET
                resume_path=excluded.resume_path,cover_letter=excluded.cover_letter,
                description_path=excluded.description_path,updated_at=CURRENT_TIMESTAMP
                WHERE application_checkpoints.stage NOT IN ('confirmed','uncertain','submitting','applying')''',
                (key, json.dumps(asdict(job)), str(resume_path) if resume_path else None,
                 cover_letter, str(description_path) if description_path else None))

    def stage(self, url, stage, note=None):
        with self.db._connect() as conn:
            conn.execute('''UPDATE application_checkpoints SET stage=?,note=?,updated_at=CURRENT_TIMESTAMP
                            WHERE job_key=? AND stage NOT IN ('confirmed','uncertain','submitting')''',
                         (stage, note, canonical_job_url(url)))

    def artifacts(self, url):
        with self.db._connect() as conn:
            row = conn.execute('SELECT resume_path,cover_letter,description_path FROM application_checkpoints WHERE job_key=?', (canonical_job_url(url),)).fetchone()
        return dict(row) if row else None

    def claim(self, job, maximum: int | None = None) -> bool:
        with self.db._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO application_checkpoints (job_key,job_json,stage) VALUES (?,?,'prepared')",
                         (canonical_job_url(job.apply_url), json.dumps(asdict(job))))
        with self.db._connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if maximum is not None:
                used = {row[0] for row in conn.execute("SELECT job_key FROM application_checkpoints WHERE submission_started=1 AND date(updated_at,'localtime')=date('now','localtime')")}
                legacy = {canonical_job_url(row[0]) for row in conn.execute("SELECT apply_url FROM applications WHERE status IN ('applied','interview','interviewed','interviewing','offer','accepted','rejected','withdrawn') AND date(applied_at,'localtime')=date('now','localtime')")}
                active = conn.execute("SELECT COUNT(*) FROM application_checkpoints WHERE stage='applying'").fetchone()[0]
                if len(used | legacy) + active >= maximum:
                    return False
            cursor = conn.execute('''UPDATE application_checkpoints SET stage='applying',updated_at=CURRENT_TIMESTAMP
                WHERE job_key=? AND submission_started=0 AND stage IN
                ('prepared','approved','retry','interrupted','blocked','review','saved')''', (canonical_job_url(job.apply_url),))
            return bool(cursor.rowcount == 1)

    def submitting(self, url):
        with self.db._connect() as conn:
            cursor = conn.execute('''UPDATE application_checkpoints SET stage='submitting',submission_started=1,
                updated_at=CURRENT_TIMESTAMP WHERE job_key=? AND stage='applying' AND submission_started=0''',
                                  (canonical_job_url(url),))
            if cursor.rowcount != 1:
                raise RuntimeError('Submission journal unavailable; manual review required')

    def finish(self, url, result):
        with self.db._connect() as conn:
            conn.execute('''UPDATE application_checkpoints SET stage=CASE
                WHEN ? THEN 'confirmed' WHEN submission_started=1 THEN 'uncertain' ELSE 'blocked' END,
                submission_started=CASE WHEN ? THEN 1 ELSE submission_started END, note=?,updated_at=CURRENT_TIMESTAMP WHERE job_key=?''',
                         (bool(result.success), bool(result.success), result.error_message, canonical_job_url(url)))

    def recover(self):
        """Call once at process startup, before a worker can run."""
        with self.db._connect() as conn:
            conn.execute("""UPDATE application_checkpoints SET stage=CASE WHEN submission_started=1
                THEN 'uncertain' ELSE 'interrupted' END WHERE stage IN
                ('applying','submitting','prepared','review','approved')""")

    def pending(self):
        from bot.search.base import RawJob
        with self.db._connect() as conn:
            rows = conn.execute("SELECT * FROM application_checkpoints WHERE stage IN ('interrupted','prepared','review','approved') ORDER BY updated_at").fetchall()
        return [RawJob(**json.loads(row['job_json'])) for row in rows]

    def list(self):
        with self.db._connect() as conn:
            rows = conn.execute('SELECT job_key,job_json,stage,resume_path,submission_started,note,updated_at FROM application_checkpoints ORDER BY updated_at DESC LIMIT 500').fetchall()
        return [dict(row) for row in rows]

    def reconcile(self, key, decision):
        """Explicit human reconciliation; never silently release uncertainty."""
        if decision not in ('submitted', 'not_submitted', 'skip'):
            raise ValueError('Choose submitted, not_submitted or skip')
        with self.db._connect() as conn:
            # A currently executing submit must not be released by another UI request.
            row = conn.execute('SELECT * FROM application_checkpoints WHERE job_key=?', (key,)).fetchone()
            if row is None or row['stage'] in ('applying', 'submitting'):
                return False
            if row['stage'] == 'confirmed':
                return False
            stage = {'submitted':'confirmed','not_submitted':'interrupted','skip':'skipped'}[decision]
            conn.execute('UPDATE application_checkpoints SET stage=?,submission_started=?,note=?,updated_at=CURRENT_TIMESTAMP WHERE job_key=?',
                         (stage, decision == 'submitted' or (decision == 'skip' and bool(row['submission_started'])), 'Manually reconciled: '+decision, key))
            if decision == 'not_submitted':
                job = json.loads(row['job_json'])
                conn.execute("UPDATE applications SET status='error' WHERE external_id=? AND platform=? AND status!='applied'", (job['external_id'], job['platform']))
            return True
