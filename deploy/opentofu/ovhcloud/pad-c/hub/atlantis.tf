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

variable "github_app" {
  description = "GitHub App that both Atlantis servers use. Required when atlantis_enabled is true."
  type = object({
    app_id          = number
    installation_id = number
  })
  default = null
}

variable "atlantis_command_users" {
  description = "GitHub user names that may give Atlantis commands."
  type        = list(string)
  default     = ["srdp-hhs-agent[bot]", "CorneeldH"]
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
  atlantis_enabled_servers = var.atlantis_enabled ? local.atlantis_servers : {}
  atlantis_hostnames       = { for k, s in local.atlantis_servers : k => "atlantis.${local.env_zones[s.zone_env]}" }

  atlantis_repo         = "github.com/ceferonl/srdp-hhs-demo"
  atlantis_tofu_version = "v1.13.13"

  atlantis_vm_paths = {
    server_config = "/etc/atlantis/server.yaml"
    repos_config  = "/etc/atlantis/repos.yaml"
    app_key       = "/etc/atlantis/github-app.pem"
    authz         = "/usr/local/bin/atlantis-authz"
    padc_tofu     = "/usr/local/bin/padc-tofu"
    data_dir      = "/var/lib/atlantis"
  }

  atlantis_server_config = {
    for k, s in local.atlantis_servers : k => templatefile("${path.module}/templates/atlantis-server.yaml.tftpl", {
      command         = s.command
      repo            = local.atlantis_repo
      app_id          = try(var.github_app.app_id, 0)
      installation_id = try(var.github_app.installation_id, 0)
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

  atlantis_cloud_init = "#cloud-config\n"

  atlantis_public_ips = {
    for k, i in ovh_cloud_instance.atlantis : k => one([
      for a in flatten([for n in i.current_state.networks : n.addresses]) : a.ip if a.version == 4
    ])
  }
}

resource "ovh_cloud_security_group" "atlantis" {
  for_each = local.atlantis_enabled_servers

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

  lifecycle {
    precondition {
      condition     = length(var.github_hook_cidrs) > 0
      error_message = "atlantis_enabled needs github_hook_cidrs, or no webhook reaches the server."
    }
  }
}

resource "ovh_cloud_instance" "atlantis" {
  for_each = local.atlantis_enabled_servers

  service_name       = var.hub_service_name
  region             = var.hub_region
  name               = "srdp-hhs-atlantis-${each.key}"
  flavor_id          = try(local.headscale_flavor_ids[0], null)
  image_id           = try(local.headscale_image_ids[0], null)
  ssh_key_name       = ovh_cloud_ssh_key.operator.name
  security_group_ids = [ovh_cloud_security_group.atlantis[each.key].id]
  user_data          = base64encode(local.atlantis_cloud_init)

  networks = [{
    auto_assign_public_ip = true
  }]

  # No prevent_destroy: the switch must be able to remove the VM.
  lifecycle {
    ignore_changes = [user_data, image_id, ssh_key_name]

    precondition {
      condition     = var.github_app != null
      error_message = "atlantis_enabled needs github_app."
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
