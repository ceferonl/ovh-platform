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

run "atlantis_may_be_absent" {
  command = plan

  variables {
    service_name     = "project"
    vrack_id         = "pn-0000"
    eso_okms_token   = "test"
    okms_id          = "okms-1"
    break_glass_cidr = "203.0.113.7/32"
    atlantis_cidr    = null
  }

  assert {
    condition     = output.api_allowed_cidrs == tolist(["198.51.100.1/32", "203.0.113.7/32"])
    error_message = "api_allowed_cidrs must hold only the gateway and the break-glass address."
  }
}

run "atlantis_may_be_empty" {
  command = plan

  variables {
    service_name     = "project"
    vrack_id         = "pn-0000"
    eso_okms_token   = "test"
    okms_id          = "okms-1"
    break_glass_cidr = "203.0.113.7/32"
    atlantis_cidr    = ""
  }

  assert {
    condition     = output.api_allowed_cidrs == tolist(["198.51.100.1/32", "203.0.113.7/32"])
    error_message = "api_allowed_cidrs must hold only the gateway and the break-glass address."
  }
}
