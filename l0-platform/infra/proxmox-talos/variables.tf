variable "proxmox_endpoint" {
  description = "Proxmox VE API endpoint URL (injected via GitHub Variables / Secrets)."
  type        = string
  validation {
    condition     = can(regex("^https://", var.proxmox_endpoint))
    error_message = "proxmox_endpoint must use HTTPS."
  }
}

variable "proxmox_api_token" {
  description = "Proxmox VE API token in user@realm!tokenid=secret format."
  type        = string
  sensitive   = true
}

variable "proxmox_insecure" {
  description = "Allow self-signed TLS certificates on Proxmox VE API (set false when using an internal CA)."
  type        = bool
  default     = false
}

variable "proxmox_node" {
  description = "Target Proxmox VE node name."
  type        = string
}

variable "proxmox_datastore" {
  description = "Proxmox VE storage pool for VM disks."
  type        = string
  default     = "local-zfs"
}

variable "proxmox_bridge" {
  description = "Proxmox VE network bridge for cluster VMs."
  type        = string
  default     = "vmbr0"
}

variable "proxmox_vlan_id" {
  description = "Optional VLAN tag for cluster VMs (null for untagged)."
  type        = number
  default     = null
}

variable "talos_iso_file_id" {
  description = "Proxmox ISO volume ID for Talos Linux image (with qemu-guest-agent extension)."
  type        = string
  default     = "local:iso/talos-nocloud-amd64.iso"
}

variable "cluster_name" {
  description = "Sovereign Kubernetes cluster name."
  type        = string
  default     = "sovereign-prod"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,30}[a-z0-9]$", var.cluster_name))
    error_message = "cluster_name must be a valid DNS-1123 lowercase slug."
  }
}

variable "cluster_vip" {
  description = "Virtual IP for the Kubernetes control plane API endpoint."
  type        = string
  validation {
    condition     = can(cidrhost("${var.cluster_vip}/32", 0))
    error_message = "cluster_vip must be a valid IPv4 address."
  }
}

variable "network_gateway" {
  description = "Default IPv4 gateway for cluster nodes."
  type        = string
  validation {
    condition     = can(cidrhost("${var.network_gateway}/32", 0))
    error_message = "network_gateway must be a valid IPv4 address."
  }
}

variable "network_cidr_prefix" {
  description = "IPv4 CIDR prefix length for node addresses (e.g. 24)."
  type        = number
  default     = 24
  validation {
    condition     = var.network_cidr_prefix >= 16 && var.network_cidr_prefix <= 30
    error_message = "network_cidr_prefix must be between 16 and 30."
  }
}

variable "dns_servers" {
  description = "DNS servers assigned to Talos nodes."
  type        = list(string)
  default     = ["192.0.2.53"]
}

variable "pod_subnet" {
  description = "Kubernetes Pod CIDR."
  type        = string
  default     = "10.244.0.0/16"
}

variable "service_subnet" {
  description = "Kubernetes Service CIDR."
  type        = string
  default     = "10.96.0.0/12"
}

variable "talos_version" {
  description = "Pinned Talos Linux version."
  type        = string
  default     = "v1.9.2"
}

variable "kubernetes_version" {
  description = "Pinned Kubernetes version."
  type        = string
  default     = "v1.32.0"
}

variable "controlplane_nodes" {
  description = "Map of control plane node definitions (minimum 3 for HA etcd)."
  type = map(object({
    vm_id     = number
    ip        = string
    cores     = number
    memory_mb = number
    disk_gb   = number
  }))
  validation {
    condition     = length(var.controlplane_nodes) >= 3 && length(var.controlplane_nodes) % 2 == 1
    error_message = "controlplane_nodes must contain an odd number of at least 3 nodes for HA etcd quorum."
  }
}

variable "worker_nodes" {
  description = "Map of worker node definitions."
  type = map(object({
    vm_id     = number
    ip        = string
    cores     = number
    memory_mb = number
    disk_gb   = number
  }))
  validation {
    condition     = length(var.worker_nodes) >= 1
    error_message = "At least 1 worker node must be defined."
  }
}
