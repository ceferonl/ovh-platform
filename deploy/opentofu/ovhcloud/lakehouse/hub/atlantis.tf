# SPDX-License-Identifier: MPL-2.0

variable "atlantis_enabled" {
  description = "Build the Atlantis servers in atlantis_servers. Off by default."
  type        = bool
  default     = false
}

variable "atlantis_servers" {
  description = "Atlantis servers to build when atlantis_enabled is true."
  type        = set(string)
  default     = ["nonprod", "prod"]

  validation {
    condition     = alltrue([for s in var.atlantis_servers : contains(["nonprod", "prod"], s)])
    error_message = "atlantis_servers may only contain nonprod and prod."
  }
}

variable "github_hook_cidrs" {
  description = "IPv4 ranges from which GitHub sends webhooks, none wider than /20. Required when atlantis_enabled is true."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for c in var.github_hook_cidrs : can(cidrnetmask(c))])
    error_message = "github_hook_cidrs takes IPv4 CIDRs only, from gh api meta --jq '.hooks[] | select(contains(\".\"))'."
  }

  validation {
    condition     = alltrue([for c in var.github_hook_cidrs : can(cidrnetmask(c)) ? tonumber(split("/", c)[1]) >= 20 : true])
    error_message = "github_hook_cidrs takes no range wider than /20, such as 0.0.0.0/0 or 10.0.0.0/8."
  }
}

variable "github_apps" {
  description = "GitHub App of each Atlantis server, per server. Each enabled server needs its own entry."
  type = map(object({
    app_id          = number
    installation_id = number
  }))
  default = {}

  validation {
    condition     = alltrue([for k in keys(var.github_apps) : contains(["nonprod", "prod"], k)])
    error_message = "github_apps takes only the keys nonprod and prod."
  }
}

variable "atlantis_command_users" {
  description = "GitHub user names that may give Atlantis commands."
  type        = list(string)
  default     = ["platform-deploy-agent[bot]", "CorneeldH"]

  validation {
    condition     = alltrue([for u in var.atlantis_command_users : can(regex("^[A-Za-z0-9-]+(\\[bot\\])?$", u))])
    error_message = "Each Atlantis command user must be a GitHub user name, with an optional [bot] suffix."
  }
}

variable "atlantis_plan_users" {
  description = "GitHub user names that may give Atlantis only the plan command."
  type        = list(string)
  default     = ["github-actions[bot]"]

  validation {
    condition     = alltrue([for u in var.atlantis_plan_users : can(regex("^[A-Za-z0-9-]+(\\[bot\\])?$", u))])
    error_message = "Each Atlantis plan user must be a GitHub user name, with an optional [bot] suffix."
  }

  validation {
    condition     = length(setintersection(var.atlantis_plan_users, var.atlantis_command_users)) == 0
    error_message = "A user must not be both a plan user and a command user."
  }
}

variable "atlantis_destroy_approvers" {
  description = "GitHub user names whose atlantis-prod apply may run a destroy of prod (#337). A bot may not be one."
  type        = list(string)
  default     = ["CorneeldH"]

  validation {
    condition     = length(var.atlantis_destroy_approvers) > 0 && alltrue([for u in var.atlantis_destroy_approvers : can(regex("^[A-Za-z0-9-]+$", u))])
    error_message = "atlantis_destroy_approvers needs at least one GitHub user name, without a [bot] suffix or glob characters."
  }
}

variable "atlantis_secrets_dir" {
  description = "Directory with the Atlantis secret files of the operator. The provisioners read it at apply."
  type        = string
  default     = "~/.config/srdp-hhs"
}

