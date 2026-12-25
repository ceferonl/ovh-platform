# SPDX-License-Identifier: MPL-2.0
locals {
  name = "platform-dev"
  padd = data.terraform_remote_state.padd.outputs

  # Users of the integration cluster write to the integration domain, users of the data cluster to the data domain.
  # The user subscriber is only for the access check of the test set.
  integration_users = toset(["cdc-connect", "uc3", "camel-soap", "verify"])
  data_users        = toset(["cdc-reader", "publisher", "lineage", "subscriber"])
  users             = setunion(local.integration_users, local.data_users)

  # Retention in hours; -1 keeps the messages for ever.
  forever = -1
  segment = 67108864
  topics = {
    "hr-cdc.public.organisation_unit" = { hours = local.forever, bytes = -1 }
    "hr-cdc.public.employee"          = { hours = local.forever, bytes = -1 }
    "hr-cdc.public.contract"          = { hours = local.forever, bytes = -1 }
    "srdp.gold.materialized"          = { hours = 168, bytes = local.segment }
    "srdp.hr.contract.changed"        = { hours = 168, bytes = local.segment }
    "srdp.hr.contract.changed.dlt"    = { hours = 168, bytes = local.segment }
    "srdp.uc3.dlt"                    = { hours = 720, bytes = local.segment }
    "srdp.uc3.delivered"              = { hours = 168, bytes = local.segment }
  }

  # ACLs of deploy/docker/kafka-init.sh. The topic is a pattern for the Connect and CDC topics.
  acl_rules = [
    { user = "cdc-connect", topic = "hr-cdc.connect-*", permission = "admin" },
    { user = "cdc-connect", topic = "hr-cdc.public.*", permission = "readwrite" },
    { user = "cdc-reader", topic = "hr-cdc.public.*", permission = "read" },
    { user = "publisher", topic = "srdp.gold.materialized", permission = "write" },
    { user = "subscriber", topic = "srdp.gold.materialized", permission = "read" },
    { user = "uc3", topic = "srdp.gold.materialized", permission = "read" },
    { user = "uc3", topic = "srdp.uc3.dlt", permission = "readwrite" },
    { user = "uc3", topic = "srdp.uc3.delivered", permission = "write" },
    { user = "lineage", topic = "srdp.uc3.delivered", permission = "read" },
    { user = "camel-soap", topic = "srdp.hr.contract.changed", permission = "write" },
    { user = "camel-soap", topic = "srdp.hr.contract.changed.dlt", permission = "write" },
    { user = "verify", topic = "srdp.hr.contract.changed", permission = "read" },
  ]
  acls = { for r in local.acl_rules : "${r.user}|${r.topic}" => r }

  kafka_endpoint = one([for e in ovh_cloud_project_database.kafka.endpoints : e if e.component == "kafka"])
  bootstrap      = "${local.kafka_endpoint.domain}:${local.kafka_endpoint.port}"
}

data "terraform_remote_state" "padd" {
  backend = "s3"

  config = {
    bucket                      = var.state_bucket
    key                         = "integration/dev.tfstate"
    region                      = var.state_s3_region
    endpoints                   = { s3 = var.state_s3_endpoint }
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
  }
}

resource "ovh_cloud_project_database" "kafka" {
  service_name        = var.integration_service_name
  description         = "${local.name}-kafka"
  engine              = "kafka"
  version             = var.kafka_version
  plan                = "production"
  flavor              = var.kafka_flavor
  deletion_protection = false

  dynamic "nodes" {
    for_each = range(3)
    content {
      region     = "RBX"
      network_id = local.padd.network_id
      subnet_id  = local.padd.subnet_id
    }
  }

  ip_restrictions {
    description = "${local.name}-subnet"
    ip          = local.padd.subnet_cidr
  }
}

resource "ovh_cloud_project_database_user" "kafka" {
  for_each     = local.users
  service_name = var.integration_service_name
  cluster_id   = ovh_cloud_project_database.kafka.id
  engine       = "kafka"
  name         = each.key
}

resource "ovh_cloud_project_database_kafka_topic" "kafka" {
  for_each            = local.topics
  service_name        = var.integration_service_name
  cluster_id          = ovh_cloud_project_database.kafka.id
  name                = each.key
  partitions          = 1
  replication         = 3
  min_insync_replicas = 2
  retention_hours     = each.value.hours
  retention_bytes     = each.value.bytes
}

resource "ovh_cloud_project_database_kafka_acl" "kafka" {
  for_each     = local.acls
  service_name = var.integration_service_name
  cluster_id   = ovh_cloud_project_database.kafka.id
  username     = each.value.user
  topic        = each.value.topic
  permission   = each.value.permission

  depends_on = [ovh_cloud_project_database_user.kafka, ovh_cloud_project_database_kafka_topic.kafka]
}

data "ovh_cloud_project_database_kafka_user_access" "kafka" {
  for_each     = local.users
  service_name = var.integration_service_name
  cluster_id   = ovh_cloud_project_database.kafka.id
  user_id      = ovh_cloud_project_database_user.kafka[each.key].id
}

data "ovh_cloud_project_database_certificates" "kafka" {
  service_name = var.integration_service_name
  cluster_id   = ovh_cloud_project_database.kafka.id
  engine       = "kafka"
}

# One secret per user and one shared secret per domain. Every path has the fields cert and key, or bootstrap and ca-crt.
locals {
  secrets = merge(
    {
      for u in local.integration_users : "integration/kafka-${u}" => {
        okms_id = var.integration_okms_id
        data    = { cert = data.ovh_cloud_project_database_kafka_user_access.kafka[u].cert, key = data.ovh_cloud_project_database_kafka_user_access.kafka[u].key }
      }
    },
    {
      for u in local.data_users : "srdp/kafka-${u}" => {
        okms_id = var.okms_id
        data    = { cert = data.ovh_cloud_project_database_kafka_user_access.kafka[u].cert, key = data.ovh_cloud_project_database_kafka_user_access.kafka[u].key }
      }
    },
    {
      "integration/kafka" = {
        okms_id = var.integration_okms_id
        data    = { bootstrap = local.bootstrap, "ca-crt" = data.ovh_cloud_project_database_certificates.kafka.ca }
      }
      "srdp/kafka" = {
        okms_id = var.okms_id
        data    = { bootstrap = local.bootstrap, "ca-crt" = data.ovh_cloud_project_database_certificates.kafka.ca }
      }
    },
  )
}

resource "ovh_okms_secret" "kafka" {
  for_each = local.secrets
  okms_id  = each.value.okms_id
  path     = each.key
  version = {
    data = jsonencode(each.value.data)
  }
}
