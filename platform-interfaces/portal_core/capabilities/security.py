"""Security Posture and Vulnerability Findings capability specs."""

from __future__ import annotations

from .common import (
    ALL_ROLES,
    RESOURCE_ID_SCHEMA,
    ROLES_DEVELOPER_AND_UP,
    TENANT_ID_SCHEMA,
    CapabilitySpec,
    _obj,
)

SECURITY_CAPABILITIES: tuple[CapabilitySpec, ...] = (
    # ------------------------------------------------------------------
    # 9. Security: Posture & Vulnerability Findings (HIVE: Security)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="security_posture_get",
        hive_module="Security",
        hive_ui_routes=("/security/controls", "/release-readiness/{assetId}"),
        domain="security",
        method="GET",
        path="/api/v1/portal/security/posture/{tenant_id}",
        cli_group="security",
        cli_command="posture",
        mcp_tool="portal_security_posture_get",
        summary="Get tenant security & supply-chain posture",
        description="Returns SAST/DAST/SBOM/Cosign verification posture, control pass rate, and open finding counts.",
        read_only=True,
        allowed_roles=ALL_ROLES,
        tenant_scoped=True,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}, required=["tenant_id"]),
    ),
    CapabilitySpec(
        operation_id="security_findings_list",
        hive_module="Security",
        hive_ui_routes=("/security/findings", "/supply-chain/components"),
        domain="security",
        method="GET",
        path="/api/v1/portal/security/findings",
        cli_group="security",
        cli_command="findings",
        mcp_tool="portal_security_findings_list",
        summary="List security vulnerability findings",
        description="Lists vulnerability and compliance findings across authorized tenants.",
        read_only=True,
        allowed_roles=ALL_ROLES,
        tenant_scoped=False,
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
            }
        ),
    ),
    CapabilitySpec(
        operation_id="security_finding_triage",
        hive_module="Security",
        hive_ui_routes=("/security/findings/{id}",),
        domain="security",
        method="POST",
        path="/api/v1/portal/security/findings/{finding_id}/triage",
        cli_group="security",
        cli_command="triage",
        mcp_tool="portal_security_finding_triage",
        summary="Triage or assign a security finding",
        description="Updates triage state and assignee on a vulnerability finding and emits a CloudEvent.",
        read_only=False,
        allowed_roles=ROLES_DEVELOPER_AND_UP,
        destructive=False,
        idempotent=True,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.security_finding.triaged.v1",
        kafka_topic_pattern="{tenant_id}.portal.security.events.v1",
        input_schema=_obj(
            {
                "finding_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "status": {"type": "string", "enum": ["triaged", "in-progress", "verified", "exception-requested"]},
                "assignee": {"type": "string", "minLength": 2, "maxLength": 120},
                "note": {"type": "string", "maxLength": 500},
            },
            required=["finding_id", "tenant_id", "status"],
        ),
    ),
)
