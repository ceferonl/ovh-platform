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

output "connect_id" {
  description = "ID of the managed Kafka Connect service, null without phase 3."
  value       = one(ovh_cloud_project_database.connect[*].id)
}

output "pg_id" {
  description = "ID of the managed PostgreSQL service, null without phase 3."
  value       = one(ovh_cloud_project_database.pg[*].id)
}

output "pg_host" {
  description = "Host of the managed PostgreSQL service, null without phase 3."
  value = one([
    for e in try(ovh_cloud_project_database.pg[0].endpoints, []) : e.domain if e.component == "postgresql"
  ])
}

output "pg_port" {
  description = "Port of the managed PostgreSQL service, null without phase 3."
  value = one([
    for e in try(ovh_cloud_project_database.pg[0].endpoints, []) : e.port if e.component == "postgresql"
  ])
}

output "pg_password" {
  description = "Password of the spike_cdc user, null without phase 3."
  value       = one(ovh_cloud_project_database_postgresql_user.cdc[*].password)
  sensitive   = true
}

output "vm_id" {
  description = "ID of the fallback VM, null without it."
  value       = one(ovh_cloud_instance.vm[*].id)
}

output "vm_pg_password" {
  description = "Password of the Postgres on the fallback VM, null without it."
  value       = one(random_password.vm_pg[*].result)
  sensitive   = true
}
