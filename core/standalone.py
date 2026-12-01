"""Windows runtime policy. Never read or change a developer's authentication."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

_START = threading.Lock()
PAID_CREDENTIALS = (
    "OPENAI_API_KEY",
    "OPENAI_ADMIN_KEY",
    "OPENAI_ACCESS_TOKEN",
    "AZURE_OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "DEEPSEEK_API_KEY",
)


def local_only():
    return os.environ.get("AUTOAPPLY_LOCAL_ONLY") == "1"


def isolate():
    """Apply only to this process and children, never global credentials/files."""
    os.environ["AUTOAPPLY_LOCAL_ONLY"] = "1"
    os.environ.pop("AUTOAPPLY_DEV", None)
    for key in PAID_CREDENTIALS:
        os.environ.pop(key, None)


def sync_daily_time(value, *, daily_end=None, interval=30):
    """Keep the existing Windows trigger aligned with a dashboard time edit."""
    import re

    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("Choose a valid daily time")
    if os.name != "nt":
        return
    from config.settings import get_data_dir

    if get_data_dir().resolve() != (Path.home() / ".autoapply/profiles/personal").resolve():
        return
    script = Path(__file__).resolve().parents[1] / "scripts/update_daily_time.ps1"
    extra = ["-DailyEnd", daily_end, "-Interval", str(interval)] if daily_end else []
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(script),
                "-DailyTime",
                value,
                *extra,
            ],
            capture_output=True,
            timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Windows task update unavailable; settings were not saved") from exc
    if result.returncode:
        raise ValueError(
            "Windows task time could not be updated; settings were not saved. Check task access in Task Scheduler."
        )


def ensure_ollama(wait_seconds=10):
    """Start an installed local server only; no installer, model pull or cloud API."""
    from core.ollama import health

    with _START:
        current = health(force=True)
        if current["available"]:
            return dict(current, started=False)
        binary = shutil.which("ollama")
        if not binary and os.name == "nt":
            candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
            if candidate.is_file():
                binary = str(candidate)
        if not binary:
            return dict(current, started=False, fallback="Verified deterministic selection")
        # Inherit the local-only credential boundary, restrict listener and cloud features.
        env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NO_CLOUD="1")
        for key in PAID_CREDENTIALS:
            env.pop(key, None)
        try:
            subprocess.Popen(
                [binary, "serve"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError:
            return dict(current, started=False, fallback="Verified deterministic selection")
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            current = health(force=True)
            if current["available"]:
                return dict(current, started=True)
            time.sleep(0.25)
        return dict(current, started=False, fallback="Verified deterministic selection")
