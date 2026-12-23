locals {
  name   = "srdp-hhs-stage"
  region = "RBX-A"
}

module "network" {
  source = "../../modules/network"

  service_name            = var.service_name
  region                  = local.region
  vrack_id                = var.vrack_id
  vlan_id                 = 20
  name                    = local.name
  subnet_cidr             = "10.20.0.0/20"
  integration_subnet_cidr = "10.20.16.0/20"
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

module "storage" {
  source = "../../modules/storage"

  service_name   = var.service_name
  storage_region = "RBX"
  name_prefix    = local.name
}

module "postgres" {
  source = "../../modules/postgres"

  service_name = var.service_name
  region       = "RBX"
  name         = local.name
  network_id   = module.network.network_id
  subnet_id    = module.network.subnet_id
  plan         = "discovery"
  flavor       = "b3-4"
  allowed_cidrs = compact([
    module.network.subnet_cidr,
    var.postgres_allow_integration_subnet ? module.network.integration_subnet_cidr : "",
  ])
  # Remove after verification (spec 6.5, C14).
  deletion_protection = false
}
