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

output "postgres_host" {
  description = "Private host name of the PostgreSQL server."
  value       = azurerm_postgresql_flexible_server.main.fqdn
}

output "postgres_port" {
  description = "Port of the PostgreSQL server."
  value       = 5432
}

output "postgres_admin_user" {
  description = "Admin user of the PostgreSQL server."
  value       = azurerm_postgresql_flexible_server.main.administrator_login
}

output "key_vault_url" {
  description = "URL of the Key Vault that holds the Secrets."
  value       = azurerm_key_vault.main.vault_uri
}

output "key_vault_name" {
  description = "Name of the Key Vault that holds the Secrets."
  value       = azurerm_key_vault.main.name
}

output "eso_client_id" {
  description = "Client ID of the identity that External Secrets Operator uses."
  value       = azurerm_user_assigned_identity.eso.client_id
}

output "ingress_ip" {
  description = "Static public IP for the Traefik Service."
  value       = azurerm_public_ip.ingress.ip_address
}

output "domain" {
  description = "Domain of the platform."
  value       = "${var.dns_subdomain}.${var.dns_zone}"
}

output "ingress_ip_name" {
  description = "Name of the static public IP, for the Traefik Service annotation."
  value       = azurerm_public_ip.ingress.name
}
