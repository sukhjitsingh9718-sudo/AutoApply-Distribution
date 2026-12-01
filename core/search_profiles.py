"""Eight role presets and read-only public employer discovery inside AutoApply."""

from __future__ import annotations

from dataclasses import asdict

from config.settings import SearchCriteria
from core.application_feasibility import assess as assess_application_feasibility
from core.filter import score_job
from core.resume_selection import rank_resumes

ROLES = {
    "software": {
        "name": "Software Developer",
        "titles": ["Software Developer", "Software Engineer", "Backend Engineer"],
        "keywords": ["software", "API", "testing"],
    },
    "fullstack": {
        "name": "Full Stack Developer",
        "titles": ["Full Stack", "Full-Stack", "Fullstack"],
        "keywords": ["React", "JavaScript", "TypeScript", "API"],
    },
    "python": {
        "name": "Python Developer",
        "titles": ["Python", "Backend Engineer", "Backend Developer"],
        "keywords": ["Python", "Django", "FastAPI", "Flask"],
    },
    "automation": {
        "name": "AI Automation Engineer",
        "titles": [
            "AI Automation",
            "AI Engineer",
            "Applied AI",
            "Generative AI",
            "GenAI",
            "Automation Engineer",
        ],
        "keywords": ["Python", "LLM", "automation", "agents"],
    },
    "analyst": {
        "name": "Data Analyst",
        "titles": ["Data Analyst", "Analytics Analyst", "Business Intelligence Analyst"],
        "keywords": ["SQL", "Python", "analytics", "dashboard"],
    },
    "cloud": {
        "name": "Cloud Engineer",
        "titles": [
            "Cloud Engineer",
            "Cloud Platform Engineer",
            "Cloud Infrastructure Engineer",
            "Cloud AI Engineer",
        ],
        "keywords": ["GCP", "cloud", "Docker", "Linux"],
    },
    "qa": {
        "name": "QA Automation Engineer",
        "titles": [
            "QA Automation",
            "Test Automation",
            "SDET",
            "Software Development Engineer in Test",
            "Quality Assurance Engineer",
        ],
        "keywords": ["testing", "automation", "Python", "API"],
    },
    "data": {
        "name": "Data Engineer",
        "titles": ["Data Engineer", "Data Platform Engineer", "Analytics Engineer"],
        "keywords": ["SQL", "Python", "ETL", "pipeline"],
    },
}
BOARDS = {
    "lever": ["netomi", "drivetrain", "smart-working-solutions", "resilinc", "jumpcloud"],
    "greenhouse": ["canonical", "gitlab", "remote", "elastic", "mariadbplc"],
    "ashby": ["ashby", "deel"],
}
CONVERSION_BOARDS = {"greenhouse": ["shipbobinc"], "lever": ["spreetail", "Onehouse"], "ashby": ["supabase"]}


def apply_roles(config, ids):
    if not isinstance(ids, list) or not ids or any(i not in ROLES for i in ids):
        raise ValueError("Select supported job categories")
    from config.settings import RoleSearchProfile

    for role_id in ids:
        if role_id not in config.search_profiles:
            criteria = config.search_criteria.model_copy(deep=True)
            criteria.job_titles = list(ROLES[role_id]["titles"])
            criteria.keywords_include = list(ROLES[role_id]["keywords"])
            criteria.priority_keywords = list(criteria.keywords_include)
            criteria.remote_scope = "india"
            criteria.remote_only = True
            criteria.locations = ["Remote", "India"]
            criteria.employer_boards = {key: list(value) for key, value in BOARDS.items()}
            config.search_profiles[role_id] = RoleSearchProfile(
                name=str(ROLES[role_id]["name"]),
                criteria=criteria,
                min_match_score=config.bot.min_match_score,
            )
    config.active_search_profile = None
    config.search_criteria.job_titles = list(
        dict.fromkeys(t for i in ids for t in ROLES[i]["titles"])
    )
    config.search_criteria.keywords_include = list(
        dict.fromkeys(t for i in ids for t in ROLES[i]["keywords"])
    )
    config.search_criteria.priority_keywords = list(config.search_criteria.keywords_include)
    config.search_criteria.remote_scope = "india"
    config.search_criteria.remote_only = True
    config.search_criteria.locations = ["Remote", "India"]
    config.search_criteria.employer_boards = BOARDS.copy()
    config.bot.enabled_platforms = ["employer"]
    config.bot.dry_run = True
    config.bot.apply_mode = "review"
    config.bot.schedule.enabled = False
    return config


