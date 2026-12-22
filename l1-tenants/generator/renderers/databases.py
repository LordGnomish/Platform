"""Tenant Lakehouse and Sovereign Operational Databases manifest renderer."""

from __future__ import annotations

from typing import Any

from .common import DB_TIER_RESOURCES, RenderContext, dump_docs


def render_lakehouse_manifests(ctx: RenderContext) -> dict[str, str]:
    """Render optional 08-lakehouse-tenant.yaml."""
    name = ctx.name
    namespace = ctx.namespace
    common_labels = ctx.common_labels
    lakehouse_cfg = ctx.lakehouse_cfg
    manifests: dict[str, str] = {}

    # 08-lakehouse-tenant.yaml (Spark Driver RBAC + Polaris Catalog / MinIO Prefix / Trino & MLflow Guardrails)
    if lakehouse_cfg.get("enabled"):
        polaris_catalog = lakehouse_cfg.get("polarisCatalog") or f"{name}_catalog"
        storage_quota_gi = int(lakehouse_cfg.get("storageQuotaGi", 100))
        max_executors = int(lakehouse_cfg.get("maxSparkExecutors", 4))
        trino_mem = lakehouse_cfg.get("trinoMemoryLimit", "4Gi")
        mlflow_prefix = lakehouse_cfg.get("mlflowExperimentPrefix") or f"{name}/"

        spark_sa = {
            "apiVersion": "v1",
            "kind": "ServiceAccount",
            "metadata": {
                "name": "spark-driver",
                "namespace": namespace,
                "labels": {**common_labels, "platform.sovereign.io/plane": "lakehouse"},
            },
        }
        spark_role = {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "Role",
            "metadata": {
                "name": f"{namespace}-spark-driver",
                "namespace": namespace,
                "labels": {**common_labels, "platform.sovereign.io/plane": "lakehouse"},
            },
            "rules": [
                {
                    "apiGroups": [""],
                    "resources": ["pods", "configmaps", "persistentvolumeclaims"],
                    "verbs": ["get", "list", "watch", "create", "delete", "patch"],
                },
                {
                    "apiGroups": [""],
                    "resources": ["services"],
                    "verbs": ["get", "list", "watch"],
                },
            ],
        }
        spark_rb = {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "RoleBinding",
            "metadata": {
                "name": f"{namespace}-spark-driver-binding",
                "namespace": namespace,
                "labels": {**common_labels, "platform.sovereign.io/plane": "lakehouse"},
            },
            "roleRef": {
                "apiGroup": "rbac.authorization.k8s.io",
                "kind": "Role",
                "name": f"{namespace}-spark-driver",
            },
            "subjects": [
                {"kind": "ServiceAccount", "name": "spark-driver", "namespace": namespace}
            ],
        }
        lakehouse_cm = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {
                "name": f"{namespace}-lakehouse-config",
                "namespace": namespace,
                "labels": {**common_labels, "platform.sovereign.io/plane": "lakehouse"},
            },
            "data": {
                "polaris_catalog": polaris_catalog,
                "minio_warehouse_uri": f"s3://{namespace}-lakehouse/warehouse",
                "storage_quota_gi": str(storage_quota_gi),
                "max_spark_executors": str(max_executors),
                "trino_memory_limit": trino_mem,
                "mlflow_experiment_prefix": mlflow_prefix,
            },
        }
        manifests["08-lakehouse-tenant.yaml"] = dump_docs([spark_sa, spark_role, spark_rb, lakehouse_cm])

    return manifests


