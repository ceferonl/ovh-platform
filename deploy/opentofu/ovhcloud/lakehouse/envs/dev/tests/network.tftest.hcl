mock_provider "ovh" {
  mock_resource "ovh_cloud_project_kube" {
    defaults = {
      kubeconfig_attributes = [{
        host                   = "https://h"
        client_certificate     = "eA=="
        client_key             = "eA=="
        cluster_ca_certificate = "eA=="
      }]
    }
  }
}

mock_provider "dns" {}

mock_provider "helm" {}

mock_provider "kubernetes" {}

override_module {
  target = module.public_lb
  outputs = {
    id          = "lb-1"
    floating_ip = "192.0.2.10"
    vip_address = "10.10.0.200"
  }
}

override_module {
  target = module.storage
  outputs = {
    s3_host                           = "s3.gra.io.cloud.ovh.net"
    s3_region                         = "gra"
    ducklake_bucket                   = "bucket"
    ducklake_writer_access_key_id     = "w"
    ducklake_writer_secret_access_key = "w"
    ducklake_reader_access_key_id     = "r"
    ducklake_reader_secret_access_key = "r"
  }
}

override_module {
  target = module.storage_per_service
  outputs = {
    s3_host   = "s3.rbx.io.cloud.ovh.net"
    s3_region = "rbx"
    bucket    = "lake-bucket"
    services = {
      "hr"          = { layers = ["main", "bronze", "silver", "gold", "platinum", "quarantine"], write = true }
      "cbs-example" = { layers = ["main"], write = true }
      "api"         = { layers = ["main", "gold", "platinum"], write = false }
      "duckdb-ui"   = { layers = ["main", "bronze", "silver", "gold", "platinum", "quarantine"], write = false }
      "streamlit"   = { layers = ["platinum"], write = false }
      "marimo"      = { layers = ["main"], write = false }
    }
    service_keys = {
      "hr"          = { "key-id" = "k", secret = "s" }
      "cbs-example" = { "key-id" = "k", secret = "s" }
      "api"         = { "key-id" = "k", secret = "s" }
      "duckdb-ui"   = { "key-id" = "k", secret = "s" }
      "streamlit"   = { "key-id" = "k", secret = "s" }
      "marimo"      = { "key-id" = "k", secret = "s" }
    }
    owner_access_key_id     = "o"
    owner_secret_access_key = "o"
  }
}

override_module {
  target = module.mesh_router
  outputs = {
    private_ip  = "10.10.0.5"
    instance_id = "instance-1"
  }
}

override_data {
  target = data.dns_a_record_set.api
  values = {
    addrs = ["198.51.100.9"]
  }
}

override_data {
  target = data.ovh_okms_secret.router_key
  values = {
    data = "{\"auth_key\":\"mock-key\"}"
  }
}

variables {
  service_name      = "project"
  vrack_id          = "pn-0000"
  eso_okms_token    = "test"
  break_glass_cidr  = "203.0.113.7/32"
  mesh_router       = true
  okms_id           = "okms-1"
  mesh_login_server = "https://mesh.example.test"
}

run "shared_subnet_with_integration_pool" {
  command = plan

  assert {
    condition     = module.network.subnet_cidr == "10.10.0.0/20"
    error_message = "Dev must own one subnet of 10.10.0.0/20."
  }

  assert {
    condition     = output.vlan_id == 10
    error_message = "The VLAN of dev must be 10."
  }

  assert {
    condition     = output.integration_range == "10.10.12.0/22"
    error_message = "The integration range must be the top quarter of the subnet."
  }

  assert {
    condition     = output.integration_gateway_ip == "10.10.12.1"
    error_message = "The integration gateway must be the first host of the integration range."
  }

  assert {
    condition     = output.integration_pool == { start = "10.10.12.2", end = "10.10.15.253" }
    error_message = "The integration pool must end at the ops load balancer IP."
  }

  assert {
    condition     = output.ops_lb_ip == "10.10.15.253"
    error_message = "The ops load balancer IP must be the last address of the integration pool."
  }
}

run "node_addresses_output" {
  command = plan

  override_data {
    target = data.kubernetes_nodes.all
    values = {
      nodes = [
        {
          metadata = [{ annotations = {}, generation = 0, labels = {}, name = "n", resource_version = "1", uid = "u" }]
          spec     = [{ pod_cidr = "", pod_cidrs = [], provider_id = "", taints = [], unschedulable = false }]
          status   = [{ allocatable = {}, capacity = {}, conditions = [], node_info = [], addresses = [{ type = "InternalIP", address = "10.10.1.11" }] }]
        },
        {
          metadata = [{ annotations = {}, generation = 0, labels = {}, name = "n", resource_version = "1", uid = "u" }]
          spec     = [{ pod_cidr = "", pod_cidrs = [], provider_id = "", taints = [], unschedulable = false }]
          status   = [{ allocatable = {}, capacity = {}, conditions = [], node_info = [], addresses = [{ type = "InternalIP", address = "10.10.1.10" }] }]
        },
      ]
    }
  }

  assert {
    condition     = output.node_addresses == tolist(["10.10.1.10", "10.10.1.11"])
    error_message = "node_addresses must list the sorted InternalIP addresses of the nodes."
  }
}
