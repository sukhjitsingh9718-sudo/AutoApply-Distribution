"""Documented free Remote OK feed; one cached sync, eight local role searches.

https://remoteok.com/api — preserve attribution and follow listing links.
Missing or generic remote geography never certifies worldwide eligibility.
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
    path = root / "remoteok.json"
    now = time.time()
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if now - data["checked"] < 86400:
            return data.get("jobs", []), {
                "platform": "remoteok",
                "cached": True,
                "http_status": data["status"],
            }
    lock = root / "remoteok.lock"
    try:
        handle = lock.open("x")
    except FileExistsError:
        return [], {"platform": "remoteok", "http_status": "lease_busy"}
    handle.close()
    rows = []
    status = "request_failed"
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                "https://remoteok.com/api",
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
                    if isinstance(data, list):
                        rows = data[1:201]
    except (requests.RequestException, ValueError, TypeError):
        rows = []
    finally:
        temp = path.with_suffix(".tmp")
        temp.write_text(
            json.dumps({"checked": now, "status": status, "jobs": rows}), encoding="utf-8"
        )
        temp.replace(path)
        lock.unlink(missing_ok=True)
    return rows, {"platform": "remoteok", "cached": False, "http_status": status, "page_limit": 200}


def normalize(row):
    text = _plain(row.get("description"))
    geo = str(row.get("location") or "Unknown")
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(row["url"])
    url = urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, ""))
    if not url.startswith("https://remoteok.com/remote-jobs/"):
        raise ValueError("Unattributed source URL")
    evidence = eligibility_from_text(text)
    evidence.update(source=url, provider_geography=geo, remote=True)
    if geo.strip().lower() in {"worldwide", "anywhere in the world"} and evidence["status"] == "unknown":
        evidence.update(status="worldwide", reason="Remote OK explicitly lists worldwide")
    if geo.strip().lower() == "india" and evidence["status"] != "restricted":
        evidence.update(status="india", reason="Remote OK explicitly lists India")
    return RawJob(row["position"], row["company"], "Remote - " + geo, None,
                  text, url, "remoteok", str(row["id"]), row.get("date"),
                  experience_level=infer_experience(row["position"]), eligibility_evidence=evidence)


def remoteok_jobs(criteria, root, profiles=None):
    data, source = fetch_jobs(root)
    from core.search_profiles import ROLES

    found = []
    counts = {role: 0 for role in ROLES}
    for row in data:
        try:
            job = normalize(row)
            if not job.apply_url.startswith("https://remoteok.com/remote-jobs/"):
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
        attribution="Remote OK; original listing links retained; bounded public API sync; Remote OK attribution and follow links required; geography may be unspecified",
    )
    return found, source
