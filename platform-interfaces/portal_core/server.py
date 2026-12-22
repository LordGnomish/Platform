"""Hardened HTTP server for the Sovereign Platform Developer Portal API."""

from __future__ import annotations

import argparse
import json
import os
import re
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .audit import AuditLogger
from .http_base import (
    DEFAULT_ALLOWED_HOSTS,
    DEFAULT_MAX_WORKERS,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    MAX_BODY_BYTES,
    HardenedJsonRequestHandler,
    HardenedThreadingHTTPServer,
    HttpBodyError,
    SlidingWindowRateLimiter,
    authenticate_bearer_map,
    is_host_header_allowed,
)
from .models import PortalError, Principal
from .registry import CAPABILITY_REGISTRY, CapabilitySpec, build_openapi_spec
from .store import PortalStore


def _compile_route(spec: CapabilitySpec) -> re.Pattern[str]:
    escaped = re.escape(spec.path)
    pattern = re.sub(r"\\\{([a-zA-Z0-9_]+)\\\}", r"(?P<\1>[a-zA-Z0-9._-]+)", escaped)
    return re.compile(f"^{pattern}$")


COMPILED_ROUTES: tuple[tuple[str, re.Pattern[str], CapabilitySpec], ...] = tuple(
    (spec.method, _compile_route(spec), spec) for spec in CAPABILITY_REGISTRY
)


def _coerce_query_value(value: str, prop_schema: dict[str, Any]) -> Any:
    ptype = prop_schema.get("type")
    if ptype == "integer":
        try:
            return int(value)
        except ValueError:
            return value
    if ptype == "number":
        try:
            return float(value)
        except ValueError:
            return value
    if ptype == "boolean":
        return value.lower() in ("true", "1", "yes")
    return value


class PortalApiServer(HardenedThreadingHTTPServer):
    """Hardened HTTP server carrying store, auth token map, Host allowlist, and audit logger."""

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        tokens: dict[str, Principal],
        store: PortalStore | None = None,
        audit_logger: AuditLogger | None = None,
        allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_HOSTS,
        max_workers: int = DEFAULT_MAX_WORKERS,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> None:
        self.tokens = tokens
        self.store = store or PortalStore()
        self.audit = audit_logger or AuditLogger(surface="portal-api")
        self.allowed_hosts = allowed_hosts
        self.openapi_bytes = json.dumps(build_openapi_spec(__version__)).encode("utf-8")
        super().__init__(
            server_address,
            PortalApiHandler,
            max_workers=max_workers,
            request_timeout=request_timeout,
            rate_limiter=rate_limiter,
        )

    def is_host_allowed(self, host_header: str | None) -> bool:
        return is_host_header_allowed(host_header, self.allowed_hosts)

    def authenticate(self, auth_header: str | None) -> Principal | None:
        return authenticate_bearer_map(auth_header, self.tokens)


