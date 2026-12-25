# The workflow `Atlantis plan` plans this root after green CI on a pull request that changes it (#379, #398).
# Address plan of #274: dev hands out the lower three quarters, the integration cluster of dev in platform-demo the top quarter.
locals {
  name              = "platform-dev"
  region            = "RBX-A"
  kube              = module.cluster.kubeconfig_attributes
  subnet_cidr       = "10.10.0.0/20"
  vlan_id           = 10
  integration_range = cidrsubnet(local.subnet_cidr, 2, 3)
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

module "network" {
  source = "../../modules/network"

  service_name = var.service_name
  region       = local.region
  vrack_id     = var.vrack_id
  vlan_id      = local.vlan_id
  name         = local.name
  subnet_cidr  = local.subnet_cidr
  allocation_pool = {
    start = cidrhost(local.subnet_cidr, 2)
    end   = cidrhost(cidrsubnet(local.subnet_cidr, 2, 2), -2)
  }
}

module "cluster" {
  source = "../../modules/cluster"

  service_name = var.service_name
  region       = local.region
  name         = local.name
  network_id   = module.network.network_id
  subnet_id    = module.network.subnet_id
  api_allowed_cidrs = compact([
    "${module.network.gateway_ip}/32",
    var.atlantis_cidr,
    var.break_glass_cidr,
  ])

  nodepool = {
    flavor        = "b3-8"
    min_nodes     = 1
    desired_nodes = 2
    max_nodes     = 3
  }
}

# The autoscaler changes the nodes. A new apply updates the members.
data "kubernetes_nodes" "all" {}

locals {
  node_addresses = sort(flatten([
    for node in data.kubernetes_nodes.all.nodes : [
      for address in node.status[0].addresses : address.address if address.type == "InternalIP"
    ]
  ]))
}

# The cluster has no public networking, so the cloud controller makes only private load balancers.
module "public_lb" {
  source = "../../modules/public-lb"

  service_name   = var.service_name
  region         = local.region
  name           = "${local.name}-public"
  network_id     = module.network.network_id
  subnet_id      = module.network.subnet_id
  node_addresses = local.node_addresses
}

# TODO(#388): remove after the switch to module.storage_per_service. A new prefix or owner replaces the live bucket.
module "storage" {
  source = "../../modules/storage"

  service_name   = var.service_name
  storage_region = "RBX"
  name_prefix    = "srdp-hhs-dev"
}

module "storage_per_service" {
  source = "../../modules/storage-per-service"

  service_name   = var.service_name
  storage_region = "RBX"
  name_prefix    = local.name
  lake_prefix    = "dev"
}

module "postgres" {
  source = "../../modules/postgres"

  service_name  = var.service_name
  region        = "RBX"
  name          = local.name
  network_id    = module.network.network_id
  subnet_id     = module.network.subnet_id
  plan          = "discovery"
  flavor        = "b3-4"
  allowed_cidrs = [module.network.subnet_cidr]

  # dev is rebuilt by destroy and apply (#230).
  deletion_protection = false
}

# Debezium of the integration cluster reads the HR source with this role (#105).
resource "ovh_cloud_project_database_postgresql_user" "hr_cdc" {
  service_name = var.service_name
  cluster_id   = module.postgres.cluster_id
  name         = "hr_cdc"
  roles        = ["replication"]
}

removed {
  from = module.secrets.ovh_okms_secret.this

  lifecycle {
    destroy = false
  }
}

removed {
  from = ovh_okms_secret.mesh_routes

  lifecycle {
    destroy = false
  }
}

module "secrets" {
  source = "../../modules/secrets"

  postgres = {
    admin_user     = module.postgres.admin_user
    admin_password = module.postgres.admin_password
    host           = module.postgres.host
    ca_certificate = module.postgres.ca_certificate
  }
  ducklake_s3 = {
    writer_access_key_id     = module.storage.ducklake_writer_access_key_id
    writer_secret_access_key = module.storage.ducklake_writer_secret_access_key
    reader_access_key_id     = module.storage.ducklake_reader_access_key_id
    reader_secret_access_key = module.storage.ducklake_reader_secret_access_key
  }
  chart_values = {
    postgres_host      = module.postgres.host
    postgres_port      = module.postgres.port
    s3_host            = module.storage.s3_host
    s3_region          = module.storage.s3_region
    ducklake_bucket    = module.storage_per_service.bucket
    public_ip          = module.public_lb.floating_ip
    subnet_cidr        = module.network.subnet_cidr
    ops_lb_ip          = local.ops_lb_ip
    ops_lb_source_cidr = local.integration_range
  }
}

module "flux" {
  source = "../../modules/flux"

  git_url        = var.git_url
  git_branch     = var.git_branch
  eso_okms_token = var.eso_okms_token

  kustomizations = [
    { name = "infra", path = "deploy/gitops/clusters/ovhcloud/dev/infra", wait = true },
    { name = "apps", path = "deploy/gitops/clusters/ovhcloud/dev/apps", depends_on = ["infra"] },
  ]

  # The controllers need a node to run on.
  depends_on = [module.cluster]
}
