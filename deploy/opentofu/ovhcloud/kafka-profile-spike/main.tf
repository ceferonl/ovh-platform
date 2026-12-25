# SPDX-License-Identifier: MPL-2.0
locals {
  prefix = "platform-kafka-profile-spike"
}

# Public nodes and no private network, because the project gateway is already in use.
resource "ovh_cloud_project_kube" "spike" {
  service_name = var.service_name
  region       = var.region
  name         = "${local.prefix}-cluster"
  version      = var.kube_version
  # The Standard plan is only offered in 3-AZ regions and Roubaix, so the 1-AZ spike regions take the Free plan.
  plan = "free"
}

resource "ovh_cloud_project_kube_nodepool" "spike" {
  service_name  = var.service_name
  kube_id       = ovh_cloud_project_kube.spike.id
  name          = "${local.prefix}-pool"
  flavor_name   = "b3-8"
  desired_nodes = 3
  min_nodes     = 3
  max_nodes     = 3
  autoscale     = false

  # OVHcloud refuses a change of the IP restrictions while a node pool installs.
  depends_on = [ovh_cloud_project_kube_iprestrictions.spike]
}

resource "ovh_cloud_project_kube_iprestrictions" "spike" {
  service_name = var.service_name
  kube_id      = ovh_cloud_project_kube.spike.id
  ips          = [var.client_cidr]
}
