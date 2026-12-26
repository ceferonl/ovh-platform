locals {
  # Listener port to the fixed NodePort of the public Traefik (values.yaml of the chart).
  node_ports = { "80" = 30080, "443" = 30443 }
  members = {
    for pair in setproduct(keys(local.node_ports), var.node_addresses) : "${pair[0]}-${pair[1]}" => {
      port    = pair[0]
      address = pair[1]
    }
  }
}

# A separate resource, so the address outlives a new load balancer and DNS stays valid.
resource "ovh_cloud_floating_ip" "this" {
  service_name = var.service_name
  region       = var.region
  description  = var.name
}

# On a cluster without public networking the cloud controller of MKS makes only internal load balancers,
# and an internal Service cannot share this one. So OpenTofu owns the listeners, the pools and the members.
resource "ovh_cloud_loadbalancer" "this" {
  service_name = var.service_name
  region       = var.region
  name         = var.name
  flavor_name  = var.flavor

  network = {
    id        = var.network_id
    subnet_id = var.subnet_id
    # An address outside the subnet is a Floating IP, which OVHcloud attaches to the VIP port.
    ip = ovh_cloud_floating_ip.this.id
  }
}

# TCP listeners pass TLS through, so Traefik keeps its own certificates.
# The pools put a PROXY v2 header in front, so Traefik sees the address of the client.
resource "ovh_cloud_loadbalancer_pool" "this" {
  for_each = local.node_ports

  service_name    = var.service_name
  loadbalancer_id = ovh_cloud_loadbalancer.this.id
  name            = "${var.name}-${each.key}"
  protocol        = "PROXYV2"
  algorithm       = "ROUND_ROBIN"

  health_monitor = {
    type        = "TCP"
    delay       = 5
    timeout     = 3
    max_retries = 3
    # The API sets this value when it is absent, and the plan then replaces every member.
    max_retries_down = 3
  }
}

resource "ovh_cloud_loadbalancer_listener" "this" {
  for_each = local.node_ports

  service_name    = var.service_name
  loadbalancer_id = ovh_cloud_loadbalancer.this.id
  name            = "${var.name}-${each.key}"
  protocol        = "TCP"
  protocol_port   = tonumber(each.key)
  default_pool_id = ovh_cloud_loadbalancer_pool.this[each.key].id
  # The API sets these versions also on a TCP listener. Without them an update fails with an inconsistent result.
  tls_versions = ["TLSv1.2", "TLSv1.3"]
}

resource "ovh_cloud_loadbalancer_pool_member" "this" {
  for_each = local.members

  service_name    = var.service_name
  loadbalancer_id = ovh_cloud_loadbalancer.this.id
  pool_id         = ovh_cloud_loadbalancer_pool.this[each.value.port].id
  name            = each.key
  address         = each.value.address
  protocol_port   = local.node_ports[each.value.port]
  subnet_id       = var.subnet_id
}
