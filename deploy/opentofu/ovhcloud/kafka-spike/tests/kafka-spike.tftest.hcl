# SPDX-License-Identifier: MPL-2.0
mock_provider "ovh" {
  # The mock lists need every attribute of the schema; only id and name matter here.
  mock_data "ovh_cloud_instance_flavors" {
    defaults = {
      flavors = [
        for f in [["flavor-d2-2", "d2-2"], ["flavor-b3-8", "b3-8"]] : {
          id        = f[0], name = f[1], availability_zone = "", description = "", disk = 25, ephemeral = 0,
          is_public = true, location = { availability_zone = "", region = "RBX-A" }, ram = 2048,
          region    = "RBX-A", swap = 0, vcpus = 1
        }
      ]
    }
  }

  mock_data "ovh_cloud_instance_images" {
    defaults = {
      images = [
        for i in [["image-ubuntu", "Ubuntu 24.04"], ["image-debian", "Debian 12"]] : {
          id         = i[0], name = i[1], availability_zone = "", created_at = "", location = { availability_zone = "", region = "RBX-A" },
          min_disk   = 0, min_ram = 0, os_type = "linux", region = "RBX-A", size = 1, status = "active",
          updated_at = "", visibility = "public"
        }
      ]
    }
  }

  mock_resource "ovh_cloud_project_database" {
    defaults = {
      endpoints = [
        { component = "kafka", domain = "kafka.example", path = "", port = 9093, scheme = "kafka", ssl = true, ssl_mode = "", uri = "" },
        { component = "kafkaConnect", domain = "connect.example", path = "", port = 443, scheme = "https", ssl = true, ssl_mode = "", uri = "" },
        { component = "postgresql", domain = "pg.example", path = "", port = 5432, scheme = "postgresql", ssl = true, ssl_mode = "require", uri = "" },
      ]
    }
  }
}

mock_provider "dns" {
  mock_data "dns_a_record_set" {
    defaults = {
      addrs = ["192.0.2.10"]
    }
  }
}

mock_provider "random" {}

variables {
  service_name = "demo"
  client_cidr  = "198.51.100.7/32"
}

# OpenTofu 1.13 crashes in a mock plan when the Connect endpoint, and with it the
# ip_restrictions blocks, is unknown. This run puts Connect in the state first,
# so that the DNS lookup of its endpoint is known in the runs below.
run "connect_in_state" {
  command = apply

  plan_options {
    target = [ovh_cloud_project_database.connect]
  }

  assert {
    condition     = length(ovh_cloud_project_database.connect) == 1
    error_message = "Connect must exist in the state."
  }
}

run "kafka_defaults" {
  command = plan

  assert {
    condition     = ovh_cloud_project_database.kafka.engine == "kafka" && ovh_cloud_project_database.kafka.version == "4.2" && ovh_cloud_project_database.kafka.plan == "production" && ovh_cloud_project_database.kafka.flavor == "b3-8"
    error_message = "Kafka must be 4.2, production, b3-8."
  }

  assert {
    condition     = length(ovh_cloud_project_database.kafka.nodes) == 3 && alltrue([for n in ovh_cloud_project_database.kafka.nodes : n.region == "RBX"])
    error_message = "Kafka must have three nodes in RBX."
  }

  assert {
    condition     = ovh_cloud_project_database.kafka.deletion_protection == false
    error_message = "Deletion protection must be off."
  }

  assert {
    condition     = ovh_cloud_project_database.kafka.description == "srdp-hhs-kafka-spike-kafka"
    error_message = "Kafka description must carry the spike prefix."
  }

  assert {
    condition     = output.bootstrap == "kafka.example:9093"
    error_message = "bootstrap must come from the kafka endpoint."
  }
}

run "users_and_acls" {
  command = plan

  assert {
    condition     = length(ovh_cloud_project_database_user.kafka) == 4
    error_message = "Four Kafka users expected."
  }

  assert {
    condition = toset([for a in ovh_cloud_project_database_kafka_acl.spike : "${a.username} ${a.permission} ${a.topic}"]) == toset([
      "spike-connect readwrite spike.hr-cdc.public.employee",
      "spike-connect readwrite spike.hr-cdc-managed.public.employee",
      "spike-connect admin spike.connect-*",
      "spike-dagster readwrite spike.gold.events",
      "spike-camel readwrite spike.camel",
      "spike-probe readwrite spike.probe",
    ])
    error_message = "ACLs differ from the six expected rules."
  }
}

run "topics_are_replicated" {
  command = plan

  assert {
    condition = toset(keys(ovh_cloud_project_database_kafka_topic.spike)) == toset([
      "spike.gold.events",
      "spike.camel",
      "spike.probe",
      "spike.hr-cdc.public.employee",
      "spike.hr-cdc-managed.public.employee",
    ])
    error_message = "Topics differ from the five expected names."
  }

  assert {
    condition     = alltrue([for t in ovh_cloud_project_database_kafka_topic.spike : t.partitions == 1])
    error_message = "Every topic needs one partition."
  }

  assert {
    condition     = alltrue([for t in ovh_cloud_project_database_kafka_topic.spike : t.replication == 3 && t.min_insync_replicas == 2])
    error_message = "Every topic needs replication 3 and min_insync_replicas 2."
  }
}

run "version_is_validated" {
  command = plan

  variables {
    kafka_version = "3.9"
  }

  expect_failures = [var.kafka_version]
}

run "flavor_is_validated" {
  command = plan

  variables {
    kafka_flavor = "b3-4"
  }

  expect_failures = [var.kafka_flavor]
}

