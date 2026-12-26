# SPDX-License-Identifier: MPL-2.0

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
  github_hook_cidrs             = ["192.0.2.0/24", "198.51.100.0/24"]
  github_apps = {
    nonprod = { app_id = 1, installation_id = 2 }
    prod    = { app_id = 3, installation_id = 4 }
  }
  atlantis_secrets_dir = "tests/fixtures/secrets"
  environments = {
    dev   = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = true }
    stage = { service_name = "mock-stage-project", okms_id = "okms-stage", routed = false }
  }
}

run "atlantis_off_by_default" {
  command = plan

  variables {
    github_apps       = {}
    github_hook_cidrs = []
  }

  assert {
    condition = alltrue([
      length(ovh_cloud_security_group.atlantis) == 0,
      length(ovh_cloud_instance.atlantis) == 0,
      length(ovh_domain_zone_record.atlantis) == 0,
      length(ovh_me_api_oauth2_client.atlantis_dns) == 0,
      length(ovh_iam_policy.atlantis_dns) == 0,
      length(terraform_data.atlantis_files) == 0,
      length(terraform_data.atlantis_env) == 0,
    ])
    error_message = "With the default settings the hub must plan no Atlantis resource."
  }

  assert {
    condition     = length(regexall("\\{\\s*\\}", local.atlantis_nftables)) == 0
    error_message = "Without GitHub hook CIDRs the ruleset must not hold an empty set."
  }
}

run "atlantis_on_two_servers" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      toset(keys(ovh_cloud_instance.atlantis)) == toset(["nonprod", "prod"]),
      ovh_cloud_instance.atlantis["prod"].name == "platform-atlantis-prod",
    ])
    error_message = "Two servers, nonprod and prod."
  }
}

run "atlantis_vm_uses_own_group" {
  command = plan

  variables {
    atlantis_enabled        = true
    security_groups_enabled = true
  }

  override_resource {
    target = ovh_cloud_security_group.atlantis["nonprod"]
    values = { id = "sg-nonprod" }
  }

  override_resource {
    target = ovh_cloud_security_group.atlantis["prod"]
    values = { id = "sg-prod" }
  }

  assert {
    condition = alltrue([
      ovh_cloud_security_group.atlantis["nonprod"].name == "platform-atlantis-nonprod",
      ovh_cloud_security_group.atlantis["prod"].name == "platform-atlantis-prod",
      alltrue([for i in values(ovh_cloud_instance.atlantis) : length(i.security_group_ids) == 1]),
      toset(ovh_cloud_instance.atlantis["nonprod"].security_group_ids) == toset(["sg-nonprod"]),
      toset(ovh_cloud_instance.atlantis["prod"].security_group_ids) == toset(["sg-prod"]),
    ])
    error_message = "Each Atlantis VM must use exactly the security group of its own server."
  }
}

run "atlantis_ingress_is_webhook_and_ssh" {
  command = plan

  variables {
    atlantis_enabled        = true
    security_groups_enabled = true
  }

  assert {
    condition = alltrue([
      for sg in values(ovh_cloud_security_group.atlantis) : toset([
        for r in sg.rule : { port = r.port_range_min, cidr = r.remote_ip_prefix } if r.direction == "INGRESS"
        ]) == toset(concat(
        [for c in var.github_hook_cidrs : { port = 443, cidr = c }],
        [{ port = 22, cidr = "203.0.113.7/32" }],
      ))
    ])
    error_message = "Ingress must be 443 from each GitHub hook CIDR and 22 from the operator."
  }

  assert {
    condition = alltrue([
      for sg in values(ovh_cloud_security_group.atlantis) : alltrue([
        for r in sg.rule : r.remote_ip_prefix != "0.0.0.0/0" if r.direction == "INGRESS"
      ])
    ])
    error_message = "No ingress rule may open to 0.0.0.0/0."
  }
}

run "atlantis_sg_off_by_default" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      length(ovh_cloud_security_group.atlantis) == 0,
      length(ovh_cloud_instance.atlantis) == 2,
    ])
    error_message = "The security groups must not exist unless security_groups_enabled is true."
  }
}

run "atlantis_firewall_ports" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      strcontains(local.atlantis_nftables, "policy drop;"),
      toset(regexall("ip saddr \\{ ([^}]+) \\} (tcp|udp) dport (\\d+) accept", local.atlantis_nftables)) == toset([
        [join(", ", var.github_hook_cidrs), "tcp", "443"],
        [var.operator_ssh_cidr, "tcp", "22"],
      ]),
      length(regexall("ip saddr [^\\n]*dport 4141", local.atlantis_nftables)) == 0,
      jsonencode(regexall("iifname \"([^\"]+)\" (tcp|udp) dport (\\d+) accept", local.atlantis_nftables)) == jsonencode([["tailscale0", "tcp", "4141"]]),
      !strcontains(local.atlantis_nftables, "0.0.0.0/0"),
    ])
    error_message = "The ruleset must drop by default and open 443/tcp to the GitHub hook CIDRs and 22/tcp to the operator only, and 4141/tcp on tailscale0 only."
  }
}

run "atlantis_firewall_ipv6" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      strcontains(local.atlantis_nftables, "table inet srdp_firewall"),
      length(regexall("ip6 saddr [^\\n]*(tcp|udp) dport (22|443|4141)", local.atlantis_nftables)) == 0,
      !strcontains(local.atlantis_nftables, "hook forward"),
      !strcontains(local.atlantis_nftables, "flush ruleset"),
      strcontains(local.atlantis_nftables, "nd-neighbor-solicit"),
      strcontains(local.atlantis_nftables, "ip6 saddr fe80::/10 udp sport 547 udp dport 546 accept"),
    ])
    error_message = "The ruleset must open no service port on IPv6, keep ND and DHCPv6, add no forward chain and never flush the ruleset."
  }
}

run "atlantis_firewall_before_service" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      contains(yamldecode(local.atlantis_cloud_init).packages, "nftables"),
      length([for f in yamldecode(local.atlantis_cloud_init).write_files : f if f.path == "/etc/nftables.conf"]) == 1,
      alltrue([for f in yamldecode(local.atlantis_cloud_init).write_files : trimspace(f.content) == trimspace(local.atlantis_nftables) if f.path == "/etc/nftables.conf"]),
      alltrue([for f in yamldecode(local.atlantis_cloud_init).write_files : f.defer == true if f.path == "/etc/nftables.conf"]),
      length([for f in yamldecode(local.atlantis_cloud_init).write_files : f if f.path == "/etc/systemd/system/nftables.service.d/override.conf"]) == 1,
      alltrue([for f in yamldecode(local.atlantis_cloud_init).write_files : f.permissions == "0644" && strcontains(f.content, "ExecStop=/usr/sbin/nft delete table inet srdp_firewall") && strcontains(f.content, "ExecStop=\n") if f.path == "/etc/systemd/system/nftables.service.d/override.conf"]),
      length(yamldecode(local.atlantis_cloud_init).runcmd) == 1,
      yamldecode(local.atlantis_cloud_init).runcmd[0] == ["sh", "-c", "nft -f /etc/nftables.conf && systemctl enable nftables.service && /usr/local/sbin/atlantis-install.sh && exec /usr/local/sbin/tailscale-install.sh"],
      length([for f in yamldecode(local.atlantis_cloud_init).write_files : f if f.path == "/usr/local/sbin/tailscale-install.sh"]) == 1,
      alltrue([for f in yamldecode(local.atlantis_cloud_init).write_files : f.permissions == "0700" && strcontains(f.content, "sha256sum -c") && strcontains(f.content, "systemctl enable --now tailscaled") && !strcontains(f.content, "tailscale up") if f.path == "/usr/local/sbin/tailscale-install.sh"]),
    ])
    error_message = "The cloud-init must write the ruleset deferred, install nftables and load the ruleset before the Atlantis install."
  }
}

