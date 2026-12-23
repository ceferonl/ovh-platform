# SPDX-License-Identifier: MPL-2.0

variable "atlantis_enabled" {
  description = "Build the two Atlantis servers, nonprod and prod. Off by default."
  type        = bool
  default     = false
}

variable "github_hook_cidrs" {
  description = "IPv4 ranges from which GitHub sends webhooks. Required when atlantis_enabled is true."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for c in var.github_hook_cidrs : can(cidrnetmask(c))])
    error_message = "github_hook_cidrs takes IPv4 CIDRs only, from gh api meta --jq '.hooks[] | select(contains(\".\"))'."
  }

  validation {
    condition     = alltrue([for c in var.github_hook_cidrs : can(cidrnetmask(c)) ? cidrnetmask(c) != "0.0.0.0" : true])
    error_message = "github_hook_cidrs takes no open range such as 0.0.0.0/0."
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
  default     = ["srdp-hhs-agent[bot]", "CorneeldH"]

  validation {
    condition     = alltrue([for u in var.atlantis_command_users : can(regex("^[A-Za-z0-9-]+(\\[bot\\])?$", u))])
    error_message = "Each Atlantis command user must be a GitHub user name, with an optional [bot] suffix."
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
    for k in keys(local.atlantis_servers) : k => pathexpand("${var.atlantis_secrets_dir}/github-app-srdp-hhs-atlantis-${k}.pem")
  }
  atlantis_enabled_servers = var.atlantis_enabled ? local.atlantis_servers : {}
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

  atlantis_tofu_version = "v${local.tofu_version}"

  atlantis_vm_paths = {
    server_config  = "/etc/atlantis/server.yaml"
    repos_config   = "/etc/atlantis/repos.yaml"
    app_key        = "/etc/atlantis/github-app.pem"
    authz          = "/usr/local/bin/atlantis-authz"
    padc_tofu      = "/usr/local/bin/padc-tofu"
    padc_run       = "/usr/local/bin/padc-run"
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

  atlantis_padc_tofu = templatefile("${path.module}/templates/padc-tofu.sh.tftpl", {
    etc_dir  = local.atlantis_vm_paths.padc_etc
    home_dir = local.atlantis_vm_paths.padc_home
    tofu_bin = local.atlantis_vm_paths.tofu
  })

  atlantis_padc_run = templatefile("${path.module}/templates/padc-run.sh.tftpl", {
    sudo_bin       = local.atlantis_vm_paths.sudo
    padc_tofu      = local.atlantis_vm_paths.padc_tofu
    plan_max_bytes = local.atlantis_plan_max_bytes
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

  # Files that atlantis_files copies to /tmp. Its first command sets a trap that
  # removes them on every outcome.
  atlantis_files_tmp = [
    "/tmp/atlantis-server.yaml",
    "/tmp/atlantis-repos.yaml",
    "/tmp/atlantis-authz",
    "/tmp/padc-tofu",
    "/tmp/padc-run",
    "/tmp/padc-split-secrets",
    "/tmp/padc-sudoers",
    "/tmp/traefik.yaml",
    "/tmp/traefik-routes.yaml",
    "/tmp/traefik.env",
    "/tmp/github-app.pem",
    "/tmp/atlantis.env",
  ]

  # Install modes and owners of the files that the provisioner copies to /tmp.
  atlantis_install_commands = [
    "sudo install -m 0755 -o root -g root /tmp/atlantis-authz ${local.atlantis_vm_paths.authz}",
    "sudo install -m 0755 -o root -g root /tmp/padc-tofu ${local.atlantis_vm_paths.padc_tofu}",
    "sudo install -m 0755 -o root -g root /tmp/padc-run ${local.atlantis_vm_paths.padc_run}",
    "sudo install -m 0600 -o atlantis -g atlantis /tmp/github-app.pem ${local.atlantis_vm_paths.app_key}",
    "sudo install -m 0600 -o atlantis -g atlantis /tmp/atlantis.env ${local.atlantis_vm_paths.atlantis_env}",
    "sudo install -m 0600 -o root -g root /tmp/traefik.env ${local.atlantis_vm_paths.traefik_env}",
    "sudo install -m 0640 -o root -g atlantis /tmp/atlantis-server.yaml ${local.atlantis_vm_paths.server_config}",
    "sudo install -m 0640 -o root -g atlantis /tmp/atlantis-repos.yaml ${local.atlantis_vm_paths.repos_config}",
    "sudo install -m 0640 -o root -g traefik /tmp/traefik.yaml ${local.atlantis_vm_paths.traefik_static}",
    "sudo install -m 0640 -o root -g traefik /tmp/traefik-routes.yaml ${local.atlantis_vm_paths.traefik_routes}",
    "sudo install -m 0700 -o root -g root /tmp/padc-split-secrets ${local.atlantis_vm_paths.padc_split}",
    "sudo visudo -cf /tmp/padc-sudoers",
    "sudo install -m 0440 -o root -g root /tmp/padc-sudoers ${local.atlantis_vm_paths.sudoers}",
    # Older VMs kept the env secrets there, readable by atlantis.
    "sudo rm -rf /etc/atlantis/env",
  ]

  atlantis_files_commands = {
    for k, s in local.atlantis_servers : k => concat(
      ["set -eu", "trap 'sudo rm -f ${join(" ", local.atlantis_files_tmp)}' EXIT", "sudo cloud-init status --wait"],
      local.atlantis_padc_setup_commands[k],
      local.atlantis_install_commands,
      ["sudo systemctl daemon-reload", "sudo systemctl enable --now traefik atlantis", "sudo systemctl restart traefik atlantis"],
    )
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
      repo_config_file = "deploy/opentofu/ovhcloud/pad-c/atlantis-${k}.yaml"
      paths            = local.atlantis_vm_paths
    })
  }

  atlantis_authz = {
    for k, s in local.atlantis_servers : k => templatefile("${path.module}/templates/atlantis-authz.sh.tftpl", {
      command = s.command
      users   = var.atlantis_command_users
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
  })

  atlantis_cloud_init = templatefile("${path.module}/templates/atlantis-cloud-init.yaml.tftpl", {
    nftables_ruleset = local.atlantis_nftables
    atlantis_version = local.atlantis_version
    atlantis_sha256  = local.atlantis_sha256
    tofu_version     = local.tofu_version
    tofu_sha256      = local.tofu_sha256
    traefik_version  = local.traefik_version
    traefik_sha256   = local.traefik_sha256
    paths            = local.atlantis_vm_paths
  })

  atlantis_env_install_commands = {
    for key, p in local.atlantis_env_pairs : key => [
      "trap 'sudo rm -rf /tmp/${p.env}.secrets /tmp/${p.env}-backend.hcl /tmp/padc-${p.env}' EXIT",
      "sudo install -d -m 0700 -o root -g root /tmp/padc-${p.env}",
      "sudo ${local.atlantis_vm_paths.padc_split} /tmp/${p.env}.secrets /tmp/padc-${p.env}",
      "sudo install -m 0600 -o padc-${p.env}-plan -g padc-${p.env}-plan /tmp/padc-${p.env}/plan.secrets ${local.atlantis_vm_paths.padc_etc}/${p.env}/plan.secrets",
      "sudo install -m 0600 -o padc-${p.env}-apply -g padc-${p.env}-apply /tmp/padc-${p.env}/apply.secrets ${local.atlantis_vm_paths.padc_etc}/${p.env}/apply.secrets",
      "sudo install -m 0640 -o root -g padc-${p.env} /tmp/${p.env}-backend.hcl ${local.atlantis_vm_paths.padc_etc}/${p.env}/backend.hcl",
    ]
  }

  atlantis_env_pairs = {
    for p in flatten([
      for k, s in local.atlantis_enabled_servers : [for e in s.envs : { server = k, env = e }]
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
    ignore_changes = [user_data, image_id, ssh_key_name]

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
# replaces this resource only, so the VM stays.
resource "terraform_data" "atlantis_files" {
  for_each = local.atlantis_enabled_servers

  triggers_replace = sha256(join("", [
    ovh_cloud_instance.atlantis[each.key].id,
    local.atlantis_server_config[each.key],
    local.atlantis_repos_config[each.key],
    local.atlantis_authz[each.key],
    local.atlantis_padc_tofu,
    local.atlantis_padc_run,
    local.atlantis_padc_split,
    local.atlantis_padc_sudoers[each.key],
    join("\n", local.atlantis_files_commands[each.key]),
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
    user        = "debian"
    agent       = false
    private_key = file(pathexpand(var.operator_ssh_private_key_file))
  }

  provisioner "file" {
    content     = local.atlantis_server_config[each.key]
    destination = "/tmp/atlantis-server.yaml"
  }

  provisioner "file" {
    content     = local.atlantis_repos_config[each.key]
    destination = "/tmp/atlantis-repos.yaml"
  }

  provisioner "file" {
    content     = local.atlantis_authz[each.key]
    destination = "/tmp/atlantis-authz"
  }

  provisioner "file" {
    content     = local.atlantis_padc_tofu
    destination = "/tmp/padc-tofu"
  }

  provisioner "file" {
    content     = local.atlantis_padc_run
    destination = "/tmp/padc-run"
  }

  provisioner "file" {
    content     = local.atlantis_padc_split
    destination = "/tmp/padc-split-secrets"
  }

  provisioner "file" {
    content     = local.atlantis_padc_sudoers[each.key]
    destination = "/tmp/padc-sudoers"
  }

  provisioner "file" {
    content     = local.atlantis_traefik_static[each.key]
    destination = "/tmp/traefik.yaml"
  }

  provisioner "file" {
    content     = local.atlantis_traefik_routes[each.key]
    destination = "/tmp/traefik-routes.yaml"
  }

  provisioner "file" {
    content     = "OVH_ENDPOINT=ovh-eu\nOVH_CLIENT_ID=${ovh_me_api_oauth2_client.atlantis_dns[each.key].client_id}\nOVH_CLIENT_SECRET=${ovh_me_api_oauth2_client.atlantis_dns[each.key].client_secret}\n"
    destination = "/tmp/traefik.env"
  }

  provisioner "file" {
    source      = local.atlantis_app_key_files[each.key]
    destination = "/tmp/github-app.pem"
  }

  provisioner "file" {
    source      = pathexpand("${var.atlantis_secrets_dir}/atlantis-${each.key}.secrets")
    destination = "/tmp/atlantis.env"
  }

  provisioner "remote-exec" {
    inline = local.atlantis_files_commands[each.key]
  }
}

# Copies the secrets of one environment to the server that runs it. A server
# never gets the files of another server's environments.
resource "terraform_data" "atlantis_env" {
  for_each = local.atlantis_env_pairs

  triggers_replace = sha256(join("", [
    terraform_data.atlantis_files[each.value.server].id,
    each.value.env,
    try(filesha256(pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${each.value.env}.secrets")), ""),
    try(filesha256(pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${each.value.env}-backend.hcl")), ""),
  ]))

  connection {
    type        = "ssh"
    host        = local.atlantis_public_ips[each.value.server]
    user        = "debian"
    agent       = false
    private_key = file(pathexpand(var.operator_ssh_private_key_file))
  }

  provisioner "file" {
    source      = pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${each.value.env}.secrets")
    destination = "/tmp/${each.value.env}.secrets"
  }

  provisioner "file" {
    source      = pathexpand("${var.atlantis_secrets_dir}/ovhcloud-${each.value.env}-backend.hcl")
    destination = "/tmp/${each.value.env}-backend.hcl"
  }

  provisioner "remote-exec" {
    inline = concat(["set -eu"], local.atlantis_env_install_commands[each.key])
  }

  depends_on = [terraform_data.atlantis_files]
}
