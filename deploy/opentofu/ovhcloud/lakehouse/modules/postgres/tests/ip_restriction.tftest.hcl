mock_provider "ovh" {}

variables {
  service_name = "mock-project"
  region       = "RBX"
  name         = "srdp-test"
  network_id   = "mock-network"
  subnet_id    = "mock-subnet"
  plan         = "discovery"
  flavor       = "b3-4"
}

run "rejects_all_addresses" {
  command = plan

  variables {
    allowed_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.allowed_cidrs]
}

run "rejects_public_range" {
  command = plan

  variables {
    allowed_cidrs = ["203.0.113.0/24"]
  }

  expect_failures = [var.allowed_cidrs]
}

run "rejects_empty_list" {
  command = plan

  variables {
    allowed_cidrs = []
  }

  expect_failures = [var.allowed_cidrs]
}

run "rejects_bare_address" {
  command = plan

  variables {
    allowed_cidrs = ["10.10.0.5"]
  }

  expect_failures = [var.allowed_cidrs]
}

run "accepts_subnets" {
  command = plan

  variables {
    allowed_cidrs = ["10.10.0.0/20", "10.10.16.0/20"]
  }
}
