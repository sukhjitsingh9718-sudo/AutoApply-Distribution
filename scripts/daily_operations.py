"""Prepare a disabled Windows task or execute an explicitly enabled daily plan."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def task_xml(profile, daily_time="09:00", *, daily_end=None, interval=30):
    """Task stays disabled, including after registration. Uses interactive user rights."""
    ns = "http://schemas.microsoft.com/windows/2004/02/mit/task"
    ET.register_namespace("", ns)
    task = ET.Element(f"{{{ns}}}Task", version="1.4")

    def child(parent, name, text=None, **attrs):
        element = ET.SubElement(parent, name, attrs)
        element.text = text
        return element

    triggers = child(task, "Triggers")
    daily = child(triggers, "CalendarTrigger")
    if daily_end:
        from datetime import time as wall_time

        start, end = map(wall_time.fromisoformat, (daily_time, daily_end))
        minutes = (end.hour - start.hour) * 60 + end.minute - start.minute
        if minutes <= 0:
            raise ValueError("The operating window must end after its start")
        repeat = child(daily, "Repetition")
        child(repeat, "Interval", f"PT{interval}M")
        child(repeat, "Duration", f"PT{minutes}M")
        child(repeat, "StopAtDurationEnd", "false")
    child(daily, "StartBoundary", "2026-01-01T" + daily_time + ":00+05:30")
    child(daily, "Enabled", "true")
    child(child(daily, "ScheduleByDay"), "DaysInterval", "1")
    child(child(triggers, "LogonTrigger"), "Enabled", "true")
    principals = child(task, "Principals")
    principal = child(principals, "Principal", id="Author")
    child(principal, "LogonType", "InteractiveToken")
    child(principal, "RunLevel", "LeastPrivilege")
    settings = child(task, "Settings")
    for key, value in {"MultipleInstancesPolicy": "IgnoreNew", "DisallowStartIfOnBatteries": "true", "StopIfGoingOnBatteries": "true", "StartWhenAvailable": "true", "RunOnlyIfNetworkAvailable": "true", "AllowStartOnDemand": "true", "Enabled": "false", "ExecutionTimeLimit": "PT30M", "Priority": "7"}.items():
        child(settings, key, value)
    execution = child(child(task, "Actions", Context="Author"), "Exec")
    child(execution, "Command", str(ROOT / ".venv/Scripts/python.exe"))
    child(execution, "Arguments", f'"{ROOT / "scripts/daily_operations.py"}" --profile "{profile}" --run')
    child(execution, "WorkingDirectory", str(ROOT))
    # Unicode COM strings and UTF-16 files must not advertise UTF-8 encoding.
    return ET.tostring(task, encoding="unicode", xml_declaration=False)


def run(profile, timeout=1500):
    os.environ["AUTOAPPLY_DATA_DIR"] = str(profile)
    import app_state
    from config.settings import load_config
    from core.daily_operations import stopped
    from core.discovery_service import DiscoveryBusy, scheduled_tick
    from core.review_workflow import daily_summary
    from db.database import Database
    from routes.personalization import STOP as PREPARATION_STOP

    config = load_config()
    if stopped() or not config or not config.discovery_plan.enabled:
        return {"executed": False, "reason": "Daily plan disabled or emergency stop active", "submission_performed": False}
    from core.distributed_operations import window_slot

    plan = config.discovery_plan
    if plan.distributed and window_slot(plan) is None:
        return {"executed": False, "reason": "Outside the India operating window", "submission_performed": False}
    from core.standalone import ensure_ollama, local_only

    if local_only():
        ensure_ollama()
    if shutil.disk_usage(profile).free < 512 * 1024 * 1024:
        return {"executed": False, "reason": "Less than 512 MiB free disk space; review resources", "submission_performed": False}
    app_state.db = Database(profile / "autoapply.db")
    started = time.monotonic()
    existing_workers = set(threading.enumerate())
    try:
        report = scheduled_tick(app_state.db)
    except DiscoveryBusy:
        return {"executed": False, "reason": "Discovery is already running", "submission_performed": False}
    if report is not None and config.discovery_plan.generate_shortlist:
        # An idle or contended worker may intentionally leave durable work queued.
        # Only wait for preparation threads started by this invocation.
        workers = [thread for thread in threading.enumerate() if thread not in existing_workers and thread.name == "review-workflow-cvs"]
        for worker in workers:
            while worker.is_alive() and not stopped() and time.monotonic() - started < timeout:
                worker.join(timeout=1)
        if any(worker.is_alive() for worker in workers):
            PREPARATION_STOP.set()
    result = daily_summary(app_state.db)
    result.update(executed=report is not None, seconds=round(time.monotonic() - started, 2))
    destination = profile / "profile/operations/daily-summary.json"
    from core.filesystem import atomic_replace

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, indent=2), encoding="utf-8")
    atomic_replace(temporary, destination)
    return result


def write_task_status(profile, state, **detail):
    """Keep the final state or most recent launch marker without storing candidate data."""
    from tempfile import NamedTemporaryFile
    from core.filesystem import atomic_replace

    if not profile.is_dir():
        return
    directory = profile / "profile/operations"
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8", delete=False) as output:
        staged = Path(output.name)
        json.dump({"state": state, "time": time.time(), **detail}, output)
    try:
        atomic_replace(staged, directory / "native-task-status.json")
    finally:
        staged.unlink(missing_ok=True)


def main():
    from core.standalone import isolate

    isolate()
    parser = argparse.ArgumentParser(description=__doc__)
    from config.settings import get_data_dir

    parser.add_argument("--profile", type=Path, default=get_data_dir())
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--prepare-task", type=Path)
    args = parser.parse_args()
    if args.prepare_task:
        from config.settings import DiscoveryPlan
        from core.operations import read_queue

        plan = DiscoveryPlan(**read_queue(args.profile.resolve())["schedule_draft"])
        args.prepare_task.parent.mkdir(parents=True, exist_ok=True)
        args.prepare_task.write_text(task_xml(
            args.profile.resolve(), plan.daily_time,
            daily_end=plan.daily_end if plan.distributed else None,
            interval=plan.batch_interval_minutes,
        ), encoding="utf-16")
        print("Disabled task XML prepared. Nothing registered or activated.")
    elif args.run:
        profile = args.profile.resolve()
        write_task_status(profile, "started")
        try:
            result = run(profile)
        except Exception as error:
            write_task_status(profile, "failed", error_type=type(error).__name__)
            raise
        write_task_status(profile, "finished", executed=result["executed"])
        print(json.dumps(result))
    else:
        parser.error("Choose --prepare-task PATH or --run; neither enables a schedule")


if __name__ == "__main__":
    main()
