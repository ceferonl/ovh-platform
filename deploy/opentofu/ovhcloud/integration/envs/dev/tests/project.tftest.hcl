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

mock_provider "dns" {
  mock_data "dns_a_record_set" {
    defaults = {
      addrs = ["192.0.2.20"]
    }
  }
}

mock_provider "helm" {}

mock_provider "kubernetes" {
  mock_data "kubernetes_nodes" {
    defaults = {
      nodes = [
        { metadata = [], spec = [], status = [{ addresses = [{ type = "InternalIP", address = "10.10.12.9" }, { type = "Hostname", address = "node-b" }], allocatable = {}, capacity = {}, conditions = [], node_info = [] }] },
        { metadata = [], spec = [], status = [{ addresses = [{ type = "InternalIP", address = "10.10.12.10" }], allocatable = {}, capacity = {}, conditions = [], node_info = [] }] },
      ]
    }
  }
}

# Without a fixed external IP the mock returns random text, which the api_allowed_cidrs validation of the cluster module rejects.
override_resource {
  target = ovh_cloud_gateway.integration
  values = {
    current_state = {
      name        = "platform-dev-integration"
      description = ""
      status      = "ACTIVE"
      external_ip = "203.0.113.10"
      external_gateway = {
        enabled = true
        model   = "S"
      }
      location = {
        region            = "RBX-A"
        availability_zone = "rbx-a"
      }
      subnets = [{ id = "subnet-1" }]
    }
  }
}

override_data {
  target = data.terraform_remote_state.padc
  values = {
    outputs = {
      region                  = "RBX-A"
      vlan_id                 = 10
      subnet_cidr             = "10.10.0.0/20"
      integration_range       = "10.10.12.0/22"
      integration_gateway_ip  = "10.10.12.1"
      integration_pool        = { start = "10.10.12.2", end = "10.10.15.253" }
      ops_lb_ip               = "10.10.15.253"
      gateway_ip              = "198.51.100.1"
      kubernetes_version      = "1.35"
      postgres_host           = "pg"
      postgres_port           = 20184
      postgres_ca_certificate = "ca"
    }
  }
}

variables {
  integration_service_name   = "demo-project"
  break_glass_cidr           = "203.0.113.7/32"
  okms_id                    = "okms-data"
  integration_okms_id        = "okms-integration"
  integration_eso_okms_token = "test"
  state_bucket               = "state-test"
  state_s3_region            = "gra"
  state_s3_endpoint          = "https://s3.gra.example"
}

run "demo_project" {
  command = plan

  assert {
    condition     = ovh_cloud_network_private_vrack.integration.service_name == "demo-project" && ovh_cloud_network_private_vrack.integration.vlan_id == 10
    error_message = "The network must be in the demo project, on VLAN 10 of the vRack of dev."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.integration.service_name == "demo-project" && ovh_cloud_network_private_vrack_subnet.integration.cidr == "10.10.0.0/20" && ovh_cloud_network_private_vrack_subnet.integration.gateway_ip == "10.10.12.1"
    error_message = "The subnet must be in the demo project, with the CIDR of dev and the demo gateway."
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.integration.allocation_pools == tolist([{ start = "10.10.12.2", end = "10.10.15.253" }])
    error_message = "The subnet must hand out only the demo pool, which dev does not hand out."
  }

  assert {
    condition     = ovh_cloud_gateway.integration.service_name == "demo-project"
    error_message = "The gateway must be in the demo project."
  }

  assert {
    condition     = module.cluster.service_name == "demo-project"
    error_message = "The cluster must be in the demo project."
  }

  assert {
    condition     = jsondecode(ovh_okms_secret.network.version.data)["integration-subnet-cidr"] == "10.10.12.0/22" && jsondecode(ovh_okms_secret.network.version.data)["data-subnet-cidr"] == "10.10.0.0/20"
    error_message = "integration/network must hold the demo range and the subnet of dev."
  }

  assert {
    condition     = jsondecode(ovh_okms_secret.network.version.data)["ops-lb-ip"] == "10.10.15.253"
    error_message = "integration/network must hold the VIP of the ops load balancer."
  }

  assert {
    condition     = jsondecode(ovh_okms_secret.network.version.data)["kafka-port"] == "20186" && output.kafka_port == 20186
    error_message = "integration/network and kafka_port must hold the measured Kafka port."
  }
}

run "network_outputs" {
  command = apply

  assert {
    condition     = output.network_id == ovh_cloud_network_private_vrack.integration.id
    error_message = "network_id must be the ID of the network in the demo project."
  }

  assert {
    condition     = output.subnet_id == ovh_cloud_network_private_vrack_subnet.integration.id
    error_message = "subnet_id must be the ID of the subnet in the demo project."
  }
}

run "kafka_port_below_range" {
  command = plan

  variables {
    kafka_port = 0
  }

  expect_failures = [var.kafka_port]
}

run "kafka_port_above_range" {
  command = plan

  variables {
    kafka_port = 65536
  }

  expect_failures = [var.kafka_port]
}

run "kafka_port_fraction" {
  command = plan

  variables {
    kafka_port = 20186.5
  }

  expect_failures = [var.kafka_port]
}

run "gateway_entry" {
  command = apply

  assert {
    condition     = yamldecode(jsondecode(ovh_okms_secret.gateway_entry.version.data)["helm-values"]) == { global = { integrationNodeAddresses = ["10.10.12.10", "10.10.12.9"] } }
    error_message = "gateway-entry must hold the sorted internal addresses of every node."
  }

  assert {
    condition     = ovh_okms_secret.gateway_entry.okms_id == "okms-data" && toset(keys(jsondecode(ovh_okms_secret.gateway_entry.version.data))) == toset(["ca-crt", "client-crt", "client-key", "helm-values"])
    error_message = "The data domain must hold the client side only."
  }

  assert {
    condition     = ovh_okms_secret.gateway_edge.okms_id == "okms-integration" && toset(keys(jsondecode(ovh_okms_secret.gateway_edge.version.data))) == toset(["ca-crt", "server-crt", "server-key"])
    error_message = "The integration domain must hold the server side only."
  }

  assert {
    condition     = tls_cert_request.gateway["server"].dns_names == tolist(["gateway-edge.internal"]) && tls_locally_signed_cert.gateway["server"].allowed_uses == tolist(["digital_signature", "server_auth"]) && tls_locally_signed_cert.gateway["client"].allowed_uses == tolist(["digital_signature", "client_auth"])
    error_message = "Each certificate must serve one side only."
  }

  assert {
    condition     = jsondecode(ovh_okms_secret.gateway_edge.version.data)["server-key"] == tls_private_key.gateway["server"].private_key_pem && jsondecode(ovh_okms_secret.gateway_edge.version.data)["server-crt"] == tls_locally_signed_cert.gateway["server"].cert_pem && jsondecode(ovh_okms_secret.gateway_edge.version.data)["ca-crt"] == tls_self_signed_cert.gateway_ca.cert_pem
    error_message = "The integration domain must hold the server certificate, its key and the CA."
  }

  assert {
    condition     = jsondecode(ovh_okms_secret.gateway_entry.version.data)["client-key"] == tls_private_key.gateway["client"].private_key_pem && jsondecode(ovh_okms_secret.gateway_entry.version.data)["client-crt"] == tls_locally_signed_cert.gateway["client"].cert_pem && jsondecode(ovh_okms_secret.gateway_entry.version.data)["ca-crt"] == tls_self_signed_cert.gateway_ca.cert_pem
    error_message = "The data domain must hold the client certificate, its key and the CA."
  }
}
