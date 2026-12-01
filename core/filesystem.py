"""Atomic artifact replacement including long Windows profile paths."""

from __future__ import annotations

import os
import time
from pathlib import Path


def native_path(path: Path) -> str:
    text = str(path.resolve())
    if os.name == "nt" and not text.startswith("\\\\?\\"):
        return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text
    return text


def _retry_windows(operation) -> None:
    for attempt in range(6):
        try:
            operation()
            return
        except PermissionError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 5:
                raise
            time.sleep(0.05 * (2**attempt))


def atomic_replace(source: Path, target: Path) -> None:
    _retry_windows(lambda: os.replace(native_path(source), native_path(target)))


def atomic_rename(source: Path, target: Path) -> None:
    _retry_windows(lambda: os.rename(native_path(source), native_path(target)))


def contained_file(file_path: str | Path, root: Path) -> bool:
    """Compare equivalent Windows native/normal paths after resolving links."""
    try:
        resolved = Path(native_path(Path(file_path))).resolve()
        allowed = Path(native_path(root)).resolve()
        return resolved.is_relative_to(allowed) and resolved.is_file()
    except (ValueError, OSError):
        return False