run "atlantis_records_in_env_zones" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      ovh_domain_zone_record.atlantis["nonprod"].zone == "dev.hhs.example.test",
      ovh_domain_zone_record.atlantis["nonprod"].subdomain == "atlantis",
      ovh_domain_zone_record.atlantis["prod"].zone == "prod.hhs.example.test",
      ovh_domain_zone_record.atlantis["prod"].subdomain == "atlantis",
    ])
    error_message = "Each Atlantis record must live in the zone of its environment."
  }
}

run "atlantis_records_target_own_vm" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  override_resource {
    target = ovh_cloud_instance.atlantis["nonprod"]
    values = {
      current_state = {
        flavor          = { disk = 25, ephemeral = 0, id = "mock-flavor", name = "d2-2", ram = 2048, swap = 0, vcpus = 1 }
        group           = null
        host_id         = "mock-host"
        image           = { deprecated = false, id = "mock-image", name = "Debian 12", size = 0, status = "active" }
        location        = { availability_zone = null, region = "GRA11" }
        locked          = false
        name            = "platform-atlantis-nonprod"
        power_state     = "running"
        project_id      = "mock-hub-project"
        security_groups = []
        shares          = []
        ssh_key_name    = "platform-hub-operator"
        user_id         = "mock-user"
        volumes         = []
        networks = [{
          addresses = [
            { ip = "198.51.100.21", mac = "fa:16:3e:00:00:02", type = "FIXED", version = 4 },
            { ip = "2001:db8::21", mac = "fa:16:3e:00:00:02", type = "FIXED", version = 6 },
          ]
          gateway_id = null
          id         = "mock-port"
          subnet_id  = null
        }]
      }
    }
  }

  override_resource {
    target = ovh_cloud_instance.atlantis["prod"]
    values = {
      current_state = {
        flavor          = { disk = 25, ephemeral = 0, id = "mock-flavor", name = "d2-2", ram = 2048, swap = 0, vcpus = 1 }
        group           = null
        host_id         = "mock-host"
        image           = { deprecated = false, id = "mock-image", name = "Debian 12", size = 0, status = "active" }
        location        = { availability_zone = null, region = "GRA11" }
        locked          = false
        name            = "platform-atlantis-prod"
        power_state     = "running"
        project_id      = "mock-hub-project"
        security_groups = []
        shares          = []
        ssh_key_name    = "platform-hub-operator"
        user_id         = "mock-user"
        volumes         = []
        networks = [{
          addresses = [
            { ip = "198.51.100.22", mac = "fa:16:3e:00:00:02", type = "FIXED", version = 4 },
            { ip = "2001:db8::22", mac = "fa:16:3e:00:00:02", type = "FIXED", version = 6 },
          ]
          gateway_id = null
          id         = "mock-port"
          subnet_id  = null
        }]
      }
    }
  }

  assert {
    condition = alltrue([
      ovh_domain_zone_record.atlantis["nonprod"].target == "198.51.100.21",
      ovh_domain_zone_record.atlantis["prod"].target == "198.51.100.22",
    ])
    error_message = "Each Atlantis record must target the public IPv4 of its own VM."
  }
}

run "atlantis_dns_key_scoped" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  override_data {
    target = data.ovh_domain_zone.parent
    values = {
      name_servers = ["dns1.example.test", "ns1.example.test"]
      urn          = "urn:v1:eu:resource:dnsZone:example.test"
    }
  }

  override_data {
    target = data.ovh_domain_zone.env["dev"]
    values = {
      name_servers = ["dns1.example.test", "ns1.example.test"]
      urn          = "urn:v1:eu:resource:dnsZone:dev.hhs.example.test"
    }
  }

  override_data {
    target = data.ovh_domain_zone.env["stage"]
    values = {
      name_servers = ["dns1.example.test", "ns1.example.test"]
      urn          = "urn:v1:eu:resource:dnsZone:stage.hhs.example.test"
    }
  }

  override_data {
    target = data.ovh_domain_zone.env["prod"]
    values = {
      name_servers = ["dns1.example.test", "ns1.example.test"]
      urn          = "urn:v1:eu:resource:dnsZone:prod.hhs.example.test"
    }
  }

  override_resource {
    target = ovh_me_api_oauth2_client.atlantis_dns["nonprod"]
    values = { identity = "urn:v1:eu:identity:credential:atlantis-nonprod" }
  }

  override_resource {
    target = ovh_me_api_oauth2_client.atlantis_dns["prod"]
    values = { identity = "urn:v1:eu:identity:credential:atlantis-prod" }
  }

  assert {
    condition = alltrue([
      ovh_iam_policy.atlantis_dns["prod"].allow == toset(local.dns_record_actions),
      ovh_iam_policy.atlantis_dns["nonprod"].allow == toset(local.dns_record_actions),
      ovh_iam_policy.atlantis_dns["prod"].resources == toset(["urn:v1:eu:resource:dnsZone:prod.hhs.example.test"]),
      ovh_iam_policy.atlantis_dns["nonprod"].resources == toset(["urn:v1:eu:resource:dnsZone:dev.hhs.example.test"]),
      ovh_iam_policy.atlantis_dns["prod"].identities == toset(["urn:v1:eu:identity:credential:atlantis-prod"]),
      ovh_iam_policy.atlantis_dns["nonprod"].identities == toset(["urn:v1:eu:identity:credential:atlantis-nonprod"]),
    ])
    error_message = "Each DNS policy must bind its own client to the DNS record actions on its own zone only."
  }
}

run "atlantis_needs_hook_cidrs" {
  command = plan

  variables {
    atlantis_enabled  = true
    github_hook_cidrs = []
  }

  expect_failures = [ovh_cloud_instance.atlantis]
}

run "atlantis_rejects_open_cidr" {
  command = plan

  variables {
    github_hook_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.github_hook_cidrs]
}

run "atlantis_rejects_unsafe_user" {
  command = plan

  variables {
    atlantis_command_users = ["$(id)"]
  }

  expect_failures = [var.atlantis_command_users]
}

run "atlantis_rejects_bot_approver" {
  command = plan

  variables {
    atlantis_destroy_approvers = ["platform-deploy-agent[bot]"]
  }

  expect_failures = [var.atlantis_destroy_approvers]
}

