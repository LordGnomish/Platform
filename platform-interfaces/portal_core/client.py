"""Shared typed HTTP client for the Sovereign Platform Developer Portal API.

Used 100% by both platform-cli and platform-mcp so every surface shares a single API contract.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .models import PortalError
from .registry import CAPABILITIES_BY_ID


class PortalApiClient:
    """Typed HTTP client for PortalApiServer / Platform API Gateway."""

    def __init__(
        self,
        base_url: str,
        token: str,
        timeout_seconds: float = 15.0,
    ) -> None:
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Invalid API base_url '{base_url}': must be http(s)://host[:port].")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_seconds = timeout_seconds

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        dry_run: bool = False,
        authenticated: bool = True,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if query:
            encoded = urllib.parse.urlencode(
                {k: v for k, v in query.items() if v is not None}
            )
            if encoded:
                url = f"{url}?{encoded}"

        headers: dict[str, str] = {"Accept": "application/json"}
        if authenticated:
            headers["Authorization"] = f"Bearer {self.token}"
        if dry_run:
            headers["X-Platform-Dry-Run"] = "true"

        data_bytes: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data_bytes = json.dumps(body).encode("utf-8")

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:  # nosec B310 - scheme validated above
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw_err = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw_err)
                err_obj = parsed.get("error", {})
                raise PortalError(
                    err_obj.get("code", "ERR_HTTP"),
                    err_obj.get("message", raw_err or str(exc)),
                    status_code=exc.code,
                    details=err_obj.get("details"),
                ) from exc
            except json.JSONDecodeError as je:
                raise PortalError("ERR_HTTP", raw_err or str(exc), status_code=exc.code) from je
        except urllib.error.URLError as exc:
            raise PortalError(
                "ERR_UPSTREAM_UNREACHABLE",
                f"Failed to reach Portal API at {self.base_url}: {exc.reason}",
                status_code=503,
            ) from exc

    def healthz(self) -> dict[str, Any]:
        return self._request("GET", "/healthz", authenticated=False)

    def openapi(self) -> dict[str, Any]:
        return self._request("GET", "/openapi.json", authenticated=False)

    def list_events(self, tenant_id: str | None = None) -> dict[str, Any]:
        query = {"tenant_id": tenant_id} if tenant_id else None
        return self._request("GET", "/api/v1/portal/events", query=query)

    def invoke(
        self,
        operation_id: str,
        params: dict[str, Any] | None = None,
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Invoke any capability declared in CAPABILITY_REGISTRY via HTTP."""
        spec = CAPABILITIES_BY_ID.get(operation_id)
        if spec is None:
            raise PortalError("ERR_NOT_FOUND", f"Unknown operation '{operation_id}'.", status_code=404)

        args = dict(params or {})
        path = spec.path
        for pname in spec.path_params:
            if pname not in args or args[pname] is None:
                raise PortalError(
                    "ERR_SCHEMA_VALIDATION",
                    f"Missing required path parameter '{pname}' for operation '{operation_id}'.",
                    status_code=422,
                )
            path = path.replace(
                f"{{{pname}}}", urllib.parse.quote(str(args.pop(pname)), safe="")
            )

        if spec.method in ("GET", "DELETE"):
            return self._request(spec.method, path, query=args, dry_run=dry_run)
        return self._request(spec.method, path, body=args, dry_run=dry_run)
