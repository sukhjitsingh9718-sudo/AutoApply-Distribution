"""Free public country-filtered searches with bounded, cached pagination."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

import requests

from bot.search.base import RawJob
from bot.search.employer import _plain
from core.eligibility_enrichment import eligibility_from_text
from core.job_policy import infer_experience

QUERIES = {
    "software": "software engineer",
    "fullstack": "full stack",
    "python": "python",
    "automation": "AI automation",
    "analyst": "data analyst",
    "cloud": "cloud engineer",
    "qa": "QA automation",
    "data": "data engineer",
}


def normalize(row):
    countries = row.get("locationRestrictions")
    zones = row.get("timezoneRestrictions")
    known = isinstance(countries, list) and all(isinstance(c, str) for c in countries)
    status = "unknown"
    if known:
        status = (
            "worldwide"
            if not countries
            else "india"
            if any(c.lower() in {"india", "in"} for c in countries)
            else "restricted"
        )
    if zones and isinstance(zones, list) and 5.5 not in zones and status in {"india", "worldwide"}:
        status = "unknown"  # timezone eligibility is a separate unresolved requirement
    description = _plain(row.get("description"))
    text_evidence = eligibility_from_text(description)
    if text_evidence["status"] == "restricted":
        status = "restricted"
    evidence = {
        "status": status,
        "remote": True,
        "countries": countries,
        "timezone_restrictions": zones,
        "source": row["applicationLink"],
        "reason": "Himalayas documented country restriction field; timezone constraints reviewed separately",
    }
    loc = (
        "Worldwide"
        if status == "worldwide"
        else "India"
        if status == "india"
        else ", ".join(countries or [])
        if status == "restricted"
        else "Unknown geography"
    )

    def date(key):
        value = row.get(key)
        return (
            datetime.fromtimestamp(value, timezone.utc).isoformat()
            if isinstance(value, (int, float))
            else None
        )

    salary = (
        f"{row.get('currency', '')} {row['minSalary']} per {row.get('salaryPeriod', 'annual')}"
        if row.get("minSalary") is not None
        else None
    )
    level = row.get("seniority")
    if isinstance(level, list):
        level = ", ".join(str(v) for v in level)
    return RawJob(
        row["title"],
        row["companyName"],
        "Remote - " + loc,
        salary,
        description,
        row["applicationLink"],
        "himalayas",
        str(row["guid"]),
        date("pubDate"),
        valid_through=date("expiryDate"),
        experience_level=infer_experience(row["title"])
        or (
            infer_experience(level)
            if isinstance(level, str) and "," not in level
            else level
            if isinstance(level, str)
            else None
        ),
        eligibility_evidence=evidence,
    )


def himalayas_jobs(criteria, root):
    from core.system_resources import profile_worker_lock

    with profile_worker_lock(root, filename="himalayas.lock") as acquired:
        if not acquired:
            return [], [{"platform": "himalayas", "http_status": "lease_busy"}]
        return read_pages(criteria, root)


def read_pages(criteria, root):
    jobs: dict[str, RawJob] = {}
    sources: list[dict] = []
    with requests.Session() as session:
        session.trust_env = False
        pages = getattr(criteria, "public_api_pages", 1)
        finished = set()
        searches = (
            (role, query, page)
            for role, query in QUERIES.items()
            for page in range(1, pages + 1)
        )
        for role, query, page in searches:
            if role in finished:
                continue
            params = {"q": query, "country": "IN", "sort": "recent", "page": page}
            key = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
            path = root / ("himalayas-" + key + ".json")
            now = time.time()
            saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            cached = bool(saved and now - saved["checked"] < 86400)
            if not cached:
                time.sleep(1.1)  # Sequential public requests; never retry a restriction.
                saved = {"checked": now, "jobs": [], "status": "request_failed"}
                try:
                    with session.get(
                        "https://himalayas.app/jobs/api/search?" + urlencode(params),
                        timeout=(3, 20),
                        stream=True,
                        allow_redirects=False,
                    ) as response:
                        saved["status"] = response.status_code
                        if response.status_code == 200:
                            body = bytearray()
                            for chunk in response.iter_content(32768):
                                body.extend(chunk)
                                if len(body) > 4_000_000:
                                    raise ValueError("Feed size limit")
                            data = json.loads(body)
                            if isinstance(data, dict) and isinstance(data.get("jobs"), list):
                                saved["jobs"] = data["jobs"][:20]
                except (requests.RequestException, ValueError, TypeError):
                    pass
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps(saved), encoding="utf-8")
                temp.replace(path)
            source = {
                "platform": "himalayas",
                "role": role,
                "query": params,
                "http_status": saved["status"],
                "cached": cached,
                "returned": len(saved["jobs"]),
                "attribution": f"Himalayas; original applicationLink retained; bounded page {page} of {pages}",
            }
            sources.append(source)
            if saved["status"] == 200 and len(saved["jobs"]) < 20:
                finished.add(role)
            for row in saved["jobs"]:
                try:
                    job = normalize(row)
                    parsed = urlsplit(job.apply_url)
                    if (
                        parsed.scheme != "https"
                        or parsed.hostname != "himalayas.app"
                        or parsed.username
                    ):
                        continue
                    if not criteria.job_titles or any(
                        t.lower() in job.title.lower() for t in criteria.job_titles
                    ):
                        jobs.setdefault(job.apply_url, job)
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
            if saved["status"] in {401, 403, 429}:
                break  # restrictions never trigger retries or alternate routes
    return list(jobs.values()), sources
