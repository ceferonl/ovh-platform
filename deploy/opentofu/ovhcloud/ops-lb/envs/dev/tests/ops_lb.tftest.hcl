mock_provider "ovh" {}

# Each run sets the pad C state itself, because two runs leave out the mesh router.

override_data {
  target = data.terraform_remote_state.padd
  values = {
    outputs = {
      network_id = "net-demo"
      subnet_id  = "subnet-demo"
    }
  }
}

variables {
  integration_service_name = "demo-project"
  state_bucket             = "state-test"
  state_s3_region          = "gra"
  state_s3_endpoint        = "https://s3.gra.example"
}

run "lb_in_demo_project" {
  command = plan

  override_data {
    target = data.terraform_remote_state.padc
    values = {
      outputs = {
        region                 = "RBX-A"
        ops_lb_ip              = "10.10.15.253"
        mesh_router_private_ip = "10.10.0.5"
        integration_range      = "10.10.12.0/22"
        node_addresses         = ["10.10.1.10", "10.10.1.11"]
      }
    }
  }

  assert {
    condition = alltrue(concat(
      [
        ovh_cloud_loadbalancer.this.service_name == "demo-project",
        ovh_cloud_loadbalancer_pool.this.service_name == "demo-project",
        ovh_cloud_loadbalancer_listener.this.service_name == "demo-project",
      ],
      [for member in values(ovh_cloud_loadbalancer_pool_member.this) : member.service_name == "demo-project"],
    ))
    error_message = "Every resource must be in the demo project."
  }

  assert {
    condition     = ovh_cloud_loadbalancer.this.region == "RBX-A" && ovh_cloud_loadbalancer.this.flavor_name == "SMALL"
    error_message = "The load balancer must be a SMALL one in the region of dev."
  }

  assert {
    condition     = ovh_cloud_loadbalancer.this.network.id == "net-demo" && ovh_cloud_loadbalancer.this.network.subnet_id == "subnet-demo"
    error_message = "The load balancer must be on the network and subnet of demo."
  }

  assert {
    condition     = ovh_cloud_loadbalancer.this.network.ip == "10.10.15.253"
    error_message = "The VIP must be the private ops_lb_ip from the pad C state, without a Floating IP."
  }
}

run "listener_for_router_and_integration" {
  command = plan

  override_data {
    target = data.terraform_remote_state.padc
    values = {
      outputs = {
        region                 = "RBX-A"
        ops_lb_ip              = "10.10.15.253"
        mesh_router_private_ip = "10.10.0.5"
        integration_range      = "10.10.12.0/22"
        node_addresses         = ["10.10.1.10", "10.10.1.11"]
      }
    }
  }

  assert {
    condition     = ovh_cloud_loadbalancer_listener.this.protocol == "TCP" && ovh_cloud_loadbalancer_listener.this.protocol_port == 443
    error_message = "The listener must be TCP on port 443."
  }

  assert {
    condition     = ovh_cloud_loadbalancer_listener.this.allowed_cidrs == tolist(["10.10.0.5/32", "10.10.12.0/22"])
    error_message = "Only the mesh router and the integration cluster may reach the listener."
  }

  assert {
    condition     = ovh_cloud_loadbalancer_listener.this.tls_versions == tolist(["TLSv1.2", "TLSv1.3"])
    error_message = "The listener must set the TLS versions that the API sets, or an update fails."
  }
}

run "pool_and_monitor" {
  command = plan

  override_data {
    target = data.terraform_remote_state.padc
    values = {
      outputs = {
        region                 = "RBX-A"
        ops_lb_ip              = "10.10.15.253"
        mesh_router_private_ip = "10.10.0.5"
        integration_range      = "10.10.12.0/22"
        node_addresses         = ["10.10.1.10", "10.10.1.11"]
      }
    }
  }

  assert {
    condition     = ovh_cloud_loadbalancer_pool.this.protocol == "TCP" && ovh_cloud_loadbalancer_pool.this.algorithm == "ROUND_ROBIN"
    error_message = "The pool must be TCP with ROUND_ROBIN."
  }

  assert {
    condition     = ovh_cloud_loadbalancer_pool.this.health_monitor.type == "TCP" && ovh_cloud_loadbalancer_pool.this.health_monitor.max_retries_down == 3
    error_message = "The health monitor must be TCP with max_retries_down = 3, or the plan keeps a diff."
  }
}

run "one_member_per_node" {
  command = apply

  override_data {
    target = data.terraform_remote_state.padc
    values = {
      outputs = {
        region                 = "RBX-A"
        ops_lb_ip              = "10.10.15.253"
        mesh_router_private_ip = "10.10.0.5"
        integration_range      = "10.10.12.0/22"
        node_addresses         = ["10.10.1.10", "10.10.1.11"]
      }
    }
  }

  assert {
    condition     = length(ovh_cloud_loadbalancer_pool_member.this) == 2
    error_message = "The pool must have one member per dev node."
  }

  assert {
    condition     = alltrue([for member in values(ovh_cloud_loadbalancer_pool_member.this) : member.protocol_port == 30444 && member.subnet_id == "subnet-demo"])
    error_message = "Every member must be on NodePort 30444 in the subnet of demo."
  }

  assert {
    condition     = output.member_addresses == tolist(["10.10.1.10", "10.10.1.11"])
    error_message = "The members must have the addresses of node_addresses."
  }

  assert {
    condition     = output.ip == "10.10.15.253" && output.id == ovh_cloud_loadbalancer.this.id
    error_message = "The outputs must give the ID and the VIP of the load balancer."
  }
}

run "stops_without_router" {
  command = plan

  override_data {
    target = data.terraform_remote_state.padc
    values = {
      outputs = {
        region            = "RBX-A"
        integration_range = "10.10.12.0/22"
        ops_lb_ip         = "10.10.15.253"
        node_addresses    = ["10.10.1.10", "10.10.1.11"]
      }
    }
  }

  expect_failures = [ovh_cloud_loadbalancer_listener.this]
}

# The last run that touches the state drops the mesh router, so the cleanup destroy of tofu test runs without it.
# The target leaves the listener out of the plan, because its precondition stops every plan that includes it.
run "destroy_without_router" {
  command = apply

  plan_options {
    target = [ovh_cloud_loadbalancer_pool_member.this]
  }

  override_data {
    target = data.terraform_remote_state.padc
    values = {
      outputs = {
        region            = "RBX-A"
        integration_range = "10.10.12.0/22"
        ops_lb_ip         = "10.10.15.253"
        node_addresses    = ["10.10.1.10", "10.10.1.11"]
      }
    }
  }

  assert {
    condition     = ovh_cloud_loadbalancer_listener.this.allowed_cidrs == tolist(["10.10.0.5/32", "10.10.12.0/22"])
    error_message = "The listener of one_member_per_node must stay in the state, so the cleanup destroy removes it without the mesh router."
  }
}
