locals {
  node_count = var.plan == "production" ? 2 : 1
}

resource "ovh_cloud_project_database" "this" {
  service_name        = var.service_name
  description         = var.name
  engine              = "postgresql"
  version             = var.engine_version
  plan                = var.plan
  flavor              = var.flavor
  deletion_protection = var.deletion_protection

  dynamic "nodes" {
    for_each = range(local.node_count)

    content {
      region     = var.region
      network_id = var.network_id
      subnet_id  = var.subnet_id
    }
  }

  dynamic "ip_restrictions" {
    for_each = toset(var.allowed_cidrs)

    content {
      ip          = ip_restrictions.value
      description = var.name
    }
  }
}

resource "ovh_cloud_project_database_postgresql_user" "admin" {
  service_name   = var.service_name
  cluster_id     = ovh_cloud_project_database.this.id
  name           = "avnadmin"
  password_reset = var.admin_password_reset
}

data "ovh_cloud_project_database_certificates" "this" {
  service_name = var.service_name
  cluster_id   = ovh_cloud_project_database.this.id
  engine       = "postgresql"
}