class PortalApiHandler(HardenedJsonRequestHandler):
    server: PortalApiServer

    def _read_json_body(self) -> dict[str, Any]:
        try:
            return self._read_json_payload(
                max_bytes=MAX_BODY_BYTES,
                allow_empty=True,
                require_object=True,
            )
        except HttpBodyError as exc:
            raise PortalError("ERR_SCHEMA_VALIDATION", exc.message, exc.status_code) from exc

    def _handle(self, method: str) -> None:
        parsed_url = urlparse(self.path)
        path = parsed_url.path

        if not self.server.is_host_allowed(self.headers.get("Host")):
            self.server.audit.record(
                operation="host_validation",
                actor="anonymous",
                role="none",
                outcome="denied",
                method=method,
                path=path,
                status_code=403,
                error_code="ERR_FORBIDDEN_HOST",
            )
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": {"code": "ERR_FORBIDDEN_HOST", "message": "Forbidden Host header."}},
            )
            return

        if not self._enforce_rate_limit():
            return

        if method == "GET" and path == "/healthz":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "component": "portal-api",
                    "version": __version__,
                    "capability_count": len(CAPABILITY_REGISTRY),
                    "upstream": {
                        "event_gateway": "connected" if self.server.store.publisher.is_connected() else "degraded",
                    },
                },
            )
            return

        if method == "GET" and path == "/readyz":
            self._send_json(HTTPStatus.OK, {"status": "ready", "component": "portal-api"})
            return

        if method == "GET" and path == "/openapi.json":
            self._send_json_bytes(HTTPStatus.OK, self.server.openapi_bytes)
            return

        principal = self.server.authenticate(self.headers.get("Authorization"))
        if principal is None:
            self.server.audit.record(
                operation="auth",
                actor="anonymous",
                role="none",
                outcome="denied",
                method=method,
                path=path,
                status_code=401,
                error_code="ERR_UNAUTHORIZED",
            )
            self._send_json(
                HTTPStatus.UNAUTHORIZED,
                {"error": {"code": "ERR_UNAUTHORIZED", "message": "Missing or invalid Bearer token."}},
            )
            return

        if method == "GET" and path == "/api/v1/portal/events":
            qs = parse_qs(parsed_url.query)
            tid = qs.get("tenant_id", [None])[0]
            if tid and not principal.can_access_tenant(tid):
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"error": {"code": "ERR_FORBIDDEN_TENANT", "message": "Forbidden tenant scope."}},
                )
                return
            events = self.server.store.publisher.list_events(tenant_id=tid)
            if not principal.is_platform_admin:
                events = [
                    e
                    for e in events
                    if e.get("tenantid") is None or e.get("tenantid") in principal.allowed_tenants
                ]
            self._send_json(HTTPStatus.OK, {"events": events, "count": len(events)})
            return

        matched_spec: CapabilitySpec | None = None
        path_params: dict[str, str] = {}
        for route_method, pattern, spec in COMPILED_ROUTES:
            if route_method == method:
                m = pattern.match(path)
                if m:
                    matched_spec = spec
                    path_params = m.groupdict()
                    break

        if matched_spec is None:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": {"code": "ERR_NOT_FOUND", "message": f"No route for {method} {path}."}},
            )
            return

        dry_run = self.headers.get("X-Platform-Dry-Run", "").lower() in ("true", "1", "yes")

        try:
            params: dict[str, Any] = {}
            props = matched_spec.input_schema.get("properties", {})
            qs = parse_qs(parsed_url.query)
            for k, vals in qs.items():
                if vals:
                    params[k] = _coerce_query_value(vals[0], props.get(k, {}))
            if method in ("POST", "PUT", "PATCH"):
                params.update(self._read_json_body())
            params.update(path_params)

            result, event = self.server.store.execute(
                matched_spec.operation_id, params, principal, dry_run=dry_run
            )
            self.server.audit.record(
                operation=matched_spec.operation_id,
                actor=principal.actor,
                role=principal.role,
                tenant=params.get("tenant_id"),
                outcome="success",
                method=method,
                path=path,
                status_code=200,
                dry_run=dry_run,
                event_id=event.event_id if event else None,
                kafka_topic=event.kafka_topic if event else None,
                mutating=not matched_spec.read_only,
            )
            self._send_json(HTTPStatus.OK, result)
        except PortalError as err:
            self.server.audit.record(
                operation=matched_spec.operation_id,
                actor=principal.actor,
                role=principal.role,
                tenant=path_params.get("tenant_id"),
                outcome="error",
                method=method,
                path=path,
                status_code=err.status_code,
                dry_run=dry_run,
                error_code=err.code,
                mutating=not matched_spec.read_only,
            )
            self._send_json(err.status_code, err.to_dict())

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_DELETE(self) -> None:
        self._handle("DELETE")


def create_portal_server(
    host: str = "127.0.0.1",
    port: int = 8780,
    tokens: dict[str, Principal] | None = None,
    store: PortalStore | None = None,
    audit_logger: AuditLogger | None = None,
    allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_HOSTS,
    max_workers: int = DEFAULT_MAX_WORKERS,
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    rate_limiter: SlidingWindowRateLimiter | None = None,
) -> PortalApiServer:
    resolved_tokens = tokens
    if resolved_tokens is None:
        env_token = os.environ.get("PLATFORM_API_TOKEN", "")
        if not env_token:
            raise RuntimeError("PLATFORM_API_TOKEN must be set when starting PortalApiServer without explicit tokens.")
        resolved_tokens = {
            env_token: Principal(
                actor="platform-admin",
                role="platform-admin",
                allowed_tenants=frozenset(),
            )
        }
    return PortalApiServer(
        (host, port),
        tokens=resolved_tokens,
        store=store,
        audit_logger=audit_logger,
        allowed_hosts=allowed_hosts,
        max_workers=max_workers,
        request_timeout=request_timeout,
        rate_limiter=rate_limiter,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Sovereign Platform Developer Portal API server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8780)
    args = parser.parse_args()
    allowed_hosts_env = os.environ.get("PLATFORM_API_ALLOWED_HOSTS", "")
    allowed_hosts = (
        frozenset(h.strip().lower() for h in allowed_hosts_env.split(",") if h.strip())
        if allowed_hosts_env.strip()
        else DEFAULT_ALLOWED_HOSTS
    )
    server = create_portal_server(host=args.host, port=args.port, allowed_hosts=allowed_hosts)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
