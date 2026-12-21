---
status: accepted
date: 2026-12-21
decision-makers: Corneel den Hartogh
---

# OVHcloud reference deployment

## Context and Problem Statement

This demo copy of SRDP runs on Kubernetes at OVHcloud.
Upstream SRDP has a Scaleway reference deployment, which [ADR-0019](./0019-scaleway-reference-deployment.md) describes.
The demo does not use Scaleway, so this ADR replaces that deployment in one change, and the repository always keeps one working path to a cloud cluster.

The demo holds synthetic data only and runs as one environment.
It needs a cluster that the existing `just prod-*` recipes can deploy to, with DuckLake on S3 storage and the same Helm chart as kind.
The full production landing zone, with private nodes and separate environments, is path C in milestone 1.

## Decision Drivers

- The `tofu apply` output stays a kubeconfig that the `Justfile` reads.
- The chart and the images stay the same.
- The setup costs little and can be torn down and rebuilt for a demo.
- No secret is in the repository.

## Considered Options

1. OVHcloud Managed Kubernetes Service (MKS).
2. A self-managed cluster on Public Cloud instances.

## Decision Outcome

Chosen option: "OVHcloud Managed Kubernetes Service (MKS)", because it keeps the contract of the old stack, and OVHcloud runs the control plane.

### Cluster and network

OpenTofu creates one MKS cluster with one node pool that scales from one to three nodes.
The region, the MKS plan, the Kubernetes version and the node flavor are variables of the stack.
The nodes have public IP addresses, as in the old Scaleway stack.
A private network at OVHcloud needs a vRack and a gateway, which is an extra order step, so private nodes move to path C.

### OpenTofu state and access

The stack in `deploy/opentofu/ovhcloud/` keeps its state in OVHcloud Object Storage through the `s3` backend.
A small bootstrap stack in `deploy/opentofu/ovhcloud/bootstrap/` creates that bucket with local state, because a bucket cannot hold its own state.
The bootstrap also creates an S3 user with a policy that only allows the state bucket.
The bootstrap state lives outside the checkout in `~/.config/srdp-hhs/ovhcloud-bootstrap.tfstate`, which `just prod-bootstrap` passes to the `local` backend.
The backend file `deploy/opentofu/ovhcloud/backend.hcl` is a symlink to `~/.config/srdp-hhs/ovhcloud-backend.hcl` with mode 600.

The OVH provider logs in with an OAuth2 service account.
An IAM policy limits that account to one Public Cloud project.
The real values live outside the repository in `~/.config/srdp-hhs/ovhcloud.secrets` with mode 600, and `deploy/opentofu/ovhcloud/secrets.sh` is a symlink to that file.
The project ID is in `TF_VAR_service_name`, which differs from the `OVH_CLOUD_PROJECT_SERVICE` of spec §2.2, because every resource reads the project from `var.service_name`.
`secrets.sh.example` and `backend.hcl.example` only hold `CHANGE_ME_*` values.

### DuckLake storage

The main stack creates a DuckLake bucket and two S3 users.
The writer may read and write the bucket, and the reader may only read it.
The DuckLake bucket has no versioning, so `tofu destroy` can delete it once the operator has emptied it.
The operator puts their keys in the Secrets `srdp-ducklake-s3-writer` and `srdp-ducklake-s3-reader`, as `docs/06-deployment.md` describes.

### GitOps and SRDP

OpenTofu installs Flux with two `helm_release` resources from the community charts, taken over from the upstream Scaleway module.
Flux reconciles one leaf, `deploy/gitops/clusters/ovhcloud/prod`, which only installs External Secrets Operator.
The repository is public, so Flux reads it without a deploy key.
SRDP itself is installed with Helm by the `prod-*` recipes, with images from `ghcr.io/srdp-hub` and a `LOAD_BALANCER_IP.nip.io` domain.

### Location in the repository

The code stays in `deploy/opentofu/ovhcloud/`.
[ADR-0017](./0017-core-platform-and-reference-deployments.md) plans a move to `reference-deployments/<provider>/`, and this deployment does not make that move yet, because issue #55 names `deploy/opentofu/ovhcloud/`.

### Consequences

- Good, because the `prod-*` recipes, the chart and the images work unchanged.
- Good, because `just prod-destroy` stops the costs and the same recipes rebuild the cluster.
- Good, because the state lives in a versioned bucket outside the operator's laptop.
- Bad, because the nodes and the Kubernetes API are public.
- Bad, because the bootstrap state with the S3 keys of the state user stays on the operator's laptop, in `~/.config/srdp-hhs/ovhcloud-bootstrap.tfstate`.
  The operator reads the bootstrap outputs with `tofu output` in `deploy/opentofu/ovhcloud/bootstrap`, after a `tofu init` with that path.
- Bad, because the operator creates the Secrets by hand, since External Secrets Operator has no store yet.

### Moved to path C

- Private nodes in a vRack, with a gateway for outbound traffic.
- A hub with shared parts and separate dev, stage and prod environments.
- A mesh for operator access and a CI runner.
- A managed Postgres database.
- SRDP installed by Flux, with a ClusterSecretStore for the secret manager.
- A review against SecNumCloud. MKS may fall outside SecNumCloud (`docs/research/2026-12-20-eu-soevereiniteit-srdp-tooling.md`).

## Not verified

These points are checked when the cluster is first provisioned.
The pull request of issue #55 records each outcome.

- The name of the MKS region in the EU and its S3 endpoint, in the form `s3.<region>.io.cloud.ovh.net`.
- The MKS plan and the cheapest node flavor that carries SRDP.
- Whether OVHcloud Object Storage supports the conditional writes that `use_lockfile` needs. Without them, the operator sets `use_lockfile = false` in `versions.tf`, and the backend runs without a lock and with one operator.
- Whether `kubeconfig_attributes` of `ovh_cloud_project_kube` are base64-encoded, as the `helm` provider configuration assumes.
- Whether the first apply can configure the `helm` provider while the cluster does not exist yet. If it fails on an unknown provider configuration, the operator runs `tofu apply -target=ovh_cloud_project_kube_nodepool.default` and then a full apply.
- Whether `just prod-uninstall` releases the OVHcloud load balancer within 30 seconds.

## More Information

This ADR supersedes [ADR-0019](./0019-scaleway-reference-deployment.md).
It builds on [ADR-0013](./0013-platform-state-and-network-needs.md) (platform state and network needs), [ADR-0014](./0014-ingress-and-login.md) (ingress and login), [ADR-0015](./0015-operator-access.md) (operator access), [ADR-0016](./0016-releases-and-delivery.md) (releases and delivery) and [ADR-0017](./0017-core-platform-and-reference-deployments.md) (core and reference deployments).
The design is in `docs/specs/2026-12-21-issue-55-ovhcloud-deployment-design.md`.
