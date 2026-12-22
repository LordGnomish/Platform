"""Core tenant namespace, ResourceQuota, and LimitRange manifest renderer."""

from __future__ import annotations

from .common import RenderContext, dump_docs


def render_core_manifests(ctx: RenderContext) -> dict[str, str]:
    """Render 00-namespace.yaml and 01-resource-quota.yaml."""
    namespace = ctx.namespace
    common_labels = ctx.common_labels
    quotas = ctx.quotas
    limits = ctx.limits

    # 00-namespace.yaml
    ns_doc = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": namespace,
            "labels": {
                **common_labels,
                "pod-security.kubernetes.io/enforce": "restricted",
                "pod-security.kubernetes.io/audit": "restricted",
                "pod-security.kubernetes.io/warn": "restricted",
            },
        },
    }

    # 01-resource-quota.yaml
    quota_doc = {
        "apiVersion": "v1",
        "kind": "ResourceQuota",
        "metadata": {
            "name": f"{namespace}-quota",
            "namespace": namespace,
            "labels": common_labels,
        },
        "spec": {
            "hard": {
                "requests.cpu": quotas["cpuRequests"],
                "limits.cpu": quotas["cpuLimits"],
                "requests.memory": quotas["memoryRequests"],
                "limits.memory": quotas["memoryLimits"],
                "pods": str(quotas["pods"]),
                "persistentvolumeclaims": str(quotas["persistentVolumeClaims"]),
            }
        },
    }

    limit_range_doc = {
        "apiVersion": "v1",
        "kind": "LimitRange",
        "metadata": {
            "name": f"{namespace}-limits",
            "namespace": namespace,
            "labels": common_labels,
        },
        "spec": {
            "limits": [
                {
                    "type": "Container",
                    "default": {"cpu": limits["default_cpu"], "memory": limits["default_memory"]},
                    "defaultRequest": {"cpu": limits["default_req_cpu"], "memory": limits["default_req_memory"]},
                    "max": {"cpu": limits["max_cpu"], "memory": limits["max_memory"]},
                }
            ]
        },
    }

    return {
        "00-namespace.yaml": dump_docs([ns_doc]),
        "01-resource-quota.yaml": dump_docs([quota_doc, limit_range_doc]),
    }
