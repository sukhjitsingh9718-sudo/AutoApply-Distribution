"""Documented free Jobicy feed; one cached sync, eight local role searches.

https://github.com/Jobicy/remote-jobs-api — preserve attribution and listing URL.
Anywhere is a provider default, so it does not certify worldwide eligibility.
"""

from __future__ import annotations

import json
import time

import requests

from bot.search.base import RawJob
from bot.search.employer import _plain
from core.eligibility_enrichment import eligibility_from_text
from core.job_policy import infer_experience


def fetch_jobs(root):
    root.mkdir(parents=True, exist_ok=True)
    path = root / "jobicy.json"
    now = time.time()
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if now - data["checked"] < 21600:
            return data.get("jobs", []), {
                "platform": "jobicy",
                "cached": True,
                "http_status": data["status"],
            }
    lock = root / "jobicy.lock"
    try:
        handle = lock.open("x")
    except FileExistsError:
        return [], {"platform": "jobicy", "http_status": "lease_busy"}
    handle.close()
    rows = []
    status = "request_failed"
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                "https://jobicy.com/api/jobs?count=200",
                timeout=(3, 20),
                allow_redirects=False,
                stream=True,
                headers={"User-Agent": "AutoApply/2.4 public API reader"},
            ) as response:
                status = str(response.status_code)
                if response.status_code == 200:
                    content = bytearray()
                    for chunk in response.iter_content(32768):
                        content.extend(chunk)
                        if len(content) > 8_000_000:
                            raise ValueError("Public feed exceeds bound")
                    data = json.loads(content)
                    if (
                        isinstance(data, dict)
                        and data.get("success") is not False
                        and isinstance(data.get("jobs"), list)
                    ):
                        rows = data["jobs"]
    except (requests.RequestException, ValueError, TypeError):
        rows = []
    finally:
        temp = path.with_suffix(".tmp")
        temp.write_text(
            json.dumps({"checked": now, "status": status, "jobs": rows}), encoding="utf-8"
        )
        temp.replace(path)
        lock.unlink(missing_ok=True)
    return rows, {"platform": "jobicy", "cached": False, "http_status": status, "page_limit": 200}


def normalize(row):
    text = _plain(row.get("jobDescription"))
    geo = str(row.get("jobGeo") or "Unknown")
    evidence = eligibility_from_text(text)
    evidence.update(source=row["url"], provider_geography=geo, remote=True)
    if geo.strip().lower() == "india" and evidence["status"] != "restricted":
        evidence.update(status="india", reason="Jobicy explicitly lists India")
    # Anywhere can mean missing geography in this provider; never infer global.
    location = "Remote - " + ("Unknown geography" if geo.lower() == "anywhere" else geo)
    salary = None
    if row.get("salaryMin") is not None:
        salary = f"{row.get('salaryCurrency', '')} {row['salaryMin']} per {row.get('salaryPeriod', 'unknown period')}"
    return RawJob(
        row["jobTitle"],
        row["companyName"],
        location,
        salary,
        text,
        row["url"],
        "jobicy",
        str(row["id"]),
        row.get("pubDate"),
        experience_level=(
            infer_experience(row["jobTitle"]) or infer_experience(str(row.get("jobLevel") or ""))
        ),
        eligibility_evidence=evidence,
    )


def jobicy_jobs(criteria, root, profiles=None):
    data, source = fetch_jobs(root)
    from core.search_profiles import ROLES

    found = []
    counts = {role: 0 for role in ROLES}
    for row in data:
        try:
            job = normalize(row)
            if not job.apply_url.startswith("https://jobicy.com/jobs/"):
                continue
            for role, preset in ROLES.items():
                titles = (
                    profiles[role].criteria.job_titles
                    if profiles and role in profiles
                    else preset["titles"]
                )
                if any(t.lower() in job.title.lower() for t in titles):
                    counts[role] += 1
            if not criteria.job_titles or any(
                t.lower() in job.title.lower() for t in criteria.job_titles
            ):
                found.append(job)
        except (KeyError, TypeError, ValueError):
            continue
    source.update(
        normalized_candidates=len(found),
        role_search_counts=counts,
        attribution="Jobicy; original listing links retained; first page of seven-day public feed; geography may be unspecified",
    )
    return found, source
