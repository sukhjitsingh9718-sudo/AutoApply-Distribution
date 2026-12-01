"""Per-user runtime entry for the packaged Windows browser application."""
from __future__ import annotations

import logging
import msvcrt
import os
import threading
import time
import webbrowser
from contextlib import contextmanager
from pathlib import Path

import requests


def configure_profile(executable: str) -> Path:
    import hashlib

    local = Path(os.environ["LOCALAPPDATA"])
    location = str(Path(executable).resolve().parent).casefold()
    key = hashlib.sha256(location.encode("utf-8")).hexdigest()[:24]
    profile = local / "AutoApply" / "Installations" / key
    profile.mkdir(parents=True, exist_ok=True)
    bundled_browser = Path(executable).resolve().parent / "playwright-browsers"
    if bundled_browser.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(bundled_browser)
    os.environ["AUTOAPPLY_DATA_DIR"] = str(profile)
    return profile


@contextmanager
def instance_lock(profile: Path):
    with (profile / ".browser-instance").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
        else:
            try:
                yield True
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def open_existing(port_file: Path, timeout: float = 25) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            port = int(port_file.read_text(encoding="ascii"))
            if 1 <= port <= 65535:
                return webbrowser.open(f"http://127.0.0.1:{port}/operations")
        except (OSError, ValueError):
            pass
        time.sleep(0.2)
    return False


def wait_for_local_health(port: int, stopped: threading.Event) -> bool:
    url = f"http://127.0.0.1:{port}/api/health"
    deadline = time.monotonic() + 20
    with requests.Session() as session:
        session.trust_env = False
        while not stopped.is_set() and time.monotonic() < deadline:
            try:
                with session.get(url, allow_redirects=False, timeout=1) as response:
                    if response.status_code == 200:
                        return True
            except requests.RequestException:
                pass
            stopped.wait(0.2)
    return False


def serve(profile: Path, port: int, run_server, *, open_browser: bool) -> None:
    from app import graceful_shutdown

    port_file = profile / "dashboard-port"

    def announce():
        if wait_for_local_health(port, stopped) and not stopped.is_set():
            pending = port_file.with_suffix(".pending")
            pending.write_text(str(port), encoding="ascii")
            pending.replace(port_file)
            if open_browser:
                webbrowser.open(f"http://127.0.0.1:{port}/operations")
        else:
            logging.getLogger(__name__).error("Dashboard health check did not complete")

    stopped = threading.Event()
    worker = threading.Thread(target=announce, daemon=True)
    worker.start()
    try:
        run_server()
    finally:
        stopped.set()
        worker.join()
        port_file.unlink(missing_ok=True)
        graceful_shutdown()
