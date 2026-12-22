#!/usr/bin/env python3
"""Hardened Platform Gateway & DataSpace MCP OpenAPI smoke server for CI DAST (OWASP ZAP).

Serves the declarative Platform Gateway HTTP & OpenAPI surface on loopback (127.0.0.1)
with strict security headers so OWASP ZAP Baseline can continuously verify HTTP posture
on every pull request without requiring an external Kubernetes cluster.
"""

from __future__ import annotations

import argparse
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

OPENAPI_SPEC: dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {
        "title": "Sovereign Platform Gateway & DataSpace MCP API",
        "version": "1.0.0",
        "description": (
            "Zero-kubectl control plane surface for Backstage IDP, platctl CLI, "
            "Sovereign Rust MCP, and Genie-style read-only DataSpace MCP endpoints."
        ),
    },
    "paths": {
        "/healthz": {
            "get": {
                "summary": "Liveness probe",
                "responses": {"200": {"description": "Service is live"}},
            }
        },
        "/readyz": {
            "get": {
                "summary": "Readiness probe",
                "responses": {"200": {"description": "Service is ready"}},
            }
        },
        "/api/v1/info": {
            "get": {
                "summary": "Platform metadata and supply-chain security posture",
                "responses": {"200": {"description": "Platform capabilities"}},
            }
        },
        "/mcp/v1/health": {
            "get": {
                "summary": "DataSpace MCP gateway health check",
                "responses": {"200": {"description": "MCP gateway healthy"}},
            }
        },
    },
}

ROUTES: dict[str, tuple[str, bytes]] = {
    "/": (
        "text/html; charset=utf-8",
        (
            "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Sovereign Platform Gateway</title></head>"
            "<body><h1>Sovereign Platform Gateway</h1>"
            "<ul>"
            "<li><a href='/healthz'>/healthz</a></li>"
            "<li><a href='/readyz'>/readyz</a></li>"
            "<li><a href='/openapi.json'>/openapi.json</a></li>"
            "<li><a href='/api/v1/info'>/api/v1/info</a></li>"
            "<li><a href='/mcp/v1/health'>/mcp/v1/health</a></li>"
            "</ul></body></html>"
        ).encode("utf-8"),
    ),
    "/healthz": (
        "application/json; charset=utf-8",
        json.dumps({"status": "ok", "component": "platform-gateway"}).encode("utf-8"),
    ),
    "/readyz": (
        "application/json; charset=utf-8",
        json.dumps({"status": "ready", "component": "platform-gateway"}).encode("utf-8"),
    ),
    "/openapi.json": (
        "application/json; charset=utf-8",
        json.dumps(OPENAPI_SPEC).encode("utf-8"),
    ),
    "/api/v1/info": (
        "application/json; charset=utf-8",
        json.dumps(
            {
                "platform": "sovereign-multi-tenant-platform",
                "layers": ["L0", "L1", "L2"],
                "zero_kubectl": True,
                "supply_chain": {
                    "sast": "semgrep",
                    "dast": "owasp-zap",
                    "sbom": "cyclonedx-dependency-track",
                    "image_signing": "sigstore-cosign-kyverno",
                },
            }
        ).encode("utf-8"),
    ),
    "/mcp/v1/health": (
        "application/json; charset=utf-8",
        json.dumps(
            {
                "status": "ok",
                "mode": "read-only",
                "tools": [
                    "list_tables",
                    "describe_schema",
                    "ask_data",
                    "run_validated_sql",
                ],
            }
        ).encode("utf-8"),
    ),
    "/robots.txt": (
        "text/plain; charset=utf-8",
        b"User-agent: *\nDisallow: /api/\n",
    ),
    "/sitemap.xml": (
        "application/xml; charset=utf-8",
        (
            "<?xml version='1.0' encoding='UTF-8'?>"
            "<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>"
            "<url><loc>http://127.0.0.1:8080/</loc></url>"
            "</urlset>"
        ).encode("utf-8"),
    ),
}

SECURITY_HEADERS: list[tuple[str, str]] = [
    (
        "Content-Security-Policy",
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    ),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "geolocation=(), microphone=(), camera=()"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Embedder-Policy", "require-corp"),
    ("Cache-Control", "no-store"),
]


class PlatformGatewayHandler(BaseHTTPRequestHandler):
    """Strict, read-only HTTP handler with hardened response headers."""

    server_version = ""
    sys_version = ""

    def send_response(self, code: int, message: str | None = None) -> None:
        self.log_request(code)
        self.send_response_only(code, message)
        self.send_header("Date", self.date_time_string())

    def _write_response(
        self, status: HTTPStatus, content_type: str, body: bytes, head_only: bool = False
    ) -> None:
        self.send_response(status.value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for header_name, header_value in SECURITY_HEADERS:
            self.send_header(header_name, header_value)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        route = ROUTES.get(path)
        if route is None:
            body = json.dumps({"error": "not_found"}).encode("utf-8")
            self._write_response(
                HTTPStatus.NOT_FOUND, "application/json; charset=utf-8", body
            )
            return
        content_type, body = route
        self._write_response(HTTPStatus.OK, content_type, body)

    def do_HEAD(self) -> None:
        path = self.path.split("?", 1)[0]
        route = ROUTES.get(path)
        if route is None:
            body = json.dumps({"error": "not_found"}).encode("utf-8")
            self._write_response(
                HTTPStatus.NOT_FOUND,
                "application/json; charset=utf-8",
                body,
                head_only=True,
            )
            return
        content_type, body = route
        self._write_response(HTTPStatus.OK, content_type, body, head_only=True)

    def log_message(self, format: str, *args: object) -> None:
        return


def create_server(host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), PlatformGatewayHandler)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the Sovereign Platform Gateway smoke target for OWASP ZAP DAST."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    server = create_server(args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
