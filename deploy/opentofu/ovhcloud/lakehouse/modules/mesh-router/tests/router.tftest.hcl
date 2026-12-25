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

run "has_no_public_interface" {
  command = plan

  assert {
    condition     = alltrue([for n in ovh_cloud_instance.this.networks : n.network_id != null && n.auto_assign_public_ip == false])
    error_message = "The router must have a private interface only."
  }
}

run "advertises_routes_with_snat" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.cloud_init, "--advertise-routes=10.10.0.0/20,198.51.100.9/32"),
      !strcontains(local.cloud_init, "--advertise-tags"),
      strcontains(local.cloud_init, "--snat-subnet-routes=true"),
    ])
    error_message = "The tailscale up command must advertise the routes with SNAT and no tag."
  }
}

run "router_sg_off_by_default" {
  command = plan

  assert {
    condition     = length(ovh_cloud_security_group.this) == 0
    error_message = "The security group must not exist unless security_groups_enabled is true."
  }
}

run "router_firewall_no_ingress" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.nftables, "policy drop;"),
      length(regexall("dport", local.nftables)) == 2,
      !strcontains(local.nftables, "hook forward"),
    ])
    error_message = "The ruleset must drop by default, open only the two DHCP ports and add no forward chain."
  }
}

run "router_firewall_ipv6" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.nftables, "table inet srdp_firewall"),
      !strcontains(local.nftables, "flush ruleset"),
      strcontains(local.nftables, "nd-neighbor-solicit"),
      strcontains(local.nftables, "ip6 saddr fe80::/10 udp sport 547 udp dport 546 accept"),
    ])
    error_message = "The ruleset must cover IPv6, keep ND and DHCPv6 and never flush the ruleset."
  }
}

run "router_firewall_before_join" {
  command = plan

  assert {
    condition = alltrue([
      contains(yamldecode(local.cloud_init).packages, "nftables"),
      length([for f in yamldecode(local.cloud_init).write_files : f if f.path == "/etc/nftables.conf"]) == 1,
      alltrue([for f in yamldecode(local.cloud_init).write_files : trimspace(f.content) == trimspace(local.nftables) if f.path == "/etc/nftables.conf"]),
      alltrue([for f in yamldecode(local.cloud_init).write_files : f.defer == true if f.path == "/etc/nftables.conf"]),
      length([for f in yamldecode(local.cloud_init).write_files : f if f.path == "/etc/systemd/system/nftables.service.d/override.conf"]) == 1,
      alltrue([for f in yamldecode(local.cloud_init).write_files : f.permissions == "0644" && strcontains(f.content, "ExecStop=/usr/sbin/nft delete table inet srdp_firewall") && strcontains(f.content, "ExecStop=\n") if f.path == "/etc/systemd/system/nftables.service.d/override.conf"]),
      length(yamldecode(local.cloud_init).runcmd) == 1,
      yamldecode(local.cloud_init).runcmd[0] == ["sh", "-c", "nft -f /etc/nftables.conf && systemctl enable nftables.service && exec sh /usr/local/sbin/mesh-join.sh"],
    ])
    error_message = "The cloud-init must write the ruleset deferred, install nftables and load the ruleset before the mesh join."
  }
}

run "allows_no_ingress" {
  command = plan

  variables {
    security_groups_enabled = true
  }

  assert {
    condition     = alltrue([for r in ovh_cloud_security_group.this[0].rule : r.direction != "INGRESS"])
    error_message = "The security group must have no ingress rule."
  }
}

# The provider updates user_data in place, and OVHcloud then keeps the old VM.
# tests/deploy/test_pad_c.py reads the plans of the runs new_user_data_replaces_router
# and same_user_data_keeps_router from `tofu test -verbose`.
run "router_created" {
  command = apply
}

run "new_user_data_replaces_router" {
  command = plan

  variables {
    auth_key = "mock-key-rotated"
  }

  assert {
    condition     = strcontains(local.cloud_init, "mock-key-rotated")
    error_message = "The new key must be in the cloud-init of the router."
  }
}

run "same_user_data_keeps_router" {
  command = plan

  assert {
    condition     = strcontains(local.cloud_init, "mock-key")
    error_message = "The key must be in the cloud-init of the router."
  }
}

run "new_network_updates_router" {
  command = plan

  variables {
    network_id = "mock-network-2"
  }

  assert {
    condition     = ovh_cloud_instance.this.networks[0].network_id == "mock-network-2"
    error_message = "A new network must show in the plan of the router."
  }
}
