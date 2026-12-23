# SPDX-License-Identifier: MPL-2.0
mock_provider "ovh" {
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
    condition     = length(ovh_cloud_project_database_kafka_topic.spike) == 5
    error_message = "Five topics expected."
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
