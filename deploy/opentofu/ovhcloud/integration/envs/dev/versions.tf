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
    tls = {
      source  = "hashicorp/tls"
      version = "~> 4.1"
    }
  }

  # Bucket, region and endpoints come from ~/.config/platform/ovhcloud-<env>-backend.hcl, written by padc-bootstrap.
  # The keys come from AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, which the padd-* recipes map from ~/.config/platform/ovhcloud-<env>.secrets.
  backend "s3" {
    key                         = "integration/dev.tfstate"
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
    # Needs conditional writes in OVHcloud Object Storage, see ADR-0020.
    use_lockfile = true
  }
}

# Reads OVH_ENDPOINT, OVH_CLIENT_ID and OVH_CLIENT_SECRET, which the padd-* recipes map from ~/.config/platform/ovhcloud-<env>.secrets.
# Every resource takes the project platform-demo from var.integration_service_name; the state stays in the bucket of dev.
provider "ovh" {}