run "atlantis_rejects_glob_approver" {
  command = plan

  variables {
    atlantis_destroy_approvers = ["*"]
  }

  expect_failures = [var.atlantis_destroy_approvers]
}

run "atlantis_padc_run_destroy_approvers" {
  command = plan
  assert {
    condition     = strcontains(local.atlantis_padc_run, "CorneeldH) ;;")
    error_message = "padc-run must list the destroy approvers in a case pattern."
  }
  assert {
    condition     = strcontains(local.atlantis_padc_run, "$DIR/DESTROY")
    error_message = "padc-run must check the DESTROY marker in DIR."
  }
  assert {
    condition     = !strcontains(local.atlantis_padc_run, "platform-deploy-agent")
    error_message = "The agent App must not be a destroy approver."
  }
}

run "atlantis_needs_app_per_server" {
  command = plan

  variables {
    atlantis_enabled = true
    github_apps      = { nonprod = { app_id = 1, installation_id = 2 } }
  }

  expect_failures = [ovh_cloud_instance.atlantis]
}

run "atlantis_own_app_per_server" {
  command = plan

  assert {
    condition = alltrue([
      local.atlantis_app_key_files["nonprod"] == "tests/fixtures/secrets/github-app-platform-atlantis-nonprod.pem",
      local.atlantis_app_key_files["prod"] == "tests/fixtures/secrets/github-app-platform-atlantis-prod.pem",
    ])
    error_message = "Each server must read the pem of its own App only."
  }
}

run "atlantis_rejects_unknown_app_server" {
  command = plan

  variables {
    github_apps = { production = { app_id = 1, installation_id = 2 } }
  }

  expect_failures = [var.github_apps]
}

run "atlantis_rejects_zero_prefix" {
  command = plan

  variables {
    github_hook_cidrs = ["1.2.3.4/0"]
  }

  expect_failures = [var.github_hook_cidrs]
}

run "atlantis_rejects_ipv6_cidr" {
  command = plan

  variables {
    github_hook_cidrs = ["2001:db8::/32"]
  }

  expect_failures = [var.github_hook_cidrs]
}

run "atlantis_server_flags" {
  command = plan

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        yamldecode(local.atlantis_server_config[k])["executable-name"] == s.command,
        yamldecode(local.atlantis_server_config[k])["vcs-status-name"] == s.command,
        yamldecode(local.atlantis_server_config[k])["allow-fork-prs"] == false,
        yamldecode(local.atlantis_server_config[k])["repo-allowlist"] == "github.com/ceferonl/polder",
        yamldecode(local.atlantis_server_config[k])["restrict-file-list"] == true,
        yamldecode(local.atlantis_server_config[k])["hide-prev-plan-comments"] == true,
        yamldecode(local.atlantis_server_config[k])["gh-app-id"] == var.github_apps[k].app_id,
        yamldecode(local.atlantis_server_config[k])["gh-app-installation-id"] == var.github_apps[k].installation_id,
        yamldecode(local.atlantis_server_config[k])["gh-app-key-file"] == "/etc/atlantis/github-app.pem",
        yamldecode(local.atlantis_server_config[k])["write-git-creds"] == true,
        yamldecode(local.atlantis_server_config[k])["repo-config"] == "/etc/atlantis/repos.yaml",
        yamldecode(local.atlantis_server_config[k])["port"] == 4141,
        yamldecode(local.atlantis_server_config[k])["atlantis-url"] == "https://${local.atlantis_hostnames[k]}",
        yamldecode(local.atlantis_server_config[k])["data-dir"] == "/var/lib/atlantis",
        yamldecode(local.atlantis_server_config[k])["default-tf-distribution"] == "opentofu",
        yamldecode(local.atlantis_server_config[k])["default-tf-version"] == "v1.13.13",
        !contains(keys(yamldecode(local.atlantis_server_config[k])), "gh-webhook-secret"),
      ]
    ]))
    error_message = "Each server config must carry the flags of its own command, name and app, and no webhook secret."
  }

  assert {
    condition     = yamldecode(local.atlantis_server_config["nonprod"])["gh-app-id"] != yamldecode(local.atlantis_server_config["prod"])["gh-app-id"]
    error_message = "The servers must not share one App id."
  }

  assert {
    condition     = local.atlantis_servers["nonprod"].command == "atlantis" && local.atlantis_servers["prod"].command == "atlantis-prod"
    error_message = "The commands must be atlantis and atlantis-prod."
  }
}

run "atlantis_mergeable_only" {
  command = plan

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        yamldecode(local.atlantis_repos_config[k]).repos[0].plan_requirements == ["mergeable"],
        yamldecode(local.atlantis_repos_config[k]).repos[0].apply_requirements == ["mergeable"],
        yamldecode(local.atlantis_repos_config[k]).repos[0].import_requirements == ["mergeable"],
        yamldecode(local.atlantis_repos_config[k]).repos[0].allow_custom_workflows == false,
        yamldecode(local.atlantis_repos_config[k]).repos[0].allowed_overrides == ["workflow"],
        yamldecode(local.atlantis_repos_config[k]).repos[0].repo_config_file == "deploy/opentofu/ovhcloud/lakehouse/atlantis-${k}.yaml",
      ]
    ]))
    error_message = "Every environment must ask mergeable only, allow no custom workflow and read its own repo file."
  }
}

run "atlantis_workflows_per_server" {
  command = plan

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        toset(yamldecode(local.atlantis_repos_config[k]).repos[0].allowed_workflows) == toset(s.envs),
        toset(keys(yamldecode(local.atlantis_repos_config[k]).workflows)) == toset(concat(s.envs, ["default"])),
      ]
    ]))
    error_message = "Each server must allow and define only the workflows of its own environments."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for stage in [
          yamldecode(local.atlantis_repos_config[k]).workflows["default"].plan,
          yamldecode(local.atlantis_repos_config[k]).workflows["default"].apply,
          ] : [
          length(stage.steps) == 1,
          !strcontains(jsonencode(stage.steps), "tofu"),
          strcontains(stage.steps[length(stage.steps) - 1].run, "exit 1"),
        ]
      ]
    ]))
    error_message = "The default workflow must only fail, so a project without workflow cannot plan or apply."
  }

  assert {
    condition     = yamldecode(local.atlantis_repos_config["prod"]).repos[0].allowed_workflows == ["prod"]
    error_message = "The prod server must allow the prod workflow only."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for w in values(yamldecode(local.atlantis_repos_config[k]).workflows) : [
          for stage in [w.plan, w.apply] : [
            for st in stage.steps : st.run.output == "show" if can(st.run.command) && strcontains(st.run.command, "padc-run")
          ]
        ]
      ]
    ]))
    error_message = "Every padc-run step must show the fixed messages of padc-run."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for e in s.envs : [
          yamldecode(local.atlantis_repos_config[k]).workflows[e].plan.steps[0].run.command == "/usr/local/bin/padc-run ${e} plan",
          yamldecode(local.atlantis_repos_config[k]).workflows[e].apply.steps[0].run.command == "/usr/local/bin/padc-run ${e} apply",
        ]
      ]
    ]))
    error_message = "Each workflow must call padc-run with its own environment, and nothing may change its exit code."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for e in s.envs : yamldecode(local.atlantis_repos_config[k]).workflows[e].plan.steps[1].run == "cat padc-summary.txt"
      ]
    ]))
    error_message = "The second plan step must only show padc-summary.txt."
  }
}

