output "secrets" {
  value       = { for name, path in local.paths : path => local.data[name] }
  sensitive   = true
  description = "Secret Manager path to the data of that secret, for just padc-secrets."
}
