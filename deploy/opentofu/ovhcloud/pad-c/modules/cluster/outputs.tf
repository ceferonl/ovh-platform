output "kube_id" {
  description = "ID of the MKS cluster."
  value       = ovh_cloud_project_kube.this.id
}

output "service_name" {
  description = "Public Cloud project of the cluster."
  value       = ovh_cloud_project_kube.this.service_name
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

output "api_allowed_cidrs" {
  description = "CIDR ranges that may reach the Kubernetes API server."
  value       = var.api_allowed_cidrs
}

output "api_host" {
  description = "Host name of the Kubernetes API server, without scheme or path."
  value       = split("/", trimprefix(ovh_cloud_project_kube.this.url, "https://"))[0]
}

output "kubeconfig_attributes" {
  description = "Host, client certificate, client key and CA of the admin kubeconfig, for the helm and kubernetes providers."
  value       = ovh_cloud_project_kube.this.kubeconfig_attributes[0]
  sensitive   = true
}
