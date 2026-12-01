"""One-application submission consent, separate from preparation approvals."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from bot.apply.base import ApplyResult
from bot.search.base import RawJob
from core.checkpoints import Checkpoints
from core.operations import LOCK, blockers, read_queue

SCHEMA = """CREATE TABLE IF NOT EXISTS submission_intents (
 token_hash TEXT PRIMARY KEY, packet_id TEXT NOT NULL, digest TEXT NOT NULL,
 expires REAL NOT NULL, state TEXT NOT NULL, policy_url TEXT NOT NULL,
 updated REAL NOT NULL, note TEXT);
"""
PLATFORMS = {"jobs.lever.co": "lever", "job-boards.greenhouse.io": "greenhouse", "boards.greenhouse.io": "greenhouse", "jobs.ashbyhq.com": "ashby"}


def packet_digest(packet):
    return hashlib.sha256(json.dumps(packet, sort_keys=True).encode()).hexdigest()


def checked_packet(root, key):
    from core.daily_operations import stopped

    if stopped() or (Path(root) / "profile/operations/STOP").exists():
        raise ValueError("Emergency stop is active")
    packet = next((r for r in read_queue(root)["jobs"] if r["id"] == key), None)
    if packet is None or not packet.get("application_approved"):
        raise ValueError("This application has not been individually approved for preparation")
    if blockers(root, packet):
        raise ValueError("Application blockers remain; review the operations queue")
    if urlsplit(packet["job"]["apply_url"]).hostname not in PLATFORMS:
        raise ValueError("This platform requires manual submission")
    return packet


def authorize(root, db, key, digest, *, policy_url, policy_permits=False):
    """Call only after the user explicitly requests submission of this exact packet."""
    policy = urlsplit(policy_url)
    if policy_permits is not True or policy.scheme != "https" or not policy.hostname or policy.username or policy.password:
        raise ValueError("Explicit platform-permission review and policy URL are required")
    with LOCK:
        packet = checked_packet(root, key)
        if not secrets.compare_digest(packet_digest(packet), digest):
            raise ValueError("Application changed; review the current packet before submission consent")
        token = secrets.token_urlsafe(32)
        with db._connect() as conn:
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE submission_intents SET state='revoked' WHERE packet_id=? AND state='authorized'", (key,))
            conn.execute("INSERT INTO submission_intents VALUES (?,?,?,?,?,?,?,NULL)", (hashlib.sha256(token.encode()).hexdigest(), key, digest, time.time() + 900, "authorized", policy_url, time.time()))
    return token


def execute(root, db, key, token, perform):
    """perform(job, pdf, packet, before_submit) must journal BEFORE its final click.

    Consent is consumed even if preparation fails; there are no automatic retries.
    The supplied performer is the hosted-form adapter, or a test-only local fixture.
    """
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    journal = Checkpoints(db)
    with LOCK:
        packet = checked_packet(root, key)
        digest = packet_digest(packet)
        with db._connect() as conn:
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute("UPDATE submission_intents SET state='executing',updated=? WHERE token_hash=? AND packet_id=? AND digest=? AND state='authorized' AND expires>?", (time.time(), token_hash, key, digest, time.time()))
            if cursor.rowcount != 1:
                raise ValueError("Submission consent is missing, expired, consumed or invalidated")
        job = RawJob(**packet["job"])
        pdf = Path(root) / "profile/resumes/personalized" / packet["cv_id"] / "resume.pdf"
        journal.prepare(job, pdf)
        claimed = journal.claim(job, maximum=1)
        if not claimed:
            with db._connect() as conn:
                conn.execute("UPDATE submission_intents SET state='blocked',note='Duplicate, concurrent attempt or daily cap' WHERE token_hash=?", (token_hash,))
            raise ValueError("Duplicate, concurrent attempt or daily submission cap reached")
    began = False

    def before_submit():
        nonlocal began
        current = checked_packet(root, key)
        if packet_digest(current) != digest:
            raise ValueError("Packet changed during preparation; submission stopped")
        with db._connect() as conn:
            valid = conn.execute("SELECT 1 FROM submission_intents WHERE token_hash=? AND state='executing' AND expires>?", (token_hash, time.time())).fetchone()
        if not valid:
            raise ValueError("Submission consent expired or was revoked during preparation")
        if began:
            raise ValueError("Only one submission click is permitted")
        journal.submitting(job.apply_url)
        began = True

    try:
        result = perform(job, pdf, packet, before_submit)
        if not isinstance(result, ApplyResult) or (result.success and not began):
            result = ApplyResult(False, manual_required=True, error_message="Submission confirmation is not tied to a journaled click")
    except Exception:
        result = ApplyResult(False, manual_required=True, error_message="Submission interrupted; reconcile before retrying")
    journal.finish(job.apply_url, result)
    state = "submitted" if result.success else "uncertain" if began else "failed"
    with db._connect() as conn:
        # The operations ledger and the main dashboard history must describe the
        # same attempt. Preserve existing terminal records rather than overwrite.
        conn.execute("""INSERT INTO applications
            (external_id,platform,job_title,company,location,salary,apply_url,
             match_score,resume_path,status,error_message)
            VALUES (?,?,?,?,?,?,?,0,?,?,?)
            ON CONFLICT(external_id,platform) DO UPDATE SET
              status=excluded.status,resume_path=excluded.resume_path,
              error_message=excluded.error_message,updated_at=CURRENT_TIMESTAMP
            WHERE applications.status IN ('saved','error','skipped')""",
            (job.external_id, job.platform, job.title, job.company, job.location,
             job.salary, job.apply_url, str(pdf),
             "applied" if result.success else "uncertain" if began else "error",
             result.error_message))
        conn.execute("UPDATE submission_intents SET state=?,updated=?,note=? WHERE token_hash=?", (state, time.time(), result.error_message, token_hash))
    return {"state": state, "submission_started": began, "confirmation_observed": result.success, "manual_review_required": not result.success}


def reporting(db):
    journal = Checkpoints(db)
    counts = {"prepared": 0, "approved": 0, "submitted": 0, "failed": 0, "manually_blocked": 0, "uncertain": 0, "in_progress": 0}
    for row in journal.list():
        category = {"confirmed": "submitted", "approved": "approved", "blocked": "manually_blocked", "uncertain": "uncertain", "interrupted": "failed", "applying": "in_progress", "submitting": "in_progress"}.get(row["stage"], "prepared")
        counts[category] += 1
    with db._connect() as conn:
        conn.executescript(SCHEMA)
        intents = [dict(r) for r in conn.execute("SELECT packet_id,state,updated,note FROM submission_intents ORDER BY updated DESC LIMIT 100")]
        attempt_counts = dict(Counter(r[0] for r in conn.execute("SELECT state FROM submission_intents")))
    return {"checkpoint_counts": counts, "attempt_counts": attempt_counts, "submission_attempts": intents, "automatic_submission_enabled": False}
