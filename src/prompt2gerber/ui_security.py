"""Shared security helpers for local interactive HTTP UIs (`pcb ui`, `bringup ui`, `enclosure ui`)."""

from __future__ import annotations

import json
import secrets
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB
TOKEN_HEADER = "X-P2G-Token"


class LocalUiServer(ThreadingHTTPServer):
    """`ThreadingHTTPServer` carrying a per-session CSRF token."""

    session_token: str = ""


def new_session_token() -> str:
    """Generate a URL-safe random per-session token."""
    return secrets.token_urlsafe(24)


def safe_json_for_script(obj: Any) -> str:
    """Serialize `obj` to JSON safe for embedding inside a `<script>` tag."""
    return (
        json.dumps(obj)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _allowed_hosts(bound_host: str, bound_port: int) -> set[str]:
    """Return allowed `Host` header values for a local server binding."""
    hosts = {f"{bound_host}:{bound_port}"}
    if bound_host in ("127.0.0.1", "localhost"):
        hosts.add(f"127.0.0.1:{bound_port}")
        hosts.add(f"localhost:{bound_port}")
    elif bound_host in ("::1", "[::1]"):
        hosts.add(f"[::1]:{bound_port}")
        hosts.add(f"localhost:{bound_port}")
    return hosts


def validate_local_post(
    handler: BaseHTTPRequestHandler,
    *,
    bound_host: str,
    bound_port: int,
    session_token: str,
    require_json: bool = False,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> tuple[bool, HTTPStatus, str, bytes]:
    """Validate `Host`, `Origin`, session token, `Content-Type`, and `Content-Length` on POST."""
    host_hdr = (handler.headers.get("Host") or "").strip().lower()
    if bound_host not in ("0.0.0.0", "::", ""):
        if host_hdr not in _allowed_hosts(bound_host.lower(), bound_port):
            return False, HTTPStatus.FORBIDDEN, "Invalid Host header", b""
    elif not host_hdr:
        return False, HTTPStatus.FORBIDDEN, "Missing Host header", b""

    origin_hdr = (handler.headers.get("Origin") or "").strip()
    if origin_hdr:
        parsed_origin = urlparse(origin_hdr)
        if parsed_origin.scheme not in ("http", "https") or parsed_origin.netloc.lower() != host_hdr:
            return False, HTTPStatus.FORBIDDEN, "Cross-origin request rejected", b""

    parsed_url = urlparse(handler.path)
    qs = parse_qs(parsed_url.query)
    provided_token = (
        handler.headers.get(TOKEN_HEADER)
        or (qs.get("token", [""])[0] if "token" in qs else "")
    ).strip()
    if not provided_token or not secrets.compare_digest(provided_token, session_token):
        return False, HTTPStatus.FORBIDDEN, "Missing or invalid session token", b""

    if require_json:
        ctype = (handler.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return False, HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json", b""

    raw_len = handler.headers.get("Content-Length")
    if raw_len is None or raw_len == "":
        length = 0
    else:
        try:
            length = int(raw_len)
        except ValueError:
            return False, HTTPStatus.BAD_REQUEST, "Invalid Content-Length", b""
    if length < 0:
        return False, HTTPStatus.BAD_REQUEST, "Negative Content-Length", b""
    if length > max_body_bytes:
        return False, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body too large", b""

    body = handler.rfile.read(length) if length > 0 else b""
    return True, HTTPStatus.OK, "", body
