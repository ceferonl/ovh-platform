output "kube_id" {
  description = "ID of the MKS cluster."
  value       = ovh_cloud_project_kube.this.id
}

output "kubernetes_version" {
  description = "Kubernetes version of the cluster."
  value       = ovh_cloud_project_kube.this.version
}

output "kubeconfig" {
  description = "Admin kubeconfig of the cluster."
  value       = ovh_cloud_project_kube.this.kubeconfig
  sensitive   = true
}