locals {
  atlantis_servers = {
    nonprod = { envs = ["dev", "stage"], command = "atlantis", zone_env = "dev" }
    prod    = { envs = ["prod"], command = "atlantis-prod", zone_env = "prod" }
  }
  atlantis_app_key_files = {
    for k in keys(local.atlantis_servers) : k => pathexpand("${var.atlantis_secrets_dir}/github-app-platform-atlantis-${k}.pem")
  }
  atlantis_mesh_key_files = {
    for k in keys(local.atlantis_servers) : k => pathexpand("${var.atlantis_secrets_dir}/ovhcloud-padc-atlantis-${k}.key")
  }
  atlantis_enabled_servers = var.atlantis_enabled ? { for k, s in local.atlantis_servers : k => s if contains(var.atlantis_servers, k) } : {}
  atlantis_hostnames       = { for k, s in local.atlantis_servers : k => "atlantis.${local.env_zones[s.zone_env]}" }

  atlantis_repo = "github.com/ceferonl/srdp-hhs-demo"

  # Binaries from the GitHub releases, pinned by version and sha256 from the
  # checksum file of each project.
  atlantis_version = "0.50.0"
  atlantis_sha256  = "f07328d3be2c9704c566a8a02366427b4da3f57e0ef112daebf6829e6b636fe9"
  tofu_version     = "1.13.13"
  tofu_sha256      = "fd5382d25a14f19fd03c6190407bd1e940492b81cbf72c00a6d0743a0eba7068"
  traefik_version  = "3.8.3"
  traefik_sha256   = "363fd1d499dd6a17b9acab8650a254f9d3581f115c0d46c8f6ad21fc98743cd1"

  # Same pin as modules/mesh-router/main.tf.
  tailscale_version = "1.106.6"
  tailscale_sha256  = "c5913f5e0ffe507759df6bdc318c6668b808dd798dd48ccdb085403c3b702eb7"

  atlantis_tofu_version = "v${local.tofu_version}"

  atlantis_vm_paths = {
    server_config  = "/etc/atlantis/server.yaml"
    repos_config   = "/etc/atlantis/repos.yaml"
    app_key        = "/etc/atlantis/github-app.pem"
    authz          = "/usr/local/bin/atlantis-authz"
    padc_tofu      = "/usr/local/bin/padc-tofu"
    padc_run       = "/usr/local/bin/padc-run"
    plan_guard     = "/usr/local/lib/padc/plan_guard.py"
    python         = "/usr/bin/python3"
    padc_etc       = "/etc/padc"
    padc_home      = "/var/lib/padc"
    padc_split     = "/usr/local/sbin/padc-split-secrets"
    sudoers        = "/etc/sudoers.d/padc"
    sudo           = "/usr/bin/sudo"
    tofu           = "/usr/local/bin/tofu"
    data_dir       = "/var/lib/atlantis"
    atlantis_env   = "/etc/atlantis/atlantis.env"
    traefik_env    = "/etc/atlantis/traefik.env"
    traefik_dir    = "/etc/traefik"
    traefik_static = "/etc/traefik/traefik.yaml"
    traefik_routes = "/etc/traefik/traefik-routes.yaml"
    traefik_acme   = "/var/lib/traefik/acme.json"
  }

  # Upper limit on the plan file that padc-run takes back from padc-tofu: 32 MiB.
  atlantis_plan_max_bytes = 33554432

  # The plan guard of the repository. The hub installs it on the VM, and padc-tofu runs only that copy.
  atlantis_plan_guard = file("${path.module}/../../../../../src/srdp/setup/plan_guard.py")

  atlantis_padc_tofu = templatefile("${path.module}/templates/padc-tofu.sh.tftpl", {
    etc_dir    = local.atlantis_vm_paths.padc_etc
    home_dir   = local.atlantis_vm_paths.padc_home
    tofu_bin   = local.atlantis_vm_paths.tofu
    plan_guard = local.atlantis_vm_paths.plan_guard
    python_bin = local.atlantis_vm_paths.python
  })

  atlantis_padc_run = templatefile("${path.module}/templates/padc-run.sh.tftpl", {
    sudo_bin       = local.atlantis_vm_paths.sudo
    padc_tofu      = local.atlantis_vm_paths.padc_tofu
    plan_max_bytes = local.atlantis_plan_max_bytes

    destroy_approvers = var.atlantis_destroy_approvers
  })

  atlantis_padc_split = file("${path.module}/scripts/padc-split-secrets.sh")

  atlantis_padc_sudoers = {
    for k, s in local.atlantis_servers : k => templatefile("${path.module}/templates/padc-sudoers.tftpl", {
      envs      = s.envs
      padc_tofu = local.atlantis_vm_paths.padc_tofu
    })
  }

  # Users, groups and directories of the environments of each server only.
  atlantis_padc_setup_commands = {
    for k, s in local.atlantis_servers : k => concat(
      ["sudo install -d -m 0755 -o root -g root ${local.atlantis_vm_paths.padc_etc} ${local.atlantis_vm_paths.padc_home}"],
      flatten([
        for e in s.envs : concat(
          ["getent group padc-${e} >/dev/null || sudo groupadd --system padc-${e}"],
          flatten([
            for a in ["plan", "apply"] : [
              "id -u padc-${e}-${a} >/dev/null 2>&1 || sudo useradd --system --user-group --groups padc-${e} --home-dir ${local.atlantis_vm_paths.padc_home}/${e}-${a} --no-create-home --shell /usr/sbin/nologin padc-${e}-${a}",
              "sudo install -d -m 0700 -o padc-${e}-${a} -g padc-${e}-${a} ${local.atlantis_vm_paths.padc_home}/${e}-${a}",
              "grep -qx padc-${e}-${a} /etc/cron.deny 2>/dev/null || echo padc-${e}-${a} | sudo tee -a /etc/cron.deny >/dev/null",
              "grep -qx padc-${e}-${a} /etc/at.deny 2>/dev/null || echo padc-${e}-${a} | sudo tee -a /etc/at.deny >/dev/null",
            ]
          ]),
          ["sudo install -d -m 0750 -o root -g padc-${e} ${local.atlantis_vm_paths.padc_etc}/${e}"],
        )
      ]),
    )
  }

  atlantis_traefik_static = {
    for k, s in local.atlantis_servers : k => templatefile("${path.module}/templates/atlantis-traefik.yaml.tftpl", {
      hostname = local.atlantis_hostnames[k]
      paths    = local.atlantis_vm_paths
    })
  }

  atlantis_traefik_routes = {
    for k, s in local.atlantis_servers : k => templatefile("${path.module}/templates/atlantis-traefik-routes.yaml.tftpl", {
      hostname = local.atlantis_hostnames[k]
    })
  }

  atlantis_ssh_user         = "debian"
  atlantis_files_upload_dir = "/home/${local.atlantis_ssh_user}/padc-upload"

  # The default remote-exec script in /tmp is world-writable before it runs; ~/.ssh is 0700.
  atlantis_script_path = "/home/${local.atlantis_ssh_user}/.ssh/terraform_%RAND%.sh"

  # Private upload directory of each server (key: server), of each environment
  # (key: server/env) and of the mesh key of each server (key: server/mesh). These dirs
  # sit next to each other on the same VM, so the names must differ.
  atlantis_upload_dirs = merge(
    { for k in keys(local.atlantis_servers) : k => local.atlantis_files_upload_dir },
    { for key, p in local.atlantis_env_pairs : key => "/home/${local.atlantis_ssh_user}/padc-upload-${p.env}" },
    { for k in keys(local.atlantis_servers) : "${k}/mesh" => "/home/${local.atlantis_ssh_user}/padc-upload-mesh-${k}" },
  )

  # Makes each upload dir empty, mode 0700 and owned by the SSH user. A symlink or
  # a dir of another owner stops the script, and with it the apply.
  atlantis_upload_prepare_commands = {
    for key, dir in local.atlantis_upload_dirs : key => [
      "set -eu",
      "sh -s -- ${dir} <<'PADC_UPLOAD_DIR'\n${file("${path.module}/scripts/padc-upload-dir.sh")}\nPADC_UPLOAD_DIR",
    ]
  }

  atlantis_traefik_env = {
    for k, s in local.atlantis_enabled_servers : k => "OVH_ENDPOINT=ovh-eu\nOVH_CLIENT_ID=${ovh_me_api_oauth2_client.atlantis_dns[k].client_id}\nOVH_CLIENT_SECRET=${ovh_me_api_oauth2_client.atlantis_dns[k].client_secret}\n"
  }

  # sha256 of each uploaded file. An empty hash (a missing source file) makes the
  # check fail as a format error. The install commands run only after the check.
  atlantis_files_sha256 = {
    for k, s in local.atlantis_servers : k => {
      "atlantis-server.yaml" = sha256(local.atlantis_server_config[k])
      "atlantis-repos.yaml"  = sha256(local.atlantis_repos_config[k])
      "atlantis-authz"       = sha256(local.atlantis_authz[k])
      "padc-tofu"            = sha256(local.atlantis_padc_tofu)
      "plan-guard"           = sha256(local.atlantis_plan_guard)
      "padc-run"             = sha256(local.atlantis_padc_run)
      "padc-split-secrets"   = sha256(local.atlantis_padc_split)
      "padc-sudoers"         = sha256(local.atlantis_padc_sudoers[k])
      "traefik.yaml"         = sha256(local.atlantis_traefik_static[k])
      "traefik-routes.yaml"  = sha256(local.atlantis_traefik_routes[k])
      "traefik.env"          = try(nonsensitive(sha256(local.atlantis_traefik_env[k])), "")
      "github-app.pem"       = try(filesha256(local.atlantis_app_key_files[k]), "")
      "atlantis.env"         = try(filesha256(pathexpand("${var.atlantis_secrets_dir}/atlantis-${k}.secrets")), "")
    }
  }

  atlantis_env_sha256 = {
    for key, p in local.atlantis_env_pairs : key => {
      "secrets"     = try(filesha256(pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${p.env}.secrets")), "")
      "backend.hcl" = try(filesha256(pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${p.env}-backend.hcl")), "")
    }
  }

  # Install modes and owners of the files that the provisioner copies to the upload dir.
  atlantis_install_commands = [
    "sudo install -m 0755 -o root -g root ${local.atlantis_files_upload_dir}/atlantis-authz ${local.atlantis_vm_paths.authz}",
    "sudo install -m 0755 -o root -g root ${local.atlantis_files_upload_dir}/padc-tofu ${local.atlantis_vm_paths.padc_tofu}",
    "sudo install -D -m 0644 -o root -g root ${local.atlantis_files_upload_dir}/plan-guard ${local.atlantis_vm_paths.plan_guard}",
    "sudo install -m 0755 -o root -g root ${local.atlantis_files_upload_dir}/padc-run ${local.atlantis_vm_paths.padc_run}",
    "sudo install -m 0600 -o atlantis -g atlantis ${local.atlantis_files_upload_dir}/github-app.pem ${local.atlantis_vm_paths.app_key}",
    "sudo install -m 0600 -o atlantis -g atlantis ${local.atlantis_files_upload_dir}/atlantis.env ${local.atlantis_vm_paths.atlantis_env}",
    "sudo install -m 0600 -o root -g root ${local.atlantis_files_upload_dir}/traefik.env ${local.atlantis_vm_paths.traefik_env}",
    "sudo install -m 0640 -o root -g atlantis ${local.atlantis_files_upload_dir}/atlantis-server.yaml ${local.atlantis_vm_paths.server_config}",
    "sudo install -m 0640 -o root -g atlantis ${local.atlantis_files_upload_dir}/atlantis-repos.yaml ${local.atlantis_vm_paths.repos_config}",
    "sudo install -m 0640 -o root -g traefik ${local.atlantis_files_upload_dir}/traefik.yaml ${local.atlantis_vm_paths.traefik_static}",
    "sudo install -m 0640 -o root -g traefik ${local.atlantis_files_upload_dir}/traefik-routes.yaml ${local.atlantis_vm_paths.traefik_routes}",
    "sudo install -m 0700 -o root -g root ${local.atlantis_files_upload_dir}/padc-split-secrets ${local.atlantis_vm_paths.padc_split}",
    "sudo visudo -cf ${local.atlantis_files_upload_dir}/padc-sudoers",
    "sudo install -m 0440 -o root -g root ${local.atlantis_files_upload_dir}/padc-sudoers ${local.atlantis_vm_paths.sudoers}",
    # Older VMs kept the env secrets there, readable by atlantis.
    "sudo rm -rf /etc/atlantis/env",
  ]

  atlantis_files_commands = {
    for k, s in local.atlantis_servers : k => concat(
      [
        "set -eu",
        "trap 'sudo rm -rf ${local.atlantis_files_upload_dir}' EXIT",
        "sudo cloud-init status --wait",
        "sha256sum --check --strict --quiet <<'PADC_SUMS'\n${join("\n", [for n, h in local.atlantis_files_sha256[k] : "${h}  ${local.atlantis_files_upload_dir}/${n}"])}\nPADC_SUMS",
      ],
      local.atlantis_padc_setup_commands[k],
      local.atlantis_install_commands,
      ["sudo systemctl daemon-reload", "sudo systemctl enable --now traefik atlantis", "sudo systemctl restart traefik atlantis", "sleep 5 && sudo systemctl is-active traefik atlantis"],
    )
  }

  # Logs the VM in to Headscale once. A VM that is logged in stops at the status check,
  # so a re-run never makes a second node. The key goes to a root-only file, never to argv.
  atlantis_mesh_commands = {
    for k in keys(local.atlantis_servers) : k => [
      "set -eu",
      "trap 'sudo rm -f /run/ts-authkey; sudo rm -rf ${local.atlantis_upload_dirs["${k}/mesh"]}' EXIT",
      "sudo cloud-init status --wait",
      "if sudo tailscale status >/dev/null 2>&1; then exit 0; fi",
      "sudo sh -c 'umask 077; sed -n \"s/^ATLANTIS_${upper(k)}_MESH_AUTH_KEY=//p\" ${local.atlantis_upload_dirs["${k}/mesh"]}/mesh.key > /run/ts-authkey'",
      "sudo test -s /run/ts-authkey",
      "sudo tailscale up --login-server=https://${local.mesh_hostname} --auth-key=file:/run/ts-authkey --hostname=atlantis-${k} --accept-dns=false --timeout=120s",
    ]
  }

  atlantis_server_config = {
    for k, s in local.atlantis_servers : k => templatefile("${path.module}/templates/atlantis-server.yaml.tftpl", {
      command         = s.command
      repo            = local.atlantis_repo
      app_id          = try(var.github_apps[k].app_id, 0)
      installation_id = try(var.github_apps[k].installation_id, 0)
      hostname        = local.atlantis_hostnames[k]
      tofu_version    = local.atlantis_tofu_version
      paths           = local.atlantis_vm_paths
    })
  }

  atlantis_repos_config = {
    for k, s in local.atlantis_servers : k => templatefile("${path.module}/templates/atlantis-repos.yaml.tftpl", {
      command          = s.command
      repo             = local.atlantis_repo
      envs             = s.envs
      repo_config_file = "deploy/opentofu/ovhcloud/lakehouse/atlantis-${k}.yaml"
      paths            = local.atlantis_vm_paths
    })
  }

  atlantis_authz = {
    for k, s in local.atlantis_servers : k => templatefile("${path.module}/templates/atlantis-authz.sh.tftpl", {
      command    = s.command
      users      = var.atlantis_command_users
      plan_users = var.atlantis_plan_users
    })
  }

  atlantis_nftables = templatefile("${path.module}/../templates/nftables.conf.tftpl", {
    rules = concat(
      length(var.github_hook_cidrs) > 0 ? [
        { comment = "GitHub webhook over HTTPS", protocol = "tcp", port = 443, sources = var.github_hook_cidrs },
      ] : [],
      [
        { comment = "SSH of the operator", protocol = "tcp", port = 22, sources = [var.operator_ssh_cidr] },
      ],
    )
    interface_rules = [
      { comment = "Atlantis UI over the mesh", interface = "tailscale0", protocol = "tcp", port = 4141 },
    ]
  })

  atlantis_cloud_init = templatefile("${path.module}/templates/atlantis-cloud-init.yaml.tftpl", {
    nftables_ruleset  = local.atlantis_nftables
    atlantis_version  = local.atlantis_version
    atlantis_sha256   = local.atlantis_sha256
    tofu_version      = local.tofu_version
    tofu_sha256       = local.tofu_sha256
    traefik_version   = local.traefik_version
    traefik_sha256    = local.traefik_sha256
    tailscale_version = local.tailscale_version
    tailscale_sha256  = local.tailscale_sha256
    paths             = local.atlantis_vm_paths
  })

  atlantis_env_install_commands = {
    for key, p in local.atlantis_env_pairs : key => [
      "trap 'sudo rm -rf ${local.atlantis_upload_dirs[key]}' EXIT",
      "sha256sum --check --strict --quiet <<'PADC_SUMS'\n${join("\n", [for n, h in local.atlantis_env_sha256[key] : "${h}  ${local.atlantis_upload_dirs[key]}/${n}"])}\nPADC_SUMS",
      "sudo install -d -m 0700 -o root -g root ${local.atlantis_upload_dirs[key]}/split",
      "sudo ${local.atlantis_vm_paths.padc_split} ${local.atlantis_upload_dirs[key]}/secrets ${local.atlantis_upload_dirs[key]}/split",
      "sudo install -m 0600 -o padc-${p.env}-plan -g padc-${p.env}-plan ${local.atlantis_upload_dirs[key]}/split/plan.secrets ${local.atlantis_vm_paths.padc_etc}/${p.env}/plan.secrets",
      "sudo install -m 0600 -o padc-${p.env}-apply -g padc-${p.env}-apply ${local.atlantis_upload_dirs[key]}/split/apply.secrets ${local.atlantis_vm_paths.padc_etc}/${p.env}/apply.secrets",
      "sudo install -m 0640 -o root -g padc-${p.env} ${local.atlantis_upload_dirs[key]}/backend.hcl ${local.atlantis_vm_paths.padc_etc}/${p.env}/backend.hcl",
    ]
  }

  atlantis_env_pairs = {
    for p in flatten([
      for k, s in local.atlantis_enabled_servers : [for e in s.envs : { server = k, env = e } if contains(keys(var.environments), e)]
    ]) : "${p.server}/${p.env}" => p
  }

  atlantis_public_ips = {
    for k, i in ovh_cloud_instance.atlantis : k => one([
      for a in flatten([for n in i.current_state.networks : n.addresses]) : a.ip if a.version == 4
    ])
  }
}

resource "ovh_cloud_security_group" "atlantis" {
  for_each = var.security_groups_enabled ? local.atlantis_enabled_servers : {}

  service_name = var.hub_service_name
  region       = var.hub_region
  name         = "srdp-hhs-atlantis-${each.key}"
  description  = "Atlantis ${each.key}: webhooks over HTTPS from GitHub, SSH from the operator only."

  rule = concat(
    [
      for c in var.github_hook_cidrs : {
        description      = "GitHub webhook over HTTPS"
        direction        = "INGRESS"
        ethernet_type    = "IPV4"
        protocol         = "TCP"
        port_range_min   = 443
        port_range_max   = 443
        remote_ip_prefix = c
      }
    ],
    [
      {
        description      = "SSH of the operator"
        direction        = "INGRESS"
        ethernet_type    = "IPV4"
        protocol         = "TCP"
        port_range_min   = 22
        port_range_max   = 22
        remote_ip_prefix = var.operator_ssh_cidr
      },
      {
        description      = "Outbound IPv4"
        direction        = "EGRESS"
        ethernet_type    = "IPV4"
        remote_ip_prefix = "0.0.0.0/0"
      },
    ],
  )
}

# The provider ignores user_data here (see ignore_changes), so a new cloud-init never
# reaches a running VM. The cloud-init holds the three pins and the nftables rules, and
# both arrive only on a new VM. A new hash of the whole cloud-init replaces that VM.
resource "terraform_data" "atlantis_cloud_init" {
  for_each = local.atlantis_enabled_servers

  input = sha256(local.atlantis_cloud_init)
}

resource "ovh_cloud_instance" "atlantis" {
  for_each = local.atlantis_enabled_servers

  service_name = var.hub_service_name
  region       = var.hub_region
  name         = "srdp-hhs-atlantis-${each.key}"
  flavor_id    = try(local.headscale_flavor_ids[0], null)
  image_id     = try(local.headscale_image_ids[0], null)
  ssh_key_name = ovh_cloud_ssh_key.operator.name
  # null gives the group default, [] would accept no inbound traffic at all.
  security_group_ids = var.security_groups_enabled ? [ovh_cloud_security_group.atlantis[each.key].id] : null
  user_data          = base64encode(local.atlantis_cloud_init)

  networks = [{
    auto_assign_public_ip = true
  }]

  # No prevent_destroy: the switch must be able to remove the VM.
  lifecycle {
    ignore_changes       = [user_data, image_id, ssh_key_name]
    replace_triggered_by = [terraform_data.atlantis_cloud_init[each.key]]

    precondition {
      condition     = length(var.github_hook_cidrs) > 0
      error_message = "atlantis_enabled needs github_hook_cidrs, or no webhook reaches the server."
    }

    precondition {
      condition     = contains(keys(var.github_apps), each.key)
      error_message = "atlantis_enabled needs github_apps.${each.key}."
    }

    precondition {
      condition     = length(local.headscale_image_ids) > 0 && length(local.headscale_flavor_ids) > 0
      error_message = "Debian 12 or flavor d2-2 was not found in the hub region."
    }
  }
}

resource "ovh_domain_zone_record" "atlantis" {
  for_each = local.atlantis_enabled_servers

  zone      = data.ovh_domain_zone.env[each.value.zone_env].name
  subdomain = "atlantis"
  fieldtype = "A"
  target    = local.atlantis_public_ips[each.key]
  ttl       = 300
}

resource "ovh_me_api_oauth2_client" "atlantis_dns" {
  for_each = local.atlantis_enabled_servers

  name        = "srdp-hhs-dns-atlantis-${each.key}"
  description = "DNS records of ${local.env_zones[each.value.zone_env]}, for Traefik on Atlantis ${each.key}."
  flow        = "CLIENT_CREDENTIALS"
}

resource "ovh_iam_policy" "atlantis_dns" {
  for_each = local.atlantis_enabled_servers

  name        = "srdp-hhs-dns-atlantis-${each.key}"
  description = "Manage records in ${local.env_zones[each.value.zone_env]} only."
  identities  = [ovh_me_api_oauth2_client.atlantis_dns[each.key].identity]
  resources   = [data.ovh_domain_zone.env[each.value.zone_env].urn]
  allow       = local.dns_record_actions
}

# Copies the config and the secrets to each VM, then starts the services. A change
# replaces this resource only, so the VM stays. The files go to a private dir of the
# SSH user, which the remote-exec command checks and removes on every outcome. Each
# upload continues on failure, so that remote-exec still runs and removes the dir.
resource "terraform_data" "atlantis_files" {
  for_each = local.atlantis_enabled_servers

  triggers_replace = sha256(join("", [
    ovh_cloud_instance.atlantis[each.key].id,
    local.atlantis_server_config[each.key],
    local.atlantis_repos_config[each.key],
    local.atlantis_authz[each.key],
    local.atlantis_padc_tofu,
    local.atlantis_plan_guard,
    local.atlantis_padc_run,
    local.atlantis_padc_split,
    local.atlantis_padc_sudoers[each.key],
    join("\n", local.atlantis_files_commands[each.key]),
    sha256(join("\n", local.atlantis_upload_prepare_commands[each.key])),
    local.atlantis_traefik_static[each.key],
    local.atlantis_traefik_routes[each.key],
    ovh_me_api_oauth2_client.atlantis_dns[each.key].client_id,
    sha256(ovh_me_api_oauth2_client.atlantis_dns[each.key].client_secret),
    try(filesha256(local.atlantis_app_key_files[each.key]), ""),
    try(filesha256(pathexpand("${var.atlantis_secrets_dir}/atlantis-${each.key}.secrets")), ""),
  ]))

  connection {
    type        = "ssh"
    host        = local.atlantis_public_ips[each.key]
    user        = local.atlantis_ssh_user
    agent       = false
    private_key = file(pathexpand(var.operator_ssh_private_key_file))
    script_path = local.atlantis_script_path
  }

  provisioner "remote-exec" {
    inline = local.atlantis_upload_prepare_commands[each.key]
  }

  provisioner "file" {
    content     = local.atlantis_server_config[each.key]
    destination = "${local.atlantis_upload_dirs[each.key]}/atlantis-server.yaml"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_repos_config[each.key]
    destination = "${local.atlantis_upload_dirs[each.key]}/atlantis-repos.yaml"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_authz[each.key]
    destination = "${local.atlantis_upload_dirs[each.key]}/atlantis-authz"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_padc_tofu
    destination = "${local.atlantis_upload_dirs[each.key]}/padc-tofu"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_plan_guard
    destination = "${local.atlantis_upload_dirs[each.key]}/plan-guard"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_padc_run
    destination = "${local.atlantis_upload_dirs[each.key]}/padc-run"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_padc_split
    destination = "${local.atlantis_upload_dirs[each.key]}/padc-split-secrets"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_padc_sudoers[each.key]
    destination = "${local.atlantis_upload_dirs[each.key]}/padc-sudoers"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_traefik_static[each.key]
    destination = "${local.atlantis_upload_dirs[each.key]}/traefik.yaml"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_traefik_routes[each.key]
    destination = "${local.atlantis_upload_dirs[each.key]}/traefik-routes.yaml"
    on_failure  = continue
  }

  provisioner "file" {
    content     = local.atlantis_traefik_env[each.key]
    destination = "${local.atlantis_upload_dirs[each.key]}/traefik.env"
    on_failure  = continue
  }

  provisioner "file" {
    source      = local.atlantis_app_key_files[each.key]
    destination = "${local.atlantis_upload_dirs[each.key]}/github-app.pem"
    on_failure  = continue
  }

  provisioner "file" {
    source      = pathexpand("${var.atlantis_secrets_dir}/atlantis-${each.key}.secrets")
    destination = "${local.atlantis_upload_dirs[each.key]}/atlantis.env"
    on_failure  = continue
  }

  provisioner "remote-exec" {
    inline = local.atlantis_files_commands[each.key]
  }
}

# Copies the secrets of one environment to the server that runs it. A server
# never gets the files of another server's environments. The files go to a private
# dir of the SSH user, which the remote-exec command checks and removes on every
# outcome. Each upload continues on failure, so that remote-exec still runs.
resource "terraform_data" "atlantis_env" {
  for_each = local.atlantis_env_pairs

  triggers_replace = sha256(join("", [
    terraform_data.atlantis_files[each.value.server].id,
    each.value.env,
    sha256(join("\n", local.atlantis_upload_prepare_commands[each.key])),
    try(filesha256(pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${each.value.env}.secrets")), ""),
    try(filesha256(pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${each.value.env}-backend.hcl")), ""),
  ]))

  connection {
    type        = "ssh"
    host        = local.atlantis_public_ips[each.value.server]
    user        = local.atlantis_ssh_user
    agent       = false
    private_key = file(pathexpand(var.operator_ssh_private_key_file))
    script_path = local.atlantis_script_path
  }

  provisioner "remote-exec" {
    inline = local.atlantis_upload_prepare_commands[each.key]
  }

  provisioner "file" {
    source      = pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${each.value.env}.secrets")
    destination = "${local.atlantis_upload_dirs[each.key]}/secrets"
    on_failure  = continue
  }

  provisioner "file" {
    source      = pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${each.value.env}-backend.hcl")
    destination = "${local.atlantis_upload_dirs[each.key]}/backend.hcl"
    on_failure  = continue
  }

  provisioner "remote-exec" {
    inline = concat(["set -eu"], local.atlantis_env_install_commands[each.key])
  }

  depends_on = [terraform_data.atlantis_files]
}

# Joins each VM to the mesh with a pre-auth key that the operator made on the hub
# (just padc-atlantis-mesh-key). The key goes over SSH to a private dir of the SSH user,
# never into user_data. A new key does not replace this resource, so a VM that is
# logged in stays as it is. The upload continues on failure, so that remote-exec still
# runs and removes the dir.
resource "terraform_data" "atlantis_mesh" {
  for_each = local.atlantis_enabled_servers

  triggers_replace = sha256(join("", [
    ovh_cloud_instance.atlantis[each.key].id,
    sha256(join("\n", local.atlantis_mesh_commands[each.key])),
    sha256(join("\n", local.atlantis_upload_prepare_commands["${each.key}/mesh"])),
  ]))

  lifecycle {
    precondition {
      condition     = fileexists(local.atlantis_mesh_key_files[each.key])
      error_message = "Atlantis ${each.key} needs a mesh key. Run just padc-atlantis-mesh-key ${each.key}."
    }
  }

  connection {
    type        = "ssh"
    host        = local.atlantis_public_ips[each.key]
    user        = local.atlantis_ssh_user
    agent       = false
    private_key = file(pathexpand(var.operator_ssh_private_key_file))
    script_path = local.atlantis_script_path
  }

  provisioner "remote-exec" {
    inline = local.atlantis_upload_prepare_commands["${each.key}/mesh"]
  }

  provisioner "file" {
    source      = local.atlantis_mesh_key_files[each.key]
    destination = "${local.atlantis_upload_dirs["${each.key}/mesh"]}/mesh.key"
    on_failure  = continue
  }

  provisioner "remote-exec" {
    inline = local.atlantis_mesh_commands[each.key]
  }

  # Headscale must know tag:atlantis-<server> before the VM logs in.
  depends_on = [terraform_data.headscale_files]
}
