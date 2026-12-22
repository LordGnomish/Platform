"""Tenant RBAC, Strimzi KafkaUser ACL, and AI Gateway policy manifest renderer."""

from __future__ import annotations

from .common import RenderContext, dump_docs


def render_security_manifests(ctx: RenderContext) -> dict[str, str]:
    """Render 03-rbac.yaml and optional 06-kafka-user.yaml / 07-ai-gateway-policy.yaml."""
    name = ctx.name
    namespace = ctx.namespace
    oidc_group = ctx.oidc_group
    common_labels = ctx.common_labels
    kafka_cfg = ctx.kafka_cfg
    ai_cfg = ctx.ai_cfg

    # 03-rbac.yaml
    role_doc = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "Role",
        "metadata": {
            "name": f"{namespace}-developer",
            "namespace": namespace,
            "labels": common_labels,
        },
        "rules": [
            {
                "apiGroups": [""],
                "resources": ["pods", "pods/log", "services", "configmaps", "events"],
                "verbs": ["get", "list", "watch"],
            },
            {
                "apiGroups": ["apps"],
                "resources": ["deployments", "replicasets", "statefulsets"],
                "verbs": ["get", "list", "watch"],
            },
        ],
    }

    rolebinding_doc = {
        "apiVersion": "rbac.authorization.k8s.io/v1",
        "kind": "RoleBinding",
        "metadata": {
            "name": f"{namespace}-developer-binding",
            "namespace": namespace,
            "labels": common_labels,
        },
        "roleRef": {
            "apiGroup": "rbac.authorization.k8s.io",
            "kind": "Role",
            "name": f"{namespace}-developer",
        },
        "subjects": [
            {"apiGroup": "rbac.authorization.k8s.io", "kind": "Group", "name": oidc_group}
        ],
    }

    manifests: dict[str, str] = {
        "03-rbac.yaml": dump_docs([role_doc, rolebinding_doc]),
    }

    # 06-kafka-user.yaml
    if kafka_cfg.get("enabled"):
        kafka_user_doc = {
            "apiVersion": "kafka.strimzi.io/v1beta2",
            "kind": "KafkaUser",
            "metadata": {
                "name": f"{namespace}-kafka-user",
                "namespace": "kafka",
                "labels": {**common_labels, "strimzi.io/cluster": "sovereign-kafka"},
            },
            "spec": {
                "authentication": {"type": "scram-sha-512"},
                "authorization": {
                    "type": "simple",
                    "acls": [
                        {
                            "resource": {"type": "topic", "name": f"{name}.", "patternType": "prefix"},
                            "operations": ["Read", "Write", "Describe", "Create"],
                            "host": "*",
                        },
                        {
                            "resource": {"type": "group", "name": f"{name}.", "patternType": "prefix"},
                            "operations": ["Read", "Describe"],
                            "host": "*",
                        },
                    ],
                },
            },
        }
        manifests["06-kafka-user.yaml"] = dump_docs([kafka_user_doc])

    # 07-ai-gateway-policy.yaml
    if ai_cfg.get("enabled"):
        tpm = int(ai_cfg.get("tokensPerMinute", 50000))
        ai_policy_doc = {
            "apiVersion": "gateway.envoyproxy.io/v1alpha1",
            "kind": "BackendTrafficPolicy",
            "metadata": {
                "name": f"{namespace}-ai-token-limit",
                "namespace": "ai-gateway",
                "labels": common_labels,
            },
            "spec": {
                "targetRefs": [
                    {
                        "group": "aigateway.envoyproxy.io",
                        "kind": "AIGatewayRoute",
                        "name": "sovereign-llm-router",
                    }
                ],
                "rateLimit": {
                    "type": "Global",
                    "global": {
                        "rules": [
                            {
                                "clientSelectors": [
                                    {
                                        "headers": [
                                            {"name": "x-sovereign-tenant", "type": "Exact", "value": name}
                                        ]
                                    }
                                ],
                                "limit": {"requests": tpm, "unit": "Minute"},
                                "cost": {
                                    "request": {"from": "Number", "number": 0},
                                    "response": {
                                        "from": "Metadata",
                                        "metadata": {
                                            "namespace": "io.envoy.ai_gateway",
                                            "key": "llm_total_token",
                                        },
                                    },
                                },
                            }
                        ]
                    },
                },
            },
        }
        manifests["07-ai-gateway-policy.yaml"] = dump_docs([ai_policy_doc])

    return manifests
