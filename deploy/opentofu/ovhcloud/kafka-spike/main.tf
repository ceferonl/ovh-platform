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

  # The smallest Connect plan and the essential PostgreSQL region that availability showed on 2026-12-23.
  connect_plan   = "discovery"
  connect_flavor = "b3-8"
  pg_region      = "GRA"
  vm_region      = "RBX-A"

  # Outbound addresses of managed Kafka Connect: DNS of its endpoint plus measured extras.
  connect_egress = var.phase3 ? sort(distinct(concat(data.dns_a_record_set.connect[0].addrs, var.connect_egress_extra))) : []
}
