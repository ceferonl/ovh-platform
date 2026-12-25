mock_provider "ovh" {
  mock_data "ovh_domain_zone" {
    defaults = {
      name_servers = ["dns1.example.test", "ns1.example.test"]
      urn          = "urn:v1:eu:resource:dnsZone:mock"
    }
  }

  mock_resource "ovh_cloud_instance" {
    defaults = {
      current_state = {
        flavor          = { disk = 25, ephemeral = 0, id = "mock-flavor", name = "d2-2", ram = 2048, swap = 0, vcpus = 1 }
        group           = null
        host_id         = "mock-host"
        image           = { deprecated = false, id = "mock-image", name = "Debian 12", size = 0, status = "active" }
        location        = { availability_zone = null, region = "GRA11" }
        locked          = false
        name            = "platform-headscale"
        power_state     = "running"
        project_id      = "mock-hub-project"
        security_groups = []
        shares          = []
        ssh_key_name    = "platform-hub-operator"
        user_id         = "mock-user"
        volumes         = []
        networks = [{
          addresses = [
            { ip = "198.51.100.10", mac = "fa:16:3e:00:00:01", type = "FIXED", version = 4 },
            { ip = "2001:db8::10", mac = "fa:16:3e:00:00:01", type = "FIXED", version = 6 },
          ]
          gateway_id = null
          id         = "mock-port"
          subnet_id  = null
        }]
      }
    }
  }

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
        region            = "GRA11"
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
        region            = "GRA11"
        swap              = 0
        vcpus             = 1
      }]
    }
  }
}

override_data {
  target = data.ovh_okms_secret.mesh_routes["dev"]
  values = {
    data = "{\"routes\":[\"10.10.0.0/20\",\"198.51.100.9/32\"],\"ops_lb_ip\":\"10.10.15.254\"}"
  }
}

variables {
  parent_zone             = "example.test"
  hub_service_name        = "mock-hub-project"
  operator_ssh_cidr       = "203.0.113.7/32"
  operator_ssh_public_key = "ssh-ed25519 AAAAmock operator"
  operators               = ["alice", "bob"]
  router_auth_keys        = { dev = "k" }
  # Plan never reads the key, so the tests do not touch the real one.
  operator_ssh_private_key_file = "/nonexistent/padc-hub-ssh"
  environments = {
    dev   = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = true }
    stage = { service_name = "mock-stage-project", okms_id = "okms-stage", routed = false }
  }
}

run "acl_allows_only_443" {
  command = plan

  assert {
    condition = alltrue([
      length(jsondecode(local.policy).acls) == 1,
      alltrue([for acl in jsondecode(local.policy).acls : acl.src == ["group:operators"]]),
      alltrue([for acl in jsondecode(local.policy).acls : acl.proto == "tcp"]),
      alltrue(flatten([for acl in jsondecode(local.policy).acls : [for dst in acl.dst : endswith(dst, ":443")]])),
    ])
    error_message = "The ACL must hold one rule from group:operators to port 443 only."
  }
}

run "acl_skips_env_without_routes" {
  command = plan

  assert {
    condition = alltrue([
      keys(jsondecode(local.policy).autoApprovers.routes) == ["10.10.0.0/20", "198.51.100.9/32"],
      alltrue([for tags in values(jsondecode(local.policy).autoApprovers.routes) : tags == ["tag:router-dev"]]),
      !strcontains(local.policy, "router-stage\"]"),
    ])
    error_message = "Only the routes of dev may be auto-approved, for tag:router-dev."
  }
}

run "tag_owners_cover_routers" {
  command = plan

  assert {
    condition     = keys(jsondecode(local.policy).tagOwners) == ["tag:router-dev", "tag:router-stage"]
    error_message = "tagOwners must define the router tag of every environment."
  }
}

run "extra_records_are_full_names" {
  command = plan

  assert {
    condition = alltrue([
      length(jsondecode(local.extra_records)) == length(local.ops_hostnames),
      alltrue([for r in jsondecode(local.extra_records) : r.type == "A" && !strcontains(r.name, "*") && endswith(r.name, ".ops.dev.${var.parent_zone}")]),
      alltrue([for r in jsondecode(local.extra_records) : r.value == "10.10.15.254"]),
    ])
    error_message = "Every extra record must be a full A name under ops.dev that points to the ops load balancer."
  }

  assert {
    condition     = toset([for r in jsondecode(local.extra_records) : r.name]) == toset(["dagster.ops.dev.${var.parent_zone}", "openmetadata.ops.dev.${var.parent_zone}"])
    error_message = "The extra records must cover dagster and openmetadata under ops.dev."
  }
}

run "delegation_has_no_label" {
  command = plan

  assert {
    condition = alltrue([
      for key, record in ovh_domain_zone_record.env_delegation :
      record.zone == var.parent_zone && record.subdomain == split("/", key)[0]
    ]) && length(ovh_domain_zone_record.env_delegation) == 6
    error_message = "Every delegation must be the name of its environment in the parent zone."
  }

  assert {
    condition     = ovh_domain_zone_record.mesh.subdomain == "mesh" && local.mesh_hostname == "mesh.${var.parent_zone}"
    error_message = "The mesh record and the Headscale hostname must be mesh in the parent zone."
  }
}

run "headscale_sg_off_by_default" {
  command = plan

  assert {
    condition     = length(ovh_cloud_security_group.headscale) == 0
    error_message = "The security group must not exist unless security_groups_enabled is true."
  }
}

