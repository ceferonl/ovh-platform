mock_provider "ovh" {}

variables {
  service_name = "mock-project"
  region       = "GRA11"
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
