"""Tenant networking (CiliumNetworkPolicy and Kong rate-limiting) manifest renderer."""

from __future__ import annotations

from typing import Any

from .common import RenderContext, dump_docs


def render_networking_manifests(ctx: RenderContext) -> dict[str, str]:
    """Render 02-network-policy.yaml and 05-kong-plugin.yaml."""
    tenant = ctx.tenant
    namespace = ctx.namespace
    common_labels = ctx.common_labels
    limits = ctx.limits
    kafka_cfg = ctx.kafka_cfg
    ai_cfg = ctx.ai_cfg
    lakehouse_cfg = ctx.lakehouse_cfg
    qdrant_cfg = ctx.qdrant_cfg
    any_db_enabled = ctx.any_db_enabled

    # 02-network-policy.yaml
    egress_rules: list[dict[str, Any]] = [
        {"toEndpoints": [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": namespace}}]},
        {
            "toEndpoints": [
                {
                    "matchLabels": {
                        "k8s:io.kubernetes.pod.namespace": "kube-system",
                        "k8s-app": "kube-dns",
                    }
                }
            ],
            "toPorts": [
                {
                    "ports": [
                        {"port": "53", "protocol": "UDP"},
                        {"port": "53", "protocol": "TCP"},
                    ],
                    "rules": {"dns": [{"matchPattern": "*"}]},
                }
            ],
        },
    ]

    if kafka_cfg.get("enabled"):
        egress_rules.append(
            {
                "toEndpoints": [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": "event-gateway"}}],
                "toPorts": [{"ports": [{"port": "9292", "protocol": "TCP"}]}],
            }
        )

    if ai_cfg.get("enabled"):
        egress_rules.append(
            {
                "toEndpoints": [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": "ai-gateway"}}],
                "toPorts": [{"ports": [{"port": "80", "protocol": "TCP"}, {"port": "443", "protocol": "TCP"}]}],
            }
        )

    if lakehouse_cfg.get("enabled"):
        egress_rules.append(
            {
                "toEndpoints": [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": "lakehouse"}}],
                "toPorts": [
                    {
                        "ports": [
                            {"port": "9000", "protocol": "TCP"},
                            {"port": "8181", "protocol": "TCP"},
                            {"port": "8080", "protocol": "TCP"},
                            {"port": "5000", "protocol": "TCP"},
                        ]
                    }
                ],
            }
        )

    if qdrant_cfg.get("enabled"):
        egress_rules.append(
            {
                "toEndpoints": [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": "platform-databases"}}],
                "toPorts": [
                    {
                        "ports": [
                            {"port": "6333", "protocol": "TCP"},
                            {"port": "6334", "protocol": "TCP"},
                        ]
                    }
                ],
            }
        )

    if any_db_enabled and not lakehouse_cfg.get("enabled"):
        egress_rules.append(
            {
                "toEndpoints": [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": "lakehouse"}}],
                "toPorts": [{"ports": [{"port": "9000", "protocol": "TCP"}]}],
            }
        )

    for entry in sorted(
        tenant["egressAllowlist"],
        key=lambda e: (e.get("fqdn", ""), e.get("cidr", ""), e["port"], e["protocol"]),
    ):
        rule: dict[str, Any] = {
            "toPorts": [{"ports": [{"port": str(entry["port"]), "protocol": entry["protocol"]}]}]
        }
        if "fqdn" in entry:
            rule["toFQDNs"] = [{"matchName": entry["fqdn"]}]
        else:
            rule["toCIDR"] = [entry["cidr"]]
        egress_rules.append(rule)

    netpol_doc = {
        "apiVersion": "cilium.io/v2",
        "kind": "CiliumNetworkPolicy",
        "metadata": {
            "name": f"{namespace}-isolation",
            "namespace": namespace,
            "labels": common_labels,
        },
        "spec": {
            "endpointSelector": {},
            "ingress": [
                {"fromEndpoints": [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": namespace}}]},
                {"fromEndpoints": [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": "kong-system"}}]},
            ],
            "egress": egress_rules,
        },
    }

    # 05-kong-plugin.yaml
    kong_plugin_doc = {
        "apiVersion": "configuration.konghq.com/v1",
        "kind": "KongPlugin",
        "metadata": {
            "name": f"{namespace}-rate-limit",
            "namespace": namespace,
            "labels": common_labels,
        },
        "plugin": "rate-limiting",
        "config": {"minute": int(limits["kong_rpm"]), "policy": "local"},
    }

    return {
        "02-network-policy.yaml": dump_docs([netpol_doc]),
        "05-kong-plugin.yaml": dump_docs([kong_plugin_doc]),
    }