run "atlantis_authz_allowlist" {
  command = plan

  assert {
    condition = alltrue([
      for u in var.atlantis_command_users : strcontains(local.atlantis_authz["prod"], "\"${u}\")")
    ])
    error_message = "Every command user must be a double-quoted case pattern, or [bot] is a glob."
  }

  assert {
    condition     = alltrue([for u in var.atlantis_command_users : !startswith(u, "platform-atlantis")])
    error_message = "No command user may be the bot of an Atlantis App."
  }

  assert {
    condition     = strcontains(local.atlantis_authz["prod"], "echo pass")
    error_message = "The authz script must print pass for an allowed user."
  }

  assert {
    condition = alltrue([
      for k, t in local.atlantis_authz : length(regexall("echo pass", t)) == length(var.atlantis_command_users) + length(var.atlantis_plan_users)
    ])
    error_message = "Only the allowed users may reach echo pass."
  }

  assert {
    condition = alltrue([
      for u in var.atlantis_plan_users : strcontains(local.atlantis_authz["prod"], "\"${u}\")")
    ])
    error_message = "Every plan user must be a double-quoted case pattern, or [bot] is a glob."
  }

  assert {
    condition = alltrue([
      for k, t in local.atlantis_authz : strcontains(t, "if [ \"$1\" = plan ]; then")
    ])
    error_message = "A plan user must pass only when the command is plan."
  }

  assert {
    condition     = alltrue([for u in var.atlantis_plan_users : !startswith(u, "platform-atlantis")])
    error_message = "No plan user may be the bot of an Atlantis App."
  }

  assert {
    condition = alltrue([
      for k, t in local.atlantis_authz : length(split("*)", t)) == 2 && !strcontains(split("*)", t)[1], "pass")
    ])
    error_message = "The default branch must not print pass."
  }

  assert {
    condition = alltrue([
      for k in keys(local.atlantis_servers) :
      yamldecode(local.atlantis_repos_config[k]).team_authz.command == "/usr/local/bin/atlantis-authz"
    ])
    error_message = "team_authz must run the authz script, at the top level next to repos."
  }
}

run "atlantis_proxy_webhook_only" {
  command = plan

  assert {
    condition = alltrue([
      for k in keys(local.atlantis_servers) : alltrue([
        length(yamldecode(local.atlantis_traefik_routes[k]).http.routers) == 1,
        one(values(yamldecode(local.atlantis_traefik_routes[k]).http.routers)).rule == "Host(`${local.atlantis_hostnames[k]}`) && Path(`/events`) && Method(`POST`)",
        one(values(yamldecode(local.atlantis_traefik_routes[k]).http.routers)).entryPoints == ["websecure"],
        length(yamldecode(local.atlantis_traefik_routes[k]).http.services) == 1,
        one(values(yamldecode(local.atlantis_traefik_routes[k]).http.services)).loadBalancer.servers[0].url == "http://127.0.0.1:4141",
      ])
    ])
    error_message = "The proxy must have one router, for POST /events on the own host, and one service on 127.0.0.1:4141."
  }
}

run "atlantis_proxy_dns01" {
  command = plan

  assert {
    condition = alltrue([
      for k in keys(local.atlantis_servers) : alltrue([
        keys(yamldecode(local.atlantis_traefik_static[k]).entryPoints) == ["websecure"],
        yamldecode(local.atlantis_traefik_static[k]).entryPoints.websecure.address == ":443",
        !can(yamldecode(local.atlantis_traefik_static[k]).api),
        yamldecode(local.atlantis_traefik_static[k]).certificatesResolvers.le.acme.dnsChallenge.provider == "ovh",
      ])
    ])
    error_message = "Traefik must listen on :443 only, have no dashboard and get certificates by DNS-01 with provider ovh."
  }
}

run "atlantis_env_files_per_server" {
  command = plan

  variables {
    atlantis_enabled = true
    environments = {
      dev   = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = true }
      stage = { service_name = "mock-stage-project", okms_id = "okms-stage", routed = false }
      prod  = { service_name = "mock-prod-project", okms_id = "okms-prod", routed = false }
    }
  }

  assert {
    condition     = toset(keys(terraform_data.atlantis_env)) == toset(["nonprod/dev", "nonprod/stage", "prod/prod"])
    error_message = "Each server must get the secrets of its own environments only."
  }

  assert {
    condition     = toset(keys(terraform_data.atlantis_files)) == toset(["nonprod", "prod"])
    error_message = "Each server must have one files resource."
  }

  assert {
    condition = alltrue([
      for e in ["dev", "stage", "prod"] : alltrue([
        contains(flatten(values(local.atlantis_env_install_commands)), "sudo install -m 0600 -o padc-${e}-plan -g padc-${e}-plan /home/debian/padc-upload-${e}/split/plan.secrets /etc/padc/${e}/plan.secrets"),
        contains(flatten(values(local.atlantis_env_install_commands)), "sudo install -m 0600 -o padc-${e}-apply -g padc-${e}-apply /home/debian/padc-upload-${e}/split/apply.secrets /etc/padc/${e}/apply.secrets"),
        contains(flatten(values(local.atlantis_env_install_commands)), "sudo install -m 0640 -o root -g padc-${e} /home/debian/padc-upload-${e}/backend.hcl /etc/padc/${e}/backend.hcl"),
      ])
    ])
    error_message = "plan.secrets and apply.secrets must be 0600 for their own user, and backend.hcl 0640 for the group of the environment."
  }

  assert {
    condition     = alltrue([for l in flatten(values(local.atlantis_env_install_commands)) : !strcontains(l, "/etc/atlantis/env")])
    error_message = "No env file may go to /etc/atlantis/env."
  }
}

