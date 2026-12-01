"""Build a per-user MSI from an independently verified WiX and payload manifest."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib
import uuid
from xml.etree import ElementTree as ET


WIX_NAMESPACE = "http://wixtoolset.org/schemas/v4/wxs"
COMPONENT_NAMESPACE = uuid.UUID("2f766552-357f-4d15-8bc2-d5cd8b4fdaf1")


def verify_payload(payload: Path, manifest: Path) -> dict[str, Path]:
    files = {}
    for path in payload.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Links are not allowed in the installer payload")
        if path.is_file():
            files[path.relative_to(payload).as_posix()] = path
    if not {"AutoApply.exe", "_internal/playwright/driver/node.exe"} <= files.keys():
        raise ValueError("The Windows runtime or bundled local browser driver is missing")
    expected = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, member = line.split("  ", 1)
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or member in expected:
            raise ValueError("Invalid reviewed payload manifest")
        expected[member] = digest
    if files.keys() != expected.keys():
        raise ValueError("Payload does not exactly match the reviewed manifest")
    for member, path in files.items():
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != expected[member]:
                raise ValueError(f"Payload checksum mismatch: {member}")
    return files


def write_components(files: dict[str, Path], target: Path) -> None:
    """Give each per-user component a stable identity and an HKCU key path."""
    root = ET.Element("Wix", xmlns=WIX_NAMESPACE)
    fragment = ET.SubElement(root, "Fragment")
    directories = {"": ET.SubElement(fragment, "DirectoryRef", Id="INSTALLFOLDER")}
    group = ET.SubElement(fragment, "ComponentGroup", Id="ProgramFiles")

    def identifier(prefix, name):
        return prefix + uuid.uuid5(COMPONENT_NAMESPACE, name.casefold()).hex

    def add_directory(parts):
        parent = directories[""]
        for index, part in enumerate(parts, 1):
            key = "/".join(parts[:index])
            if key not in directories:
                directories[key] = ET.SubElement(parent, "Directory", Id=identifier("D", key), Name=part)
            parent = directories[key]
        return parent

    def key_path(component, component_id):
        ET.SubElement(component, "RegistryValue", Root="HKCU", Key=r"Software\AutoApply\Msi\Components",
                      Name=component_id, Type="integer", Value="1", KeyPath="yes")

    parents_with_cleanup = set()
    for member, source in sorted(files.items()):
        parts = member.split("/")
        directory = add_directory(parts[:-1])
        component_id = identifier("C", member)
        component = ET.SubElement(group, "Component", Id=component_id,
                                  Directory=directory.attrib["Id"],
                                  Guid=str(uuid.uuid5(COMPONENT_NAMESPACE, member.casefold())))
        ET.SubElement(component, "File", Id=identifier("F", member), Name=parts[-1], Source=str(source))
        key_path(component, component_id)
        if directory.attrib["Id"] not in parents_with_cleanup:
            ET.SubElement(component, "RemoveFolder", Id=identifier("R", member), On="uninstall")
            parents_with_cleanup.add(directory.attrib["Id"])

    ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wix", type=Path, help="WiX executable from a verified official package")
    parser.add_argument("payload", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fixture-version", choices=("2.4.1",), help="Build a baseline for runner upgrade tests only")
    args = parser.parse_args()
    payload = args.payload.resolve(strict=True)
    output = args.output.resolve()
    if output.suffix.lower() != ".msi" or output.exists() or output.is_relative_to(payload):
        parser.error("Choose a new MSI path outside the payload")
    files = verify_payload(payload, args.manifest)
    root = Path(__file__).resolve().parent
    version = tomllib.loads((root.parent / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if args.fixture_version:
        version = args.fixture_version
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        staged = Path(temporary) / output.name
        components = Path(temporary) / "Payload.wxs"
        write_components(files, components)
        subprocess.run(
            [str(args.wix.resolve(strict=True)), "build", str(root / "AutoApply.wxs"), str(components),
             "-arch", "x64", "-d", f"AppVersion={version}",
             "-o", str(staged)],
            check=True,
        )
        staged.rename(output)


if __name__ == "__main__":
    main()
