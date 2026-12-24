output "kubeconfig" {
  description = "Kubeconfig of the Kapsule cluster, written by just scaleway-up."
  value       = scaleway_k8s_cluster.srdp.kubeconfig[0].config_file
  sensitive   = true
}

output "kubernetes_version" {
  description = "Kubernetes version of the Kapsule cluster."
  value       = scaleway_k8s_cluster.srdp.version
}

output "postgres_version" {
  description = "Engine of the Managed Database for PostgreSQL."
  value       = scaleway_rdb_instance.postgres.engine
}

output "domain" {
  description = "sslip.io domain of the Traefik load balancer IP, global.domain of the chart."
  value       = local.domain
}

output "ducklake_bucket" {
  description = "Bucket of the DuckLake data files, ducklake-bucket in the Secret srdp-chart-values."
  value       = scaleway_object_bucket.ducklake.name
}

output "region" {
  description = "Scaleway region of the stack."
  value       = var.region
}
