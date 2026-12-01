"""Bounded public hosted-job enrichment; no arbitrary URL access or redirects."""

from __future__ import annotations

import json
import re
import time
from dataclasses import replace
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

HOSTS = {"job-boards.greenhouse.io", "boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com", "jobs.elastic.co"}
AGENT = "AutoApplyPublicReader"


def eligibility_from_text(text):
    """Only role-scoped hiring statements, never generic global-company prose."""
    from bot.search.employer import _plain

    sentences = re.split(r"[\n.!?]+", _plain(text))
    evidence = []
    for sentence in sentences:
        sentence = " ".join(sentence.split())
        low = sentence.lower()
        if len(sentence) > 650:
            continue
        role = re.search(r"\b(?:this (?:role|position|job)|candidates?|applicants?|you (?:must|can|may)|hiring|work remotely|remote (?:in|from))\b", low)
        if not role:
            continue
        if re.search(r"\b(?:must|only|required|restricted)\b", low) and re.search(r"\b(?:based|located|reside|residents|hiring|open to candidates in)\b", low):
            if re.search(r"\b(?:united states|usa|canada|united kingdom|germany|europe|emea)\b", low) and not re.search(r"\bindia\b", low):
                evidence.append(("restricted", sentence))
        if re.search(r"(?:open to|hiring|based in|remote (?:in|from)|located in|reside in)[^.]{0,45}\bindia\b", low) and not re.search(r"\b(?:not|except|excluding)\b", low):
            evidence.append(("india", sentence))
        if re.search(r"(?:this (?:role|position|job)|candidates?|applicants?)[^.]{0,65}(?:worldwide|anywhere in the world)", low) and not re.search(r"\b(?:not|except|excluding|only)\b", low):
            evidence.append(("worldwide", sentence))
    statuses = {v[0] for v in evidence}
    if "restricted" in statuses and statuses & {"india", "worldwide"}:
        return {"status": "unknown", "reason": "Conflicting role-scoped geography", "snippets": [s for _, s in evidence]}
    status = "restricted" if "restricted" in statuses else "india" if "india" in statuses else "worldwide" if "worldwide" in statuses else "unknown"
    return {"status": status, "remote": bool(re.search(r"\bremote|telecommute\b", text, re.I)), "snippets": [s for _, s in evidence], "reason": "Role-scoped description evidence" if evidence else "No explicit role-scoped country statement"}


class StructuredJobs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.active = dict(attrs).get("type", "").lower() == "application/ld+json"

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.blocks.append(data)


def parse_eligibility(page):
    parser = StructuredJobs()
    parser.feed(page)
    postings = []

    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            types = value.get("@type", [])
            if types == "JobPosting" or isinstance(types, list) and "JobPosting" in types:
                postings.append(value)
            if "@graph" in value:
                walk(value["@graph"])

    for block in parser.blocks:
        try:
            walk(json.loads(block))
        except (ValueError, TypeError):
            continue
    if len(postings) != 1:
        return {
            "status": "unknown",
            "remote": False,
            "reason": "No unique JobPosting structured record",
        }
    posting = postings[0]
    remote = str(posting.get("jobLocationType", "")).upper() == "TELECOMMUTE"
    requirements = posting.get("applicantLocationRequirements") or []
    if isinstance(requirements, dict):
        requirements = [requirements]
    names = []
    for item in requirements:
        if isinstance(item, dict):
            value = item.get("name") or item.get("addressCountry")
            if isinstance(value, dict):
                value = value.get("name")
            if isinstance(value, str):
                names.append(value.strip().lower())
    if not remote:
        status = "unknown"
    elif any(n in {"india", "in"} for n in names):
        status = "india"
    elif any(n in {"worldwide", "world", "anywhere", "global"} for n in names):
        status = "worldwide"
    elif names and all(
        n
        in {
            "united states",
            "us",
            "usa",
            "canada",
            "united kingdom",
            "uk",
            "germany",
            "france",
            "australia",
        }
        for n in names
    ):
        status = "restricted"
    else:
        status = "unknown"
    description = eligibility_from_text(str(posting.get("description", "")))
    if status == "unknown" and description["status"] != "unknown":
        return description
    if status != "unknown" and description["status"] not in {"unknown", status}:
        return {"status": "unknown", "remote": remote, "reason": "Conflicting structured and description geography"}
    return {
        "status": status,
        "remote": remote,
        "countries": names,
        "reason": "Role-specific JobPosting structured metadata; absent country scope remains unknown",
    }


def enrich_job(job, cache, session=None):
    from core.job_policy import canonical_job_url

    text_evidence = eligibility_from_text(job.description)
    if text_evidence["status"] != "unknown":
        text_evidence.update(source=job.apply_url, checked=time.time(), origin="employer_feed_description")
        return replace(job, eligibility_evidence=text_evidence), text_evidence

    parsed = urlsplit(job.apply_url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in HOSTS
        or parsed.port not in (None, 443)
        or parsed.username
        or parsed.password
    ):
        return job, {"status": "skipped", "reason": "Outside permitted hosted-job origins"}
    if not re.fullmatch(r"/[A-Za-z0-9_./-]+", parsed.path):
        return job, {"status": "skipped", "reason": "Unsupported listing path"}
    key = canonical_job_url(job.apply_url)
    now = time.time()
    if key in cache and now - cache[key]["checked"] < 86400:
        evidence = cache[key]
        return replace(job, eligibility_evidence=evidence), dict(evidence, cached=True)
    owned = session is None
    session = session or requests.Session()
    session.trust_env = False
    evidence = {"status": "unknown", "remote": False, "checked": now, "source": key}
    try:
        origin = "https://" + parsed.hostname
        robot_key = origin + "/robots.txt"
        robot = cache.get(robot_key)
        if not robot or now - robot["checked"] >= 86400:
            response = session.get(
                robot_key, timeout=(3, 12), allow_redirects=False, headers={"User-Agent": AGENT}
            )
            robot = {
                "checked": now,
                "text": response.text if response.status_code == 200 else "",
                "status": response.status_code,
            }
            cache[robot_key] = robot
        rules = RobotFileParser()
        rules.parse(robot["text"].splitlines())
        if robot["status"] not in {200, 404} or not rules.can_fetch(AGENT, key):
            evidence["reason"] = "Robots policy unavailable or does not permit reading"
        else:
            with session.get(
                key,
                timeout=(3, 15),
                allow_redirects=False,
                headers={"User-Agent": AGENT},
                stream=True,
            ) as response:
                evidence["http_status"] = response.status_code
                if response.status_code != 200:
                    evidence["reason"] = "Listing unavailable or restricted; no retry/bypass"
                else:
                    content = bytearray()
                    for chunk in response.iter_content(32768):
                        content.extend(chunk)
                        if len(content) > 2_000_000:
                            raise ValueError("Listing exceeds public-page size limit")
                    evidence.update(parse_eligibility(content.decode("utf-8", errors="replace")))
    except (requests.RequestException, ValueError, TypeError):
        evidence["reason"] = "Public listing could not be verified"
    finally:
        if owned:
            session.close()
    cache[key] = evidence
    return replace(job, eligibility_evidence=evidence), evidence