def collect_jobs(config, cancelled=None):
    from bot.search.employer import EmployerSearcher
    from core.job_policy import canonical_job_url

    criteria = config.search_criteria
    if config.active_search_profile is None and config.search_profiles:
        titles = [*criteria.job_titles]
        for profile in config.search_profiles.values():
            titles.extend(profile.criteria.job_titles)
        criteria = criteria.model_copy(update={"job_titles": list(dict.fromkeys(titles))})
    jobs: dict = {}
    feeds = []
    configured_boards = {platform: list(boards) for platform, boards in criteria.employer_boards.items()}
    if config.discovery_plan.distributed and configured_boards:
        for platform, boards in CONVERSION_BOARDS.items():
            configured_boards[platform] = list(dict.fromkeys(configured_boards.get(platform, []) + boards))
    for platform, boards in configured_boards.items():
        for board in boards:
            if cancelled and cancelled():
                from core.discovery_service import DiscoveryBusy

                raise DiscoveryBusy("Discovery interrupted")
            batch = SearchCriteria(
                job_titles=criteria.job_titles,
                locations=[],
                employer_boards={platform: [board]},
                max_results_per_search=500,
            )
            reader = EmployerSearcher()
            found = list(reader.search(batch))
            feeds.append(
                {
                    "platform": platform,
                    "board": board,
                    "normalized_candidates": len(found),
                    "http_status": reader.last_status,
                }
            )
            for job in found:
                jobs.setdefault(canonical_job_url(job.apply_url), job)
    from config.settings import get_data_dir

    if "remotive" in config.search_criteria.public_remote_boards:
        from bot.search.public_remote import remotive_jobs

        found, source = remotive_jobs(
            criteria, get_data_dir() / "profile/discovery/public-cache"
        )
        feeds.append(source)
        for job in found:
            jobs.setdefault(canonical_job_url(job.apply_url), job)
    if "remoteok" in config.search_criteria.public_remote_boards:
        from bot.search.remoteok import remoteok_jobs

        found, source = remoteok_jobs(criteria, get_data_dir() / "profile/discovery/public-cache", config.search_profiles)
        feeds.append(source)
        for job in found:
            jobs.setdefault(canonical_job_url(job.apply_url), job)

    if "jobicy" in config.search_criteria.public_remote_boards:
        from bot.search.jobicy import jobicy_jobs

        found, source = jobicy_jobs(criteria, get_data_dir() / "profile/discovery/public-cache", config.search_profiles)
        feeds.append(source)
        for job in found:
            jobs.setdefault(canonical_job_url(job.apply_url), job)
    if "himalayas" in config.search_criteria.public_remote_boards:
        from bot.search.himalayas import himalayas_jobs

        found, sources = himalayas_jobs(criteria, get_data_dir() / "profile/discovery/public-cache")
        feeds.extend(sources)
        for job in found:
            jobs.setdefault(canonical_job_url(job.apply_url), job)
    if config.search_criteria.enrich_eligibility:
        import json

        from core.discovery_policy import assess_job
        from core.eligibility_enrichment import enrich_job

        cache_path = get_data_dir() / "profile/discovery/eligibility-cache.json"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        count = 0
        for key, job in list(jobs.items()):
            if cancelled and cancelled():
                raise ValueError("Discovery interrupted during enrichment")
            row = assess_job(job, config)
            if (
                row["eligibility_status"] == "unknown"
                and count < config.search_criteria.enrichment_limit
            ):
                jobs[key], _ = enrich_job(job, cache)
                count += 1
        from core.filesystem import atomic_replace

        temp = cache_path.with_suffix(".tmp")
        temp.write_text(json.dumps(cache), encoding="utf-8")
        atomic_replace(temp, cache_path)
    return list(jobs.values()), feeds


