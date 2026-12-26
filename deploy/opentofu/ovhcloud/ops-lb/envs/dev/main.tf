# Temporary root: #278 removes it when the operator Traefik moves to its own design (#132).

locals {
  name = "platform-dev-ops"
  padc = data.terraform_remote_state.padc.outputs
  padd = data.terraform_remote_state.padd.outputs
  # OpenTofu does not store an output with the value null, so the key is absent without a mesh router.
  mesh_router_ip = try(local.padc.mesh_router_private_ip, null)
  # Fixed NodePort of websecure on the private Traefik of dev.
  node_port = 30444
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

data "terraform_remote_state" "padd" {
  backend = "s3"

  config = {
    bucket                      = var.state_bucket
    key                         = "integration/dev.tfstate"
    region                      = var.state_s3_region
    endpoints                   = { s3 = var.state_s3_endpoint }
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
  }
}

# A private VIP inside the demo pool of the subnet, so the load balancer gets no Floating IP.
resource "ovh_cloud_loadbalancer" "this" {
  service_name = var.integration_service_name
  region       = local.padc.region
  name         = local.name
  flavor_name  = "SMALL"

  network = {
    id        = local.padd.network_id
    subnet_id = local.padd.subnet_id
    ip        = local.padc.ops_lb_ip
  }
}

# The clients are the mesh router, which hides the laptops behind SNAT, and the nodes of the integration cluster.
# No route on the private Traefik filters on the client address, so the pool sends no PROXY header.
resource "ovh_cloud_loadbalancer_pool" "this" {
  service_name    = var.integration_service_name
  loadbalancer_id = ovh_cloud_loadbalancer.this.id
  name            = local.name
  protocol        = "TCP"
  algorithm       = "ROUND_ROBIN"

  health_monitor = {
    type        = "TCP"
    delay       = 5
    timeout     = 3
    max_retries = 3
    # The API sets this value when it is absent, and the plan then keeps a diff.
    max_retries_down = 3
  }
}

# The TCP listener passes TLS through, so Traefik keeps its own certificates.
resource "ovh_cloud_loadbalancer_listener" "this" {
  service_name    = var.integration_service_name
  loadbalancer_id = ovh_cloud_loadbalancer.this.id
  name            = local.name
  protocol        = "TCP"
  protocol_port   = 443
  default_pool_id = ovh_cloud_loadbalancer_pool.this.id
  # The mesh router serves the operators, and the monitoring agent of the integration cluster writes from integration_range.
  # The pre-destroy refresh evaluates this list also without a router, and the precondition below stops every other plan.
  # The fallback is the limited broadcast address, which is never the source of a TCP connection, so it fails closed.
  allowed_cidrs = ["${coalesce(local.mesh_router_ip, "255.255.255.255")}/32", local.padc.integration_range]
  # The API sets these versions also on a TCP listener. Without them an update fails with an inconsistent result.
  tls_versions = ["TLSv1.2", "TLSv1.3"]

  lifecycle {
    # Without the router address the listener would accept the whole network.
    precondition {
      condition     = local.mesh_router_ip != null
      error_message = "mesh_router_private_ip is missing in the pad C state: turn on the mesh router and run just padc-apply dev first."
    }
  }
}

resource "ovh_cloud_loadbalancer_pool_member" "this" {
  for_each = toset(local.padc.node_addresses)

  service_name    = var.integration_service_name
  loadbalancer_id = ovh_cloud_loadbalancer.this.id
  pool_id         = ovh_cloud_loadbalancer_pool.this.id
  name            = "${local.name}-${each.key}"
  address         = each.key
  protocol_port   = local.node_port
  subnet_id       = local.padd.subnet_id
}
