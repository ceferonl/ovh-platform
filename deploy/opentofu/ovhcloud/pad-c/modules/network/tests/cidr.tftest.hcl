mock_provider "ovh" {}

variables {
  service_name = "mock-project"
  region       = "RBX-A"
  vrack_id     = "pn-0000000"
  vlan_id      = 10
  name         = "srdp-test"
}

run "rejects_contained_integration" {
  command = plan

  variables {
    subnet_cidr             = "10.10.0.0/16"
    integration_subnet_cidr = "10.10.16.0/20"
  }

  expect_failures = [var.integration_subnet_cidr]
}

run "rejects_mks_internal_range" {
  command = plan

  variables {
    subnet_cidr             = "10.2.128.0/20"
    integration_subnet_cidr = "10.10.16.0/20"
  }

  expect_failures = [var.subnet_cidr]
}

run "accepts_disjoint_ranges" {
  command = plan

  variables {
    subnet_cidr             = "10.10.0.0/20"
    integration_subnet_cidr = "10.10.16.0/20"
  }
}

run "pool_sets_allocation_pools" {
  command = plan

  variables {
    subnet_cidr     = "10.10.0.0/20"
    allocation_pool = { start = "10.10.0.2", end = "10.10.11.254" }
  }

  assert {
    condition     = ovh_cloud_network_private_vrack_subnet.this.allocation_pools == tolist([{ start = "10.10.0.2", end = "10.10.11.254" }])
    error_message = "allocation_pool must reach the subnet as its only pool."
  }
}

run "no_pool_leaves_provider_default" {
  command = plan

  variables {
    subnet_cidr = "10.10.0.0/20"
  }

  assert {
    condition     = length(ovh_cloud_network_private_vrack_subnet.this.allocation_pools) == 0
    error_message = "Without allocation_pool the root must not set allocation_pools."
  }
}

run "integration_cidr_is_optional" {
  command = plan

  variables {
    subnet_cidr = "10.10.0.0/20"
  }

  assert {
    condition     = output.integration_subnet_cidr == null
    error_message = "integration_subnet_cidr must be null when the variable is absent."
  }
}
