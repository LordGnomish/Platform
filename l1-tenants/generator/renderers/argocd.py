"""Tenant ArgoCD AppProject and Application manifest renderer."""

from __future__ import annotations

from .common import RenderContext, dump_docs


def render_argocd_manifests(ctx: RenderContext) -> dict[str, str]:
    """Render 04-argocd-appproject.yaml."""
    name = ctx.name
    namespace = ctx.namespace
    tier = ctx.tier
    tenant_dir_name = ctx.tenant_dir_name
    repo_url = ctx.repo_url
    oidc_group = ctx.oidc_group
    common_labels = ctx.common_labels

    # 04-argocd-appproject.yaml
    appproject_doc = {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "AppProject",
        "metadata": {
            "name": namespace,
            "namespace": "argocd",
            "labels": common_labels,
        },
        "spec": {
            "description": f"Isolated L2 GitOps project for tenant '{name}' (tier: {tier})",
            "sourceRepos": [repo_url],
            "destinations": [{"namespace": namespace, "server": "https://kubernetes.default.svc"}],
            "clusterResourceWhitelist": [],
            "namespaceResourceBlacklist": [
                {"group": "", "kind": "Namespace"},
                {"group": "", "kind": "ResourceQuota"},
                {"group": "", "kind": "LimitRange"},
                {"group": "rbac.authorization.k8s.io", "kind": "Role"},
                {"group": "rbac.authorization.k8s.io", "kind": "RoleBinding"},
                {"group": "networking.k8s.io", "kind": "NetworkPolicy"},
                {"group": "cilium.io", "kind": "CiliumNetworkPolicy"},
                {"group": "argoproj.io", "kind": "AppProject"},
                {"group": "argoproj.io", "kind": "Application"},
                {"group": "kafka.strimzi.io", "kind": "KafkaUser"},
            ],
        },
    }

    application_doc = {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {
            "name": f"{namespace}-workloads",
            "namespace": "argocd",
            "labels": common_labels,
        },
        "spec": {
            "project": namespace,
            "source": {
                "repoURL": repo_url,
                "targetRevision": "main",
                "path": f"tenants/{tenant_dir_name}/workloads",
            },
            "destination": {"server": "https://kubernetes.default.svc", "namespace": namespace},
            "syncPolicy": {
                "automated": {"prune": True, "selfHeal": True},
                "syncOptions": ["ServerSideApply=true"],
            },
        },
    }

    return {
        "04-argocd-appproject.yaml": dump_docs([appproject_doc, application_doc]),
    }