def render_database_manifests(ctx: RenderContext) -> dict[str, str]:
    """Render optional 09-tenant-databases.yaml (CNPG+pgvector, Valkey, FerretDB, Qdrant)."""
    name = ctx.name
    namespace = ctx.namespace
    tier = ctx.tier
    common_labels = ctx.common_labels
    pg_cfg = ctx.pg_cfg
    valkey_cfg = ctx.valkey_cfg
    ferretdb_cfg = ctx.ferretdb_cfg
    qdrant_cfg = ctx.qdrant_cfg
    any_db_enabled = ctx.any_db_enabled
    manifests: dict[str, str] = {}

    # 09-tenant-databases.yaml (CloudNativePG + pgvector, Valkey, FerretDB, Qdrant & Database Isolation)
    if any_db_enabled:
        db_labels = {**common_labels, "platform.sovereign.io/plane": "databases"}
        db_docs: list[dict[str, Any]] = []

        if pg_cfg.get("enabled"):
            pg_tier = pg_cfg.get("tier", tier)
            pg_instances = int(pg_cfg.get("instances", 2 if pg_tier == "production" else 1))
            pg_storage_gi = int(pg_cfg.get("storageGi", 20))
            pg_retention = int(pg_cfg.get("backupRetentionDays", 30))
            pgvector_enabled = bool(pg_cfg.get("pgvectorEnabled", True))
            pg_res = DB_TIER_RESOURCES[pg_tier]
            pg_params: dict[str, str] = {
                "ssl": "on",
                "ssl_min_protocol_version": "TLSv1.3",
            }
            pg_spec: dict[str, Any] = {
                "instances": pg_instances,
                "imageName": "ghcr.io/tensorchord/cloudnative-vectorchord:16.6-0.1.0@sha256:ee37c63000774aeef6d136d0f42f4fefdc2594056b97f518141dcfa9a0f1a3d3",
                "storage": {"size": f"{pg_storage_gi}Gi"},
                "resources": {
                    "requests": dict(pg_res["requests"]),
                    "limits": dict(pg_res["limits"]),
                },
                "postgresql": {
                    "parameters": pg_params,
                    **({"shared_preload_libraries": ["vector"]} if pgvector_enabled else {}),
                },
                "bootstrap": {
                    "initdb": {
                        "database": f"{name.replace('-', '_')}_db",
                        "owner": "app",
                        **(
                            {"postInitSQL": ["CREATE EXTENSION IF NOT EXISTS vector;"]}
                            if pgvector_enabled
                            else {}
                        ),
                    }
                },
                "backup": {
                    "barmanObjectStore": {
                        "destinationPath": f"s3://{namespace}-backups/cnpg",
                        "endpointURL": "https://minio.lakehouse.svc.cluster.local:9000",
                        "s3Credentials": {
                            "accessKeyId": {
                                "name": f"{namespace}-backup-s3-creds",
                                "key": "ACCESS_KEY_ID",
                            },
                            "secretAccessKey": {
                                "name": f"{namespace}-backup-s3-creds",
                                "key": "ACCESS_SECRET_KEY",
                            },
                        },
                        "wal": {
                            "compression": "gzip",
                            "encryption": "AES256",
                        },
                    },
                    "retentionPolicy": f"{pg_retention}d",
                },
            }
            db_docs.append(
                {
                    "apiVersion": "postgresql.cnpg.io/v1",
                    "kind": "Cluster",
                    "metadata": {
                        "name": f"{namespace}-pg",
                        "namespace": namespace,
                        "labels": {
                            **db_labels,
                            "platform.sovereign.io/db-engine": "postgres-pgvector",
                        },
                    },
                    "spec": pg_spec,
                }
            )

        if valkey_cfg.get("enabled"):
            vk_tier = valkey_cfg.get("tier", tier)
            vk_storage_gi = int(valkey_cfg.get("storageGi", 5))
            vk_maxmem_mb = int(valkey_cfg.get("maxMemoryMb", 512))
            vk_res = DB_TIER_RESOURCES[vk_tier]
            vk_labels = {
                **db_labels,
                "app.kubernetes.io/name": f"{namespace}-valkey",
                "platform.sovereign.io/db-engine": "valkey",
            }
            db_docs.append(
                {
                    "apiVersion": "apps/v1",
                    "kind": "StatefulSet",
                    "metadata": {
                        "name": f"{namespace}-valkey",
                        "namespace": namespace,
                        "labels": vk_labels,
                    },
                    "spec": {
                        "serviceName": f"{namespace}-valkey",
                        "replicas": 1,
                        "selector": {"matchLabels": {"app.kubernetes.io/name": f"{namespace}-valkey"}},
                        "template": {
                            "metadata": {"labels": vk_labels},
                            "spec": {
                                "automountServiceAccountToken": False,
                                "securityContext": {
                                    "runAsNonRoot": True,
                                    "runAsUser": 1000,
                                    "runAsGroup": 1000,
                                    "fsGroup": 1000,
                                    "seccompProfile": {"type": "RuntimeDefault"},
                                },
                                "containers": [
                                    {
                                        "name": "valkey",
                                        "image": "valkey/valkey:8.0.2-alpine@sha256:752ba000a58bc8925d11ee863a39b5225617cd2cb3dbc9ec8ac65268b65ebb6d",
                                        "imagePullPolicy": "IfNotPresent",
                                        "args": [
                                            "valkey-server",
                                            "--port",
                                            "0",
                                            "--tls-port",
                                            "6379",
                                            "--tls-cert-file",
                                            "/tls/tls.crt",
                                            "--tls-key-file",
                                            "/tls/tls.key",
                                            "--tls-ca-cert-file",
                                            "/tls/ca.crt",
                                            "--maxmemory",
                                            f"{vk_maxmem_mb}mb",
                                            "--maxmemory-policy",
                                            "allkeys-lru",
                                            "--appendonly",
                                            "yes",
                                        ],
                                        "ports": [{"name": "valkey-tls", "containerPort": 6379}],
                                        "securityContext": {
                                            "runAsNonRoot": True,
                                            "runAsUser": 1000,
                                            "runAsGroup": 1000,
                                            "allowPrivilegeEscalation": False,
                                            "readOnlyRootFilesystem": True,
                                            "capabilities": {"drop": ["ALL"]},
                                        },
                                        "resources": {
                                            "requests": dict(vk_res["requests"]),
                                            "limits": dict(vk_res["limits"]),
                                        },
                                        "livenessProbe": {
                                            "tcpSocket": {"port": 6379},
                                            "initialDelaySeconds": 10,
                                            "periodSeconds": 15,
                                        },
                                        "readinessProbe": {
                                            "tcpSocket": {"port": 6379},
                                            "initialDelaySeconds": 5,
                                            "periodSeconds": 10,
                                        },
                                        "volumeMounts": [
                                            {"name": "data", "mountPath": "/data"},
                                            {"name": "tmp", "mountPath": "/tmp"},
                                            {"name": "tls", "mountPath": "/tls", "readOnly": True},
                                        ],
                                    }
                                ],
                                "volumes": [
                                    {"name": "tmp", "emptyDir": {}},
                                    {"name": "tls", "secret": {"secretName": f"{namespace}-valkey-tls"}},
                                ],
                            },
                        },
                        "volumeClaimTemplates": [
                            {
                                "metadata": {"name": "data"},
                                "spec": {
                                    "accessModes": ["ReadWriteOnce"],
                                    "resources": {"requests": {"storage": f"{vk_storage_gi}Gi"}},
                                },
                            }
                        ],
                    },
                }
            )
            db_docs.append(
                {
                    "apiVersion": "v1",
                    "kind": "Service",
                    "metadata": {
                        "name": f"{namespace}-valkey",
                        "namespace": namespace,
                        "labels": vk_labels,
                    },
                    "spec": {
                        "type": "ClusterIP",
                        "selector": {"app.kubernetes.io/name": f"{namespace}-valkey"},
                        "ports": [{"name": "valkey-tls", "port": 6379, "targetPort": 6379}],
                    },
                }
            )

        if ferretdb_cfg.get("enabled"):
            fd_tier = ferretdb_cfg.get("tier", tier)
            fd_replicas = int(ferretdb_cfg.get("replicas", 2 if fd_tier == "production" else 1))
            fd_res = DB_TIER_RESOURCES[fd_tier]
            fd_labels = {
                **db_labels,
                "app.kubernetes.io/name": f"{namespace}-ferretdb",
                "platform.sovereign.io/db-engine": "ferretdb",
            }
            db_docs.append(
                {
                    "apiVersion": "apps/v1",
                    "kind": "Deployment",
                    "metadata": {
                        "name": f"{namespace}-ferretdb",
                        "namespace": namespace,
                        "labels": fd_labels,
                    },
                    "spec": {
                        "replicas": fd_replicas,
                        "selector": {"matchLabels": {"app.kubernetes.io/name": f"{namespace}-ferretdb"}},
                        "template": {
                            "metadata": {"labels": fd_labels},
                            "spec": {
                                "automountServiceAccountToken": False,
                                "securityContext": {
                                    "runAsNonRoot": True,
                                    "runAsUser": 65532,
                                    "runAsGroup": 65532,
                                    "seccompProfile": {"type": "RuntimeDefault"},
                                },
                                "containers": [
                                    {
                                        "name": "ferretdb",
                                        "image": "ghcr.io/ferretdb/ferretdb:1.24.0@sha256:e4e442895ae2aaf8284db3d012c8d0e1c84d6f353d16678a0d3edf6d7e81d624",
                                        "imagePullPolicy": "IfNotPresent",
                                        "env": [
                                            {
                                                "name": "FERRETDB_POSTGRESQL_URL",
                                                "valueFrom": {
                                                    "secretKeyRef": {
                                                        "name": f"{namespace}-pg-app",
                                                        "key": "uri",
                                                    }
                                                },
                                            },
                                            {"name": "FERRETDB_LISTEN_TLS", "value": ":27017"},
                                            {"name": "FERRETDB_LISTEN_TLS_CERT_FILE", "value": "/tls/tls.crt"},
                                            {"name": "FERRETDB_LISTEN_TLS_KEY_FILE", "value": "/tls/tls.key"},
                                        ],
                                        "ports": [{"name": "mongodb-tls", "containerPort": 27017}],
                                        "securityContext": {
                                            "runAsNonRoot": True,
                                            "runAsUser": 65532,
                                            "runAsGroup": 65532,
                                            "allowPrivilegeEscalation": False,
                                            "readOnlyRootFilesystem": True,
                                            "capabilities": {"drop": ["ALL"]},
                                        },
                                        "resources": {
                                            "requests": dict(fd_res["requests"]),
                                            "limits": dict(fd_res["limits"]),
                                        },
                                        "livenessProbe": {
                                            "tcpSocket": {"port": 27017},
                                            "initialDelaySeconds": 10,
                                            "periodSeconds": 15,
                                        },
                                        "readinessProbe": {
                                            "tcpSocket": {"port": 27017},
                                            "initialDelaySeconds": 5,
                                            "periodSeconds": 10,
                                        },
                                        "volumeMounts": [
                                            {"name": "tmp", "mountPath": "/tmp"},
                                            {"name": "tls", "mountPath": "/tls", "readOnly": True},
                                        ],
                                    }
                                ],
                                "volumes": [
                                    {"name": "tmp", "emptyDir": {}},
                                    {"name": "tls", "secret": {"secretName": f"{namespace}-ferretdb-tls"}},
                                ],
                            },
                        },
                    },
                }
            )
            db_docs.append(
                {
                    "apiVersion": "v1",
                    "kind": "Service",
                    "metadata": {
                        "name": f"{namespace}-ferretdb",
                        "namespace": namespace,
                        "labels": fd_labels,
                    },
                    "spec": {
                        "type": "ClusterIP",
                        "selector": {"app.kubernetes.io/name": f"{namespace}-ferretdb"},
                        "ports": [{"name": "mongodb-tls", "port": 27017, "targetPort": 27017}],
                    },
                }
            )

        if qdrant_cfg.get("enabled"):
            qd_tier = qdrant_cfg.get("tier", tier)
            qd_storage_gi = int(qdrant_cfg.get("storageGi", 20))
            qd_retention = int(qdrant_cfg.get("backupRetentionDays", 30))
            qd_collections = int(qdrant_cfg.get("collectionsQuota", 25))
            db_docs.append(
                {
                    "apiVersion": "v1",
                    "kind": "ConfigMap",
                    "metadata": {
                        "name": f"{namespace}-qdrant-config",
                        "namespace": namespace,
                        "labels": {
                            **db_labels,
                            "platform.sovereign.io/db-engine": "qdrant",
                        },
                    },
                    "data": {
                        "endpoint": "https://qdrant.platform-databases.svc.cluster.local:6333",
                        "grpc_endpoint": "https://qdrant.platform-databases.svc.cluster.local:6334",
                        "collection_prefix": f"{namespace}-",
                        "collections_quota": str(qd_collections),
                        "storage_quota_gi": str(qd_storage_gi),
                        "snapshot_bucket_uri": f"s3://{namespace}-backups/qdrant",
                        "backup_retention_days": str(qd_retention),
                        "tier": qd_tier,
                    },
                }
            )

        db_docs.append(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": {
                    "name": f"{namespace}-databases-isolation",
                    "namespace": namespace,
                    "labels": db_labels,
                },
                "spec": {
                    "podSelector": {"matchLabels": {"platform.sovereign.io/plane": "databases"}},
                    "policyTypes": ["Ingress", "Egress"],
                    "ingress": [
                        {
                            "from": [
                                {
                                    "namespaceSelector": {
                                        "matchLabels": {"kubernetes.io/metadata.name": namespace}
                                    }
                                }
                            ],
                            "ports": [
                                {"protocol": "TCP", "port": 5432},
                                {"protocol": "TCP", "port": 6379},
                                {"protocol": "TCP", "port": 27017},
                            ],
                        },
                        {
                            "from": [
                                {
                                    "namespaceSelector": {
                                        "matchLabels": {"kubernetes.io/metadata.name": "platform-databases"}
                                    }
                                }
                            ],
                            "ports": [{"protocol": "TCP", "port": 8000}],
                        },
                    ],
                    "egress": [
                        {
                            "to": [
                                {
                                    "namespaceSelector": {
                                        "matchLabels": {"kubernetes.io/metadata.name": namespace}
                                    }
                                }
                            ],
                            "ports": [
                                {"protocol": "TCP", "port": 5432},
                                {"protocol": "TCP", "port": 6379},
                            ],
                        },
                        {
                            "to": [
                                {
                                    "namespaceSelector": {
                                        "matchLabels": {"kubernetes.io/metadata.name": "lakehouse"}
                                    }
                                }
                            ],
                            "ports": [{"protocol": "TCP", "port": 9000}],
                        },
                        {
                            "to": [
                                {
                                    "namespaceSelector": {
                                        "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
                                    }
                                }
                            ],
                            "ports": [
                                {"protocol": "UDP", "port": 53},
                                {"protocol": "TCP", "port": 53},
                            ],
                        },
                    ],
                },
            }
        )

        manifests["09-tenant-databases.yaml"] = dump_docs(db_docs)

    return manifests
