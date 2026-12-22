output "cluster_endpoint" {
  description = "Kubernetes API server endpoint (Control Plane VIP)."
  value       = local.cluster_endpoint
}

output "controlplane_ips" {
  description = "IPv4 addresses of Talos control plane nodes."
  value       = local.controlplane_ips
}

output "worker_ips" {
  description = "IPv4 addresses of Talos worker nodes."
  value       = local.worker_ips
}

output "talosconfig" {
  description = "Sensitive Talos client configuration for L0 break-glass/pipeline operations."
  value       = data.talos_client_configuration.this.talos_config
  sensitive   = true
}

output "kubeconfig" {
  description = "Sensitive Kubernetes admin kubeconfig for L0 GitOps bootstrap only."
  value       = talos_cluster_kubeconfig.this.kubeconfig_raw
  sensitive   = true
}
