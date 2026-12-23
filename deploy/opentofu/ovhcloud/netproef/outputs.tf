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

output "probe_user_data" {
  description = "Cloud-init of the probe VM."
  value       = local.probe_user_data
  sensitive   = true
}

output "network_id" {
  description = "OpenStack ID of the trial network."
  value       = ovh_cloud_network_private_vrack.netproef.id
}

output "subnet_id" {
  description = "ID of the trial subnet."
  value       = ovh_cloud_network_private_vrack_subnet.netproef.id
}
