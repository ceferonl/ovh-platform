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

  # The path lies outside the checkout,
  # in ~/.config/srdp-hhs/ovhcloud-ducklake-s3-spike.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET from the spike recipe.
# Every resource takes the project from var.service_name.
provider "ovh" {}
