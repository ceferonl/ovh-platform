# SPDX-License-Identifier: MPL-2.0
terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
  }

  # The path comes from just padc-hub-apply and lies outside the checkout,
  # in ~/.config/srdp-hhs/ovhcloud-padc-hub.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT and either OVH_CLIENT_ID with OVH_CLIENT_SECRET or
# OVH_ACCESS_TOKEN from ~/.config/srdp-hhs/ovhcloud-hub.secrets.
provider "ovh" {}
