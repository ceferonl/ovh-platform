# SPDX-License-Identifier: MPL-2.0
output "kubeconfig" {
  description = "Kubeconfig of the spike cluster."
  value       = ovh_cloud_project_kube.spike.kubeconfig
  sensitive   = true
}

output "cluster_id" {
  description = "ID of the MKS cluster."
  value       = ovh_cloud_project_kube.spike.id
}

output "region" {
  description = "Region of the MKS cluster."
  value       = ovh_cloud_project_kube.spike.region
}

output "kube_version" {
  description = "Kubernetes version of the MKS cluster."
  value       = ovh_cloud_project_kube.spike.version
}
