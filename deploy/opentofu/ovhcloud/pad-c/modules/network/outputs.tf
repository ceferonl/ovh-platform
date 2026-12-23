output "network_id" {
  description = "OpenStack ID of the private network in the region."
  value       = ovh_cloud_network_private_vrack.this.id
}

# The gateway dependency keeps the cluster and the node pool from starting before the gateway.
output "subnet_id" {
  description = "ID of the subnet. Available after the gateway exists."
  value       = ovh_cloud_network_private_vrack_subnet.this.id

  depends_on = [ovh_cloud_gateway.this]
}

output "gateway_ip" {
  description = "External IPv4 address of the gateway, the single outbound IP."
  value       = ovh_cloud_gateway.this.current_state.external_ip
}

output "subnet_cidr" {
  description = "CIDR of the subnet for the MKS nodes."
  value       = var.subnet_cidr
}

output "integration_subnet_cidr" {
  description = "CIDR reserved for the integration cluster subnet."
  value       = var.integration_subnet_cidr
}
