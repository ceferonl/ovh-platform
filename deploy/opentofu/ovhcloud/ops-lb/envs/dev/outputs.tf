output "id" {
  description = "ID of the private ops load balancer in platform-demo."
  value       = ovh_cloud_loadbalancer.this.id
}

output "ip" {
  description = "Private VIP of the ops load balancer, the ops_lb_ip of the pad C state."
  value       = ovh_cloud_loadbalancer.this.network.ip
}

output "member_addresses" {
  description = "Sorted private IPv4 addresses of the pool members, one per dev node."
  value       = sort([for member in ovh_cloud_loadbalancer_pool_member.this : member.address])
}
