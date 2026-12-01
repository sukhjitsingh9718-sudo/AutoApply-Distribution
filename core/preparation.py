"""Portable preparation plans; no network, candidate inventions or form submission."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from core.filter import detect_ats, score_job
from core.resume_selection import select_resume


def preparation_plan(job, config, db=None) -> dict:
    scored = score_job(job, config, db)
    resume = select_resume(job, config)
    if resume is None and config.profile.fallback_resume_path:
        candidate = Path(config.profile.fallback_resume_path)
        if candidate.is_file():
            resume = candidate
    missing = [label for field, label in [('first_name','First name'),('last_name','Last name'),
               ('email','Email'),('phone','Phone'),('city','City'),('country','Country')]
               if not str(getattr(config.profile,field,'')).strip()]
    reasons = []
    if missing:
        reasons.append('Complete personal profile: ' + ', '.join(missing))
    if not resume:
        reasons.append('Upload a suitable candidate-provided resume')
    if not scored.pass_filter:
        reasons.append(scored.skip_reason or "Job did not pass configured filters")
    platform = detect_ats(job.apply_url)
    parsed = urlsplit(job.apply_url)
    if parsed.scheme != 'https' or parsed.username or not parsed.hostname:
        reasons.append('Unsafe or unsupported application URL')
    if platform in ('linkedin','indeed'):
        reasons.append('Use permitted discovery and complete platform authentication/restrictions manually')
    elif platform not in ('greenhouse','lever','ashby','workday'):
        reasons.append('Unsupported external form: manual application required')
    return {'platform':platform or 'external','job_title':job.title,'company':job.company,
            'score':scored.score,'suitable':scored.pass_filter,'selected_resume':str(resume) if resume else None,
            'manual_reasons':reasons,'review_required':True,'submission_performed':False,
            'checklist':['Verify job is open and region eligible','Inspect required questions and personal answers',
                         'Check authentication and CAPTCHA','Review selected resume and screening answers',
                         'Reconcile prior submissions before applying']}
