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
import re
import uuid

if __package__:
    from .build_windows_msi import COMPONENT_NAMESPACE
else:
    from build_windows_msi import COMPONENT_NAMESPACE

msi = ctypes.WinDLL("msi") if os.name == "nt" else None
UINT = wintypes.UINT
TEXT = wintypes.LPCWSTR
HANDLE = ctypes.POINTER(UINT)


def api(name, result, *args):
    fn = getattr(msi, name)
    fn.argtypes = args
    fn.restype = result
    return fn


def checked(code):
    if code in {1641, 3010}:
        raise RuntimeError(f"Windows Installer requires a reboot ({code}); lifecycle verification cannot continue")
    if code != 0:
        raise RuntimeError(f"Windows Installer returned {code}")


def package_value(package, query, field=1):
    database, view, record = UINT(), UINT(), UINT()
    try:
        checked(api("MsiOpenDatabaseW", UINT, TEXT, ctypes.c_void_p, HANDLE)(str(package), None, ctypes.byref(database)))
        checked(api("MsiDatabaseOpenViewW", UINT, UINT, TEXT, HANDLE)(database, query, ctypes.byref(view)))
        checked(api("MsiViewExecute", UINT, UINT, UINT)(view, 0))
        checked(api("MsiViewFetch", UINT, UINT, HANDLE)(view, ctypes.byref(record)))
        buffer = ctypes.create_unicode_buffer(1024)
        size = UINT(len(buffer))
        checked(api("MsiRecordGetStringW", UINT, UINT, UINT, wintypes.LPWSTR, HANDLE)(record, field, buffer, ctypes.byref(size)))
        return buffer.value
    finally:
        for handle in (record, view, database):
            if handle.value:
                msi.MsiCloseHandle(handle)


def product_property(package, name):
    return package_value(package, f"SELECT `Value` FROM `Property` WHERE `Property` = '{name}'")


def executable_layout(package):
    file_id = "F" + uuid.uuid5(COMPONENT_NAMESPACE, "autoapply.exe").hex
    component = package_value(package, f"SELECT `Component_` FROM `File` WHERE `File` = '{file_id}'")
    query = f"SELECT `ComponentId`, `Directory_`, `KeyPath` FROM `Component` WHERE `Component` = '{component}'"
    return tuple(package_value(package, query, field) for field in (1, 2, 3))


def enable_log(path):
    # All standard installer messages plus verbose and extra debug, flushed per line.
    checked(api("MsiEnableLogW", UINT, UINT, TEXT, UINT)(0x3FFF, str(path), 2))


def diagnostics(raw, output):
    output.mkdir(exist_ok=True, parents=True)
    for path in raw.glob("*.log"):
        data = path.read_bytes()
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8"
        # Retain only structured fields; raw property values, paths and free text stay on the runner.
        lines = []
        for row in data.decode(encoding, errors="replace").splitlines():
            match = re.search(r"Action (start|ended) [0-9:]+: ([A-Za-z0-9_]+)\.(?: Return value ([0-9]+)\.)?", row)
            if match:
                lines.append(" ".join(value for value in match.groups() if value))
            match = re.search(r"MainEngineThread is returning ([0-9]+)", row)
            if match:
                lines.append("exit " + match[1])
        (output / path.name).write_text("\n".join(lines)+"\n", encoding="utf-8")


def require_executable(destination, stage, expected=None):
    executable = destination / "AutoApply.exe"
    if not executable.is_file():
        raise AssertionError(f"{stage}: AutoApply.exe missing from expected installation directory {destination}")
    actual = digest(executable)
    if expected is not None and actual != expected:
        raise AssertionError(f"{stage}: AutoApply.exe checksum differs from the baseline")
    return actual


def check_install_location(destination, stage):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\AutoApply\Msi") as key:
        installed, _ = winreg.QueryValueEx(key, "InstallFolder")
    if Path(installed).resolve() != destination.resolve():
        raise AssertionError(f"{stage}: Windows Installer recorded a different installation directory")


def check_rollback(previous_state, current_state, destination, expected):
    if previous_state != 5 or current_state == 5:
        raise AssertionError("rollback did not restore the previous product registration")
    require_executable(destination, "rollback", expected)


def state(code):
    return api("MsiQueryProductStateW", ctypes.c_int, TEXT)(code)


def install(package, destination, repair=False):
    properties = "REBOOT=ReallySuppress"
    if destination is not None:
        properties = f'INSTALLFOLDER="{destination}" {properties}'
    if repair:
        properties += " REINSTALL=ALL REINSTALLMODE=amus"
    checked(api("MsiInstallProductW", UINT, TEXT, TEXT)(str(package), properties))


