output "secrets" {
  value       = { for name, data in local.data : "srdp/${name}" => data }
  sensitive   = true
  description = "Secret Manager path to the data of that secret, for just padc-secrets."
}
