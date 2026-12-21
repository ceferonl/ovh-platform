# Flux from the community Helm charts. Helm only, so `tofu plan` does not
# reach the API server before the cluster exists.
#   - flux2      : the controllers
#   - flux2-sync : a GitRepository and a Kustomization for one leaf

locals {
  flux_path = "deploy/gitops/clusters/ovhcloud/prod"
  kube      = ovh_cloud_project_kube.srdp.kubeconfig_attributes[0]
}

provider "helm" {
  kubernetes = {
    host                   = local.kube.host
    client_certificate     = base64decode(local.kube.client_certificate)
    client_key             = base64decode(local.kube.client_key)
    cluster_ca_certificate = base64decode(local.kube.cluster_ca_certificate)
  }
}

resource "helm_release" "flux" {
  name             = "flux2"
  namespace        = "flux-system"
  create_namespace = true
  repository       = "https://fluxcd-community.github.io/helm-charts"
  chart            = "flux2"
  version          = var.flux_version

  # The controllers need a node to run on.
  depends_on = [ovh_cloud_project_kube_nodepool.default]
}

resource "helm_release" "sync" {
  name       = "flux2-sync"
  namespace  = "flux-system"
  repository = "https://fluxcd-community.github.io/helm-charts"
  chart      = "flux2-sync"
  version    = var.sync_version
  depends_on = [helm_release.flux]

  set = [
    { name = "gitRepository.spec.url", value = var.git_url },
    { name = "gitRepository.spec.ref.branch", value = var.git_branch },
    { name = "gitRepository.spec.interval", value = var.sync_interval },
    { name = "kustomization.spec.path", value = "./${local.flux_path}" },
    { name = "kustomization.spec.interval", value = var.sync_interval },
    { name = "kustomization.spec.prune", value = "true" },
  ]
}
