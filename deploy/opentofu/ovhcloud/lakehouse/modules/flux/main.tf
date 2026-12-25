# Flux from the community Helm charts. Helm only, so `tofu plan` does not
# reach the API server before the cluster exists.
#   - flux2               : the controllers
#   - flux2-sync          : the GitRepository flux2-sync, without a Kustomization
#   - flux-kustomizations : the local chart, one named Kustomization per item of var.kustomizations

resource "helm_release" "flux" {
  name             = "flux2"
  namespace        = "flux-system"
  create_namespace = true
  repository       = "https://fluxcd-community.github.io/helm-charts"
  chart            = "flux2"
  version          = var.flux_version

  # The upstream source-controller manifest sets TUF_ROOT, the community chart does not.
  # Cosign keyless verification writes its trusted root there, and only /tmp is writable.
  values = [yamlencode({
    sourceController = {
      extraEnv = [{ name = "TUF_ROOT", value = "/tmp/.sigstore" }]
    }
  })]
}

resource "helm_release" "sync" {
  name       = "flux2-sync"
  namespace  = "flux-system"
  repository = "https://fluxcd-community.github.io/helm-charts"
  chart      = "flux2-sync"
  version    = var.sync_version
  depends_on = [helm_release.flux]

  # A null kustomization drops the Kustomization that the chart makes by default.
  values = [yamlencode({ kustomization = null })]

  set = [
    { name = "gitRepository.spec.url", value = var.git_url },
    { name = "gitRepository.spec.ref.branch", value = var.git_branch },
    { name = "gitRepository.spec.interval", value = var.sync_interval },
  ]
}

resource "helm_release" "kustomizations" {
  name       = "flux-kustomizations"
  namespace  = "flux-system"
  chart      = "${path.module}/chart"
  depends_on = [helm_release.sync]

  values = [yamlencode({
    source         = "flux2-sync"
    interval       = var.sync_interval
    kustomizations = var.kustomizations
  })]
}

resource "kubernetes_namespace_v1" "external_secrets" {
  metadata {
    name = "external-secrets"
  }

  # Flux applies the same Namespace from platform/base. The dependency on
  # flux2 makes destroy remove the Namespace while the controllers still run.
  depends_on = [helm_release.flux]

  lifecycle {
    ignore_changes = [metadata[0].labels, metadata[0].annotations]
  }
}

resource "kubernetes_secret_v1" "eso_okms_token" {
  metadata {
    name      = "ovh-okms-token"
    namespace = kubernetes_namespace_v1.external_secrets.metadata[0].name
  }

  data = {
    token = var.eso_okms_token
  }

  depends_on = [helm_release.flux]
}
