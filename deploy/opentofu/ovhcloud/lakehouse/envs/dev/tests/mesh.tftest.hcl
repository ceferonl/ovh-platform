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
  target = module.network
  outputs = {
    network_id  = "net-1"
    subnet_id   = "subnet-1"
    gateway_ip  = "198.51.100.1"
    subnet_cidr = "10.10.0.0/20"
  }
}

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

run "no_router_by_default" {
  command = plan

  variables {
    mesh_router       = false
    okms_id           = "okms-1"
    mesh_login_server = null
  }

  assert {
    condition     = length(module.mesh_router) == 0
    error_message = "Without mesh_router the environment must not create a router."
  }
}

run "routes_without_integration" {
  command = plan

  assert {
    condition     = local.mesh_routes == tolist(["10.10.0.0/20", "198.51.100.9/32"])
    error_message = "The routes must hold the node subnet and the API address."
  }
}

run "routes_with_integration" {
  command = plan

  variables {
    integration_api = true
  }

  override_data {
    target = data.ovh_okms_secret.integration_api
    values = {
      data = "{\"address\":\"198.51.100.20\"}"
    }
  }

  assert {
    condition     = contains(local.mesh_routes, "198.51.100.20/32")
    error_message = "The routes must hold the integration API address."
  }
}

run "ops_lb_ip_below_last_host" {
  command = plan

  assert {
    condition     = local.ops_lb_ip == "10.10.15.253"
    error_message = "The ops load balancer IP must be the second-to-last host of the node subnet, inside the demo pool."
  }
}

run "okms_secrets_with_router" {
  command = plan
  assert {
    condition     = length(output.okms_secrets) == 7 && output.okms_secrets["mesh/routes"].ops_lb_ip == "10.10.15.253" && output.okms_secrets["mesh/routes"].routes == tolist(["10.10.0.0/20", "198.51.100.9/32"])
    error_message = "With mesh_router the output must hold seven paths, with the routes and the ops IP on mesh/routes."
  }
}

run "okms_secrets_without_router" {
  command = plan
  variables {
    mesh_router = false
  }
  assert {
    condition     = length(output.okms_secrets) == 6 && !contains(keys(output.okms_secrets), "mesh/routes")
    error_message = "Without mesh_router the output must hold six paths and no mesh/routes."
  }
}