def remove(code):
    if state(code) == 5:
        checked(api("MsiConfigureProductExW", UINT, TEXT, ctypes.c_int, ctypes.c_int, TEXT)(
            code, 0, 2, "REMOVE=ALL REBOOT=ReallySuppress"
        ))


def rollback_upgrade(candidate, destination, log, expected):
    transaction, owner = UINT(), wintypes.HANDLE()
    checked(api("MsiBeginTransactionW", UINT, TEXT, UINT, HANDLE, ctypes.POINTER(wintypes.HANDLE))(
        "AutoApply runner rollback", 0, ctypes.byref(transaction), ctypes.byref(owner)
    ))
    try:
        install(candidate, destination)
        require_executable(destination, "upgrade inside transaction", expected)
    finally:
        try:
            enable_log(log)
            checked(api("MsiEndTransaction", UINT, UINT)(0))
        finally:
            msi.MsiCloseHandle(transaction)
            if owner:
                close = ctypes.windll.kernel32.CloseHandle
                close.argtypes = [wintypes.HANDLE]
                close(owner)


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
    destination = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "AutoApply"
    assert not destination.exists(), "The runner default installation directory is occupied"
    executable = destination / "AutoApply.exe"
    raw = root / "msi-logs"
    raw.mkdir()
    output = report.parent.parent / "runner-diagnostics"
    previous, current = (product_property(package, "ProductCode") for package in (baseline, candidate))
    assert product_property(baseline, "UpgradeCode") == product_property(candidate, "UpgradeCode")
    assert product_property(baseline, "ProductVersion") != product_property(candidate, "ProductVersion")
    left, right = (executable_layout(package) for package in (baseline, candidate))
    assert left == right and left[0] and left[1] == "INSTALLFOLDER" and left[2]
    print(f"MSI products {previous} and {current}; executable GUID {left[0]}, directory {left[1]}, key path {left[2]}")
    assert previous != current and state(previous) != 5 and state(current) != 5
    msi.MsiSetInternalUI(2, None)
    try:
        rejected = root / ("unsupported-destination-" + "x" * 115)
        invalid_log = raw / "reject-path.log"
        enable_log(invalid_log)
        try:
            install(baseline, rejected)
        except RuntimeError as exc:
            assert str(exc) == "Windows Installer returned 1603"
        else:
            raise AssertionError("Installer accepted an unsupported destination")
        raw_result = invalid_log.read_bytes()
        message = "AutoApply setup requires the default per-user installation folder"
        assert message.encode() in raw_result or message.encode("utf-16le") in raw_result
        assert not rejected.exists() and not destination.exists() and state(previous) != 5
        enable_log(raw / "install.log")
        install(baseline, None)
        check_install_location(destination, "initial install")
        original = require_executable(destination, "initial install")
        executable.unlink()
        enable_log(raw / "repair.log")
        install(baseline, destination, repair=True)
        check_install_location(destination, "repair")
        require_executable(destination, "repair", original)
        with running(executable, root / "profile-one") as (session, base, profile, token):
            create_candidate(session, base, 1)
        database = profile / "autoapply.db"
        before = digest(database)
        enable_log(raw / "transaction-upgrade.log")
        rollback_upgrade(candidate, destination, raw / "rollback.log", original)
        check_rollback(state(previous), state(current), destination, original)
        check_install_location(destination, "rollback")
        assert digest(database) == before
        enable_log(raw / "upgrade.log")
        install(candidate, destination)
        check_install_location(destination, "committed upgrade")
        require_executable(destination, "committed upgrade", original)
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
        enable_log(raw / "uninstall.log")
        remove(current)
        assert not executable.exists() and state(current) != 5 and digest(database) == retained
    finally:
        try:
            enable_log(raw / "cleanup-candidate.log")
            remove(current)
            enable_log(raw / "cleanup-baseline.log")
            remove(previous)
        finally:
            diagnostics(raw, output)
    report.write_text(json.dumps({
        "scope": "Windows hosted runner only", "unsupported_install_path_rejected": True, "repair": "missing file restored",
        "upgrade": "distinct MSI versions with same runtime", "rollback": "native transaction abort",
        "uninstall": "program removed and synthetic database retained", "synthetic_profiles": 2,
        "deterministic_pdf_docx": True, "clean_recipient_smart_app_control": "not certified",
    }, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
