resource "azurerm_kubernetes_cluster" "main" {
  name                = "${var.resource_group_name}-aks"
  location            = var.location
  resource_group_name = data.azurerm_resource_group.test.name
  dns_prefix          = var.resource_group_name
  kubernetes_version  = var.kube_version
  sku_tier            = "Free"

  oidc_issuer_enabled       = true
  workload_identity_enabled = true

  default_node_pool {
    name           = "default"
    vm_size        = var.node_vm_size
    node_count     = var.node_count
    vnet_subnet_id = azurerm_subnet.aks.id

    # The default of Azure. Without this block every plan wants to remove it.
    upgrade_settings {
      max_surge = "10%"
    }
  }

  identity {
    type = "SystemAssigned"
  }

  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
    network_data_plane  = "cilium"
    network_policy      = "cilium"
  }

  api_server_access_profile {
    authorized_ip_ranges = var.api_authorized_cidrs
  }

  depends_on = [azurerm_consumption_budget_resource_group.test]
}

# The brokers require the label. There is no taint, so the other pods of the integration layer can use the free space.
resource "azurerm_kubernetes_cluster_node_pool" "kafka" {
  count                 = var.integration_enabled ? 1 : 0
  name                  = "kafka"
  kubernetes_cluster_id = azurerm_kubernetes_cluster.main.id
  mode                  = "User"
  vm_size               = var.node_vm_size
  node_count            = 3
  vnet_subnet_id        = azurerm_subnet.aks.id
  node_labels           = { workload = "kafka" }

  # The default of Azure. Without this block every plan wants to remove it.
  upgrade_settings {
    max_surge = "10%"
  }
}
