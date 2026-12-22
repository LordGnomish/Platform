"""Production MCP Server backed 100% by PortalApiClient and CAPABILITY_REGISTRY.

Features:
  - 1:1 tool parity with Portal API & platform-cli
  - Explicit MCP annotations (readOnlyHint, destructiveHint, idempotentHint, openWorldHint)
  - PLATFORM_MCP_READ_ONLY safety switch
  - Constant-time Bearer token auth & DNS rebinding Host validation
  - Structured JSON audit logging for every mutating call & denial
  - /healthz endpoint reporting status, version, tool_count, read_only, and upstream connectivity
  - Streamable HTTP (/mcp) and stdio (--stdio) transports
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from portal_core import __version__
from portal_core.audit import AuditLogger
from portal_core.client import PortalApiClient
from portal_core.models import PortalError
from portal_core.registry import CAPABILITIES_BY_MCP_TOOL, CAPABILITY_REGISTRY, CapabilitySpec

MCP_PROTOCOL_VERSION = "2025-03-26"
MAX_BODY_BYTES = 1_048_576  # 1 MiB

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
)

DEFAULT_ALLOWED_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "[::1]"})


def _tool_descriptor(spec: CapabilitySpec) -> dict[str, Any]:
    schema = json.loads(json.dumps(spec.input_schema))
    if not spec.read_only:
        schema.setdefault("properties", {})["dry_run"] = {
            "type": "boolean",
            "description": "When true, validate and preview mutation without modifying state.",
        }
    return {
        "name": spec.mcp_tool,
        "description": f"[{spec.hive_module}] {spec.summary}. {spec.description}",
        "inputSchema": schema,
        "annotations": spec.mcp_annotations,
    }


class PlatformMcpEngine:
    """Protocol engine handling MCP JSON-RPC 2.0 requests via PortalApiClient."""

    def __init__(
        self,
        client: PortalApiClient,
        *,
        read_only: bool = False,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        self.client = client
        self.read_only = read_only
        self.audit = audit_logger or AuditLogger(surface="platform-mcp")
        self._tools = [_tool_descriptor(spec) for spec in CAPABILITY_REGISTRY]

    @property
    def tool_count(self) -> int:
        return len(self._tools)

    def healthz(self) -> dict[str, Any]:
        try:
            upstream = self.client.healthz()
            upstream_ok = upstream.get("status") == "ok"
        except PortalError as exc:
            upstream = {"status": "unreachable", "error": exc.code}
            upstream_ok = False
        return {
            "status": "ok" if upstream_ok else "degraded",
            "component": "platform-mcp",
            "version": __version__,
            "tool_count": self.tool_count,
            "read_only": self.read_only,
            "upstream": upstream,
        }

    def handle_jsonrpc(self, request: dict[str, Any], actor: str = "mcp-client") -> dict[str, Any] | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request."},
            }

        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "sovereign-platform-mcp",
                        "version": __version__,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self._tools},
            }

        if method == "tools/call":
            return self._handle_tool_call(req_id, params, actor)

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def _handle_tool_call(
        self, req_id: Any, params: dict[str, Any], actor: str
    ) -> dict[str, Any]:
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Tool arguments must be a JSON object."},
            }

        spec = CAPABILITIES_BY_MCP_TOOL.get(str(tool_name))
        if spec is None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": f"Unknown tool: {tool_name}"},
            }

        args_copy = dict(arguments)
        dry_run = bool(args_copy.pop("dry_run", False))

        if self.read_only and not spec.read_only:
            self.audit.record(
                operation=spec.operation_id,
                actor=actor,
                role="mcp",
                tenant=args_copy.get("tenant_id"),
                outcome="blocked_read_only",
                dry_run=dry_run,
                error_code="ERR_READ_ONLY_MODE",
                mutating=True,
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": True,
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "error": {
                                        "code": "ERR_READ_ONLY_MODE",
                                        "message": (
                                            f"Tool '{spec.mcp_tool}' is blocked because "
                                            "PLATFORM_MCP_READ_ONLY is enabled."
                                        ),
                                    }
                                }
                            ),
                        }
                    ],
                },
            }

        try:
            result = self.client.invoke(spec.operation_id, args_copy, dry_run=dry_run)
            event_obj = result.get("event") if isinstance(result, dict) else None
            if not spec.read_only:
                self.audit.record(
                    operation=spec.operation_id,
                    actor=actor,
                    role="mcp",
                    tenant=args_copy.get("tenant_id"),
                    outcome="success",
                    status_code=200,
                    dry_run=dry_run,
                    event_id=event_obj.get("id") if isinstance(event_obj, dict) else None,
                    kafka_topic=event_obj.get("kafkatopic") if isinstance(event_obj, dict) else None,
                    mutating=True,
                )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": False,
                    "content": [{"type": "text", "text": json.dumps(result, sort_keys=True)}],
                },
            }
        except PortalError as pe:
            if not spec.read_only:
                self.audit.record(
                    operation=spec.operation_id,
                    actor=actor,
                    role="mcp",
                    tenant=args_copy.get("tenant_id"),
                    outcome="error",
                    status_code=pe.status_code,
                    dry_run=dry_run,
                    error_code=pe.code,
                    mutating=True,
                )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps(pe.to_dict(), sort_keys=True)}],
                },
            }


class PlatformMcpHttpServer(ThreadingHTTPServer):
    """Hardened Streamable HTTP MCP Server with Bearer auth and DNS rebinding protection."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        engine: PlatformMcpEngine,
        auth_token: str,
        allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_HOSTS,
    ) -> None:
        self.engine = engine
        self.auth_token = auth_token
        self.allowed_hosts = allowed_hosts
        super().__init__(server_address, PlatformMcpHandler)

    def is_host_allowed(self, host_header: str | None) -> bool:
        if not host_header:
            return False
        host_only = host_header.strip()
        if host_only.startswith("["):
            end = host_only.find("]")
            if end != -1:
                host_only = host_only[: end + 1]
        elif ":" in host_only:
            host_only = host_only.split(":", 1)[0]
        return host_only.lower() in self.allowed_hosts

    def authenticate(self, auth_header: str | None) -> bool:
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        presented = auth_header[7:].strip()
        if not presented:
            return False
        return hmac.compare_digest(presented.encode("utf-8"), self.auth_token.encode("utf-8"))


