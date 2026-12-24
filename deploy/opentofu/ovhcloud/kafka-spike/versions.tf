# SPDX-License-Identifier: MPL-2.0
terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
    dns = {
      source  = "hashicorp/dns"
      version = "~> 3.4"
    }
  }

  # The path comes from just _kafka-spike-tofu and lies outside the checkout,
  # in ~/.config/srdp-hhs/ovhcloud-kafka-spike.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET of the spike client.
# Every resource takes the project from var.service_name.
provider "ovh" {}