run "atlantis_vm_paths_match" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.atlantis_padc_tofu, "/etc/padc/"),
      strcontains(local.atlantis_padc_tofu, "/var/lib/padc/"),
    ])
    error_message = "padc-tofu must read the secrets from /etc/padc and work under /var/lib/padc."
  }

  assert {
    condition = alltrue([
      strcontains(local.atlantis_padc_tofu, "/usr/bin/python3 -I /usr/local/lib/padc/plan_guard.py"),
    ])
    error_message = "padc-tofu must run the plan guard installed on the VM, isolated with -I, not one from the checkout."
  }

  assert {
    condition = alltrue([
      strcontains(local.atlantis_cloud_init, local.atlantis_vm_paths.atlantis_env),
      strcontains(local.atlantis_cloud_init, local.atlantis_vm_paths.traefik_env),
      strcontains(local.atlantis_cloud_init, "/usr/local/bin/tofu"),
    ])
    error_message = "Cloud-init must name the env files and install tofu on the PATH."
  }

  assert {
    condition = alltrue([
      for line in [
        "sudo install -m 0755 -o root -g root /home/debian/padc-upload/atlantis-authz /usr/local/bin/atlantis-authz",
        "sudo install -m 0755 -o root -g root /home/debian/padc-upload/padc-tofu /usr/local/bin/padc-tofu",
        "sudo install -D -m 0644 -o root -g root /home/debian/padc-upload/plan-guard /usr/local/lib/padc/plan_guard.py",
        "sudo install -m 0755 -o root -g root /home/debian/padc-upload/padc-run /usr/local/bin/padc-run",
        "sudo install -m 0600 -o atlantis -g atlantis /home/debian/padc-upload/github-app.pem /etc/atlantis/github-app.pem",
        "sudo install -m 0600 -o atlantis -g atlantis /home/debian/padc-upload/atlantis.env /etc/atlantis/atlantis.env",
        "sudo install -m 0600 -o root -g root /home/debian/padc-upload/traefik.env /etc/atlantis/traefik.env",
        "sudo install -m 0640 -o root -g atlantis /home/debian/padc-upload/atlantis-server.yaml /etc/atlantis/server.yaml",
        "sudo install -m 0640 -o root -g atlantis /home/debian/padc-upload/atlantis-repos.yaml /etc/atlantis/repos.yaml",
        "sudo install -m 0640 -o root -g traefik /home/debian/padc-upload/traefik.yaml /etc/traefik/traefik.yaml",
        "sudo install -m 0640 -o root -g traefik /home/debian/padc-upload/traefik-routes.yaml /etc/traefik/traefik-routes.yaml",
        "sudo install -m 0700 -o root -g root /home/debian/padc-upload/padc-split-secrets /usr/local/sbin/padc-split-secrets",
        "sudo visudo -cf /home/debian/padc-upload/padc-sudoers",
        "sudo install -m 0440 -o root -g root /home/debian/padc-upload/padc-sudoers /etc/sudoers.d/padc",
      ] : contains(local.atlantis_install_commands, line)
    ])
    error_message = "Each file must be installed with its own mode, owner and destination."
  }

  assert {
    condition     = length([for l in local.atlantis_install_commands : l if startswith(l, "sudo install ")]) == 13
    error_message = "No install line may be added or dropped without a test."
  }

  assert {
    condition = (
      index(local.atlantis_install_commands, "sudo visudo -cf /home/debian/padc-upload/padc-sudoers")
      < index(local.atlantis_install_commands, "sudo install -m 0440 -o root -g root /home/debian/padc-upload/padc-sudoers /etc/sudoers.d/padc")
    )
    error_message = "visudo must check the sudoers file before it is installed."
  }

  assert {
    condition     = strcontains(local.atlantis_cloud_init, "install -d -m 0750 -o root -g traefik /etc/traefik")
    error_message = "Cloud-init must make the Traefik config directory readable for the traefik group."
  }
}

run "atlantis_padc_run_checks_dir" {
  command = plan

  assert {
    condition = alltrue([
      strcontains(local.atlantis_padc_run, "expected=\"deploy/opentofu/ovhcloud/lakehouse/envs/$env\""),
      strcontains(local.atlantis_padc_run, "if [ \"$${REPO_REL_DIR:-}\" != \"$expected\" ]; then"),
      strcontains(local.atlantis_padc_run, "exit 2"),
      strcontains(local.atlantis_padc_run, "set -eu"),
    ])
    error_message = "padc-run must compare REPO_REL_DIR with the directory of the environment and exit 2."
  }

  assert {
    condition     = startswith(local.atlantis_padc_run, "#!/bin/sh\n# SPDX-License-Identifier: MPL-2.0\n")
    error_message = "padc-run must start with the shebang and then the SPDX line."
  }

  assert {
    condition     = startswith(local.atlantis_padc_tofu, "#!/bin/sh\n# SPDX-License-Identifier: MPL-2.0\n")
    error_message = "padc-tofu must start with the shebang and then the SPDX line."
  }
}

run "atlantis_padc_tofu_kills_leftovers" {
  command = plan

  assert {
    condition     = strcontains(split("tar -xf -", local.atlantis_padc_tofu)[0], "\nkill -KILL -1 2>/dev/null || true\n")
    error_message = "padc-tofu must kill every process of its user before it unpacks the input."
  }

  assert {
    condition     = strcontains(local.atlantis_padc_tofu, "\ntrap 'kill -KILL -1 2>/dev/null || true; rm -rf \"$work\"' EXIT\n")
    error_message = "The EXIT trap of padc-tofu must kill every process of its user and then remove the work directory."
  }
}

run "atlantis_no_tofu_outside_padc_run" {
  command = plan

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for w in values(yamldecode(local.atlantis_repos_config[k]).workflows) : [
          for stage in ["plan", "apply", "import", "state_rm"] : !strcontains(jsonencode(w[stage].steps), "tofu")
        ]
      ]
    ]))
    error_message = "No workflow step may call tofu; only padc-run runs it."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for w in values(yamldecode(local.atlantis_repos_config[k]).workflows) : [
          for stage in ["plan", "apply", "import", "state_rm"] : [
            for st in w[stage].steps : can(st.run)
          ]
        ]
      ]
    ]))
    error_message = "Every workflow step must be a run step, so no built-in step runs tofu as atlantis."
  }
}

run "atlantis_stages_fail_closed" {
  command = plan

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for w in values(yamldecode(local.atlantis_repos_config[k]).workflows) : [
          toset(keys(w)) == toset(["plan", "apply", "import", "state_rm"]),
          [for stage in ["import", "state_rm"] : length(w[stage].steps) == 1],
          [for stage in ["import", "state_rm"] : strcontains(w[stage].steps[0].run, "exit 1")],
        ]
      ]
    ]))
    error_message = "Every workflow must define plan, apply, import and state_rm, and import and state_rm must only fail."
  }
}

run "atlantis_service_allows_sudo" {
  command = plan

  assert {
    condition = alltrue([
      !strcontains(one([for f in yamldecode(local.atlantis_cloud_init).write_files : f.content if f.path == "/etc/systemd/system/atlantis.service"]), "NoNewPrivileges"),
      strcontains(one([for f in yamldecode(local.atlantis_cloud_init).write_files : f.content if f.path == "/etc/systemd/system/atlantis.service"]), "ProtectSystem=full"),
      strcontains(one([for f in yamldecode(local.atlantis_cloud_init).write_files : f.content if f.path == "/etc/systemd/system/atlantis.service"]), "PrivateTmp=true"),
    ])
    error_message = "atlantis.service must allow sudo, so no NoNewPrivileges, and keep ProtectSystem=full and PrivateTmp=true."
  }

  assert {
    condition     = strcontains(one([for f in yamldecode(local.atlantis_cloud_init).write_files : f.content if f.path == "/etc/systemd/system/traefik.service"]), "NoNewPrivileges=true")
    error_message = "traefik.service must keep NoNewPrivileges=true."
  }
}

