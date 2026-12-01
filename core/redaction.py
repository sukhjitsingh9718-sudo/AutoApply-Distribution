"""Credential redaction for formatted logs, including exception tracebacks."""
from __future__ import annotations

import logging
import re

_secrets: set[str] = set()


def register_secret(value: str) -> None:
    if isinstance(value, str) and len(value) >= 4:
        _secrets.add(value)


def redact(text: str) -> str:
    for secret in sorted(_secrets, key=len, reverse=True):
        text = text.replace(secret, '[REDACTED]')
    text = re.sub(r'(?i)(bearer\s+|basic\s+)[A-Za-z0-9._~+/=-]+', r'\1[REDACTED]', text)
    text = re.sub(r'''(?i)((?:api[_-]?key|password|access[_-]?token|refresh[_-]?token|client[_-]?secret)["']?\s*[:=]\s*["']?)[^\s&"',}]+''', r'\1[REDACTED]', text)
    return re.sub(r'\bsk-[A-Za-z0-9_-]{8,}', '[REDACTED]', text)


class RedactingFormatter(logging.Formatter):
    def __init__(self, delegate: logging.Formatter):
        super().__init__()
        self.delegate = delegate

    def format(self, record: logging.LogRecord) -> str:
        return redact(self.delegate.format(record))
