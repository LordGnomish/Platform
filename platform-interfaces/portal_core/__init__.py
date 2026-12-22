"""Sovereign Platform Developer Portal core API contract, store, server, and client.

Single source of truth shared by Reference UI (HIVE), platform-cli, and platform-mcp.
"""

from .models import CloudEvent, PortalError, Principal
from .registry import CAPABILITY_REGISTRY, CapabilitySpec, build_openapi_spec

__version__ = "1.0.0"

__all__ = [
    "CAPABILITY_REGISTRY",
    "CapabilitySpec",
    "CloudEvent",
    "PortalError",
    "Principal",
    "__version__",
    "build_openapi_spec",
]
