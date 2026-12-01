"""Read-only discovery using documented public employer posting feeds.

Only GET requests to fixed public API hosts; board tokens contain no URLs.
See docs/verification/phase3/sources.md for the API documentation.
"""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone

import requests

from bot.search.base import BaseSearcher, RawJob

logger = logging.getLogger(__name__)
ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{board}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true",
}


def _plain(value):
    text = html.unescape(value or "")
    text = re.sub(r"</?(?:p|li|div|h[1-6]|br)\b[^>]*>", "\n", text, flags=re.I)
    return re.sub(r"<[^>]+>", " ", text).strip()


def normalize_posting(platform: str, board: str, job: dict) -> RawJob:
    if platform == "greenhouse":
        return RawJob(
            title=job["title"],
            company=job.get("company_name") or board,
            location=job.get("location", {}).get("name", ""),
            salary=None,
            description=_plain(job.get("content")),
            apply_url=job["absolute_url"],
            platform=platform,
            external_id=str(job["id"]),
            posted_at=job.get("first_published"),
            valid_through=job.get("application_deadline"),
            category=", ".join(d["name"] for d in job.get("departments", [])),
        )
    if platform == "lever":
        categories = job.get("categories", {})
        location = categories.get("location", "")
        if job.get("workplaceType") == "remote":
            location = "Remote - " + location
        created = job.get("createdAt")
        compensation = job.get("salaryRange") or {}
        salary = None
        if compensation.get("min") is not None:
            salary = f"{compensation.get('currency', '')} {compensation['min']} per {compensation.get('interval', 'year')}"
        return RawJob(
            title=job["text"],
            company=board,
            location=location,
            salary=salary,
            description="\n".join(
                [job.get("descriptionPlain", ""), job.get("additionalPlain", "")]
                + [
                    section.get("text", "") + " " + _plain(section.get("content"))
                    for section in job.get("lists", [])
                ]
            ),
            apply_url=job["applyUrl"],
            platform=platform,
            external_id=job["id"],
            posted_at=datetime.fromtimestamp(created / 1000, timezone.utc).isoformat()
            if created
            else None,
            category=categories.get("team"),
        )
    location = job.get("location", "")
    secondary = [entry.get('location', '') for entry in job.get('secondaryLocations', []) if isinstance(entry, dict)]
    location = ' / '.join(dict.fromkeys(v for v in [location, *secondary] if isinstance(v, str) and v.strip()))
    if job.get("isRemote") and "remote" not in location.lower():
        location = "Remote - " + location
    salary = None
    components = (job.get("compensation") or {}).get("summaryComponents", [])
    for component in components:
        if component.get("compensationType") == "Salary" and component.get("minValue") is not None:
            interval = " per month" if component.get("interval") == "1 MONTH" else ""
            salary = f"{component.get('currencyCode', '')} {component['minValue']}{interval}"
            break
    return RawJob(
        title=job["title"],
        company=board,
        location=location,
        salary=salary,
        description=job.get("descriptionPlain") or _plain(job.get("descriptionHtml")),
        apply_url=job.get("applyUrl") or job["jobUrl"],
        platform=platform,
        external_id=job["id"],
        posted_at=job.get("publishedAt"),
        is_active=job.get("isListed", True),
        category=job.get("department"),
    )


class EmployerSearcher(BaseSearcher):
    def __init__(self):
        self.last_status = "not_requested"

    def search(self, criteria, page=None):
        count = 0
        boards = getattr(criteria, "employer_boards", {})
        if not isinstance(boards, dict):
            return
        maximum = getattr(criteria, "max_results_per_search", 100)
        if not isinstance(maximum, int):
            maximum = 100
        for platform, names in boards.items():
            if platform not in ENDPOINTS:
                logger.warning("Unsupported public employer source: %s", platform)
                continue
            for board in names:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", board):
                    logger.warning("Invalid public board token; skipped")
                    continue
                try:
                    response = requests.get(
                        ENDPOINTS[platform].format(board=board),
                        timeout=20,
                        headers={"User-Agent": "AutoApply/2.4 (public job board reader)"},
                        allow_redirects=False,
                    )
                    self.last_status = str(response.status_code)
                    response.raise_for_status()
                    if isinstance(response.status_code, int) and 300 <= response.status_code < 400:
                        raise requests.RequestException("Public feed redirected; not followed")
                    payload = response.json()
                    jobs = payload if isinstance(payload, list) else payload.get("jobs", [])
                    titles = [t.lower() for t in criteria.job_titles]
                    priorities = getattr(criteria, "priority_keywords", [])

                    def priority(data):
                        title = str(data.get("title") or data.get("text") or "").lower()
                        body = str(
                            data.get("descriptionPlain") or data.get("content") or ""
                        ).lower()
                        return sum(t in title for t in titles) * 10 + sum(
                            k.lower() in title + " " + body
                            for k in priorities
                            if isinstance(k, str)
                        )

                    for data in sorted(jobs, key=priority, reverse=True):
                        try:
                            job = normalize_posting(platform, board, data)
                            if not job.is_active:
                                continue
                            if criteria.job_titles and not any(
                                t.lower() in job.title.lower() for t in criteria.job_titles
                            ):
                                continue
                            yield job
                            count += 1
                            if count >= maximum:
                                return
                        except (KeyError, TypeError, ValueError):
                            logger.warning("Malformed public posting skipped (%s)", platform)
                except (requests.RequestException, ValueError, TypeError):
                    if self.last_status == "not_requested":
                        self.last_status = "request_failed"
                    logger.warning("Public employer board unavailable: %s/%s", platform, board)
