provider "proxmox" {
  endpoint  = var.proxmox_endpoint
  api_token = var.proxmox_api_token
  insecure  = var.proxmox_insecure
}

locals {
  cluster_endpoint = "https://${var.cluster_vip}:6443"

  all_nodes = merge(
    {
      for k, v in var.controlplane_nodes : k => merge(v, { role = "controlplane" })
    },
    {
      for k, v in var.worker_nodes : k => merge(v, { role = "worker" })
    }
  )

  controlplane_ips = [for _, v in var.controlplane_nodes : v.ip]
  worker_ips       = [for _, v in var.worker_nodes : v.ip]
  bootstrap_ip     = sort(local.controlplane_ips)[0]

  common_talos_patch = yamlencode({
    machine = {
      install = {
        disk = "/dev/sda"
      }
      network = {
        nameservers = var.dns_servers
      }
      features = {
        rbac                 = true
        stableHostname       = true
        apidCheckExtKeyUsage = true
        hostDNS = {
          enabled              = true
          forwardKubeDNSToHost = true
        }
      }
      kubelet = {
        extraArgs = {
          "rotate-server-certificates" = "true"
        }
      }
    }
    cluster = {
      network = {
        cni = {
          name = "none"
        }
        podSubnets     = [var.pod_subnet]
        serviceSubnets = [var.service_subnet]
      }
      proxy = {
        disabled = true
      }
    }
  })

  controlplane_security_patch = yamlencode({
    cluster = {
      allowSchedulingOnControlPlanes = false
      apiServer = {
        extraArgs = {
          "audit-log-path"      = "/var/log/audit/kube-apiserver-audit.log"
          "audit-log-maxage"    = "30"
          "audit-log-maxbackup" = "10"
          "audit-log-maxsize"   = "100"
          "profiling"           = "false"
        }
        admissionControl = [
          {
            name = "PodSecurity"
            configuration = {
              apiVersion = "pod-security.admission.config.k8s.io/v1alpha1"
              kind       = "PodSecurityConfiguration"
              defaults = {
                enforce         = "restricted"
                enforce-version = "latest"
                audit           = "restricted"
                audit-version   = "latest"
                warn            = "restricted"
                warn-version    = "latest"
              }
              exemptions = {
                namespaces = [
                  "kube-system",
                  "cilium-secrets",
                  "metallb-system",
                  "cert-manager",
                  "kyverno",
                  "argocd",
                  "observability"
                ]
              }
            }
          }
        ]
      }
      etcd = {
        extraArgs = {
          "listen-metrics-urls" = "http://127.0.0.1:2381"
        }
      }
    }
  })
}

resource "proxmox_virtual_environment_vm" "talos_node" {
  for_each = local.all_nodes

  name        = "${var.cluster_name}-${each.key}"
  description = "Managed by OpenTofu L0 pipeline (${each.value.role})"
  node_name   = var.proxmox_node
  vm_id       = each.value.vm_id
  tags        = ["sovereign-platform", "l0", "talos", each.value.role]
  on_boot     = true
  started     = true
  machine     = "q35"

  agent {
    enabled = true
  }

  operating_system {
    type = "l26"
  }

  cpu {
    cores = each.value.cores
    type  = "x86-64-v2-AES"
  }

  memory {
    dedicated = each.value.memory_mb
  }

  scsi_hardware = "virtio-scsi-single"

  disk {
    datastore_id = var.proxmox_datastore
    interface    = "scsi0"
    size         = each.value.disk_gb
    iothread     = true
    discard      = "on"
    ssd          = true
  }

  cdrom {
    file_id   = var.talos_iso_file_id
    interface = "ide3"
  }

  boot_order = ["scsi0", "ide3"]

  network_device {
    bridge  = var.proxmox_bridge
    model   = "virtio"
    vlan_id = var.proxmox_vlan_id
  }

  initialization {
    ip_config {
      ipv4 {
        address = "${each.value.ip}/${var.network_cidr_prefix}"
        gateway = var.network_gateway
      }
    }
  }
}

resource "talos_machine_secrets" "this" {
  talos_version = var.talos_version
}

data "talos_machine_configuration" "controlplane" {
  cluster_name       = var.cluster_name
  cluster_endpoint   = local.cluster_endpoint
  machine_type       = "controlplane"
  machine_secrets    = talos_machine_secrets.this.machine_secrets
  talos_version      = var.talos_version
  kubernetes_version = var.kubernetes_version
  config_patches = [
    local.common_talos_patch,
    local.controlplane_security_patch
  ]
}

data "talos_machine_configuration" "worker" {
  cluster_name       = var.cluster_name
  cluster_endpoint   = local.cluster_endpoint
  machine_type       = "worker"
  machine_secrets    = talos_machine_secrets.this.machine_secrets
  talos_version      = var.talos_version
  kubernetes_version = var.kubernetes_version
  config_patches = [
    local.common_talos_patch
  ]
}

data "talos_client_configuration" "this" {
  cluster_name         = var.cluster_name
  client_configuration = talos_machine_secrets.this.client_configuration
  endpoints            = local.controlplane_ips
  nodes                = concat(local.controlplane_ips, local.worker_ips)
}

resource "talos_machine_configuration_apply" "controlplane" {
  for_each = var.controlplane_nodes

  client_configuration        = talos_machine_secrets.this.client_configuration
  machine_configuration_input = data.talos_machine_configuration.controlplane.machine_configuration
  node                        = each.value.ip
  endpoint                    = each.value.ip
  config_patches = [
    yamlencode({
      machine = {
        network = {
          hostname = "${var.cluster_name}-${each.key}"
          interfaces = [
            {
              interface = "eth0"
              addresses = ["${each.value.ip}/${var.network_cidr_prefix}"]
              routes = [
                {
                  network = "0.0.0.0/0"
                  gateway = var.network_gateway
                }
              ]
              vip = {
                ip = var.cluster_vip
              }
            }
          ]
        }
      }
    })
  ]

  depends_on = [proxmox_virtual_environment_vm.talos_node]
}

resource "talos_machine_configuration_apply" "worker" {
  for_each = var.worker_nodes

  client_configuration        = talos_machine_secrets.this.client_configuration
  machine_configuration_input = data.talos_machine_configuration.worker.machine_configuration
  node                        = each.value.ip
  endpoint                    = each.value.ip
  config_patches = [
    yamlencode({
      machine = {
        network = {
          hostname = "${var.cluster_name}-${each.key}"
          interfaces = [
            {
              interface = "eth0"
              addresses = ["${each.value.ip}/${var.network_cidr_prefix}"]
              routes = [
                {
                  network = "0.0.0.0/0"
                  gateway = var.network_gateway
                }
              ]
            }
          ]
        }
      }
    })
  ]

  depends_on = [proxmox_virtual_environment_vm.talos_node]
}

resource "talos_machine_bootstrap" "this" {
  client_configuration = talos_machine_secrets.this.client_configuration
  node                 = local.bootstrap_ip
  endpoint             = local.bootstrap_ip

  depends_on = [talos_machine_configuration_apply.controlplane]
}

resource "talos_cluster_kubeconfig" "this" {
  client_configuration = talos_machine_secrets.this.client_configuration
  node                 = local.bootstrap_ip
  endpoint             = local.bootstrap_ip

  depends_on = [talos_machine_bootstrap.this]
}
