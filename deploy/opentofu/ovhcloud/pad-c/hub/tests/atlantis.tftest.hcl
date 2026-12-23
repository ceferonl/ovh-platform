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
        name            = "srdp-hhs-headscale"
        power_state     = "running"
        project_id      = "mock-hub-project"
        security_groups = []
        shares          = []
        ssh_key_name    = "srdp-hhs-hub-operator"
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
  github_app                    = { app_id = 1, installation_id = 2 }
  atlantis_secrets_dir          = "/nonexistent"
  environments = {
    dev   = { service_name = "mock-dev-project", okms_id = "okms-dev", routed = true }
    stage = { service_name = "mock-stage-project", okms_id = "okms-stage", routed = false }
  }
}

run "atlantis_off_by_default" {
  command = plan

  variables {
    github_app        = null
    github_hook_cidrs = []
  }

  assert {
    condition = alltrue([
      length(ovh_cloud_security_group.atlantis) == 0,
      length(ovh_cloud_instance.atlantis) == 0,
      length(ovh_domain_zone_record.atlantis) == 0,
      length(ovh_me_api_oauth2_client.atlantis_dns) == 0,
      length(ovh_iam_policy.atlantis_dns) == 0,
    ])
    error_message = "With the default settings the hub must plan no Atlantis resource."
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
      ovh_cloud_security_group.atlantis["nonprod"].name == "srdp-hhs-atlantis-nonprod",
      ovh_cloud_security_group.atlantis["prod"].name == "srdp-hhs-atlantis-prod",
      alltrue([for i in values(ovh_cloud_instance.atlantis) : length(i.security_group_ids) == 1]),
      ovh_cloud_instance.atlantis["prod"].name == "srdp-hhs-atlantis-prod",
    ])
    error_message = "Two servers, nonprod and prod, each with its own security group."
  }
}

run "atlantis_vm_uses_own_group" {
  command = plan

  variables {
    atlantis_enabled = true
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
      toset(ovh_cloud_instance.atlantis["nonprod"].security_group_ids) == toset(["sg-nonprod"]),
      toset(ovh_cloud_instance.atlantis["prod"].security_group_ids) == toset(["sg-prod"]),
    ])
    error_message = "Each Atlantis VM must use exactly the security group of its own server."
  }
}

run "atlantis_ingress_is_webhook_and_ssh" {
  command = plan

  variables {
    atlantis_enabled = true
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

  expect_failures = [ovh_cloud_security_group.atlantis]
}

run "atlantis_rejects_open_cidr" {
  command = plan

  variables {
    github_hook_cidrs = ["0.0.0.0/0"]
  }

  expect_failures = [var.github_hook_cidrs]
}

run "atlantis_needs_github_app" {
  command = plan

  variables {
    atlantis_enabled = true
    github_app       = null
  }

  expect_failures = [ovh_cloud_instance.atlantis]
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
        yamldecode(local.atlantis_server_config[k])["repo-allowlist"] == "github.com/ceferonl/srdp-hhs-demo",
        yamldecode(local.atlantis_server_config[k])["restrict-file-list"] == true,
        yamldecode(local.atlantis_server_config[k])["hide-prev-plan-comments"] == true,
        yamldecode(local.atlantis_server_config[k])["gh-app-id"] == 1,
        yamldecode(local.atlantis_server_config[k])["gh-app-installation-id"] == 2,
        yamldecode(local.atlantis_server_config[k])["gh-app-key-file"] == "/etc/atlantis/github-app.pem",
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
        yamldecode(local.atlantis_repos_config[k]).repos[0].repo_config_file == "deploy/opentofu/ovhcloud/pad-c/atlantis-${k}.yaml",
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
            for st in stage.steps : st.run.output == "hide" if can(st.run.command) && strcontains(st.run.command, "padc-tofu")
          ]
        ]
      ]
    ]))
    error_message = "Every padc-tofu step must hide its output."
  }

  assert {
    condition = alltrue(flatten([
      for k, s in local.atlantis_servers : [
        for e in s.envs : [
          strcontains(yamldecode(local.atlantis_repos_config[k]).workflows[e].plan.steps[0].run.command, "padc-tofu ${e} PLAN plan"),
          strcontains(yamldecode(local.atlantis_repos_config[k]).workflows[e].apply.steps[0].run.command, "padc-tofu ${e} APPLY apply"),
        ]
      ]
    ]))
    error_message = "Each workflow must call padc-tofu with its own environment."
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
    condition     = strcontains(local.atlantis_authz["prod"], "echo pass")
    error_message = "The authz script must print pass for an allowed user."
  }

  assert {
    condition = alltrue([
      for k, t in local.atlantis_authz : length(regexall("echo pass", t)) == length(var.atlantis_command_users)
    ])
    error_message = "Only the allowed users may reach echo pass."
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
