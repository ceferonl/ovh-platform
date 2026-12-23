# SPDX-License-Identifier: MPL-2.0
output "kafka_id" {
  description = "ID of the managed Kafka cluster."
  value       = ovh_cloud_project_database.kafka.id
}

output "bootstrap" {
  description = "Bootstrap address host:port of the Kafka cluster."
  value = one([
    for e in ovh_cloud_project_database.kafka.endpoints : "${e.domain}:${e.port}" if e.component == "kafka"
  ])
}

output "ca" {
  description = "CA certificate of the Kafka cluster."
  value       = data.ovh_cloud_project_database_certificates.kafka.ca
  sensitive   = true
}

output "user_access" {
  description = "Client certificate and key per Kafka user."
  value = {
    for u, a in data.ovh_cloud_project_database_kafka_user_access.kafka : u => { cert = a.cert, key = a.key }
  }
  sensitive = true
}
