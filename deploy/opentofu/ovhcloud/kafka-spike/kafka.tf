# SPDX-License-Identifier: MPL-2.0
resource "ovh_cloud_project_database" "kafka" {
  service_name        = var.service_name
  description         = "${local.prefix}-kafka"
  engine              = "kafka"
  version             = var.kafka_version
  plan                = "production"
  flavor              = var.kafka_flavor
  deletion_protection = false

  dynamic "nodes" {
    for_each = range(3)
    content {
      region = "RBX"
    }
  }

  ip_restrictions {
    description = "${local.prefix}-client"
    ip          = var.client_cidr
  }

  dynamic "ip_restrictions" {
    for_each = var.phase3 ? toset(local.connect_egress) : toset([])
    content {
      description = "${local.prefix}-connect"
      ip          = "${ip_restrictions.value}/32"
    }
  }
}

resource "ovh_cloud_project_database_user" "kafka" {
  for_each     = local.users
  service_name = var.service_name
  cluster_id   = ovh_cloud_project_database.kafka.id
  engine       = "kafka"
  name         = each.key
}

resource "ovh_cloud_project_database_kafka_topic" "spike" {
  for_each            = local.topics
  service_name        = var.service_name
  cluster_id          = ovh_cloud_project_database.kafka.id
  name                = each.key
  partitions          = 1
  replication         = 3
  min_insync_replicas = 2
}

resource "ovh_cloud_project_database_kafka_acl" "spike" {
  for_each     = local.acls
  service_name = var.service_name
  cluster_id   = ovh_cloud_project_database.kafka.id
  username     = each.value.username
  topic        = each.value.topic
  permission   = each.value.permission

  depends_on = [ovh_cloud_project_database_user.kafka]
}

data "ovh_cloud_project_database_kafka_user_access" "kafka" {
  for_each     = local.users
  service_name = var.service_name
  cluster_id   = ovh_cloud_project_database.kafka.id
  user_id      = ovh_cloud_project_database_user.kafka[each.key].id
}

data "ovh_cloud_project_database_certificates" "kafka" {
  service_name = var.service_name
  cluster_id   = ovh_cloud_project_database.kafka.id
  engine       = "kafka"
}
