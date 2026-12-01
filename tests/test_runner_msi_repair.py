import pytest

from release import verify_runner_msi as verifier


def test_missing_file_must_be_restored_to_expected_install_path(tmp_path):
    correct = tmp_path / "installed"
    correct.mkdir()
    wrong = tmp_path / "default"
    wrong.mkdir()
    (wrong / "AutoApply.exe").write_bytes(b"program")
    exe = correct / "AutoApply.exe"
    exe.write_bytes(b"program")
    original = verifier.require_executable(correct, "install")
    exe.unlink()
    with pytest.raises(AssertionError, match="repair: AutoApply.exe missing"):
        verifier.require_executable(correct, "repair", original)
    exe.write_bytes(b"wrong")
    with pytest.raises(AssertionError, match="checksum differs"):
        verifier.require_executable(correct, "repair", original)
    exe.write_bytes(b"program")
    assert verifier.require_executable(correct, "repair", original) == original


def test_repair_passes_the_install_path_and_full_file_reinstall(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(verifier, "api", lambda *args: lambda *values: calls.append(values) or 0)
    verifier.install(tmp_path / "baseline.msi", tmp_path / "custom path", repair=True)
    assert calls == [(str(tmp_path / "baseline.msi"),
                      f'INSTALLFOLDER="{tmp_path / "custom path"}" REBOOT=ReallySuppress REINSTALL=ALL REINSTALLMODE=amus')]


def test_rollback_requires_registration_and_exact_executable(tmp_path):
    with pytest.raises(AssertionError, match="registration"):
        verifier.check_rollback(5, 5, tmp_path, "expected")
    with pytest.raises(AssertionError, match="rollback: AutoApply.exe missing"):
        verifier.check_rollback(5, -1, tmp_path, "expected")


@pytest.mark.parametrize("code", [1641, 3010])
def test_reboot_is_not_treated_as_a_pass(code):
    with pytest.raises(RuntimeError, match="requires a reboot"):
        verifier.checked(code)


def test_failure_artifact_excludes_raw_paths_and_properties(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "repair.log").write_text(
        "Action start 12:00:00: InstallFiles.\n"
        "PROPERTY Change: token secret\n"
        "Action ended 12:00:01: InstallFiles. Return value 3.\n"
        "MainEngineThread is returning 1603\n", encoding="utf-16"
    )
    output = tmp_path / "safe"
    verifier.diagnostics(raw, output)
    assert (output / "repair.log").read_text().splitlines() == [
        "start InstallFiles", "ended InstallFiles 3", "exit 1603"
    ]


def test_default_install_does_not_override_windows_folder(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(verifier, "api", lambda *args: lambda *values: calls.append(values) or 0)
    verifier.install(tmp_path / "baseline.msi", None)
    assert calls == [(str(tmp_path / "baseline.msi"), "REBOOT=ReallySuppress")]
