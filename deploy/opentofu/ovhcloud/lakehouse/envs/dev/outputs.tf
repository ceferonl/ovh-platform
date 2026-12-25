output "network_id" {
  description = "OpenStack ID of the private network."
  value       = module.network.network_id
}

output "region" {
  description = "OVHcloud region of the network and the cluster."
  value       = local.region
}

output "gateway_ip" {
  description = "External IPv4 address of the gateway, the single outbound IP."
  value       = module.network.gateway_ip
}

output "kubernetes_version" {
  description = "Kubernetes version of the MKS cluster."
  value       = module.cluster.kubernetes_version
}

output "subnet_cidr" {
  description = "CIDR of the subnet for the MKS nodes."
  value       = module.network.subnet_cidr
}

output "vlan_id" {
  description = "VLAN of the shared subnet in the vRack."
  value       = local.vlan_id
}

output "integration_range" {
  description = "CIDR of the top quarter of the subnet, for the integration cluster of dev."
  value       = local.integration_range
}

output "integration_gateway_ip" {
  description = "Private gateway address of the integration cluster of dev."
  value       = cidrhost(local.integration_range, 1)
}

output "integration_pool" {
  description = "Address pool of the integration cluster of dev. Its last address is the ops load balancer IP, which the load balancer in demo needs inside the pool."
  value = {
    start = cidrhost(local.integration_range, 2)
    end   = cidrhost(local.subnet_cidr, -3)
  }
}

output "node_addresses" {
  description = "Private IPv4 addresses of the dev nodes, the members of both load balancers."
  value       = local.node_addresses
}

output "api_allowed_cidrs" {
  description = "CIDR ranges that may reach the Kubernetes API server."
  value       = module.cluster.api_allowed_cidrs
}

output "kubeconfig" {
  description = "Admin kubeconfig of the MKS cluster."
  value       = module.cluster.kubeconfig
  sensitive   = true
}

output "s3_host" {
  description = "S3 endpoint without scheme, for ducklakeStorage.s3.endpoint."
  value       = module.storage.s3_host
}

output "s3_region" {
  description = "S3 region, for ducklakeStorage.s3.region."
  value       = module.storage.s3_region
}

output "ducklake_bucket" {
  description = "Bucket of the DuckLake data files, for ducklakeStorage.s3.bucket."
  value       = module.storage.ducklake_bucket
}

output "ducklake_writer_access_key_id" {
  description = "key-id in the Secret srdp-ducklake-s3-writer."
  value       = module.storage.ducklake_writer_access_key_id
  sensitive   = true
}

output "ducklake_writer_secret_access_key" {
  description = "secret in the Secret srdp-ducklake-s3-writer."
  value       = module.storage.ducklake_writer_secret_access_key
  sensitive   = true
}

output "ducklake_reader_access_key_id" {
  description = "key-id in the Secret srdp-ducklake-s3-reader."
  value       = module.storage.ducklake_reader_access_key_id
  sensitive   = true
}

output "ducklake_reader_secret_access_key" {
  description = "secret in the Secret srdp-ducklake-s3-reader."
  value       = module.storage.ducklake_reader_secret_access_key
  sensitive   = true
}

output "lake_bucket" {
  description = "Bucket of the lake data files with a key per service."
  value       = module.storage_per_service.bucket
}

output "lake_prefix" {
  description = "Prefix of the lake data files, for ducklakeStorage.s3.prefix."
  value       = "dev"
}

output "lake_services" {
  description = "Layers and write right of each service."
  value       = module.storage_per_service.services
}

output "lake_service_secrets" {
  description = "Secret Manager path of each service to its key-id and secret."
  value = {
    for name, key in module.storage_per_service.service_keys : "srdp/srdp-ducklake-s3-${name}" => key
  }
  sensitive = true
}

output "lake_owner_access_key_id" {
  description = "Access key ID of the lake bucket owner."
  value       = module.storage_per_service.owner_access_key_id
  sensitive   = true
}

output "lake_owner_secret_access_key" {
  description = "Secret access key of the lake bucket owner."
  value       = module.storage_per_service.owner_secret_access_key
  sensitive   = true
}

output "mesh_routes" {
  description = "CIDRs that the mesh router advertises, empty without mesh_router."
  value       = local.mesh_routes
}

output "ops_lb_ip" {
  description = "Fixed IPv4 address of the private operations load balancer."
  value       = local.ops_lb_ip
}

output "mesh_router_private_ip" {
  description = "Private IPv4 address of the mesh router, null without mesh_router."
  value       = one(module.mesh_router[*].private_ip)
}

output "postgres_host" {
  description = "Private host of the managed PostgreSQL, for the external Postgres values."
  value       = module.postgres.host
}

output "postgres_port" {
  description = "Port of the managed PostgreSQL."
  value       = module.postgres.port
}

output "postgres_admin_user" {
  description = "Admin role of the managed PostgreSQL, for the Secret srdp-postgres."
  value       = module.postgres.admin_user
}

output "postgres_admin_password" {
  description = "Admin password of the managed PostgreSQL, for the Secret srdp-postgres."
  value       = module.postgres.admin_password
  sensitive   = true
}

output "postgres_ca_certificate" {
  description = "CA certificate of the managed PostgreSQL."
  value       = module.postgres.ca_certificate
}

output "postgres_network_type" {
  description = "Network type of the managed PostgreSQL, private when it sits on the subnet."
  value       = module.postgres.network_type
}

output "okms_secrets" {
  description = "Secret Manager path to the data of that secret, for just padc-secrets."
  value = merge(module.secrets.secrets, {
    "srdp/srdp-hr-cdc" = { password = ovh_cloud_project_database_postgresql_user.hr_cdc.password }
    }, {
    for path in var.mesh_router ? ["mesh/routes"] : [] : path => {
      routes    = local.mesh_routes
      ops_lb_ip = local.ops_lb_ip
    }
  })
  sensitive = true
}

output "public_lb_id" {
  description = "ID of the public load balancer."
  value       = module.public_lb.id
}

output "public_lb_floating_ip" {
  description = "Public IPv4 address of the public load balancer."
  value       = module.public_lb.floating_ip
}
