resource "azurerm_virtual_network" "main" {
  name                = "${var.resource_group_name}-vnet"
  location            = var.location
  resource_group_name = data.azurerm_resource_group.test.name
  address_space       = ["10.40.0.0/16"]

  depends_on = [azurerm_consumption_budget_resource_group.test]
}

resource "azurerm_subnet" "aks" {
  name                 = "aks"
  resource_group_name  = data.azurerm_resource_group.test.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.40.0.0/20"]
}

resource "azurerm_subnet" "postgres" {
  name                 = "postgres"
  resource_group_name  = data.azurerm_resource_group.test.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.40.16.0/28"]
  # Azure adds this endpoint to the subnet of a Flexible Server.
  service_endpoints = ["Microsoft.Storage"]

  delegation {
    name = "postgres-flexible-server"

    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}
