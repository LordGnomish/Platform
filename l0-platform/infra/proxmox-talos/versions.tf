terraform {
  required_version = ">= 1.8.0"

  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.70"
    }
    talos = {
      source  = "siderolabs/talos"
      version = "~> 0.7"
    }
  }

  # Remote state backend configured dynamically via -backend-config in L0 pipeline
  # (S3-compatible object storage; zero endpoints or credentials in Git).
  backend "s3" {}
}
