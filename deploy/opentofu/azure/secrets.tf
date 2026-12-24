locals {
  secret_spec = jsondecode(file("${path.module}/keyvault-secrets.json"))

  secret_entries = merge([
    for secret, keys in local.secret_spec : {
      for key, format in keys : "${secret}/${key}" => { secret = secret, key = key, format = format }
    }
  ]...)

  alnum_lengths = {
    for id, entry in local.secret_entries : id => tonumber(split(":", entry.format)[1]) if startswith(entry.format, "alnum:")
  }
  hex_sizes = {
    for id, entry in local.secret_entries : id => tonumber(split(":", entry.format)[1]) if startswith(entry.format, "hex:")
  }
  garage_ids  = toset([for id, entry in local.secret_entries : id if entry.format == "garage-key-id"])
  zitadel_ids = toset([for id, entry in local.secret_entries : id if entry.format == "zitadel-password"])

  generated = merge(
    { for id, secret in random_password.alnum : id => secret.result },
    { for id, secret in random_bytes.hex : id => secret.hex },
    { for id, secret in random_id.garage : id => "GK${secret.hex}" },
    { for id, secret in random_password.zitadel : id => secret.result },
  )

  secret_values = {
    for secret, keys in local.secret_spec : secret => { for key, format in keys : key => local.generated["${secret}/${key}"] }
  }
}

resource "random_password" "alnum" {
  for_each = local.alnum_lengths

  length  = each.value
  special = false
}

resource "random_bytes" "hex" {
  for_each = local.hex_sizes

  length = each.value
}

resource "random_id" "garage" {
  for_each = local.garage_ids

  byte_length = 12
}

# Zitadel wants an uppercase letter, a lowercase letter, a digit and a symbol.
resource "random_password" "zitadel" {
  for_each = local.zitadel_ids

  length           = 24
  min_upper        = 1
  min_lower        = 1
  min_numeric      = 1
  min_special      = 1
  override_special = "!%+-_"
}

resource "azurerm_key_vault_secret" "generated" {
  for_each = toset(keys(local.secret_spec))

  name         = each.value
  key_vault_id = azurerm_key_vault.main.id
  value        = jsonencode(local.secret_values[each.value])

  depends_on = [time_sleep.role_propagation]
}

resource "azurerm_key_vault_secret" "postgres" {
  name         = "srdp-postgres"
  key_vault_id = azurerm_key_vault.main.id
  value = jsonencode({
    password = random_password.postgres_admin.result
    username = azurerm_postgresql_flexible_server.main.administrator_login
    host     = azurerm_postgresql_flexible_server.main.fqdn
  })

  depends_on = [time_sleep.role_propagation]
}

resource "azurerm_key_vault_secret" "chart_values" {
  name         = "srdp-chart-values"
  key_vault_id = azurerm_key_vault.main.id
  value = jsonencode({
    postgres-host = azurerm_postgresql_flexible_server.main.fqdn
    postgres-port = "5432"
  })

  depends_on = [time_sleep.role_propagation]
}

resource "azurerm_key_vault_secret" "postgres_ca" {
  name         = "postgres-ca"
  key_vault_id = azurerm_key_vault.main.id
  value        = jsonencode({ "ca.crt" = file("${path.module}/postgres-ca.pem") })

  depends_on = [time_sleep.role_propagation]
}
