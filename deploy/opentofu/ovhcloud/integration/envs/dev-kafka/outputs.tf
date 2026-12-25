# SPDX-License-Identifier: MPL-2.0
output "bootstrap" {
  description = "Bootstrap address host:port of the Kafka cluster."
  value       = local.bootstrap
}

output "kafka_port" {
  description = "Port of the Kafka endpoint, which padd-kafka-up compares with kafka_port of integration/envs/dev."
  value       = local.kafka_endpoint.port
}

output "kafka_version" {
  description = "Version of the managed Kafka."
  value       = ovh_cloud_project_database.kafka.version
}

output "ca" {
  description = "CA certificate of the Kafka cluster."
  value       = data.ovh_cloud_project_database_certificates.kafka.ca
  sensitive   = true
}

output "verify_access" {
  description = "Client certificate and key of the user verify, for padd-soap-send."
  value = {
    cert = data.ovh_cloud_project_database_kafka_user_access.kafka["verify"].cert
    key  = data.ovh_cloud_project_database_kafka_user_access.kafka["verify"].key
  }
  sensitive = true
}
