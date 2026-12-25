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
  }

  # The path comes from just iceberg-spike-bucket and lies outside the checkout,
  # in ~/.config/platform/ovhcloud-iceberg-spike.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT and either OVH_CLIENT_ID with OVH_CLIENT_SECRET or
# OVH_ACCESS_TOKEN from secrets.sh. Every resource takes the project from var.service_name.
provider "ovh" {}
