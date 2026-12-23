mock_provider "ovh" {
  mock_data "ovh_cloud_instance_images" {
    defaults = {
      images = [{
        availability_zone = null
        created_at        = "2026-01-01T00:00:00Z"
        id                = "mock-image"
        location          = null
        min_disk          = 0
        min_ram           = 0
        name              = "Debian 12"
        os_type           = "linux"
        region            = "RBX-A"
        size              = 0
        status            = "active"
        updated_at        = "2026-01-01T00:00:00Z"
        visibility        = "public"
      }]
    }
  }

  mock_data "ovh_cloud_instance_flavors" {
    defaults = {
      flavors = [{
        availability_zone = null
        description       = "mock"
        disk              = 25
        ephemeral         = 0
        id                = "mock-flavor"
        is_public         = true
        location          = null
        name              = "d2-2"
        ram               = 2048
        region            = "RBX-A"
        swap              = 0
        vcpus             = 1
      }]
    }
  }
}

variables {
  service_name = "mock-project"
  region       = "RBX-A"
  name         = "srdp-test-mesh"
  network_id   = "mock-network"
  subnet_id    = "mock-subnet"
  routes       = ["10.10.0.0/20", "198.51.100.9/32"]
  tag          = "tag:router-dev"
  login_server = "https://mesh.example.test"
  auth_key     = "mock-key"
}

run "rejects_default_route" {
  command = plan

  variables {
    routes = ["0.0.0.0/0"]
  }

  expect_failures = [var.routes]
}

run "rejects_empty_routes" {
  command = plan

  variables {
    routes = []
  }

  expect_failures = [var.routes]
}

run "rejects_untagged" {
  command = plan

  variables {
    tag = "router-dev"
  }

  expect_failures = [var.tag]
}

run "has_no_public_interface" {
  command = plan

  assert {
    condition     = alltrue([for n in ovh_cloud_instance.this.networks : n.network_id != null && n.auto_assign_public_ip != true])
    error_message = "The router must have a private interface only."
  }
}

run "advertises_routes_with_snat" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.cloud_init, "--advertise-routes=10.10.0.0/20,198.51.100.9/32"),
      strcontains(local.cloud_init, "--advertise-tags=tag:router-dev"),
      strcontains(local.cloud_init, "--snat-subnet-routes=true"),
    ])
    error_message = "The tailscale up command must advertise the routes and tag with SNAT."
  }
}

run "allows_no_ingress" {
  command = plan

  assert {
    condition     = alltrue([for r in ovh_cloud_security_group.this.rule : r.direction != "INGRESS"])
    error_message = "The security group must have no ingress rule."
  }
}
