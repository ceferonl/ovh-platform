terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.3"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # Bucket, region and endpoints come from backend.hcl (see backend.hcl.example).
  # The keys come from AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY in secrets.sh.
  backend "s3" {
    key                         = "srdp-hhs/prod.tfstate"
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
    # Needs conditional writes in OVHcloud Object Storage, see ADR-0020.
    use_lockfile = true
  }
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET from secrets.sh.
# Every resource takes the project from var.service_name.
provider "ovh" {}
