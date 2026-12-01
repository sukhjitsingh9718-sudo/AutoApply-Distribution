"""Persistent discovery leases, cooldowns and opt-in discovery-only daily scheduling."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

from config.settings import get_data_dir, load_config

SCHEMA = """CREATE TABLE IF NOT EXISTS discovery_runs (
 id TEXT PRIMARY KEY, state TEXT NOT NULL, started REAL NOT NULL, report TEXT,
 schedule_key TEXT UNIQUE);"""
POLICY_VERSION = 5
INDIA = timezone(timedelta(hours=5, minutes=30))
STOP = threading.Event()
SHUTDOWN = threading.Event()


def background_power_available():
    """Automatic Windows work follows the registered task's AC requirement."""
    if os.name != "nt":
        return True
    import ctypes

    class PowerStatus(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flags", ctypes.c_ubyte),
                    ("percent", ctypes.c_ubyte), ("reserved", ctypes.c_ubyte),
                    ("remaining", ctypes.c_ulong), ("full", ctypes.c_ulong)]

    try:
        status = PowerStatus()
        return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))) and status.ac == 1
    except (AttributeError, OSError):
        return False  # Unknown power status must not start automatic work.


class DiscoveryBusy(ValueError):
    pass


def run_discovery(config, db, *, schedule_key=None):
    from core.daily_operations import observe, stopped
    from core.filesystem import atomic_replace
    from core.search_profiles import discover

    if STOP.is_set() or stopped():
        raise DiscoveryBusy("Emergency stop is active")
    now = time.time()
    signature = hashlib.sha256(
        json.dumps(
            {
                "criteria": config.search_criteria.model_dump(),
                "role_profiles": {key: value.model_dump() for key, value in config.search_profiles.items()},
                "profile": config.profile.model_dump(),
                "blacklist": config.company_blacklist,
                "minimum_score": config.bot.min_match_score,
                "policy_version": POLICY_VERSION,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    with db._connect() as conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM discovery_runs WHERE state='running' AND started>?", (now - 1800,)
        ).fetchone():
            raise DiscoveryBusy("Discovery already running; retry later")
        conn.execute("UPDATE discovery_runs SET state='interrupted' WHERE state='running'")
        previous = (
            conn.execute(
                "SELECT state,report FROM discovery_runs WHERE schedule_key=?", (schedule_key,)
            ).fetchone()
            if schedule_key
            else None
        )
        if previous and previous["state"] == "complete":
            return {**json.loads(previous["report"] or "{}"), "cached": True, "scheduled_duplicate": True, "submission_performed": False}
        if previous:
            conn.execute(
                "UPDATE discovery_runs SET schedule_key=NULL WHERE schedule_key=?", (schedule_key,)
            )
        row = conn.execute(
            "SELECT id,report FROM discovery_runs WHERE id LIKE ? AND state='complete' AND started>? ORDER BY started DESC LIMIT 1",
            (signature + "-%", now - config.discovery_plan.cooldown_minutes * 60),
        ).fetchone()
        if row:
            report = json.loads(row["report"])
            # Cache feed requests, not eligibility: time and application history
            # can change during the cooldown without a policy version change.
            if "decisions" in report:
                from bot.search.base import RawJob
                from core.search_profiles import evaluate_jobs

                assessed = evaluate_jobs(
                    config,
                    [RawJob(**item["job"]) for item in report["decisions"]],
                    report.get("sources"),
                    db,
                )
                assessed.update(
                    checked_at=report.get("checked_at"),
                    assessed_at=datetime.now(INDIA).isoformat(),
                    policy_version=POLICY_VERSION,
                )
                report = assessed
                conn.execute(
                    "UPDATE discovery_runs SET report=? WHERE id=?", (json.dumps(report), row["id"])
                )
            report["cached"] = True
            path = get_data_dir() / "profile/discovery/latest.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(report, indent=2), encoding="utf-8")
            atomic_replace(temporary, path)

            if schedule_key:
                conn.execute(
                    "INSERT INTO discovery_runs(id,state,started,report,schedule_key) VALUES (?,?,?,?,?)",
                    (
                        signature + "-" + str(time.time_ns()),
                        "complete",
                        now,
                        json.dumps(report),
                        schedule_key,
                    ),
                )
            return report
        key = signature + "-" + str(time.time_ns())
        conn.execute(
            "INSERT INTO discovery_runs(id,state,started,schedule_key) VALUES (?,?,?,?)",
            (key, "running", now, schedule_key),
        )
    try:
        report = discover(config, db, cancelled=lambda: STOP.is_set() or stopped())
        if STOP.is_set() or stopped():
            raise DiscoveryBusy("Discovery stopped before publishing results")
        report.update(
            checked_at=datetime.now(INDIA).isoformat(), cached=False, policy_version=POLICY_VERSION
        )
        observe(db, report)
        path = get_data_dir() / "profile/discovery/latest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(report, indent=2), encoding="utf-8")
        atomic_replace(temp, path)
        with db._connect() as conn:
            conn.execute(
                "UPDATE discovery_runs SET state='complete',report=? WHERE id=?",
                (json.dumps(report), key),
            )
        return report
    except Exception:
        with db._connect() as conn:
            conn.execute("UPDATE discovery_runs SET state='interrupted' WHERE id=?", (key,))
        raise


def scheduled_tick(db, now=None):
    from core.daily_operations import stopped
    config = load_config()
    now = now or datetime.now(INDIA)
    if now.tzinfo:
        now = now.astimezone(INDIA)
    if STOP.is_set() or stopped() or not config or not config.discovery_plan.enabled:
        return None
    if config.discovery_plan.distributed:
        return distributed_tick(config, db, now)
    # Remain independent of application automation and its existing weekly schedule.
    if now.strftime("%H:%M") < config.discovery_plan.daily_time:
        return None
    report = run_discovery(config, db, schedule_key=now.strftime("%Y-%m-%d"))
    if config.discovery_plan.generate_shortlist:
        from core.review_workflow import enqueue_shortlist, resume_pending

        # Replay the handoff after restart; the durable queue owns deduplication.
        enqueue_shortlist(config, db, report, schedule_key=now.strftime("%Y-%m-%d"))
        from core.knowledge_base import ApplicationKnowledge

        bank = ApplicationKnowledge(db)
        bank.queue_collection(get_data_dir())
        bank.queue_daily_preparation(get_data_dir())
        resume_pending(db)
    return report


def distributed_tick(config, db, now):
    from core.distributed_operations import eligible_jobs, fresh_after, window_slot
    from core.review_workflow import enqueue_shortlist, resume_pending
    from core.system_resources import preparation_intensity

    plan = config.discovery_plan
    slot = window_slot(plan, now)
    if slot is None or not background_power_available() or not preparation_intensity(get_data_dir()):
        return None
    if not now.tzinfo:
        now = now.replace(tzinfo=INDIA)
    timestamp = now.timestamp()
    started = time.monotonic()
    # A cached listing may only contribute while the actual feed observation is fresh.
    live_config = config.model_copy(update={"discovery_plan": plan.model_copy(update={
        "cooldown_minutes": min(plan.cooldown_minutes, plan.batch_interval_minutes),
    })})
    report = run_discovery(live_config, db, schedule_key="distributed:" + slot)
    if not plan.generate_shortlist:
        return report
    try:
        checked_at = datetime.fromisoformat(report["checked_at"])
        observed = checked_at.timestamp() if checked_at.tzinfo else checked_at.replace(tzinfo=INDIA).timestamp()
    except (KeyError, TypeError, ValueError):
        observed = 0
    # Public feeds can take minutes. Compare their publication time against the
    # completion clock, while keeping the original slot as the idempotency key.
    completed = timestamp + (time.monotonic() - started)
    if window_slot(plan, datetime.fromtimestamp(completed, INDIA)) and fresh_after(completed) <= observed <= completed + 60:
        handoff = enqueue_shortlist(config, db, report, schedule_key="distributed:" + slot, observed=observed, now=completed)
        from core.knowledge_base import ApplicationKnowledge

        reused = ApplicationKnowledge(db).queue_daily_preparation(
            get_data_dir(), current_jobs=eligible_jobs(report), observed=observed,
        )
        report = {**report, "queued_cvs": len(handoff["queued"]), "queued_existing_packets": reused}
    resume_pending(db, distributed=True)
    return report


def start_scheduler(db):
    def work():
        while not SHUTDOWN.wait(60):
            try:
                if not background_power_available():
                    continue
                scheduled_tick(db)
            except Exception:
                pass  # State remains interrupted and is inspectable/retryable.

    thread = threading.Thread(target=work, daemon=True, name="discovery-only-scheduler")
    thread.start()
    return thread
