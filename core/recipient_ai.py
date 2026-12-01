"""Explicitly requested Windows Ollama provisioning for the packaged dashboard."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import requests

from core import ollama
from core.standalone import PAID_CREDENTIALS, ensure_ollama
from core.system_resources import windows_memory_status

MODELS = ("llama3.2:1b", "nomic-embed-text:v1.5")
GIB = 2**30
_lock = threading.Lock()
_status = {"state": "idle", "message": "Deterministic preparation is available."}


def supported():
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def status():
    with _lock:
        return dict(_status)


def _report(state, message, **progress):
    with _lock:
        _status.clear()
        _status.update(state=state, message=message, **progress)


def _install():
    # Use the Windows App Installer alias, not an executable resolved from PATH.
    winget = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WindowsApps/winget.exe"
    if not winget.exists():
        raise RuntimeError("Windows App Installer is unavailable. Use deterministic preparation or install Ollama separately.")
    _report("running", "Windows Package Manager is verifying and installing Ollama.")
    env = {key: value for key, value in os.environ.items() if key not in PAID_CREDENTIALS}
    env.update(OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NO_CLOUD="1")
    try:
        subprocess.run(
            [str(winget), "install", "--id", "Ollama.Ollama", "--exact", "--source", "winget",
             "--scope", "user", "--silent", "--accept-package-agreements",
             "--accept-source-agreements", "--disable-interactivity"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, timeout=900, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Windows Package Manager could not install Ollama. Check your connection and Windows settings before retrying.") from exc


def _pull(model):
    for attempt in range(2):
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.post(ollama.BASE + "/api/pull", json={"model": model, "stream": True},
                                  timeout=(3, 90), stream=True, allow_redirects=False) as response:
                    if response.status_code != 200:
                        raise RuntimeError("Ollama declined the model download.")
                    for line in response.iter_lines():
                        if not line:
                            continue
                        event = json.loads(line)
                        if event.get("error"):
                            raise RuntimeError("Ollama could not download or verify the model.")
                        if event.get("status") == "success":
                            return
                        done, total = event.get("completed"), event.get("total")
                        progress = {}
                        if type(total) is int and type(done) is int and 0 <= done <= total and total > 0:
                            progress["layer_percent"] = done * 100 // total
                        _report("running", f"Downloading and verifying {model}.", **progress)
                    raise requests.ConnectionError("Incomplete model download")
        except requests.RequestException:
            if attempt == 0:
                _report("running", f"Connection interrupted. Retrying {model} once.")
                time.sleep(2)
    raise RuntimeError("Model download was interrupted. You can retry or use deterministic preparation.")


def _work():
    try:
        memory = windows_memory_status()
        if not memory or memory[2] < 4 * GIB:
            raise RuntimeError("This computer is better suited to deterministic preparation. Model setup needs at least 4 GB of physical memory.")
        recommended = MODELS if memory[2] >= 8 * GIB else MODELS[1:]
        inventory = ensure_ollama()
        missing = [model for model in recommended if model not in inventory["models"]]
        storage = Path(os.environ.get("OLLAMA_MODELS", str(Path.home() / ".ollama/models"))).expanduser()
        while not storage.exists() and storage != storage.parent:
            storage = storage.parent
        if (missing or not inventory["available"]) and shutil.disk_usage(storage).free < 6 * GIB:
            raise RuntimeError("Free at least 6 GB on the model drive or continue with deterministic preparation.")
        if not inventory["available"]:
            if shutil.which("ollama") or (Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama.exe").is_file():
                raise RuntimeError("Ollama is already installed but is not responding. Check that its local service starts before retrying.")
            _install()
            inventory = ensure_ollama()
        if not inventory["available"]:
            raise RuntimeError("Ollama did not start. Restart it from the Start menu and retry model setup.")
        for model in recommended:
            if model not in inventory["models"]:
                _report("running", f"Downloading and verifying {model}.")
                _pull(model)
        if not set(recommended).issubset(ollama.health(force=True)["models"]):
            raise RuntimeError("Ollama did not report all recommended models after download.")
        _report("complete", "Recommended local models are available.")
    except RuntimeError as exc:
        _report("failed", str(exc))
    except Exception:
        _report("failed", "Local AI setup could not finish. You can retry or continue with deterministic preparation.")


def start():
    with _lock:
        if _status["state"] == "running":
            return False
        _status.update(state="running", message="Checking local AI and available hardware.")
        _status.pop("layer_percent", None)
    worker = threading.Thread(target=_work, name="recipient-local-ai-setup", daemon=True)
    try:
        worker.start()
    except RuntimeError:
        _report("failed", "Local AI setup could not start. You can continue with deterministic preparation.")
        return False
    return True