def evaluate_jobs(config, jobs, feed_results=None, db=None) -> dict:
    from collections import Counter

    from core.discovery_policy import assess_job
    from core.experience_library import build_library
    from core.opportunity_intelligence import evaluate, listing_warnings

    verified = [fact.model_dump() for fact in config.profile.master_facts if fact.verified]
    try:
        evidence = build_library(verified)["bullets"] if verified else []
    except ValueError:
        evidence = []

    strict_config = config.model_copy(deep=True)
    strict_config.search_criteria.matching_mode = "strict"
    decisions, shortlist, manual = [], [], []
    strict_reasons: Counter[str] = Counter()
    primary: Counter[str] = Counter()
    all_reasons: Counter[str] = Counter()
    categories: Counter[str] = Counter()
    for job in jobs:
        strict = score_job(job, strict_config, db)
        assessment = assess_job(job, config, db)
        from datetime import datetime, timezone

        published = None
        try:
            if job.posted_at:
                published = datetime.fromisoformat(job.posted_at.replace("Z", "+00:00"))
                published = published.replace(tzinfo=published.tzinfo or timezone.utc)
        except (ValueError, TypeError):
            pass
        age = max(0, (datetime.now(timezone.utc) - published).days) if published else None
        row = {
            "age_days": age,
            "freshness": "unknown" if age is None else "recent" if age <= 30 else "older",
            "job": asdict(job),
            **assessment,
            "strict_pass": strict.pass_filter,
            "strict_reason": strict.skip_reason,
            "strict_score": strict.score,
            "roles": [
                value["name"]
                for key, value in ROLES.items()
                if any(
                    t.lower() in job.title.lower()
                    for t in (
                        config.search_profiles[key].criteria.job_titles
                        if key in config.search_profiles
                        else value["titles"]
                    )
                )
            ],
            "score_type": "Unchanged search relevance formula; not verified qualifications",
            "review_required": True,
            "submission_performed": False,
        }
        row["listing_quality"] = listing_quality(job, age)
        row["application_feasibility"] = assess_application_feasibility(row["job"], row.get("eligibility_status"), lifecycle=row.get("lifecycle"))
        warnings = listing_warnings(row["job"])
        row["opportunity"] = evaluate(row, config.profile, config.search_criteria, evidence, warnings)
        if warnings and row["category"] in {"strong_match", "potential_match"}:
            row["category"] = "manual_review"
            row["reasons"] = ["Listing safety needs manual review", *row["reasons"]]
        categories[row["category"]] += 1
        primary[row["reasons"][0]] += 1
        all_reasons.update(row["reasons"])
        if not strict.pass_filter:
            strict_reasons[strict.skip_reason or "Unsuitable"] += 1
        decisions.append(row)
        accepted = row["category"] in {"strong_match", "potential_match"}
        if not warnings and ((config.search_criteria.matching_mode == "strict" and strict.pass_filter) or (
            config.search_criteria.matching_mode == "broad" and accepted
        )):
            alternatives = rank_resumes(job, config)
            resume = alternatives[0]["path"] if alternatives else None
            row["resume_alternatives"] = [
                {key: value for key, value in option.items() if key != "path"}
                for option in alternatives
            ]
            if resume is None and config.profile.fallback_resume_path:
                from pathlib import Path

                path = Path(config.profile.fallback_resume_path)
                resume = path if path.is_file() else None
            row["recommended_resume"] = str(resume) if resume else None
            shortlist.append(row)
        if row["category"] == "manual_review":
            manual.append(row)
    shortlist.sort(
        key=lambda r: (
            "Worldwide" not in r["eligibility"],
            "Experience level outside preferences" in r["preference_notes"],
            (r["age_days"] if r["age_days"] is not None else 100000)
            if config.search_criteria.prefer_recent
            else 0,
            -r["score"],
            r["job"]["company"],
            r["job"]["title"],
        )
    )
    shortlist = exclude_reposted_vacancies(shortlist)
    return {
        "sources": feed_results or [],
        "unique_candidates": len(decisions),
        "shortlist": shortlist,
        "manual_review": manual,
        "decisions": decisions,
        "rejections": dict(strict_reasons),
        "primary_reasons": dict(primary),
        "all_reasons": dict(all_reasons),
        "categories": dict(categories),
        "comparison": {
            "strict_pass": sum(r["strict_pass"] for r in decisions),
            "broad_eligible": sum(
                r["category"] in {"strong_match", "potential_match"} for r in decisions
            ),
        },
        "submission_performed": False,
    }


