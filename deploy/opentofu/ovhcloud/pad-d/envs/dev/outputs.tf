output "kubernetes_version" {
  description = "Kubernetes version of the integration cluster, the same as the data cluster."
  value       = module.cluster.kubernetes_version
}

output "gateway_ip" {
  description = "External IPv4 address of the integration gateway, the single outbound IP of the integration cluster."
  value       = ovh_cloud_gateway.integration.current_state.external_ip
}

output "network_id" {
  description = "OpenStack ID of the network in srdp-hhs-demo, for the ops load balancer and the Kafka root."
  value       = ovh_cloud_network_private_vrack.integration.id
}

output "subnet_id" {
  description = "ID of the subnet in srdp-hhs-demo, for the ops load balancer and the Kafka root."
  value       = ovh_cloud_network_private_vrack_subnet.integration.id
}

output "subnet_cidr" {
  description = "CIDR of the integration subnet in srdp-hhs-demo, the shared CIDR of dev from the pad C state."
  value       = ovh_cloud_network_private_vrack_subnet.integration.cidr
}

output "kafka_port" {
  description = "Port that the policy allow-kafka opens, which padd-kafka-up compares with the port of Kafka."
  value       = var.kafka_port
}

output "api_allowed_cidrs" {
  description = "CIDR ranges that may reach the Kubernetes API server of the integration cluster."
  value       = module.cluster.api_allowed_cidrs
}

output "kubeconfig" {
  description = "Admin kubeconfig of the integration cluster."
  value       = module.cluster.kubeconfig
  sensitive   = true
}
