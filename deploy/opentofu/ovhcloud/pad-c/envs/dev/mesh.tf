data "dns_a_record_set" "api" {
  count = var.mesh_router ? 1 : 0

  host = module.cluster.api_host
}

data "ovh_okms_secret" "router_key" {
  count = var.mesh_router ? 1 : 0

  okms_id      = var.okms_id
  path         = "mesh/router-auth-key"
  include_data = true
}

data "ovh_okms_secret" "integration_api" {
  count = var.mesh_router && var.integration_api ? 1 : 0

  okms_id      = var.okms_id
  path         = "integration/api-address"
  include_data = true
}

locals {
  ops_lb_ip = cidrhost(module.network.subnet_cidr, -2)

  mesh_routes = var.mesh_router ? concat(
    [module.network.subnet_cidr],
    [for address in one(data.dns_a_record_set.api).addrs : "${address}/32"],
    [for secret in data.ovh_okms_secret.integration_api : "${nonsensitive(jsondecode(secret.data).address)}/32"],
  ) : []
}

module "mesh_router" {
  count  = var.mesh_router ? 1 : 0
  source = "../../modules/mesh-router"

  service_name = var.service_name
  region       = local.region
  name         = "${local.name}-mesh"
  network_id   = module.network.network_id
  subnet_id    = module.network.subnet_id
  routes       = local.mesh_routes
  tag          = "tag:router-${local.env}"
  login_server = var.mesh_login_server
  auth_key     = jsondecode(one(data.ovh_okms_secret.router_key).data).auth_key
}

resource "ovh_okms_secret" "mesh_routes" {
  count = var.mesh_router ? 1 : 0

  okms_id = var.okms_id
  path    = "mesh/routes"
  version = {
    data = jsonencode({
      routes    = local.mesh_routes
      ops_lb_ip = local.ops_lb_ip
    })
  }
}