class PlatformMcpHandler(BaseHTTPRequestHandler):
    server: PlatformMcpHttpServer

    def send_response(self, code: int, message: str | None = None) -> None:
        self.send_response_only(code, message)
        self.send_header("Date", self.date_time_string())

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in SECURITY_HEADERS:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if not self.server.is_host_allowed(self.headers.get("Host")):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden_host"})
            return
        if path == "/healthz":
            health = self.server.engine.healthz()
            status = HTTPStatus.OK if health["status"] == "ok" else HTTPStatus.SERVICE_UNAVAILABLE
            self._send_json(status, health)
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if not self.server.is_host_allowed(self.headers.get("Host")):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden_host"})
            return
        if path != "/mcp":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return
        if not self.server.authenticate(self.headers.get("Authorization")):
            self.server.engine.audit.record(
                operation="mcp_auth",
                actor="anonymous",
                role="none",
                outcome="denied",
                method="POST",
                path="/mcp",
                status_code=401,
                error_code="ERR_UNAUTHORIZED",
            )
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_content_length"})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "invalid_body_size"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_json"})
            return

        response = self.server.engine.handle_jsonrpc(payload)
        if response is None:
            self.send_response(HTTPStatus.ACCEPTED)
            self.send_header("Content-Length", "0")
            for k, v in SECURITY_HEADERS:
                self.send_header(k, v)
            self.end_headers()
            return
        self._send_json(HTTPStatus.OK, response)


def create_mcp_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8790,
    api_url: str,
    api_token: str,
    mcp_auth_token: str,
    read_only: bool = False,
    audit_logger: AuditLogger | None = None,
    allowed_hosts: frozenset[str] = DEFAULT_ALLOWED_HOSTS,
) -> PlatformMcpHttpServer:
    client = PortalApiClient(base_url=api_url, token=api_token)
    engine = PlatformMcpEngine(client, read_only=read_only, audit_logger=audit_logger)
    return PlatformMcpHttpServer(
        (host, port),
        engine=engine,
        auth_token=mcp_auth_token,
        allowed_hosts=allowed_hosts,
    )


def _run_stdio(engine: PlatformMcpEngine) -> None:
    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            req = json.loads(stripped)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            resp = engine.handle_jsonrpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="Sovereign Platform Developer Portal MCP Server")
    parser.add_argument("--host", default=os.environ.get("PLATFORM_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PLATFORM_MCP_PORT", "8790")))
    parser.add_argument("--stdio", action="store_true", help="Run over stdio instead of Streamable HTTP")
    args = parser.parse_args()

    api_url = os.environ.get("PLATFORM_API_URL", "http://127.0.0.1:8780")
    api_token = os.environ.get("PLATFORM_API_TOKEN", "")
    if not api_token:
        raise RuntimeError("PLATFORM_API_TOKEN environment variable is required.")

    read_only = os.environ.get("PLATFORM_MCP_READ_ONLY", "false").lower() in ("true", "1", "yes")
    client = PortalApiClient(base_url=api_url, token=api_token)
    engine = PlatformMcpEngine(client, read_only=read_only)

    if args.stdio:
        _run_stdio(engine)
        return

    mcp_auth_token = os.environ.get("PLATFORM_MCP_AUTH_TOKEN", "")
    if not mcp_auth_token:
        raise RuntimeError("PLATFORM_MCP_AUTH_TOKEN environment variable is required for HTTP transport.")

    extra_hosts = {
        h.strip().lower()
        for h in os.environ.get("PLATFORM_MCP_ALLOWED_HOSTS", "").split(",")
        if h.strip()
    }
    server = PlatformMcpHttpServer(
        (args.host, args.port),
        engine=engine,
        auth_token=mcp_auth_token,
        allowed_hosts=DEFAULT_ALLOWED_HOSTS | extra_hosts,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
