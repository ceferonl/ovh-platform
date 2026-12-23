output "private_ip" {
  description = "Private IPv4 address of the router."
  value       = one([for a in flatten([for n in ovh_cloud_instance.this.current_state.networks : n.addresses]) : a.ip if a.version == 4])
}

output "instance_id" {
  description = "ID of the router instance."
  value       = ovh_cloud_instance.this.id
}
