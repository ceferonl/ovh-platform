resource "ovh_cloud_project_kube" "srdp" {
  service_name = var.service_name
  name         = "platform"
  region       = var.kube_region
  plan         = var.kube_plan
  version      = var.kube_version
}

resource "ovh_cloud_project_kube_nodepool" "default" {
  service_name  = var.service_name
  kube_id       = ovh_cloud_project_kube.srdp.id
  name          = "default"
  flavor_name   = var.node_flavor
  desired_nodes = 2
  min_nodes     = 1
  max_nodes     = 3
  autoscale     = true

  lifecycle {
    # The autoscaler changes the node count.
    ignore_changes = [desired_nodes]
  }
}