run "headscale_firewall_ports" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.headscale_nftables, "policy drop;"),
      toset(regexall("ip saddr \\{ ([^}]+) \\} (tcp|udp) dport (\\d+) accept", local.headscale_nftables)) == toset([
        ["0.0.0.0/0", "tcp", "443"],
        ["0.0.0.0/0", "udp", "3478"],
        [var.operator_ssh_cidr, "tcp", "22"],
      ]),
    ])
    error_message = "The ruleset must drop by default and open exactly 443/tcp and 3478/udp to anywhere and 22/tcp to the operator."
  }
}

run "headscale_firewall_ipv6" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.headscale_nftables, "table inet srdp_firewall"),
      length(regexall("ip6 saddr [^\\n]*(tcp|udp) dport (22|443|3478)", local.headscale_nftables)) == 0,
      !strcontains(local.headscale_nftables, "hook forward"),
      !strcontains(local.headscale_nftables, "flush ruleset"),
      strcontains(local.headscale_nftables, "nd-neighbor-solicit"),
      strcontains(local.headscale_nftables, "ip6 saddr fe80::/10 udp sport 547 udp dport 546 accept"),
    ])
    error_message = "The ruleset must open no service port on IPv6, keep ND and DHCPv6, add no forward chain and never flush the ruleset."
  }
}

run "headscale_firewall_before_service" {
  command = plan

  assert {
    condition = alltrue([
      contains(yamldecode(local.cloud_init).packages, "nftables"),
      length([for f in yamldecode(local.cloud_init).write_files : f if f.path == "/etc/nftables.conf"]) == 1,
      alltrue([for f in yamldecode(local.cloud_init).write_files : trimspace(f.content) == trimspace(local.headscale_nftables) if f.path == "/etc/nftables.conf"]),
      alltrue([for f in yamldecode(local.cloud_init).write_files : f.defer == true if f.path == "/etc/nftables.conf"]),
      length([for f in yamldecode(local.cloud_init).write_files : f if f.path == "/etc/systemd/system/nftables.service.d/override.conf"]) == 1,
      alltrue([for f in yamldecode(local.cloud_init).write_files : f.permissions == "0644" && strcontains(f.content, "ExecStop=/usr/sbin/nft delete table inet srdp_firewall") && strcontains(f.content, "ExecStop=\n") if f.path == "/etc/systemd/system/nftables.service.d/override.conf"]),
      length(yamldecode(local.cloud_init).runcmd) == 1,
      yamldecode(local.cloud_init).runcmd[0] == ["sh", "-c", "nft -f /etc/nftables.conf && systemctl enable nftables.service && exec sh /usr/local/sbin/headscale-install.sh"],
    ])
    error_message = "The cloud-init must write the ruleset deferred, install nftables and load the ruleset before the Headscale install."
  }
}

run "sg_opens_only_mesh_ports" {
  command = plan

  variables {
    security_groups_enabled = true
  }

  assert {
    condition = toset([
      for r in ovh_cloud_security_group.headscale[0].rule : {
        port     = r.port_range_min
        max      = r.port_range_max
        protocol = r.protocol
        source   = r.remote_ip_prefix
      } if r.direction == "INGRESS"
      ]) == toset([
      { port = 443, max = 443, protocol = "TCP", source = "0.0.0.0/0" },
      { port = 3478, max = 3478, protocol = "UDP", source = "0.0.0.0/0" },
      { port = 22, max = 22, protocol = "TCP", source = var.operator_ssh_cidr },
    ])
    error_message = "Ingress must be exactly 443/TCP and 3478/UDP from anywhere and 22/TCP from the operator."
  }
}

run "policy_change_keeps_vm" {
  command = plan

  assert {
    condition = alltrue([
      !strcontains(local.cloud_init, "acls"),
      !strcontains(local.cloud_init, "extra_records"),
      ovh_cloud_instance.headscale.user_data == base64encode(local.cloud_init),
    ])
    error_message = "The cloud-init must not hold the policy or the records, so a change keeps the VM."
  }
}

run "config_points_to_policy" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.config, "path: /etc/headscale/policy.hujson"),
      strcontains(local.config, "extra_records_path: /etc/headscale/extra-records.json"),
      !strcontains(local.config, "controlplane.tailscale.com"),
      strcontains(local.config, "urls: []"),
      strcontains(local.config, "auto_update_enabled: false"),
      strcontains(local.config, "automatically_add_embedded_derp_region: true"),
    ])
    error_message = "The config must load the policy file and the extra records file."
  }
}

run "router_key_paths" {
  command = plan

  assert {
    condition = alltrue([
      ovh_okms_secret.router_key["dev"].path == "mesh/router-auth-key",
      ovh_okms_secret.router_key["dev"].okms_id == "okms-dev",
      length(ovh_okms_secret.router_key) == 1,
    ])
    error_message = "Each router key must go to mesh/router-auth-key in the OKMS of its environment."
  }
}

run "routed_env_needs_key" {
  command = plan

  variables {
    router_auth_keys = {}
  }

  expect_failures = [terraform_data.headscale_files]
}

run "empty_key_is_refused" {
  command = plan

  variables {
    router_auth_keys = { dev = "" }
  }

  expect_failures = [var.router_auth_keys]
}

run "no_routed_env_denies_all" {
  command = plan

  variables {
    router_auth_keys = {}
    environments = {
      dev   = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = false }
      stage = { service_name = "mock-stage-project", okms_id = "okms-stage", routed = false }
    }
  }

  assert {
    condition = alltrue([
      strcontains(local.policy, "\"acls\":[]"),
      length(jsondecode(local.policy).autoApprovers.routes) == 0,
    ])
    error_message = "Without a routed environment the policy must hold an empty acls list, which denies all."
  }
}
