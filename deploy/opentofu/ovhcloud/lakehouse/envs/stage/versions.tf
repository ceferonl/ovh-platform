terraform {
  required_version = ">= 1.10"

  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "~> 2.27"
    }
    dns = {
      source  = "hashicorp/dns"
      version = "~> 3.4"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.3"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 3.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # Bucket, region and endpoints come from ~/.config/srdp-hhs/ovhcloud-<env>-backend.hcl, written by padc-bootstrap.
  # The keys come from AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, which the padc-* recipes map from ~/.config/srdp-hhs/ovhcloud-<env>.secrets.
  backend "s3" {
    key                         = "lakehouse/stage.tfstate"
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
    # Needs conditional writes in OVHcloud Object Storage, see ADR-0020.
    use_lockfile = true
  }
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET, which the padc-* recipes map from ~/.config/srdp-hhs/ovhcloud-<env>.secrets.
# Every resource takes the project from var.service_name.
provider "ovh" {}
