output "kubeconfig" {
  description = "Admin kubeconfig of the AKS cluster."
  value       = azurerm_kubernetes_cluster.main.kube_config_raw
  sensitive   = true
}

output "kubernetes_version" {
  description = "Kubernetes version the cluster runs."
  value       = azurerm_kubernetes_cluster.main.kubernetes_version
}

output "oidc_issuer_url" {
  description = "OIDC issuer URL for workload identity federation."
  value       = azurerm_kubernetes_cluster.main.oidc_issuer_url
}

output "node_resource_group" {
  description = "Resource group that AKS manages for the node resources."
  value       = azurerm_kubernetes_cluster.main.node_resource_group
}
