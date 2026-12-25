data "scaleway_k8s_version" "latest" {
  name = "latest"
}

resource "scaleway_k8s_cluster" "srdp" {
  name                        = "platform-lakehouse"
  version                     = coalesce(var.kube_version, data.scaleway_k8s_version.latest.name)
  cni                         = "cilium"
  private_network_id          = scaleway_vpc_private_network.srdp.id
  delete_additional_resources = true

  # Destroy removes the cluster, and with it the load balancer of Traefik, before the IP that it holds.
  depends_on = [scaleway_lb_ip.traefik]
}

resource "scaleway_k8s_pool" "default" {
  cluster_id          = scaleway_k8s_cluster.srdp.id
  name                = "default"
  node_type           = var.node_type
  zone                = var.zone
  size                = var.integration_enabled ? var.integration_node_count : 3
  min_size            = var.integration_enabled ? var.integration_node_count : 3
  max_size            = 5
  autoscaling         = true
  public_ip_disabled  = true
  wait_for_pool_ready = true

  # Nodes without a public IP need the gateway to pull images and to join the cluster.
  depends_on = [scaleway_vpc_gateway_network.srdp]
}

resource "scaleway_k8s_acl" "srdp" {
  cluster_id = scaleway_k8s_cluster.srdp.id

  dynamic "acl_rules" {
    for_each = var.operator_cidr == null ? [] : [var.operator_cidr]

    content {
      ip          = acl_rules.value
      description = "Operator"
    }
  }

  acl_rules {
    ip          = "${scaleway_vpc_public_gateway_ip.srdp.address}/32"
    description = "Public Gateway, the egress of the nodes"
  }
}
