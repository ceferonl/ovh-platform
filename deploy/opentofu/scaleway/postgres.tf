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
  name               = "srdp-hhs-lakehouse"
  node_type          = var.postgres_node_type
  engine             = var.postgres_engine
  is_ha_cluster      = false
  disable_backup     = true
  encryption_at_rest = true
  user_name          = "srdp_admin"
  password           = random_password.postgres.result
  public_exposition  = false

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
