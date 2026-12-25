locals {
  name = "platform-dev"
  padc = data.terraform_remote_state.padc.outputs
  kube = module.cluster.kubeconfig_attributes
}

data "terraform_remote_state" "padc" {
  backend = "s3"

  config = {
    bucket                      = var.state_bucket
    key                         = "lakehouse/dev.tfstate"
    region                      = var.state_s3_region
    endpoints                   = { s3 = var.state_s3_endpoint }
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
  }
}

provider "helm" {
  kubernetes = {
    host                   = local.kube.host
    client_certificate     = base64decode(local.kube.client_certificate)
    client_key             = base64decode(local.kube.client_key)
    cluster_ca_certificate = base64decode(local.kube.cluster_ca_certificate)
  }
}

provider "kubernetes" {
  host                   = local.kube.host
  client_certificate     = base64decode(local.kube.client_certificate)
  client_key             = base64decode(local.kube.client_key)
  cluster_ca_certificate = base64decode(local.kube.cluster_ca_certificate)
}

# The network of platform-demo on VLAN 10 of the vRack of dev (ADR 0023). The subnet has the CIDR of dev and a pool that dev does not hand out.
resource "ovh_cloud_network_private_vrack" "integration" {
  service_name = var.integration_service_name
  region       = local.padc.region
  name         = "${local.name}-integration"
  vlan_id      = local.padc.vlan_id
}

resource "ovh_cloud_network_private_vrack_subnet" "integration" {
  service_name     = var.integration_service_name
  region           = local.padc.region
  network_id       = ovh_cloud_network_private_vrack.integration.id
  name             = "${local.name}-integration"
  cidr             = local.padc.subnet_cidr
  dhcp_enabled     = true
  gateway_ip       = local.padc.integration_gateway_ip
  allocation_pools = [local.padc.integration_pool]
}

# NAT and an own outbound IP, separate from the gateway of pad C.
resource "ovh_cloud_gateway" "integration" {
  service_name = var.integration_service_name
  region       = local.padc.region
  name         = "${local.name}-integration"
  subnet_ids   = [ovh_cloud_network_private_vrack_subnet.integration.id]

  external_gateway = {
    enabled = true
    model   = "S"
  }
}

module "cluster" {
  source = "../../../lakehouse/modules/cluster"

  service_name = var.integration_service_name
  region       = local.padc.region
  name         = "${local.name}-integration"
  kube_version = local.padc.kubernetes_version
  network_id   = ovh_cloud_network_private_vrack.integration.id
  subnet_id    = ovh_cloud_network_private_vrack_subnet.integration.id
  api_allowed_cidrs = compact([
    "${data.terraform_remote_state.padc.outputs.gateway_ip}/32",
    "${ovh_cloud_gateway.integration.current_state.external_ip}/32",
    var.atlantis_cidr,
    var.break_glass_cidr,
  ])

  nodepool = {
    flavor        = "b3-8"
    min_nodes     = 1
    desired_nodes = 1
    max_nodes     = 2
  }

  # The nodes need the gateway as default route before they start.
  depends_on = [ovh_cloud_gateway.integration]
}

module "flux" {
  source = "../../../lakehouse/modules/flux"

  git_url        = var.git_url
  git_branch     = var.git_branch
  eso_okms_token = var.integration_eso_okms_token

  kustomizations = [
    { name = "infra", path = "deploy/gitops/clusters/ovhcloud/integration-dev/infra", wait = true },
    { name = "config", path = "deploy/gitops/clusters/ovhcloud/integration-dev/config", depends_on = ["infra"], wait = true },
    { name = "network", path = "deploy/gitops/clusters/ovhcloud/integration-dev/network", depends_on = ["config"],
    substitute_from = [{ kind = "Secret", name = "integration-network" }] },
    { name = "apps", path = "deploy/gitops/clusters/ovhcloud/integration-dev/apps", depends_on = ["network"] },
    { name = "monitoring", path = "deploy/gitops/clusters/ovhcloud/integration-dev/monitoring", depends_on = ["config"],
    substitute_from = [{ kind = "Secret", name = "integration-network" }] },
  ]

  # The controllers need a node to run on.
  depends_on = [module.cluster]
}

# The integration leaf reads both CIDRs through External Secrets, as Flux variables of the network Kustomization.
# ops-lb-ip is the address to which the monitoring agent of the integration cluster writes its metrics.
resource "ovh_okms_secret" "network" {
  okms_id = var.integration_okms_id
  path    = "integration/network"
  version = {
    data = jsonencode({
      "data-subnet-cidr"        = local.padc.subnet_cidr
      "integration-subnet-cidr" = local.padc.integration_range
      "postgres-port"           = tostring(local.padc.postgres_port)
      "kafka-port"              = tostring(var.kafka_port)
      "ops-lb-ip"               = local.padc.ops_lb_ip
    })
  }
}

resource "ovh_okms_secret" "postgres" {
  okms_id = var.integration_okms_id
  path    = "integration/postgres"
  version = {
    data = jsonencode({
      host     = local.padc.postgres_host
      port     = local.padc.postgres_port
      "ca-crt" = local.padc.postgres_ca_certificate
    })
  }
}

data "dns_a_record_set" "api" {
  host = module.cluster.api_host
}

# Not secret: the mesh router of pad C reads it to route the API of the integration cluster.
resource "ovh_okms_secret" "api_address" {
  okms_id = var.okms_id
  path    = "integration/api-address"
  version = {
    data = jsonencode({
      address = sort(data.dns_a_record_set.api.addrs)[0]
    })
  }
}
