# SPDX-License-Identifier: MPL-2.0
locals {
  prefix = "srdp-hhs-kafka-spike"

  users = toset(["spike-connect", "spike-dagster", "spike-camel", "spike-probe"])

  topics = toset([
    "spike.gold.events",
    "spike.camel",
    "spike.probe",
    "spike.hr-cdc.public.employee",
    "spike.hr-cdc-managed.public.employee",
  ])

  acl_rules = [
    { username = "spike-connect", topic = "spike.hr-cdc.public.employee", permission = "readwrite" },
    { username = "spike-connect", topic = "spike.hr-cdc-managed.public.employee", permission = "readwrite" },
    { username = "spike-connect", topic = "spike.connect-*", permission = "admin" },
    { username = "spike-dagster", topic = "spike.gold.events", permission = "readwrite" },
    { username = "spike-camel", topic = "spike.camel", permission = "readwrite" },
    { username = "spike-probe", topic = "spike.probe", permission = "readwrite" },
  ]

  acls = { for r in local.acl_rules : "${r.username}/${r.topic}" => r }

  # Outbound addresses of managed Kafka Connect, filled in by phase3.tf.
  connect_egress = []
}
