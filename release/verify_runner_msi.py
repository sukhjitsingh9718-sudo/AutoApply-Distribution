"""Verify a real MSI lifecycle and two synthetic profiles on the disposable runner."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import requests

msi = ctypes.WinDLL("msi")
UINT = wintypes.UINT
TEXT = wintypes.LPCWSTR
HANDLE = ctypes.POINTER(UINT)


def api(name, result, *args):
    fn = getattr(msi, name)
    fn.argtypes = args
    fn.restype = result
    return fn


def checked(code):
    if code != 0:
        raise RuntimeError(f"Windows Installer returned {code}")


def product_code(package):
    database, view, record = UINT(), UINT(), UINT()
    try:
        checked(api("MsiOpenDatabaseW", UINT, TEXT, ctypes.c_void_p, HANDLE)(str(package), None, ctypes.byref(database)))
        query = "SELECT `Value` FROM `Property` WHERE `Property` = 'ProductCode'"
        checked(api("MsiDatabaseOpenViewW", UINT, UINT, TEXT, HANDLE)(database, query, ctypes.byref(view)))
        checked(api("MsiViewExecute", UINT, UINT, UINT)(view, 0))
        checked(api("MsiViewFetch", UINT, UINT, HANDLE)(view, ctypes.byref(record)))
        buffer = ctypes.create_unicode_buffer(64)
        size = UINT(len(buffer))
        checked(api("MsiRecordGetStringW", UINT, UINT, UINT, wintypes.LPWSTR, HANDLE)(record, 1, buffer, ctypes.byref(size)))
        return buffer.value
    finally:
        for handle in (record, view, database):
            if handle.value:
                msi.MsiCloseHandle(handle)


def state(code):
    return api("MsiQueryProductStateW", ctypes.c_int, TEXT)(code)


def install(package, destination):
    checked(api("MsiInstallProductW", UINT, TEXT, TEXT)(str(package), f'INSTALLFOLDER="{destination}" REBOOT=ReallySuppress'))


def remove(code):
    if state(code) == 5:
        checked(api("MsiConfigureProductExW", UINT, TEXT, ctypes.c_int, ctypes.c_int, TEXT)(
            code, 0, 2, "REMOVE=ALL REBOOT=ReallySuppress"
        ))


def rollback_upgrade(candidate, destination, previous, current):
    transaction, owner = UINT(), wintypes.HANDLE()
    checked(api("MsiBeginTransactionW", UINT, TEXT, UINT, HANDLE, ctypes.POINTER(wintypes.HANDLE))(
        "AutoApply runner rollback", 0, ctypes.byref(transaction), ctypes.byref(owner)
    ))
    try:
        install(candidate, destination)
    finally:
        try:
            checked(api("MsiEndTransaction", UINT, UINT)(0))
        finally:
            msi.MsiCloseHandle(transaction)
            if owner:
                close = ctypes.windll.kernel32.CloseHandle
                close.argtypes = [wintypes.HANDLE]
                close(owner)
    assert state(previous) == 5 and state(current) != 5


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


@contextmanager
def running(executable, local):
    local.mkdir(exist_ok=True)
    env = dict(os.environ, LOCALAPPDATA=str(local), APPDATA=str(local / "roaming"))
    proc = subprocess.Popen([str(executable), "--no-browser"], env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    base = None
    with requests.Session() as session:
        session.trust_env = False
        try:
            for _ in range(100):
                for marker in local.glob("AutoApply/Installations/*/dashboard-port"):
                    try:
                        candidate = "http://127.0.0.1:" + marker.read_text(encoding="ascii").strip()
                        token = (marker.parent / ".api_token").read_text(encoding="ascii").strip()
                        if session.get(candidate + "/api/health", timeout=.8).ok and session.get(
                            candidate + "/api/config", headers={"Authorization": f"Bearer {token}"}, timeout=2
                        ).ok:
                            base = candidate
                            session.headers["Authorization"] = f"Bearer {token}"
                            break
                    except (OSError, requests.RequestException):
                        pass
                if base:
                    break
                time.sleep(.3)
            else:
                raise RuntimeError("Installed backend did not become ready")
            yield session, base, marker.parent, token
        finally:
            if proc.poll() is None and base:
                try:
                    session.post(base + "/api/shutdown", timeout=4)
                    proc.wait(timeout=8)
                except (requests.RequestException, subprocess.TimeoutExpired):
                    pass
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def create_candidate(session, base, index):
    runtime = session.get(base + "/api/runtime", timeout=10)
    runtime.raise_for_status()
    assert runtime.json()["local_only"] and not runtime.json()["ollama"]["available"]
    role = "Data Engineer"
    profile = {"first_name": f"Fixture{index}", "last_name": "Candidate",
               "email": f"profile-{index}@example.invalid", "city": "Pune", "country": "India"}
    response = session.post(base + "/api/setup/quick", json={
        "profile": profile, "search_criteria": {"job_titles": [role], "locations": ["India"]},
    }, timeout=12)
    response.raise_for_status()
    assert response.json()["dry_run"]
    response = session.put(base + "/api/config", json={
        "profile": {"master_facts": [{"id": "fixture", "section": "experience", "verified": True,
                                      "text": "Data Engineer | Fixture Studio | 2020-2024. Built Python APIs."}]},
        "personalization": {"mode": "rules"}, "bot": {"min_match_score": 0},
    }, timeout=12)
    response.raise_for_status()
    response = session.post(base + "/api/personalization/queue", json={
        "title": role, "company": "Fixture Studio", "location": "Remote - India",
        "description": "Python APIs", "apply_url": f"https://jobs.lever.co/fixture/{index}",
        "external_id": str(index), "platform": "lever", "salary": None, "posted_at": None,
    }, timeout=12)
    response.raise_for_status()
    job_id = response.json()["id"]
    for _ in range(100):
        rows = session.get(base + "/api/personalization/queue", timeout=8).json()["requests"]
        result = next(row for row in rows if row["id"] == job_id)
        if result["state"] == "complete":
            break
        if result["state"] not in {"queued", "running"}:
            raise RuntimeError("The synthetic generation failed")
        time.sleep(.9)
    else:
        raise RuntimeError("Timed out waiting for deterministic CV")
    endpoint = base + "/api/personalization/results/" + result["cv_id"]
    assert session.get(endpoint, timeout=8).json()["submission_performed"] is False
    assert session.get(endpoint + "/pdf", timeout=8).content.startswith(b"%PDF")
    assert session.get(endpoint + "/docx", timeout=8).content.startswith(b"PK")


def main():
    if os.getenv("AUTOAPPLY_DISPOSABLE_RUNNER") != "1" or os.getenv("RUNNER_OS") != "Windows":
        raise RuntimeError("Use an authorized disposable Windows runner")
    baseline, candidate, root, report = map(lambda value: Path(value).resolve(), sys.argv[1:])
    root.mkdir()
    destination = root / "installed"
    executable = destination / "AutoApply.exe"
    previous, current = product_code(baseline), product_code(candidate)
    assert previous != current and state(previous) != 5 and state(current) != 5
    msi.MsiSetInternalUI(2, None)
    try:
        install(baseline, destination)
        original = digest(executable)
        executable.unlink()
        checked(api("MsiReinstallProductW", UINT, TEXT, UINT)(previous, 0x2 | 0x80 | 0x100))
        assert digest(executable) == original
        with running(executable, root / "profile-one") as (session, base, profile, token):
            create_candidate(session, base, 1)
        database = profile / "autoapply.db"
        before = digest(database)
        rollback_upgrade(candidate, destination, previous, current)
        assert digest(executable) == original and digest(database) == before
        install(candidate, destination)
        assert state(previous) != 5 and state(current) == 5 and digest(database) == before
        with running(executable, root / "profile-one") as (one, base_one, _, token_one):
            assert token_one == token
            assert one.get(base_one + "/api/config", timeout=8).json()["profile"]["first_name"] == "Fixture1"
            with running(executable, root / "profile-two") as (two, base_two, second, token_two):
                assert second != profile and token_two != token_one
                assert one.get(base_two + "/api/config", timeout=8).status_code == 401
                assert two.get(base_one + "/api/config", timeout=8).status_code == 401
                create_candidate(two, base_two, 2)
        retained = digest(database)
        remove(current)
        assert not executable.exists() and state(current) != 5 and digest(database) == retained
    finally:
        remove(current)
        remove(previous)
    report.write_text(json.dumps({
        "scope": "Windows hosted runner only", "repair": "missing file restored",
        "upgrade": "distinct MSI versions with same runtime", "rollback": "native transaction abort",
        "uninstall": "program removed and synthetic database retained", "synthetic_profiles": 2,
        "deterministic_pdf_docx": True, "clean_recipient_smart_app_control": "not certified",
    }, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