run "phase3_on_by_default" {
  command = apply

  assert {
    condition     = length(ovh_cloud_project_database.pg) == 1 && ovh_cloud_project_database.pg[0].engine == "postgresql" && ovh_cloud_project_database.pg[0].version == "18"
    error_message = "Phase 3 must create PostgreSQL 18."
  }

  assert {
    condition     = ovh_cloud_project_database.pg[0].plan == "essential" && ovh_cloud_project_database.pg[0].flavor == "db1-4"
    error_message = "PostgreSQL must be essential on db1-4."
  }

  assert {
    condition     = length(ovh_cloud_project_database.pg[0].nodes) == 1 && ovh_cloud_project_database.pg[0].nodes[0].region == "GRA"
    error_message = "PostgreSQL essential must have one node in GRA, because RBX has no essential plan."
  }

  assert {
    condition     = ovh_cloud_project_database.connect[0].plan == "discovery" && ovh_cloud_project_database.connect[0].flavor == "b3-8"
    error_message = "Kafka Connect must be discovery on b3-8, the smallest plan in RBX."
  }

  assert {
    condition     = ovh_cloud_project_database.connect[0].engine == "kafkaConnect" && ovh_cloud_project_database.connect[0].version == "4.3"
    error_message = "Phase 3 must create Kafka Connect 4.3."
  }

  assert {
    condition     = ovh_cloud_project_database_integration.connect[0].type == "kafkaConnect"
    error_message = "Integration type must be kafkaConnect."
  }

  assert {
    condition     = ovh_cloud_project_database_postgresql_user.cdc[0].roles == toset(["replication"])
    error_message = "The CDC user needs only the replication role."
  }

  assert {
    condition     = toset([for r in ovh_cloud_project_database.kafka.ip_restrictions : r.ip]) == toset(["198.51.100.7/32", "192.0.2.10/32"])
    error_message = "Kafka must allow the client and the Connect egress address."
  }

  assert {
    condition     = toset([for r in ovh_cloud_project_database.pg[0].ip_restrictions : r.ip]) == toset(["198.51.100.7/32", "192.0.2.10/32"])
    error_message = "PostgreSQL must allow the client and the Connect egress address."
  }
}

run "phase3_off" {
  command = plan

  variables {
    phase3 = false
  }

  assert {
    condition     = length(ovh_cloud_project_database.pg) == 0 && length(ovh_cloud_project_database.connect) == 0 && length(ovh_cloud_project_database_integration.connect) == 0
    error_message = "Phase 3 off must create no PostgreSQL, Connect or integration."
  }

  assert {
    condition     = toset([for r in ovh_cloud_project_database.kafka.ip_restrictions : r.ip]) == toset(["198.51.100.7/32"])
    error_message = "Kafka must allow only the client with phase 3 off."
  }

  assert {
    condition     = output.connect_id == null && output.pg_id == null && output.pg_host == null && output.pg_port == null && output.pg_password == null
    error_message = "Phase 3 outputs must be null with phase 3 off."
  }
}

run "fallback_off_by_default" {
  command = plan

  assert {
    condition     = length(ovh_cloud_instance.vm) == 0
    error_message = "The fallback VM must be off by default."
  }

  assert {
    condition     = output.vm_id == null && output.vm_pg_password == null
    error_message = "VM outputs must be null without the VM."
  }
}

run "fallback_vm" {
  command = apply

  variables {
    fallback_vm = true
  }

  assert {
    condition     = length(ovh_cloud_instance.vm) == 1
    error_message = "One fallback VM expected."
  }

  assert {
    condition = alltrue([
      for s in [
        "--network host",
        "wal_level=logical",
        "ufw allow from 198.51.100.7 to any port 22 proto tcp",
        "ufw allow from 198.51.100.7 to any port 5432 proto tcp",
        "ufw allow from 192.0.2.10 to any port 5432 proto tcp",
      ] : strcontains(nonsensitive(base64decode(ovh_cloud_instance.vm[0].user_data)), s)
    ])
    error_message = "The VM init must run host-networked Postgres with logical WAL and the ufw rules."
  }

  assert {
    condition     = can(yamldecode(nonsensitive(base64decode(ovh_cloud_instance.vm[0].user_data))))
    error_message = "The VM init must be valid YAML."
  }

  assert {
    condition     = trimspace(yamldecode(nonsensitive(base64decode(ovh_cloud_instance.vm[0].user_data))).write_files[0].content) == trimspace(file("${path.module}/../../../../docs/research/2026-12-23-managed-kafka-ovhcloud/source.sql"))
    error_message = "The VM init must carry source.sql unchanged."
  }
}

run "fallback_needs_phase3" {
  command = plan

  variables {
    phase3      = false
    fallback_vm = true
  }

  expect_failures = [var.fallback_vm]
}

run "egress_extra" {
  command = apply

  variables {
    connect_egress_extra = ["203.0.113.5"]
  }

  assert {
    condition     = toset([for r in ovh_cloud_project_database.kafka.ip_restrictions : r.ip]) == toset(["198.51.100.7/32", "192.0.2.10/32", "203.0.113.5/32"])
    error_message = "Kafka must allow the extra egress address."
  }

  assert {
    condition     = toset([for r in ovh_cloud_project_database.pg[0].ip_restrictions : r.ip]) == toset(["198.51.100.7/32", "192.0.2.10/32", "203.0.113.5/32"])
    error_message = "PostgreSQL must allow the extra egress address."
  }
}