run "atlantis_sudoers_per_env" {
  command = plan

  assert {
    condition = alltrue([
      for k, s in local.atlantis_servers : toset([
        for l in split("\n", local.atlantis_padc_sudoers[k]) : l if trimspace(l) != "" && !startswith(l, "#")
        ]) == toset(concat(
        ["Defaults!/usr/local/bin/padc-tofu env_reset, !use_pty"],
        flatten([for e in s.envs : [
          "atlantis ALL=(padc-${e}-plan) NOPASSWD: /usr/local/bin/padc-tofu ${e} plan",
          "atlantis ALL=(padc-${e}-apply) NOPASSWD: /usr/local/bin/padc-tofu ${e} apply",
        ]]),
      ))
    ])
    error_message = "The sudoers file must hold env_reset and exactly one rule per environment and account of its own server."
  }

  assert {
    condition = alltrue([
      for k, s in local.atlantis_servers : length([
        for l in split("\n", local.atlantis_padc_sudoers[k]) : l if trimspace(l) != "" && !startswith(l, "#")
      ]) == 1 + 2 * length(s.envs)
    ])
    error_message = "The sudoers file must have no extra or repeated rule."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        !strcontains(local.atlantis_padc_sudoers[k], "SETENV"),
        !strcontains(local.atlantis_padc_sudoers[k], "ALL)"),
        [
          for other, o in local.atlantis_servers : [
            for e in o.envs : !strcontains(local.atlantis_padc_sudoers[k], "padc-${e}-") && !strcontains(local.atlantis_padc_sudoers[k], " ${e} ")
          ] if other != k
        ],
      ]
    ]))
    error_message = "No sudoers rule may set SETENV, run as ALL or name an environment of the other server."
  }
}

run "atlantis_padc_accounts_per_server" {
  command = plan

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for l in local.atlantis_padc_setup_commands[k] : [
          length(regexall("padc-[a-z]+(?:-[a-z]+)?", l)) > 0,
          [
            for n in regexall("padc-[a-z]+(?:-[a-z]+)?", l) : contains(concat(
              [for e in s.envs : "padc-${e}"],
              flatten([for e in s.envs : ["padc-${e}-plan", "padc-${e}-apply"]]),
            ), n)
          ],
        ] if strcontains(l, "useradd") || strcontains(l, "groupadd")
      ]
    ]))
    error_message = "Each useradd and groupadd line must name only the group or the users of an environment of its own server."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for l in local.atlantis_padc_setup_commands[k] : [
          !strcontains(l, "usermod"),
          !strcontains(l, "gpasswd"),
          !strcontains(l, "atlantis"),
        ]
      ]
    ]))
    error_message = "The padc setup must not change any other user, so atlantis joins no padc group."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for e in s.envs : [
          contains(local.atlantis_padc_setup_commands[k], "sudo install -d -m 0750 -o root -g padc-${e} /etc/padc/${e}"),
          [
            for a in ["plan", "apply"] :
            contains(local.atlantis_padc_setup_commands[k], "sudo install -d -m 0700 -o padc-${e}-${a} -g padc-${e}-${a} /var/lib/padc/${e}-${a}")
          ],
        ]
      ]
    ]))
    error_message = "Each environment must get /etc/padc/<env> for its group and a private home per account."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for e in s.envs : [
          for a in ["plan", "apply"] : [
            for f in ["cron", "at"] :
            contains(local.atlantis_padc_setup_commands[k], "grep -qx padc-${e}-${a} /etc/${f}.deny 2>/dev/null || echo padc-${e}-${a} | sudo tee -a /etc/${f}.deny >/dev/null")
          ]
        ]
      ]
    ]))
    error_message = "Each padc user must be in /etc/cron.deny and /etc/at.deny, so no job of PR code outlives its run."
  }
}

run "atlantis_env_cleans_upload_dir" {
  command = plan

  variables {
    atlantis_enabled = true
    environments = {
      dev   = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = true }
      stage = { service_name = "mock-stage-project", okms_id = "okms-stage", routed = false }
      prod  = { service_name = "mock-prod-project", okms_id = "okms-prod", routed = false }
    }
  }

  assert {
    condition     = toset(keys(local.atlantis_env_install_commands)) == toset(["nonprod/dev", "nonprod/stage", "prod/prod"])
    error_message = "Each environment must have its own install commands."
  }

  assert {
    condition = alltrue([
      for key, cmds in local.atlantis_env_install_commands :
      cmds[0] == "trap 'sudo rm -rf /home/debian/padc-upload-${split("/", key)[1]}' EXIT"
    ])
    error_message = "Each env install must first set a trap that removes the upload dir on every outcome."
  }

  assert {
    condition = alltrue([
      for key, cmds in local.atlantis_env_install_commands :
      index(cmds, "sudo /usr/local/sbin/padc-split-secrets /home/debian/padc-upload-${split("/", key)[1]}/secrets /home/debian/padc-upload-${split("/", key)[1]}/split") > 0
    ])
    error_message = "The split must run after the trap."
  }

  assert {
    condition = alltrue([
      for key, cmds in local.atlantis_env_install_commands :
      index(cmds, [for l in cmds : l if startswith(l, "sha256sum --check --strict ")][0]) < index(cmds, [for l in cmds : l if startswith(l, "sudo install -m")][0])
    ])
    error_message = "The sha256 check must run before the first install."
  }

  assert {
    condition = alltrue([
      for key, cmds in local.atlantis_env_install_commands :
      index(cmds, [for l in cmds : l if startswith(l, "sha256sum --check --strict ")][0]) < index(cmds, [for l in cmds : l if strcontains(l, "padc-split-secrets")][0])
    ])
    error_message = "The sha256 check must run before the split."
  }

  assert {
    condition = alltrue([
      for key, cmds in local.atlantis_env_install_commands : alltrue([
        for n in ["secrets", "backend.hcl"] : strcontains(join("\n", cmds), "  /home/debian/padc-upload-${split("/", key)[1]}/${n}\n")
      ])
    ])
    error_message = "The sha256 check must list the secrets and backend.hcl files."
  }

  assert {
    condition     = alltrue([for key, cmds in local.atlantis_env_install_commands : alltrue([for l in cmds : !strcontains(l, "/tmp/")])])
    error_message = "No env install command may use /tmp."
  }
}

