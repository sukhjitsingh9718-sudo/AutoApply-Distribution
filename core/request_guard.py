"""Local dashboard boundary, including pages that embed the profile token."""

from ipaddress import ip_address
from urllib.parse import urlsplit

from flask import jsonify, request

from core.i18n import t


def _loopback(value):
    if value == "localhost":
        return True
    try:
        return ip_address(value).is_loopback
    except (ValueError, TypeError):
        return False


def _same_origin(value, target, *, referer=False):
    source = urlsplit(value)
    return (
        (source.scheme, source.hostname, source.port)
        == (target.scheme, target.hostname, target.port)
        and not source.username
        and not source.password
        and (referer or source.path in ("", "/"))
    )


def local_request():
    # Binding loopback alone does not prevent a hostile DNS name rebinding there.
    try:
        target = urlsplit(request.host_url)
        if not _loopback(target.hostname) or not _loopback(request.remote_addr):
            raise ValueError("Non-local request")
        origin = request.headers.get("Origin")
        if origin:
            if not _same_origin(origin, target):
                raise ValueError("Cross-origin request")
        elif request.method not in {"GET", "HEAD", "OPTIONS"}:
            referer = request.headers.get("Referer")
            if referer and not _same_origin(referer, target, referer=True):
                raise ValueError("Cross-origin mutation")
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            # Clicking a link from another site is normal dashboard entry. It
            # carries no Origin and cannot read the resulting document. Frames,
            # fetch/XHR and mutations must still fail before exposing the token.
            navigation = (
                request.method in {"GET", "HEAD"}
                and request.headers.get("Sec-Fetch-Mode") == "navigate"
                and request.headers.get("Sec-Fetch-Dest") == "document"
                and not origin
            )
            if not navigation:
                raise ValueError("Cross-site request")
    except ValueError:
        return jsonify(error="Use the local AutoApply dashboard origin"), 403


def json_object():
    """All current JSON mutation endpoints accept named object properties."""
    if request.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH"}:
        if request.is_json and not isinstance(request.get_json(silent=True), dict):
            return jsonify(error=t("errors.request_body_json")), 400