def exclude_reposted_vacancies(shortlist):
    """Hold near-identical reposts only within the same employer and normalized role."""
    import re

    groups = {}
    # An employer's publication takes precedence over an equivalent aggregator copy.
    for row in sorted(shortlist, key=lambda item: item["listing_quality"]["source_reliability"] != "employer_public_feed"):
        job = row["job"]
        title = re.sub(r"\bsr\b", "senior", job["title"].casefold())
        title_words = re.findall(r"\w+", title)
        title_key = tuple(word for word in title_words if word not in {"global", "remote", "contract"})
        key = " ".join(job["company"].casefold().split()), title_key
        if not all(key):
            continue
        words = re.findall(r"\w+", job["description"].casefold())
        shingles = set(zip(words, words[1:], words[2:], words[3:]))
        if len(shingles) < 80:
            continue
        records = groups.setdefault(key, [])
        equivalent = next((url for url, previous in records if len(shingles & previous) / len(shingles | previous) >= 0.91), None)
        if equivalent:
            row["duplicate_of"] = equivalent
        else:
            records.append((job["apply_url"], shingles))
    return [row for row in shortlist if not row.get("duplicate_of")]


def discover(config, db=None, cancelled=None) -> dict:
    jobs, feeds = collect_jobs(config, cancelled)
    return evaluate_jobs(config, jobs, feeds, db)


def expand_sources_and_aliases(config):
    """Explicitly upgrade aliases and public feeds without changing personal preferences."""
    extras = {
        "software": [
            "Backend Developer",
            "Platform Engineer",
            "Application Developer",
            "Backend Software Engineer",
        ],
        "fullstack": [
            "Full Stack Engineer",
            "Full-Stack Developer",
            "Web Developer",
            "Fullstack Engineer",
        ],
        "python": [
            "Python Engineer",
            "Python Software Engineer",
            "Django Developer",
            "FastAPI Developer",
        ],
        "automation": [
            "Machine Learning Engineer",
            "ML Engineer",
            "LLM Engineer",
            "AI/ML",
            "Agentic AI",
            "MLOps Engineer",
            "AI Software Engineer",
            "LLM Application Engineer",
        ],
        "analyst": [
            "BI Analyst",
            "Product Analyst",
            "Analytics Consultant",
            "Reporting Analyst",
            "Business Data Analyst",
        ],
        "data": [
            "ETL Developer",
            "Data Integration Engineer",
            "BI Engineer",
            "Data Pipeline Engineer",
            "ETL Engineer",
        ],
        "cloud": [
            "DevOps Engineer",
            "Site Reliability Engineer",
            "Infrastructure Engineer",
            "Cloud Operations Engineer",
            "Reliability Engineer",
        ],
        "qa": [
            "Automation Tester",
            "QA Engineer",
            "Software Test Engineer",
            "Test Engineer",
            "Quality Engineer",
            "Automation QA",
        ],
    }
    boards = {
        "greenhouse": ["grafanalabs", "wikimedia"],
        "ashby": ["supabase", "posthog", "linear", "n8n", "zapier", "docker"],
    }
    targets = [(config.search_criteria, list(ROLES))] + [
        (p.criteria, [key]) for key, p in config.search_profiles.items() if key in ROLES
    ]
    for criteria, ids in targets:
        criteria.job_titles = list(
            dict.fromkeys(criteria.job_titles + [t for key in ids for t in extras[key]])
        )
        for platform, names in boards.items():
            criteria.employer_boards[platform] = list(
                dict.fromkeys(criteria.employer_boards.get(platform, []) + names)
            )
    return config


def listing_quality(job, age=None):
    """Transparent metadata indicators independent of suitability scoring."""
    fields = {"description": len(job.description.strip()) >= 200,
              "location": bool(job.location.strip()), "salary": bool(job.salary),
              "publication": bool(job.posted_at), "eligibility": (job.eligibility_evidence or {}).get("status") in {"india", "worldwide", "restricted"}}
    return {"complete_fields": sum(fields.values()), "fields": fields,
            "source_reliability": "employer_public_feed" if job.platform in {"greenhouse", "lever", "ashby"} else "attributed_aggregator",
            "date_basis": "provider_last_updated" if job.platform == "himalayas" else "provider_publication",
            "freshness": "unknown" if age is None else "recent" if age <= 30 else "older",
            "explanation": "Metadata completeness and source provenance; not a qualification score"}


def activate_profile(config, role_id):
    if role_id not in ROLES or role_id not in config.search_profiles:
        raise ValueError("Create this role profile first")
    profile = config.search_profiles[role_id]
    config.search_criteria = profile.criteria.model_copy(deep=True)
    config.search_criteria.remote_scope = "india"
    config.search_criteria.remote_only = True
    config.search_criteria.locations = ["Remote", "India"]
    config.bot.min_match_score = profile.min_match_score
    config.active_search_profile = role_id
    config.bot.dry_run = True
    config.bot.apply_mode = "review"
    config.bot.schedule.enabled = False
    return config
