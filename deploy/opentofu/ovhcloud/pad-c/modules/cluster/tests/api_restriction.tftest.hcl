mock_provider "ovh" {}

variables {
  service_name = "mock-project"
  region       = "GRA11"
  name         = "srdp-test"
  kube_version = "1.31"
  network_id   = "mock-network"
  subnet_id    = "mock-subnet"
  nodepool = {
    flavor        = "b3-8"
    min_nodes     = 1
    max_nodes     = 3
    desired_nodes = 2
  }
}

run "rejects_all_addresses" {
  command = plan

  variables {
    api_allowed_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.api_allowed_cidrs]
}

run "rejects_slash_16" {
  command = plan

  variables {
    api_allowed_cidrs = ["198.51.0.0/16"]
  }

  expect_failures = [var.api_allowed_cidrs]
}

run "rejects_bare_address" {
  command = plan

  variables {
    api_allowed_cidrs = ["203.0.113.7"]
  }

  expect_failures = [var.api_allowed_cidrs]
}

run "rejects_empty_list" {
  command = plan

  variables {
    api_allowed_cidrs = []
  }

  expect_failures = [var.api_allowed_cidrs]
}

run "rejects_host_bits" {
  command = plan

  variables {
    api_allowed_cidrs = ["203.0.113.7/24"]
  }

  expect_failures = [var.api_allowed_cidrs]
}

run "accepts_hosts_and_slash_24" {
  command = plan

  variables {
    api_allowed_cidrs = ["203.0.113.7/32", "192.0.2.0/24"]
  }

  assert {
    condition     = length(ovh_cloud_project_kube_iprestrictions.this.ips) == 2
    error_message = "The restriction must carry both allowed ranges."
  }
}
