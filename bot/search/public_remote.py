"""Attributed Remotive public API with a durable six-hour request cooldown."""

from __future__ import annotations

import json
import time
from pathlib import Path

import requests

from bot.search.base import RawJob
from bot.search.employer import _plain


def fetch_remotive(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    path = root / "remotive.json"
    now = time.time()
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if now - saved["checked"] < 21600:
            return saved.get("jobs", []), {
                "platform": "remotive",
                "cached": True,
                "http_status": saved.get("status"),
            }
    lock = root / "remotive.lock"
    try:
        handle = lock.open("x")
    except FileExistsError:
        # A stale lock requires explicit recovery; never flood a public endpoint.
        return [], {"platform": "remotive", "http_status": "lease_busy"}
    with handle:
        handle.write(str(now))
    status: str | int = "request_failed"
    jobs: list = []
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(
                "https://remotive.com/api/remote-jobs",
                timeout=(3, 20),
                allow_redirects=False,
                headers={"User-Agent": "AutoApply/2.4 public API reader"},
            )
            status = response.status_code
            if status == 200:
                data = response.json()
                jobs = data.get("jobs", []) if isinstance(data, dict) else []
                if not isinstance(jobs, list):
                    jobs = []
    except (requests.RequestException, ValueError, TypeError):
        pass
    finally:
        # Persist failed requests too: restrictions must not trigger repeat polling.
        temp = path.with_suffix(".tmp")
        temp.write_text(
            json.dumps({"checked": now, "jobs": jobs, "status": status}), encoding="utf-8"
        )
        temp.replace(path)
        lock.unlink(missing_ok=True)
    return jobs, {"platform": "remotive", "cached": False, "http_status": status}


def remotive_jobs(criteria, root):
    data, source = fetch_remotive(root)
    jobs = []
    for row in data:
        try:
            title = row["title"]
            if criteria.job_titles and not any(
                t.lower() in title.lower() for t in criteria.job_titles
            ):
                continue
            jobs.append(
                RawJob(
                    title,
                    row["company_name"],
                    "Remote - " + (row.get("candidate_required_location") or "Unknown geography"),
                    row.get("salary") or None,
                    _plain(row.get("description")),
                    row["url"],
                    "remotive",
                    str(row["id"]),
                    row.get("publication_date"),
                )
            )
        except (KeyError, TypeError):
            continue
    source["normalized_candidates"] = len(jobs)
    source["attribution"] = (
        "Remotive; public feed delayed 24 hours; retain original Remotive listing links"
    )
    return jobs, source
