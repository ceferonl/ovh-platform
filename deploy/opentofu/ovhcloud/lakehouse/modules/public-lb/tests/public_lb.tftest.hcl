mock_provider "ovh" {
  mock_resource "ovh_cloud_floating_ip" {
    defaults = {
      id = "192.0.2.10"
    }
  }

  mock_resource "ovh_cloud_loadbalancer" {
    defaults = {
      id = "mock-lb-id"
      current_state = {
        availability_zone   = null
        description         = null
        flavor              = { id = "mock-flavor" }
        name                = "srdp-test-public"
        operating_status    = "ONLINE"
        provisioning_status = "ACTIVE"
        region              = "RBX-A"
        network = {
          id        = "mock-network"
          subnet_id = "mock-subnet"
          addresses = [
            { ip = "10.10.0.200", type = "FIXED" },
            { ip = "192.0.2.10", type = "FLOATING" },
          ]
        }
      }
    }
  }
}

variables {
  service_name   = "mock-project"
  region         = "RBX-A"
  name           = "srdp-test-public"
  network_id     = "mock-network"
  subnet_id      = "mock-subnet"
  node_addresses = ["10.10.1.225", "10.10.3.152"]
}

run "puts_vip_on_subnet_with_floating_ip" {
  command = apply

  assert {
    condition     = ovh_cloud_loadbalancer.this.network.id == "mock-network" && ovh_cloud_loadbalancer.this.network.subnet_id == "mock-subnet"
    error_message = "The VIP must sit on the subnet of the nodes."
  }
  assert {
    condition     = ovh_cloud_loadbalancer.this.network.ip == ovh_cloud_floating_ip.this.id
    error_message = "The load balancer must carry the Floating IP of this module."
  }
  assert {
    condition     = ovh_cloud_floating_ip.this.region == "RBX-A" && ovh_cloud_loadbalancer.this.region == "RBX-A"
    error_message = "The Floating IP and the load balancer must be in the region of the subnet."
  }
}

run "defaults_to_small_flavor" {
  command = plan

  assert {
    condition     = ovh_cloud_loadbalancer.this.flavor_name == "SMALL"
    error_message = "The default flavor must be SMALL."
  }
}

run "rejects_unknown_flavor" {
  command = plan

  variables {
    flavor = "HUGE"
  }

  expect_failures = [var.flavor]
}

run "outputs_id_and_addresses" {
  command = apply

  assert {
    condition     = output.id == "mock-lb-id" && output.floating_ip == "192.0.2.10" && output.vip_address == "10.10.0.200"
    error_message = "The module must output the id, the Floating IP and the VIP."
  }
}

run "listens_on_80_and_443_over_tcp" {
  command = plan

  assert {
    condition = {
      for k, l in ovh_cloud_loadbalancer_listener.this : k => [l.protocol, l.protocol_port]
    } == { "80" = ["TCP", 80], "443" = ["TCP", 443] }
    error_message = "The load balancer must have TCP listeners on 80 and 443, so Traefik keeps TLS."
  }
}

run "sets_tls_versions_of_the_api" {
  command = plan

  assert {
    condition     = alltrue([for l in ovh_cloud_loadbalancer_listener.this : l.tls_versions == tolist(["TLSv1.2", "TLSv1.3"])])
    error_message = "Each listener must state the TLS versions that the API sets, or an update of the listener fails."
  }
}

run "sends_each_port_to_its_node_port" {
  command = plan

  assert {
    condition = toset([for m in ovh_cloud_loadbalancer_pool_member.this : "${m.address}:${m.protocol_port}"]) == toset([
      "10.10.1.225:30080", "10.10.3.152:30080", "10.10.1.225:30443", "10.10.3.152:30443",
    ])
    error_message = "Every node must be a member on the NodePort of each listener."
  }
  assert {
    condition     = alltrue([for m in ovh_cloud_loadbalancer_pool_member.this : m.subnet_id == "mock-subnet"])
    error_message = "The members must sit on the subnet of the nodes."
  }
}

run "sends_proxy_header_to_traefik" {
  command = plan

  assert {
    condition     = alltrue([for p in ovh_cloud_loadbalancer_pool.this : p.protocol == "PROXYV2"])
    error_message = "Each pool must send a PROXY v2 header, so Traefik sees the address of the client."
  }
}

run "checks_member_health_over_tcp" {
  command = plan

  assert {
    condition     = alltrue([for p in ovh_cloud_loadbalancer_pool.this : p.health_monitor.type == "TCP"])
    error_message = "Each pool must have a TCP health monitor, so a removed node drops out."
  }
}

run "sets_retries_down_of_the_api" {
  command = plan

  assert {
    condition     = alltrue([for p in ovh_cloud_loadbalancer_pool.this : p.health_monitor.max_retries_down == 3])
    error_message = "Each health monitor must state the max_retries_down that the API sets, or each plan replaces every member."
  }
}

run "rejects_address_outside_ipv4" {
  command = plan

  variables {
    node_addresses = ["node-1"]
  }

  expect_failures = [var.node_addresses]
}

run "rejects_ipv6_address" {
  command = plan

  variables {
    node_addresses = ["fe80::1"]
  }

  expect_failures = [var.node_addresses]
}
