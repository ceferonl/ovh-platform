# The public IP lives in the maintainer resource group. The roles of the maintainer do not reach the AKS node resource group.
resource "azurerm_public_ip" "ingress" {
  name                = "${var.resource_group_name}-ingress"
  resource_group_name = data.azurerm_resource_group.test.name
  location            = var.location
  sku                 = "Standard"
  allocation_method   = "Static"

  # The cluster goes first on destroy, so its load balancer releases the IP.
  depends_on = [azurerm_consumption_budget_resource_group.test, azurerm_kubernetes_cluster.main]

  lifecycle {
    ignore_changes = [tags]
  }
}

# The cloud controller of AKS needs this role to bind the IP to the Traefik Service.
resource "azurerm_role_assignment" "aks_ingress_ip" {
  scope                = data.azurerm_resource_group.test.id
  role_definition_name = "Network Contributor"
  principal_id         = azurerm_kubernetes_cluster.main.identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

resource "ovh_domain_zone_record" "ingress" {
  zone      = var.dns_zone
  subdomain = var.dns_subdomain
  fieldtype = "A"
  ttl       = 60
  target    = azurerm_public_ip.ingress.ip_address
}

resource "ovh_domain_zone_record" "ingress_wildcard" {
  zone      = var.dns_zone
  subdomain = "*.${var.dns_subdomain}"
  fieldtype = "A"
  ttl       = 60
  target    = azurerm_public_ip.ingress.ip_address
}
