# SPDX-License-Identifier: MPL-2.0
mock_provider "ovh" {
  mock_resource "ovh_cloud_project_database" {
    defaults = {
      endpoints = [
        { component = "kafka", domain = "kafka.example", path = "", port = 9093, scheme = "kafka", ssl = true, ssl_mode = "", uri = "" },
      ]
    }
  }
}

override_data {
  target = data.terraform_remote_state.padd
  values = {
    outputs = {
      network_id  = "net-1"
      subnet_id   = "sub-1"
      subnet_cidr = "10.10.0.0/20"
    }
  }
}

variables {
  integration_service_name = "demo"
  okms_id                  = "okms-data"
  integration_okms_id      = "okms-integration"
  state_bucket             = "state"
  state_s3_region          = "gra"
  state_s3_endpoint        = "https://s3.example"
}

run "kafka_on_private_network" {
  command = plan

  assert {
    condition = (
      ovh_cloud_project_database.kafka.service_name == var.integration_service_name
      && ovh_cloud_project_database.kafka.engine == "kafka"
      && ovh_cloud_project_database.kafka.plan == "production"
      && ovh_cloud_project_database.kafka.deletion_protection == false
    )
    error_message = "The Kafka service must be a production Kafka without deletion protection in the demo project."
  }

  assert {
    condition = (
      length(ovh_cloud_project_database.kafka.nodes) == 3
      && alltrue([
        for n in ovh_cloud_project_database.kafka.nodes : n.network_id == "net-1" && n.subnet_id == "sub-1"
      ])
    )
    error_message = "Kafka needs three nodes on the network and subnet of pad-d/envs/dev."
  }

  assert {
    condition     = [for r in ovh_cloud_project_database.kafka.ip_restrictions : r.ip] == ["10.10.0.0/20"]
    error_message = "The only IP restriction must be the shared subnet CIDR."
  }

  assert {
    condition     = toset(keys(ovh_cloud_project_database_user.kafka)) == toset(["cdc-connect", "cdc-reader", "publisher", "lineage", "uc3", "camel-soap", "verify"])
    error_message = "The Kafka users must be the seven users with a client in dev."
  }

  assert {
    condition = toset(keys(ovh_cloud_project_database_kafka_acl.kafka)) == toset([
      "cdc-connect|hr-cdc.connect-*", "cdc-connect|hr-cdc.public.*", "cdc-reader|hr-cdc.public.*",
      "publisher|srdp.gold.materialized", "uc3|srdp.gold.materialized", "uc3|srdp.uc3.dlt",
      "uc3|srdp.uc3.delivered", "lineage|srdp.uc3.delivered", "camel-soap|srdp.hr.contract.changed",
      "camel-soap|srdp.hr.contract.changed.dlt", "verify|srdp.hr.contract.changed",
    ])
    error_message = "The ACLs must be the eleven rules of hhs-kafka-init.sh."
  }

  assert {
    condition = alltrue([
      for s in values(ovh_okms_secret.kafka) :
      (s.okms_id == var.okms_id && startswith(s.path, "srdp/hhs-kafka"))
      || (s.okms_id == var.integration_okms_id && startswith(s.path, "integration/kafka"))
    ])
    error_message = "Each OKMS secret must sit in the domain that matches its path."
  }
}
