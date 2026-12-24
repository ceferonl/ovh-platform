# SPDX-License-Identifier: MPL-2.0
mock_provider "ovh" {}

variables {
  service_name = "demo"
  region       = "GRA9"
  client_cidr  = "198.51.100.7/32"
}

run "nodepool_is_three_fixed_b3_8" {
  command = plan

  assert {
    condition     = ovh_cloud_project_kube_nodepool.spike.flavor_name == "b3-8" && ovh_cloud_project_kube_nodepool.spike.desired_nodes == 3 && ovh_cloud_project_kube_nodepool.spike.min_nodes == 3 && ovh_cloud_project_kube_nodepool.spike.max_nodes == 3
    error_message = "The node pool must have three b3-8 nodes."
  }

  assert {
    condition     = ovh_cloud_project_kube_nodepool.spike.autoscale == false
    error_message = "Autoscale must be off."
  }
}

run "names_carry_the_spike_prefix" {
  command = plan

  assert {
    condition     = startswith(ovh_cloud_project_kube.spike.name, "srdp-hhs-kafka-profile-spike-") && startswith(ovh_cloud_project_kube_nodepool.spike.name, "srdp-hhs-kafka-profile-spike-")
    error_message = "Cluster and node pool names must start with srdp-hhs-kafka-profile-spike-."
  }
}

run "cluster_is_public_standard" {
  command = plan

  assert {
    condition     = ovh_cloud_project_kube.spike.plan == "standard" && ovh_cloud_project_kube.spike.region == "GRA9"
    error_message = "The cluster must be standard in the given region."
  }

  assert {
    condition     = ovh_cloud_project_kube.spike.private_network_id == null && ovh_cloud_project_kube.spike.disable_public_networking != true
    error_message = "The cluster must have no private network."
  }
}

run "api_is_restricted_to_client" {
  command = plan

  assert {
    condition     = ovh_cloud_project_kube_iprestrictions.spike.ips == toset(["198.51.100.7/32"])
    error_message = "The API must allow only the client address."
  }
}

run "client_cidr_needs_32" {
  command = plan

  variables {
    client_cidr = "198.51.100.0/24"
  }

  expect_failures = [var.client_cidr]
}

run "outputs_come_from_the_cluster" {
  command = apply

  assert {
    condition     = output.cluster_id == ovh_cloud_project_kube.spike.id && output.region == "GRA9"
    error_message = "cluster_id and region must be outputs."
  }
}
