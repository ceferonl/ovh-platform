output "vm_id" {
  description = "ID of the probe VM, or null before stage 1."
  value       = one(ovh_cloud_instance.probe[*].id)
}

output "console_username" {
  description = "OpenStack user name of the console reader, or null before stage 1."
  value       = one(ovh_cloud_project_user.console[*].username)
  sensitive   = true
}

output "console_password" {
  description = "OpenStack password of the console reader, or null before stage 1."
  value       = one(ovh_cloud_project_user.console[*].password)
  sensitive   = true
}

output "gateway_external_ip" {
  description = "External IPv4 address of the trial gateway, or null before stage 3."
  value       = one(ovh_cloud_gateway.netproef[*].current_state.external_ip)
}
