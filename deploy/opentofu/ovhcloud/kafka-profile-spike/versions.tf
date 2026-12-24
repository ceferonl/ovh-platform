# SPDX-License-Identifier: MPL-2.0
terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
  }

  # The path comes from the just recipe and lies outside the checkout,
  # in ~/.config/platform/ovhcloud-kafka-profile-spike.tfstate.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET.
# Every resource takes the project from var.service_name.
provider "ovh" {}
