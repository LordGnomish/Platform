"""Domain models, error codes, CloudEvents 1.0 envelopes, and Strimzi Kafka topic routing."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

TENANT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}[a-z0-9]$")
RESOURCE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}$")

CLOUDEVENTS_SPEC_VERSION = "1.0"
DEFAULT_EVENT_SOURCE = "urn:sovereign-platform:portal:api-gateway"


@dataclass(frozen=True)
class Principal:
    """Authenticated caller identity derived from OIDC/Bearer token."""

    actor: str
    role: str  # "platform-admin" | "tenant-admin" | "tenant-developer" | "auditor"
    allowed_tenants: frozenset[str] = field(default_factory=frozenset)

    @property
    def is_platform_admin(self) -> bool:
        return self.role == "platform-admin"

    def can_access_tenant(self, tenant_id: str) -> bool:
        if self.is_platform_admin:
            return True
        return tenant_id in self.allowed_tenants


class PortalError(Exception):
    """Structured error raised by Portal API operations."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": {
                "code": self.code,
                "message": self.message,
            }
        }
        if self.details:
            payload["error"]["details"] = self.details
        return payload


@dataclass(frozen=True)
class CloudEvent:
    """CloudEvents 1.0 envelope aligned with Event Gateway and Strimzi Kafka."""

    event_type: str
    subject: str
    kafka_topic: str
    actor: str
    data: dict[str, Any]
    tenant_id: str | None = None
    source: str = DEFAULT_EVENT_SOURCE
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    correlation_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    time: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    def to_dict(self) -> dict[str, Any]:
        envelope: dict[str, Any] = {
            "specversion": CLOUDEVENTS_SPEC_VERSION,
            "id": self.event_id,
            "source": self.source,
            "type": self.event_type,
            "subject": self.subject,
            "time": self.time,
            "datacontenttype": "application/json",
            "actor": self.actor,
            "correlationid": self.correlation_id,
            "kafkatopic": self.kafka_topic,
            "data": self.data,
        }
        if self.tenant_id is not None:
            envelope["tenantid"] = self.tenant_id
        return envelope


def resolve_kafka_topic(pattern: str, tenant_id: str | None) -> str:
    """Resolve a Strimzi Kafka topic name respecting tenant prefix isolation.

    Tenant-scoped topics always start with '<tenant_id>.' so Strimzi KafkaUser ACLs
    enforce strict L1 tenant isolation. Platform-scoped topics start with 'platform.'.
    """
    if "{tenant_id}" in pattern:
        if not tenant_id or not TENANT_ID_RE.match(tenant_id):
            raise PortalError(
                "ERR_SCHEMA_VALIDATION",
                f"Invalid or missing tenant_id for topic pattern '{pattern}'.",
                status_code=422,
            )
        return pattern.replace("{tenant_id}", tenant_id)
    return pattern


def validate_tenant_id(tenant_id: str) -> str:
    if not isinstance(tenant_id, str) or not TENANT_ID_RE.match(tenant_id):
        raise PortalError(
            "ERR_SCHEMA_VALIDATION",
            f"Invalid tenant_id '{tenant_id}': must match ^[a-z][a-z0-9-]{{1,30}}[a-z0-9]$.",
            status_code=422,
        )
    return tenant_id


def validate_resource_id(resource_id: str, field_name: str = "id") -> str:
    if not isinstance(resource_id, str) or not RESOURCE_ID_RE.match(resource_id):
        raise PortalError(
            "ERR_SCHEMA_VALIDATION",
            f"Invalid {field_name} '{resource_id}': must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{{0,62}}$.",
            status_code=422,
        )
    return resource_id
