"""Prepare hash-checked installs and review the packaged Windows runtime."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import re
import urllib.request

MARKERS = re.compile(rb"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----|[A-Z]:[/\\]+Users[/\\]+[^/\\\r\n]{1,80}[/\\]+(?:OneDrive|Documents|\.autoapply)[/\\]", re.I)
PRIVATE_NAMES = {".git", ".api_token", ".flask_secret", ".env", "config.json", "browser_profile", "profiles"}


def hash_requirements(source, target):
    lines = []
    for line in source.read_text(encoding="utf-8").splitlines():
        name, version = line.split("==", 1)
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or not re.fullmatch(r"[0-9][A-Za-z0-9.]*", version):
            raise ValueError(f"Invalid exact requirement: {line}")
        with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as response:
            metadata = json.load(response)
        hashes = sorted({item["digests"]["sha256"] for item in metadata["urls"]
                         if not item["yanked"] and item["url"].startswith("https://files.pythonhosted.org/")})
        if not hashes or not all(re.fullmatch(r"[a-f0-9]{64}", value) for value in hashes):
            raise ValueError(f"No trusted PyPI distributions for {line}")
        lines.append(line + "".join(f" --hash=sha256:{value}" for value in hashes))
    target.write_text("\n".join(lines) + "\n", encoding="ascii")


def scan_payload(root, manifest):
    rows = []
    for path in sorted(root.rglob("*")):
        member = path.relative_to(root)
        if path.is_symlink() or path.is_junction() or PRIVATE_NAMES.intersection(part.lower() for part in member.parts):
            raise ValueError(f"Unexpected runtime member: {member}")
        if not path.is_file():
            continue
        is_template = member.as_posix() == "_internal/docx/templates/default.docx"
        if path.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".key", ".pdf", ".docx"} and not is_template:
            raise ValueError(f"Unexpected private file type: {member}")
        with path.open("rb") as handle:
            digest = hashlib.sha256()
            overlap = b""
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                if MARKERS.search(overlap + chunk):
                    raise ValueError(f"Private marker in {member}")
                digest.update(chunk)
                overlap = chunk[-256:]
        rows.append(f"{digest.hexdigest()}  {member.as_posix()}")
    if not rows:
        raise ValueError("No runtime files scanned")
    manifest.write_text("\n".join(rows) + "\n", encoding="utf-8")


def notices(target):
    rows = ["# Build dependency notices", "",
            "Python build environment inventory. See the bundled third-party license files.",
            "Browser assets come from Playwright's pinned distribution. WiX 6.0.2 is build-only.", ""]
    for package in sorted(importlib.metadata.distributions(), key=lambda item: item.metadata["Name"].lower()):
        print_name = package.metadata["Name"]
        license_name = package.metadata.get("License-Expression") or "See upstream package license"
        rows.append(f"- {print_name} {package.version} — {license_name}")
    target.write_text("\n".join(rows) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("hash-requirements", "scan-payload", "notices"))
    parser.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args()
    {"hash-requirements": hash_requirements, "scan-payload": scan_payload, "notices": notices}[args.action](*args.paths)


if __name__ == "__main__":
    main()
