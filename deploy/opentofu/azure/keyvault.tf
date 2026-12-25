data "azurerm_client_config" "current" {}

# A suffix keeps a vault name free while an older vault is still soft-deleted.
resource "random_string" "vault_suffix" {
  length  = 6
  lower   = true
  upper   = false
  numeric = true
  special = false
}

resource "azurerm_key_vault" "main" {
  name                          = "platform-${random_string.vault_suffix.result}"
  location                      = var.location
  resource_group_name           = data.azurerm_resource_group.test.name
  tenant_id                     = data.azurerm_client_config.current.tenant_id
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  purge_protection_enabled      = false
  soft_delete_retention_days    = 7
  public_network_access_enabled = true

  depends_on = [azurerm_consumption_budget_resource_group.test]
}

resource "azurerm_role_assignment" "vault_officer" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}

# A role assignment needs time to reach the Key Vault data plane.
resource "time_sleep" "role_propagation" {
  create_duration = "60s"

  depends_on = [azurerm_role_assignment.vault_officer]
}

resource "azurerm_user_assigned_identity" "eso" {
  name                = "${var.resource_group_name}-eso"
  location            = var.location
  resource_group_name = data.azurerm_resource_group.test.name

  depends_on = [azurerm_consumption_budget_resource_group.test]
}

resource "azurerm_role_assignment" "eso_reader" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.eso.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_federated_identity_credential" "eso" {
  name                      = "external-secrets"
  resource_group_name       = data.azurerm_resource_group.test.name
  user_assigned_identity_id = azurerm_user_assigned_identity.eso.id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = azurerm_kubernetes_cluster.main.oidc_issuer_url
  subject                   = "system:serviceaccount:external-secrets:external-secrets"
}