run "atlantis_files_cleans_upload_dir" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      for k, cmds in local.atlantis_files_commands : alltrue([
        cmds[0] == "set -eu",
        cmds[1] == "trap 'sudo rm -rf /home/debian/padc-upload' EXIT",
        cmds[2] == "sudo cloud-init status --wait",
        startswith(cmds[3], "sha256sum --check --strict --quiet <<'PADC_SUMS'\n"),
        endswith(cmds[3], "\nPADC_SUMS"),
      ])
    ])
    error_message = "The files install must set a trap and run the sha256 check before any other command."
  }

  assert {
    condition = alltrue([
      for k, cmds in local.atlantis_files_commands :
      index(cmds, [for l in cmds : l if startswith(l, "sha256sum --check --strict ")][0]) < index(cmds, [for l in cmds : l if startswith(l, "sudo install ")][0])
    ])
    error_message = "The sha256 check must run before the first install."
  }

  assert {
    condition = alltrue([
      for k, cmds in local.atlantis_files_commands :
      toset([for l in split("\n", cmds[3]) : trimprefix(regex("^[^ ]* +(.*)$", l)[0], "/home/debian/padc-upload/") if strcontains(l, "/home/debian/padc-upload/")]) == toset(keys(local.atlantis_files_sha256[k]))
    ])
    error_message = "The sha256 check must list exactly the files in atlantis_files_sha256."
  }

  assert {
    condition = alltrue(flatten([
      for k, sums in local.atlantis_files_sha256 : [
        for l in local.atlantis_install_commands : [
          for p in regexall("/home/debian/padc-upload/([^ ]+)", l) : contains(keys(sums), p[0])
        ]
      ]
    ]))
    error_message = "Each upload file that an install line reads must be in the sha256 check."
  }

  assert {
    condition = alltrue([
      for l in concat(local.atlantis_install_commands, flatten(values(local.atlantis_env_install_commands))) : !strcontains(l, "/tmp/")
    ])
    error_message = "No install command may read from /tmp."
  }
}

run "atlantis_upload_dirs_private" {
  command = plan

  variables {
    atlantis_enabled = true
    environments = {
      dev   = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = true }
      stage = { service_name = "mock-stage-project", okms_id = "okms-stage", routed = false }
      prod  = { service_name = "mock-prod-project", okms_id = "okms-prod", routed = false }
    }
  }

  assert {
    condition     = toset(keys(local.atlantis_upload_dirs)) == toset(["nonprod", "prod", "nonprod/dev", "nonprod/stage", "prod/prod", "nonprod/mesh", "prod/mesh"])
    error_message = "Each server and each environment must have its own upload dir."
  }

  assert {
    condition     = length(distinct([for k, v in local.atlantis_upload_dirs : v if strcontains(k, "/")])) == 5
    error_message = "The upload dirs of the environments and of the mesh keys must differ from each other."
  }

  assert {
    condition     = alltrue([for k, v in local.atlantis_upload_dirs : v != "/home/debian/padc-upload" if strcontains(k, "/")])
    error_message = "No environment may share the upload dir of the server on the same VM."
  }

  assert {
    condition     = alltrue([for k, v in local.atlantis_upload_dirs : startswith(v, "/home/debian/")])
    error_message = "Each upload dir must lie in the home of the SSH user."
  }

  assert {
    condition = alltrue([
      for k, v in local.atlantis_upload_dirs :
      strcontains(join("\n", local.atlantis_upload_prepare_commands[k]), v) && strcontains(join("\n", local.atlantis_upload_prepare_commands[k]), "PADC_UPLOAD_DIR")
    ])
    error_message = "Each prepare command must name its dir and run the upload dir script."
  }
}

run "atlantis_secrets_only_for_atlantis" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      for path in [local.atlantis_vm_paths.app_key, local.atlantis_vm_paths.atlantis_env] :
      [for l in local.atlantis_install_commands : l if endswith(l, " ${path}")] == ["sudo install -m 0600 -o atlantis -g atlantis /home/debian/padc-upload/${basename(path)} ${path}"]
    ])
    error_message = "The pem and atlantis.env must be installed once, with mode 0600 for atlantis only."
  }

  assert {
    condition     = strcontains(local.atlantis_cloud_init, "install -d -m 0700 -o atlantis -g atlantis /var/lib/atlantis")
    error_message = "The home of atlantis, with .git-credentials, must be private to atlantis."
  }

  assert {
    condition     = contains(local.atlantis_install_commands, "sudo rm -rf /etc/atlantis/env")
    error_message = "The files install must remove /etc/atlantis/env, where older VMs kept the env secrets."
  }

  assert {
    condition = alltrue([
      for l in concat(flatten(values(local.atlantis_padc_setup_commands)), flatten(values(local.atlantis_env_install_commands))) :
      !strcontains(l, "/etc/atlantis") && !strcontains(l, "/var/lib/atlantis")
    ])
    error_message = "The padc setup and the env install must not touch the files of atlantis."
  }
}

run "atlantis_only_listed_servers" {
  command = plan
  variables {
    atlantis_enabled = true
    atlantis_servers = ["nonprod"]
    github_apps      = { nonprod = { app_id = 1, installation_id = 2 } }
  }
  assert {
    condition = alltrue([
      toset(keys(ovh_cloud_instance.atlantis)) == toset(["nonprod"]),
      toset(keys(ovh_me_api_oauth2_client.atlantis_dns)) == toset(["nonprod"]),
      toset(keys(ovh_domain_zone_record.atlantis)) == toset(["nonprod"]),
    ])
    error_message = "Only the servers in atlantis_servers may be built."
  }
}

run "atlantis_env_pairs_known_envs" {
  command = plan
  variables {
    atlantis_enabled = true
    atlantis_servers = ["nonprod"]
    github_apps      = { nonprod = { app_id = 1, installation_id = 2 } }
    environments     = { dev = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = true } }
  }
  assert {
    condition     = toset(keys(terraform_data.atlantis_env)) == toset(["nonprod/dev"])
    error_message = "Atlantis may upload the secrets of an environment only when the hub knows that environment."
  }
}

run "atlantis_rejects_unknown_server" {
  command = plan
  variables { atlantis_servers = ["stage"] }
  expect_failures = [var.atlantis_servers]
}

run "atlantis_rejects_wide_cidr" {
  command = plan

  variables {
    github_hook_cidrs = ["10.0.0.0/8"]
  }

  expect_failures = [var.github_hook_cidrs]
}

run "atlantis_rejects_slash_19" {
  command = plan

  variables {
    github_hook_cidrs = ["140.82.0.0/19"]
  }

  expect_failures = [var.github_hook_cidrs]
}

run "atlantis_accepts_slash_20" {
  command = plan

  variables {
    atlantis_enabled  = true
    github_hook_cidrs = ["140.82.112.0/20", "192.30.252.0/22"]
  }

  assert {
    condition     = length(ovh_cloud_instance.atlantis) == 2
    error_message = "A /20 range from gh api meta must pass."
  }
}

run "atlantis_vm_follows_cloud_init" {
  command = plan

  variables {
    atlantis_enabled = true
  }

  assert {
    condition = alltrue([
      for k in ["nonprod", "prod"] : terraform_data.atlantis_cloud_init[k].input == sha256(base64decode(ovh_cloud_instance.atlantis[k].user_data))
    ])
    error_message = "The replace trigger of each VM must hold the hash of its cloud-init."
  }
}

