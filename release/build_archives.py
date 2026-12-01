"""Build allowlisted release ZIPs from the committed tree, excluding Git history."""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import subprocess
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ("bot/", "config/", "core/", "db/", "routes/", "shell/", "static/", "templates/")
FILES = {
    ".dockerignore", "app.py", "app_state.py", "autoapply.spec", "run.py", "pyproject.toml",
    "requirements.txt", "LICENSE", "Start-AutoApply.cmd", "scripts/launch_windows.py",
    "scripts/daily_operations.py", ".github/workflows/windows-msi.yml",
    "website/index.html", "website/site.css", "website/LICENSE.txt", "website/.nojekyll", "scripts/submit_approved.py", "scripts/manage_backup.py",
}
PRIVATE = re.compile(rb"(?:[A-Z]:[/\\]+Users[/\\]+[^\s%]+|-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----|[A-Z0-9._%+-]+@(?:gmail|outlook|hotmail|yahoo)\.com)", re.I)
ASSETS = {".py", ".js", ".css", ".html", ".svg", ".json", ".png", ".ico", ".icns", ".map", ".j2", ".md", ".woff2"}


def git(*args, input=None):
    return subprocess.check_output(["git", *args], cwd=ROOT, input=input)


def release_sources(ref):
    refs = git("ls-tree", "-rz", "--full-tree", ref).split(b"\0")
    selected = []
    for record in filter(None, refs):
        metadata, filename = record.split(b"\t", 1)
        mode, _, oid = metadata.decode("ascii").split()
        name = filename.decode("utf-8")
        path = PurePosixPath(name)
        allowed = name in FILES or (
            name.startswith(RUNTIME)
            and (path.suffix in ASSETS or path.name == "LICENSE")
        ) or name.startswith("release/") and path.name in {
            "Dockerfile", "compose.yaml", "guide.md", "release-notes.md", "build_archives.py",
            "AutoApply.nsi", "build_windows_installer.py", "security.md", "upgrade.md",
            "AutoApply.wxs", "build_windows_msi.py", "windows-msi-remediation.md",
            "build_runner.ps1", "verify_runner_msi.py", "runner_integrity.py", "independent-windows.md",
            "software-bill-of-materials.json", "requirements-windows-py312.lock", "hybrid-windows.md",
        }
        if not allowed:
            continue
        assert mode in {"100644", "100755"} and ".." not in path.parts, name
        selected.append((name, oid))
    objects = io.BytesIO(git("cat-file", "--batch", input="".join(oid + "\n" for _, oid in selected).encode("ascii")))
    for name, oid in selected:
        actual, kind, size = objects.readline().decode("ascii").split()
        if actual != oid or kind != "blob":
            raise ValueError(f"Unexpected Git object for {name}")
        content = objects.read(int(size))
        if objects.read(1) != b"\n":
            raise ValueError(f"Truncated Git object for {name}")
        if name != "release/build_archives.py" and PRIVATE.search(content):
            raise ValueError(f"Review a possible private marker in {name}")
        yield name, content


def make_archive(path, members):
    with ZipFile(path, "x") as archive:
        for name, content in members:
            record = ZipInfo("AutoApply/" + name)
            record.compress_type = ZIP_DEFLATED
            record.external_attr = 0o100644 << 16
            archive.writestr(record, content)
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        assert len(set(archive.namelist())) == len(archive.namelist())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--portable", type=Path)
    parser.add_argument("--ref", default="HEAD", help="Verified Git revision to package")
    parser.add_argument("--source-only", action="store_true", help="Export only the sanitized source ZIP")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    source = list(release_sources(args.ref))
    make_archive(args.output / "AutoApply-Source.zip", source)
    if args.source_only:
        return
    make_archive(args.output / "AutoApply-Docker.zip", source)
    if args.portable:
        binary = args.portable.resolve()
        if not (binary / "AutoApply.exe").is_file():
            parser.error("The portable build has no AutoApply.exe")
        forbidden = {".api_token", ".flask_secret", "config.json"}
        files = sorted(path for path in binary.rglob("*") if path.is_file())
        for path in files:
            if path.is_symlink() or path.name in forbidden or path.suffix in {".db", ".sqlite", ".key"}:
                raise ValueError(f"Unexpected portable member: {path.name}")
            if path.suffix == ".pem" and PRIVATE.search(path.read_bytes()):
                raise ValueError(f"Unexpected private PEM in portable member: {path.name}")
        portable = ((path.relative_to(binary).as_posix(), path.read_bytes()) for path in files)
        make_archive(args.output / "AutoApply-Portable-Windows.zip", portable)
    sums = []
    for path in sorted(args.output.glob("AutoApply-*.zip")):
        with path.open("rb") as stream:
            sums.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {path.name}")
    (args.output / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
