# SPDX-License-Identifier: MPL-2.0
terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
  }

  # The path comes from the caller and lies outside the checkout.
  backend "local" {}
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET of an account admin,
# because a service account cannot grant itself rights.
provider "ovh" {}