run "atlantis_proxy_hardened" {
  command = plan
  assert {
    condition = alltrue([
      for k in keys(local.atlantis_servers) : alltrue([
        yamldecode(local.atlantis_traefik_static[k]).global.checkNewVersion == false,
        yamldecode(local.atlantis_traefik_static[k]).global.sendAnonymousUsage == false,
        one(values(yamldecode(local.atlantis_traefik_routes[k]).http.routers)).tls.certResolver == "le",
        contains(keys(yamldecode(local.atlantis_traefik_static[k]).certificatesResolvers), "le"),
      ])
    ])
    error_message = "Traefik must not phone home, and the webhook router must use the resolver le."
  }
  assert {
    condition = alltrue([
      for f in yamldecode(local.atlantis_cloud_init).write_files :
      strcontains(f.content, "ProtectSystem=full\n") && strcontains(f.content, "PrivateTmp=true\n")
      if f.path == "/etc/systemd/system/traefik.service"
    ])
    error_message = "The Traefik unit must set ProtectSystem=full and PrivateTmp=true."
  }
  assert {
    condition     = length([for f in yamldecode(local.atlantis_cloud_init).write_files : f if f.path == "/etc/systemd/system/traefik.service"]) == 1
    error_message = "The cloud-init must write exactly one Traefik unit."
  }
}

run "atlantis_files_checks_services" {
  command = plan
  variables { atlantis_enabled = true }
  assert {
    condition     = alltrue([for k in ["nonprod", "prod"] : local.atlantis_files_commands[k][length(local.atlantis_files_commands[k]) - 1] == "sleep 5 && sudo systemctl is-active traefik atlantis"])
    error_message = "The provisioner must fail when traefik or atlantis does not run after the restart."
  }
}

run "atlantis_ui_acl" {
  command = plan
  variables { atlantis_enabled = true }

  assert {
    condition = alltrue([
      jsonencode(jsondecode(local.policy).tagOwners["tag:atlantis-nonprod"]) == "[]",
      jsonencode(jsondecode(local.policy).tagOwners["tag:atlantis-prod"]) == "[]",
    ])
    error_message = "tagOwners must define an ownerless tag for each Atlantis server."
  }

  assert {
    condition = alltrue([
      length([for acl in jsondecode(local.policy).acls : acl if contains(acl.dst, "tag:atlantis-nonprod:4141")]) == 1,
      length([for acl in jsondecode(local.policy).acls : acl if length(regexall("tag:atlantis-", jsonencode(acl.dst))) > 0]) == 1,
    ])
    error_message = "Exactly one ACL rule may name the Atlantis tags."
  }

  assert {
    condition = alltrue([
      for acl in jsondecode(local.policy).acls : (
        length(regexall("tag:atlantis-", jsonencode(acl.dst))) == 0 || (
          jsonencode(acl.src) == jsonencode(["group:operators"]) &&
          acl.proto == "tcp" &&
          jsonencode(acl.dst) == jsonencode(["tag:atlantis-nonprod:4141", "tag:atlantis-prod:4141"])
        )
      )
    ])
    error_message = "The Atlantis rule must run from group:operators over tcp to port 4141 of both tags."
  }

  assert {
    condition     = alltrue([for acl in jsondecode(local.policy).acls : length(regexall("tag:atlantis-", jsonencode(acl.src))) == 0])
    error_message = "An Atlantis node must get no src rights."
  }

  assert {
    condition     = length([for acl in jsondecode(local.policy).acls : acl if anytrue([for dst in acl.dst : endswith(dst, ":443")])]) == 1
    error_message = "The route rule on port 443 must stay in the policy when Atlantis is on."
  }
}

run "atlantis_ui_acl_without_routes" {
  command = plan

  variables {
    atlantis_enabled = true
    router_auth_keys = {}
    environments = {
      dev   = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = false }
      stage = { service_name = "mock-stage-project", okms_id = "okms-stage", routed = false }
    }
  }

  assert {
    condition = alltrue([
      length(jsondecode(local.policy).acls) == 1,
      jsonencode(jsondecode(local.policy).acls[0].dst) == jsonencode(["tag:atlantis-nonprod:4141", "tag:atlantis-prod:4141"]),
    ])
    error_message = "Without a routed environment the policy must still hold the Atlantis rule."
  }
}

run "atlantis_mesh_join" {
  command = plan
  variables { atlantis_enabled = true }

  assert {
    condition     = length(terraform_data.atlantis_mesh) == 2
    error_message = "Each Atlantis server must join the mesh."
  }

  assert {
    condition = alltrue(flatten([
      for k, cmds in local.atlantis_mesh_commands : [
        for flag in [
          "--login-server=https://mesh.hhs.example.test",
          "--auth-key=file:/run/ts-authkey",
          "--hostname=atlantis-${k}",
          "--accept-dns=false",
          "--timeout=120s",
        ] : length([for l in cmds : l if startswith(l, "sudo tailscale up ") && strcontains(l, flag)]) == 1
      ]
    ]))
    error_message = "tailscale up must log in to the hub with the key file, the server hostname, no DNS and a timeout."
  }

  assert {
    condition = alltrue(flatten([
      for k, cmds in local.atlantis_mesh_commands : [
        for l in cmds : !strcontains(l, "--advertise-routes") && !strcontains(l, "--accept-routes") && !strcontains(l, "mock")
      ]
    ]))
    error_message = "The Atlantis node must not route, and no command may hold the key."
  }

  assert {
    condition = alltrue([
      for k, cmds in local.atlantis_mesh_commands : alltrue([
        cmds[0] == "set -eu",
        cmds[1] == "trap 'sudo rm -f /run/ts-authkey; sudo rm -rf /home/debian/padc-upload-mesh-${k}' EXIT",
        cmds[2] == "sudo cloud-init status --wait",
        cmds[3] == "if sudo tailscale status >/dev/null 2>&1; then exit 0; fi",
      ])
    ])
    error_message = "The join must set the trap, wait for cloud-init and skip a VM that is logged in, before it reads the key."
  }

  assert {
    condition = alltrue([
      for k, cmds in local.atlantis_mesh_commands :
      cmds[4] == "sudo sh -c 'umask 077; sed -n \"s/^ATLANTIS_${upper(k)}_MESH_AUTH_KEY=//p\" /home/debian/padc-upload-mesh-${k}/mesh.key > /run/ts-authkey'" &&
      cmds[5] == "sudo test -s /run/ts-authkey" &&
      startswith(cmds[6], "sudo tailscale up ") &&
      length(cmds) == 7
    ])
    error_message = "The join must copy the key of its own server to a root-only file, check it, then run tailscale up."
  }

  assert {
    condition     = !strcontains(local.atlantis_cloud_init, "MESH_AUTH_KEY") && !strcontains(local.atlantis_cloud_init, "ts-authkey") && !strcontains(local.atlantis_cloud_init, "mock")
    error_message = "The mesh key must never be in user_data."
  }
}

run "atlantis_mesh_needs_key" {
  command = plan

  variables {
    atlantis_enabled     = true
    atlantis_secrets_dir = "/nonexistent"
  }

  expect_failures = [terraform_data.atlantis_mesh]
}
