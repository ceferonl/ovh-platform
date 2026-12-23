# SPDX-License-Identifier: MPL-2.0
resource "ovh_cloud_project_database" "pg" {
  count = var.phase3 ? 1 : 0

  service_name        = var.service_name
  description         = "${local.prefix}-pg"
  engine              = "postgresql"
  version             = "18"
  plan                = "essential"
  flavor              = "db1-4"
  deletion_protection = false

  nodes {
    region = local.pg_region
  }

  ip_restrictions {
    description = "${local.prefix}-client"
    ip          = var.client_cidr
  }

  dynamic "ip_restrictions" {
    for_each = toset(local.connect_egress)
    content {
      description = "${local.prefix}-connect"
      ip          = "${ip_restrictions.value}/32"
    }
  }
}

resource "ovh_cloud_project_database_database" "spike" {
  count = var.phase3 ? 1 : 0

  service_name = var.service_name
  cluster_id   = ovh_cloud_project_database.pg[0].id
  engine       = "postgresql"
  name         = "spike"
}

resource "ovh_cloud_project_database_postgresql_user" "cdc" {
  count = var.phase3 ? 1 : 0

  service_name = var.service_name
  cluster_id   = ovh_cloud_project_database.pg[0].id
  name         = "spike_cdc"
  roles        = ["replication"]
}

resource "ovh_cloud_project_database" "connect" {
  count = var.phase3 ? 1 : 0

  service_name        = var.service_name
  description         = "${local.prefix}-connect"
  engine              = "kafkaConnect"
  version             = "4.3"
  plan                = local.connect_plan
  flavor              = local.connect_flavor
  deletion_protection = false

  nodes {
    region = "RBX"
  }

  ip_restrictions {
    description = "${local.prefix}-client"
    ip          = var.client_cidr
  }
}

resource "ovh_cloud_project_database_integration" "connect" {
  count = var.phase3 ? 1 : 0

  service_name           = var.service_name
  cluster_id             = ovh_cloud_project_database.kafka.id
  engine                 = "kafka"
  type                   = "kafkaConnect"
  source_service_id      = ovh_cloud_project_database.kafka.id
  destination_service_id = ovh_cloud_project_database.connect[0].id
}

# The outbound address of Connect is assumed to equal the DNS address of its endpoint.
# The spike checks that assumption, and connect_egress_extra adds a measured address.
data "dns_a_record_set" "connect" {
  count = var.phase3 ? 1 : 0

  host = one([
    for e in ovh_cloud_project_database.connect[0].endpoints : e.domain if e.component == "kafkaConnect"
  ])
}
