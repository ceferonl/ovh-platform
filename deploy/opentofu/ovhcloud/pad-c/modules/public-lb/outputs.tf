output "id" {
  description = "ID of the load balancer, for the annotation loadbalancer.openstack.org/load-balancer-id."
  value       = ovh_cloud_loadbalancer.this.id
}

output "floating_ip" {
  description = "Public IPv4 address of the load balancer."
  value       = ovh_cloud_floating_ip.this.id
}

output "vip_address" {
  description = "Private IPv4 address of the load balancer on the subnet."
  value       = one([for a in ovh_cloud_loadbalancer.this.current_state.network.addresses : a.ip if a.type == "FIXED"])
}
