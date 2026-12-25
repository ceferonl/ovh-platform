# The private network settings only exist on the standard plan and apply at creation.
resource "ovh_cloud_project_kube" "this" {
  service_name = var.service_name
  region       = var.region
  name         = var.name
  version      = var.kube_version
  plan         = "standard"

  private_network_id        = var.network_id
  nodes_subnet_id           = var.subnet_id
  disable_public_networking = true

  private_network_configuration {
    use_user_gateway = true
  }
}

resource "ovh_cloud_project_kube_nodepool" "this" {
  service_name  = var.service_name
  kube_id       = ovh_cloud_project_kube.this.id
  name          = "default"
  flavor_name   = var.nodepool.flavor
  desired_nodes = var.nodepool.desired_nodes
  min_nodes     = var.nodepool.min_nodes
  max_nodes     = var.nodepool.max_nodes
  autoscale     = true

  lifecycle {
    # The autoscaler changes the node count.
    ignore_changes = [desired_nodes]
  }
}

resource "ovh_cloud_project_kube_iprestrictions" "this" {
  service_name = var.service_name
  kube_id      = ovh_cloud_project_kube.this.id
  ips          = var.api_allowed_cidrs
}
