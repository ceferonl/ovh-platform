output "cluster_id" {
  description = "ID of the database service, for a user outside this module."
  value       = ovh_cloud_project_database.this.id
}

output "host" {
  description = "Private host name of the PostgreSQL endpoint."
  value       = one([for e in ovh_cloud_project_database.this.endpoints : e.domain if e.component == "postgresql"])
}

output "port" {
  description = "Port of the PostgreSQL endpoint."
  value       = one([for e in ovh_cloud_project_database.this.endpoints : e.port if e.component == "postgresql"])
}

output "admin_user" {
  description = "Name of the admin role."
  value       = ovh_cloud_project_database_postgresql_user.admin.name
}

output "admin_password" {
  description = "Password of the admin role."
  value       = ovh_cloud_project_database_postgresql_user.admin.password
  sensitive   = true
}

output "ca_certificate" {
  description = "CA certificate of the database service, for sslmode=verify-full."
  value       = data.ovh_cloud_project_database_certificates.this.ca
}

output "network_type" {
  description = "Network type of the service, private when the nodes sit on the subnet."
  value       = ovh_cloud_project_database.this.network_type
}
