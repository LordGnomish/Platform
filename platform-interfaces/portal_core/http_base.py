"""Shared hardened HTTP server, JSON framing, rate limiting, and constant-time Bearer auth base.

Used by both portal_core.server (Developer Portal Core API) and
platform_mcp.server (Streamable HTTP MCP server) to guarantee identical
security headers, Server-banner suppression, body-size guards, bounded worker
pooling, socket timeouts, per-IP rate limiting, and hmac.compare_digest Bearer
token verification.
"""

from __future__ import annotations

import hmac
import json
import math
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, TypeVar

T = TypeVar("T")

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
)

DEFAULT_ALLOWED_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "[::1]"})

MAX_BODY_BYTES = 1_048_576  # 1 MiB
DEFAULT_MAX_WORKERS = 32
DEFAULT_REQUEST_TIMEOUT_SECONDS = 15.0
DEFAULT_RATE_LIMIT_REQUESTS = 600
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60.0
DEFAULT_RATE_LIMIT_MAX_CLIENTS = 4096


class HttpBodyError(Exception):
    """Raised when an HTTP request body fails Content-Length, size, or JSON parsing."""

    def __init__(self, status_code: int, error_key: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_key = error_key
        self.message = message


class SlidingWindowRateLimiter:
    """Thread-safe, bounded-memory per-IP sliding-window rate limiter."""

    def __init__(
        self,
        *,
        max_requests: int = DEFAULT_RATE_LIMIT_REQUESTS,
        window_seconds: float = DEFAULT_RATE_LIMIT_WINDOW_SECONDS,
        max_clients: int = DEFAULT_RATE_LIMIT_MAX_CLIENTS,
    ) -> None:
        if max_requests <= 0:
            raise ValueError("max_requests must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if max_clients <= 0:
            raise ValueError("max_clients must be positive")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_clients = max_clients
        self._lock = threading.Lock()
        self._clients: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, client_ip: str, *, now: float | None = None) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds) for the given client IP."""
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds

        with self._lock:
            timestamps = self._clients.get(client_ip)
            if timestamps is None:
                if len(self._clients) >= self.max_clients:
                    self._evict_stale_locked(cutoff)
                if len(self._clients) >= self.max_clients:
                    self._clients.popitem(last=False)
                timestamps = deque()
                self._clients[client_ip] = timestamps
            else:
                self._clients.move_to_end(client_ip)

            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()

            if len(timestamps) >= self.max_requests:
                retry_after = max(1, math.ceil(timestamps[0] + self.window_seconds - current))
                return False, retry_after

            timestamps.append(current)
            return True, 0

    def _evict_stale_locked(self, cutoff: float) -> None:
        stale = [ip for ip, dq in self._clients.items() if not dq or dq[-1] <= cutoff]
        for ip in stale:
            del self._clients[ip]


def extract_bearer_token(auth_header: str | None) -> str | None:
    """Extract a non-empty Bearer token from an Authorization header."""
    if not auth_header or not auth_header.startswith("Bearer "):
        return None
    presented = auth_header[7:].strip()
    return presented or None


def verify_bearer_token(auth_header: str | None, expected_token: str) -> bool:
    """Verify a Bearer token against a single expected secret in constant time.

    Explicitly rejects empty or whitespace-only expected tokens (fail-closed).
    """
    if not expected_token or not expected_token.strip():
        return False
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
        if not expected_token or not expected_token.strip():
            continue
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


class HardenedThreadingHTTPServer(HTTPServer):
    """Bounded worker-pool HTTP server with per-socket timeouts and per-IP rate limiting.

    Replaces unbounded ThreadingHTTPServer thread creation with a fixed-size
    ThreadPoolExecutor and bounded in-flight semaphore to prevent thread and
    file-descriptor exhaustion, and applies per-connection socket timeouts to
    mitigate slowloris attacks.
    """

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        *,
        max_workers: int = DEFAULT_MAX_WORKERS,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> None:
        if max_workers <= 0:
            raise ValueError("max_workers must be positive")
        if request_timeout <= 0:
            raise ValueError("request_timeout must be positive")
        self.max_workers = max_workers
        self.request_timeout = request_timeout
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="platform-http",
        )
        self._inflight = threading.Semaphore(max_workers * 2)
        super().__init__(server_address, RequestHandlerClass)

    def process_request(self, request: Any, client_address: Any) -> None:
        try:
            request.settimeout(self.request_timeout)
        except OSError:
            pass

        if not self._inflight.acquire(blocking=False):
            try:
                body = b'{"error":{"code":"ERR_OVERLOADED","message":"Server busy."}}'
                resp = (
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: application/json; charset=utf-8\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode("ascii")
                    + b"Connection: close\r\n\r\n"
                    + body
                )
                request.sendall(resp)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return

        try:
            self._executor.submit(self._process_request_worker, request, client_address)
        except RuntimeError:
            self._inflight.release()
            self.shutdown_request(request)

    def _process_request_worker(self, request: Any, client_address: Any) -> None:
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)
            self._inflight.release()

    def server_close(self) -> None:
        try:
            self._executor.shutdown(wait=True, cancel_futures=False)
        finally:
            super().server_close()


class HardenedJsonRequestHandler(BaseHTTPRequestHandler):
    """BaseHTTPRequestHandler with stripped Server banner, security headers, rate limiting, and JSON helpers."""

    server: HardenedThreadingHTTPServer

    def send_response(self, code: int, message: str | None = None) -> None:
        self.send_response_only(code, message)
        self.send_header("Date", self.date_time_string())

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_security_headers(self) -> None:
        for k, v in SECURITY_HEADERS:
            self.send_header(k, v)

    def _send_json_bytes(
        self,
        status: int,
        body: bytes,
        extra_headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra_headers:
            self.send_header(k, v)
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        payload: Any,
        extra_headers: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self._send_json_bytes(status, json.dumps(payload).encode("utf-8"), extra_headers=extra_headers)

    def _send_empty(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self._send_security_headers()
        self.end_headers()

    def _enforce_rate_limit(self) -> bool:
        """Enforce per-IP rate limiting; sends 429 Too Many Requests and returns False when exceeded."""
        client_ip = self.client_address[0] if self.client_address else "unknown"
        allowed, retry_after = self.server.rate_limiter.allow(client_ip)
        if not allowed:
            self._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {
                    "error": {
                        "code": "ERR_RATE_LIMITED",
                        "message": "Too many requests; please retry later.",
                    }
                },
                extra_headers=(("Retry-After", str(retry_after)),),
            )
            return False
        return True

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
    "DEFAULT_ALLOWED_HOSTS",
    "DEFAULT_MAX_WORKERS",
    "DEFAULT_RATE_LIMIT_MAX_CLIENTS",
    "DEFAULT_RATE_LIMIT_REQUESTS",
    "DEFAULT_RATE_LIMIT_WINDOW_SECONDS",
    "DEFAULT_REQUEST_TIMEOUT_SECONDS",
    "MAX_BODY_BYTES",
    "SECURITY_HEADERS",
    "HardenedJsonRequestHandler",
    "HardenedThreadingHTTPServer",
    "HttpBodyError",
    "SlidingWindowRateLimiter",
    "authenticate_bearer_map",
    "extract_bearer_token",
    "is_host_header_allowed",
    "verify_bearer_token",
]
