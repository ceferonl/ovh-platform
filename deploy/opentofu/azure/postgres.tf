resource "azurerm_private_dns_zone" "postgres" {
  name                = "platform.private.postgres.database.azure.com"
  resource_group_name = data.azurerm_resource_group.test.name

  depends_on = [azurerm_consumption_budget_resource_group.test]
}

resource "azurerm_private_dns_zone_virtual_network_link" "postgres" {
  name                  = "${var.resource_group_name}-postgres"
  resource_group_name   = data.azurerm_resource_group.test.name
  private_dns_zone_name = azurerm_private_dns_zone.postgres.name
  virtual_network_id    = azurerm_virtual_network.main.id
}

resource "random_password" "postgres_admin" {
  length  = 24
  special = false
}

# No extensions: nothing in src/, projects/ or deploy/ runs CREATE EXTENSION.
resource "azurerm_postgresql_flexible_server" "main" {
  name                          = "${var.resource_group_name}-pg"
  location                      = var.location
  resource_group_name           = data.azurerm_resource_group.test.name
  version                       = "18"
  sku_name                      = var.postgres_sku_name
  storage_mb                    = 32768
  administrator_login           = "platformadmin"
  administrator_password        = random_password.postgres_admin.result
  public_network_access_enabled = false
  delegated_subnet_id           = azurerm_subnet.postgres.id
  private_dns_zone_id           = azurerm_private_dns_zone.postgres.id

  depends_on = [azurerm_private_dns_zone_virtual_network_link.postgres]

  # Azure picks the zone. The provider refuses to change it, so a second apply would fail.
  lifecycle {
    ignore_changes = [zone]
  }
}

# Debezium reads the logical WAL. The parameter is static, so the provider restarts the server.
resource "azurerm_postgresql_flexible_server_configuration" "wal_level" {
  count     = var.integration_enabled ? 1 : 0
  name      = "wal_level"
  server_id = azurerm_postgresql_flexible_server.main.id
  value     = "logical"
}
