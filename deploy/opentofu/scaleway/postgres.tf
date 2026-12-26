resource "random_password" "postgres" {
  length      = 24
  upper       = true
  lower       = true
  numeric     = true
  special     = true
  min_upper   = 1
  min_lower   = 1
  min_numeric = 1
  min_special = 1
}

resource "scaleway_rdb_instance" "postgres" {
  name               = "platform-lakehouse"
  node_type          = var.postgres_node_type
  engine             = var.postgres_engine
  is_ha_cluster      = false
  disable_backup     = true
  encryption_at_rest = true
  user_name          = "srdp_admin"
  password           = random_password.postgres.result
  public_exposition  = false

  # Scaleway sets wal_level itself from these settings. The map replaces the settings of the instance.
  settings = var.integration_enabled ? {
    "rdb.enable_logical_replication" = "on"
    hot_standby_feedback             = "on"
    sync_replication_slots           = "on"
  } : null

  private_network {
    pn_id       = scaleway_vpc_private_network.srdp.id
    enable_ipam = true
  }
}

locals {
  postgres_endpoint = scaleway_rdb_instance.postgres.private_network[0]
  # sslmode=verify-full checks this name against the certificate of the instance.
  postgres_host = coalesce(local.postgres_endpoint.hostname, local.postgres_endpoint.ip)
}
