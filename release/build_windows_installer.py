"""Build a per-user installer from the already reviewed Windows payload."""
import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import tomllib
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--compiler-sha256", required=True, help="SHA-256 from a trusted compiler distribution")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with compiler.open("rb") as handle:
        actual = hashlib.file_digest(handle, "sha256").hexdigest()
    if not re.fullmatch("[a-fA-F0-9]{64}", args.compiler_sha256) or actual != args.compiler_sha256.lower():
        parser.error("NSIS compiler checksum mismatch. Obtain a trusted copy and expected checksum.")
    binary = args.binary.resolve(strict=True)
    if not (binary / "AutoApply.exe").is_file():
        parser.error("Expected a built AutoApply.exe and its runtime")
    runtime = binary / "_internal"
    if not list(runtime.glob("python3*.dll")) or not (runtime / "playwright/driver/node.exe").is_file():
        parser.error("Bundle the Python runtime and Playwright's Node driver before building setup")
    browser = binary / "playwright-browsers"
    registry = runtime / "playwright/driver/package/browsers.json"
    if not registry.is_file():
        parser.error("The packaged Playwright browser registry is missing")
    revisions = {item["name"]: item["revision"] for item in json.loads(registry.read_text(encoding="utf-8"))["browsers"]}
    expected = (
        (f"chromium-{revisions['chromium']}", "chrome.exe"),
        (f"chromium_headless_shell-{revisions['chromium-headless-shell']}", "chrome-headless-shell.exe"),
        (f"ffmpeg-{revisions['ffmpeg']}", "ffmpeg-win64.exe"),
        (f"winldd-{revisions['winldd']}", "PrintDeps.exe"),
    )
    if not all(any((browser / folder).rglob(name)) for folder, name in expected):
        parser.error("Bundle the Chromium revision for the packaged Playwright before building setup")
    output = args.output.resolve()
    if output.is_relative_to(binary):
        parser.error("Keep the installer output outside the runtime payload")
    output.mkdir(parents=True, exist_ok=True)
    target = output / "AutoApply-Setup-Windows.exe"
    if target.exists():
        parser.error("Choose a fresh output folder to preserve the existing installer")
    version = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    entries = sorted(binary.rglob("*"), key=lambda path: (-len(path.parts), str(path)))
    instructions = []
    forbidden = {"profiles", "browser_profile", "backups", ".api_token", ".flask_secret", "config.json", ".env"}
    for path in entries:
        relative = path.relative_to(binary)
        name = str(relative)
        public_roots = relative.as_posix() == "_internal/certifi/cacert.pem"
        if public_roots and b"PRIVATE KEY" in path.read_bytes():
            raise ValueError("The public CA bundle contains unexpected private key material")
        if (any(part.casefold() in forbidden for part in relative.parts)
                or (not public_roots and path.suffix.lower() in {".sqlite", ".sqlite3", ".db", ".pem", ".key", ".log"})):
            raise ValueError(f"Private or mutable installer payload member: {relative.name}")
        if path.is_symlink() or path.is_junction() or any(c in name for c in '$"\r\n'):
            raise ValueError("Unexpected installer payload member")
        command = "Delete" if path.is_file() else "RMDir"
        instructions.append(f'{command} "$INSTDIR\\{name}"')
    with tempfile.TemporaryDirectory(dir=args.output) as workspace:
        manifest = Path(workspace).resolve() / "uninstall.nsh"
        manifest.write_text("\n".join(instructions), encoding="utf-8-sig")
        subprocess.run([
            str(compiler), "/V2",
            f"/DBINARY_DIR={binary}", f"/DRELEASE_DIR={manifest.parent}", f"/DAPP_VERSION={version}",
            f"/DUNINSTALL_MANIFEST={manifest}", str(Path(__file__).with_name("AutoApply.nsi").resolve()),
        ], check=True)
        (manifest.parent / target.name).rename(target)


if __name__ == "__main__":
    main()
