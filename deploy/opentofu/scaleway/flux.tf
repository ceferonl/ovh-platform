# Flux from the community Helm charts, in the shape of lakehouse/modules/flux.
#   - flux2               : the controllers
#   - flux2-sync          : the GitRepository flux2-sync, without a Kustomization
#   - flux-kustomizations : the local chart of pad C, one named Kustomization per folder of the leaf

locals {
  kube = scaleway_k8s_cluster.srdp.kubeconfig[0]
}

provider "helm" {
  kubernetes = {
    host                   = local.kube.host
    token                  = local.kube.token
    cluster_ca_certificate = base64decode(local.kube.cluster_ca_certificate)
  }
}

provider "kubernetes" {
  host                   = local.kube.host
  token                  = local.kube.token
  cluster_ca_certificate = base64decode(local.kube.cluster_ca_certificate)
}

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

  # The controllers need a node to run on, and tofu needs the ACL that admits the operator.
  depends_on = [scaleway_k8s_pool.default, scaleway_k8s_acl.srdp]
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
  name      = "flux-kustomizations"
  namespace = "flux-system"
  chart     = "${path.module}/../ovhcloud/lakehouse/modules/flux/chart"

  # apps substitutes from cluster-vars, and External Secrets reads scaleway-eso-key.
  depends_on = [helm_release.sync, kubernetes_config_map_v1.cluster_vars, kubernetes_secret_v1.scaleway_eso_key]

  values = [yamlencode({
    source   = "flux2-sync"
    interval = var.sync_interval
    kustomizations = [
      {
        name = "infra"
        path = "deploy/gitops/clusters/scaleway/lakehouse/infra"
        wait = true
      },
      {
        name            = "apps"
        path            = "deploy/gitops/clusters/scaleway/lakehouse/apps"
        depends_on      = ["infra"]
        substitute_from = [{ kind = "ConfigMap", name = "cluster-vars" }]
      },
    ]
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

resource "kubernetes_secret_v1" "scaleway_eso_key" {
  metadata {
    name      = "scaleway-eso-key"
    namespace = kubernetes_namespace_v1.external_secrets.metadata[0].name
  }

  data = {
    access-key = scaleway_iam_api_key.eso.access_key
    secret-key = scaleway_iam_api_key.eso.secret_key
  }

  depends_on = [helm_release.flux]
}

resource "kubernetes_config_map_v1" "cluster_vars" {
  metadata {
    name      = "cluster-vars"
    namespace = "flux-system"
  }

  # The id of scaleway_lb_ip is <zone>/<uuid>, and the cloud controller annotation takes the bare uuid.
  # The cloud controller makes the load balancer in LB_ZONE, the zone of that IP.
  data = {
    SRDP_DOMAIN    = local.domain
    SCW_PROJECT_ID = var.project_id
    SCW_REGION     = var.region
    LB_IP_ID       = basename(scaleway_lb_ip.traefik.id)
    LB_ZONE        = scaleway_lb_ip.traefik.zone
  }

  depends_on = [helm_release.flux]
}
