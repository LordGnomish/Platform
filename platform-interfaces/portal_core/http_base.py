"""Shared hardened HTTP server, JSON framing, and constant-time Bearer auth base.

Used by both portal_core.server (Developer Portal Core API) and
platform_mcp.server (Streamable HTTP MCP server) to guarantee identical
security headers, Server-banner suppression, body-size guards, and
hmac.compare_digest Bearer token verification.
"""

from __future__ import annotations

import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, TypeVar

T = TypeVar("T")

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
)

MAX_BODY_BYTES = 1_048_576  # 1 MiB


class HttpBodyError(Exception):
    """Raised when an HTTP request body fails Content-Length, size, or JSON parsing."""

    def __init__(self, status_code: int, error_key: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_key = error_key
        self.message = message


def extract_bearer_token(auth_header: str | None) -> str | None:
    """Extract a non-empty Bearer token from an Authorization header."""
    if not auth_header or not auth_header.startswith("Bearer "):
        return None
    presented = auth_header[7:].strip()
    return presented or None


def verify_bearer_token(auth_header: str | None, expected_token: str) -> bool:
    """Verify a Bearer token against a single expected secret in constant time."""
    presented = extract_bearer_token(auth_header)
    if presented is None:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected_token.encode("utf-8"))


def authenticate_bearer_map(auth_header: str | None, tokens: dict[str, T]) -> T | None:
    """Authenticate a Bearer token against a token->principal mapping in constant time."""
    presented = extract_bearer_token(auth_header)
    if presented is None:
        return None
    presented_bytes = presented.encode("utf-8")
    matched: T | None = None
    for expected_token, principal in tokens.items():
        if hmac.compare_digest(presented_bytes, expected_token.encode("utf-8")):
            matched = principal
    return matched


def is_host_header_allowed(host_header: str | None, allowed_hosts: frozenset[str]) -> bool:
    """Validate the HTTP Host header against an allowlist (DNS rebinding protection)."""
    if not host_header:
        return False
    host_only = host_header.strip()
    if host_only.startswith("["):
        end = host_only.find("]")
        if end != -1:
            host_only = host_only[: end + 1]
    elif ":" in host_only:
        host_only = host_only.split(":", 1)[0]
    return host_only.lower() in allowed_hosts


class HardenedThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer base with SO_REUSEADDR enabled."""

    allow_reuse_address = True


class HardenedJsonRequestHandler(BaseHTTPRequestHandler):
    """BaseHTTPRequestHandler with stripped Server banner, security headers, and JSON helpers."""

    def send_response(self, code: int, message: str | None = None) -> None:
        self.send_response_only(code, message)
        self.send_header("Date", self.date_time_string())

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_security_headers(self) -> None:
        for k, v in SECURITY_HEADERS:
            self.send_header(k, v)

    def _send_json_bytes(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        self._send_json_bytes(status, json.dumps(payload).encode("utf-8"))

    def _send_empty(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self._send_security_headers()
        self.end_headers()

    def _read_json_payload(
        self,
        *,
        max_bytes: int = MAX_BODY_BYTES,
        allow_empty: bool = True,
        require_object: bool = False,
    ) -> Any:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise HttpBodyError(400, "invalid_content_length", "Invalid Content-Length header.") from exc

        if length < 0 or length > max_bytes or (not allow_empty and length == 0):
            raise HttpBodyError(413, "invalid_body_size", "Request body exceeds maximum size.")

        if length == 0:
            return {}

        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HttpBodyError(400, "invalid_json", "Request body must be valid JSON.") from exc

        if require_object and not isinstance(parsed, dict):
            raise HttpBodyError(422, "invalid_json_object", "JSON request body must be an object.")
        return parsed


__all__ = [
    "MAX_BODY_BYTES",
    "SECURITY_HEADERS",
    "HardenedJsonRequestHandler",
    "HardenedThreadingHTTPServer",
    "HttpBodyError",
    "authenticate_bearer_map",
    "extract_bearer_token",
    "is_host_header_allowed",
    "verify_bearer_token",
]
