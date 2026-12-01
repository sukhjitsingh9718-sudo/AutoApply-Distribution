"""Conservative eligibility checks and stable public job identities."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def canonical_job_url(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or '').lower().removeprefix('www.')
    if host in {'boards.greenhouse.io', 'job-boards.greenhouse.io'}:
        host = 'boards.greenhouse.io'
    path = re.sub(r'/(apply|application)/?$', '', parts.path).rstrip('/')
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query)
                             if not k.lower().startswith('utm_') and k.lower() not in {'ref','referrer','source','tracking','gh_src'}))
    return urlunsplit(('https', host, path, query, ''))


def infer_experience(title: str) -> str | None:
    for level, pattern in [('intern', r'\bintern(ship)?\b'), ('entry', r'\b(junior|entry|graduate|associate)\b'),
                           ('executive', r'\b(director|vp|vice president|head of|chief)\b'),
                           ('lead', r'\b(lead|manager)\b'),
                           ('senior', r'\b(senior|sr\.?|staff|principal)\b'),
                           ('mid', r'\b(mid|intermediate)\b')]:
        if re.search(pattern, title, re.I):
            return level
    if re.search(r'\b(?:engineer|developer|analyst)\s+(?:ii|2)\b', title, re.I):
        return 'mid'
    return None


def policy_rejection(job, criteria) -> str | None:
    if getattr(job, 'is_active', True) is False:
        return 'Expired or closed job'
    expiry = getattr(job, 'valid_through', None)
    if isinstance(expiry, str) and expiry:
        try:
            dt = datetime.fromisoformat(expiry.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt <= datetime.now(timezone.utc):
                return 'Expired job'
        except ValueError:
            return 'Invalid job expiry; review required'
    text = f'{job.title} {job.location} {job.description}'.lower()
    location = job.location.lower()
    if re.search(r'\b(position (has been |is )?closed|job (is )?no longer available|no longer accepting applications)\b', text):
        return 'Expired or closed job'
    scope = getattr(criteria, 'remote_scope', 'any')
    remote = 'remote' in location or bool(re.search(r'\b(fully remote|remote position|work from anywhere)\b', text))
    if (criteria.remote_only is True or scope in ('worldwide', 'india')) and not remote:
        return 'Remote work not confirmed'
    if scope in ('worldwide', 'india'):
        worldwide = bool(re.search(r'\b(worldwide|world-wide|anywhere in the world|global remote|work from anywhere)\b', location + ' ' + job.description.lower()))
        restriction = re.search(r"\b(us|usa|united states|canada|uk|united kingdom|europe|eu|emea|australia)[ -]*(only|residents only)\b|\b(?:must|need to|required to) (?:be |reside |live )?(?:based |located |resident )?(?:in |within )?(?:the )?(?:us|usa|united states|canada|uk|europe|eu|australia)\b|\bnot (?:available|open) (?:in|to) india\b", text)
        location_restriction = bool(re.search(r"\b(us|usa|united states|canada|uk|united kingdom|europe|eu|emea|australia)\b", location))
        if location_restriction and 'india' not in location and not re.search(r'worldwide|anywhere in the world', location):
            return 'Remote geography conflicts with requested eligibility'
        if restriction:
            return 'Remote location restricted; eligibility not confirmed'
        if scope == 'worldwide' and not worldwide:
            return 'Worldwide eligibility not confirmed'
        if scope == 'india' and not (worldwide or re.search(r'\bindia\b', location)):
            return 'India eligibility not confirmed'
    categories = getattr(criteria, 'job_categories', [])
    if isinstance(categories, list) and categories:
        category_text = f'{job.title} {getattr(job, "category", "") or ""}'.lower()
        if not any(c.lower() in category_text for c in categories):
            return 'Job category mismatch'
    if getattr(criteria, 'enforce_experience_levels', False) is True:
        level = getattr(job, 'experience_level', None) or infer_experience(job.title)
        if level is None:
            years = required_experience(job.description)
            if years is not None:
                level = 'senior' if years >= 5 else 'mid' if years >= 2 else 'entry'
        if level is None or level not in criteria.experience_levels:
            return 'Experience level not confirmed or outside selected levels'
    if getattr(criteria, 'strict_salary', False) is True and criteria.salary_min is not None:
        from core.filter import _extract_salary_number
        salary = job.salary or ''
        number = _extract_salary_number(salary)
        if number is None:
            return None if criteria.allow_unknown_salary else 'Salary not disclosed'
        currency = None
        for code, symbols in [('INR', ('inr', '₹', 'lpa', 'lakh', 'crore')), ('EUR', ('eur', '€')),
                              ('GBP', ('gbp', '£')), ('USD', ('usd', '$'))]:
            if any(symbol in salary.lower() for symbol in symbols):
                currency = code
                break
        if currency != criteria.salary_currency:
            return 'Salary currency not confirmed; no conversion assumed'
        if number < criteria.salary_min:
            return 'Salary below required minimum'
    return None


def required_experience(description: str) -> float | None:
    # Bound the phrase so dates, headcount and unrelated company ages cannot
    # cross sentence boundaries and become invented experience requirements.
    pattern = r"\b(\d{1,2}(?:\.\d)?)(?:\s*(?:[-\u2013\u2014]|to)\s*\d{1,2}(?:\.\d)?)?\+?\s+(?:years?|yrs?)[?']?\s+(?:of\s+)?(?:(?:[a-z][a-z/-]*|&|and)\s+){0,8}experience\b"
    matches = re.findall(pattern, description, re.I)
    return max(float(value) for value in matches) if matches else None


def candidate_rejection(job, profile) -> str | None:
    years = required_experience(job.description)
    if years is None and re.search(r"\b\d+(?:\.\d+)?\+?\s+(?:years?|yrs?)\b", job.description, re.I):
        return 'Experience requirement needs manual review'
    available = getattr(profile, 'years_experience', None)
    if years is not None and (not isinstance(available, (float, int)) or available < years):
        return 'Required experience exceeds supplied profile or is unconfirmed'
    return None
