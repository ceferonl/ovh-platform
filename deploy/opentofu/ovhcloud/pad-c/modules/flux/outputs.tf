output "kustomization_names" {
  description = "Names of the Flux Kustomizations in flux-system."
  value       = [for k in var.kustomizations : k.name]
}
