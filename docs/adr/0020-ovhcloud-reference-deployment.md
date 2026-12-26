---
status: accepted
date: 2026-12-21
decision-makers: the maintainer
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
The bootstrap state lives outside the checkout in `~/.config/platform/ovhcloud-bootstrap.tfstate`, which `just prod-bootstrap` passes to the `local` backend.
The backend file `deploy/opentofu/ovhcloud/backend.hcl` is a symlink to `~/.config/platform/ovhcloud-backend.hcl` with mode 600.

The OVH provider logs in with an OAuth2 service account.
An IAM policy limits that account to one Public Cloud project.
The real values live outside the repository in `~/.config/platform/ovhcloud.secrets` with mode 600, and `deploy/opentofu/ovhcloud/secrets.sh` is a symlink to that file.
The project ID is in `TF_VAR_service_name`, which differs from the `OVH_CLOUD_PROJECT_SERVICE` of the original design, because every resource reads the project from `var.service_name`.
`secrets.sh.example` and `backend.hcl.example` only hold `CHANGE_ME_*` values.

### DuckLake storage

The main stack creates a DuckLake bucket and two S3 users.
The writer may read and write the bucket, and the reader may only read it.
The DuckLake bucket has no versioning, so `tofu destroy` can delete it once the operator has emptied it.
The operator puts their keys in the Secrets `srdp-ducklake-s3-writer` and `srdp-ducklake-s3-reader`, as `docs/06-deployment.md` describes.

### GitOps and SRDP

OpenTofu installs Flux with two `helm_release` resources from the community charts, taken over from the upstream Scaleway module.
Flux reconciles one leaf, `deploy/gitops/clusters/ovhcloud/demo`, which only installs External Secrets Operator.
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
- Bad, because the bootstrap state with the S3 keys of the state user stays on the operator's laptop, in `~/.config/platform/ovhcloud-bootstrap.tfstate`.
  The operator reads the bootstrap outputs with `tofu output` in `deploy/opentofu/ovhcloud/bootstrap`, after a `tofu init` with that path.
- Bad, because the operator creates the Secrets by hand, since External Secrets Operator has no store yet.

### Moved to path C

- Private nodes in a vRack, with a gateway for outbound traffic.
- A hub with shared parts and separate dev, stage and prod environments.
- A mesh for operator access and a CI runner.
- A managed Postgres database.
- SRDP installed by Flux, with a ClusterSecretStore for the secret manager.
- A review against SecNumCloud. MKS may fall outside SecNumCloud (`docs/research/2026-12-20-eu-soevereiniteit-srdp-tooling.md`).

## Verified

A fresh install on 2026-12-22 checked these points, with provider `ovh` 2.27.0 and Kubernetes 1.36.6.
The pull request of issue #66 holds the output.

- The MKS region `GRA11` and the S3 region `gra` work together.
  The S3 endpoint is `s3.gra.io.cloud.ovh.net`.
- The MKS plan `free` with two `b3-8` nodes carries SRDP with the example project.
  With all apps running, the nodes used at most 49% of their CPU and 37% of their memory.
  Smaller flavors were not tried.
- Object Storage supports the conditional writes that `use_lockfile` needs.
  A second `tofu plan` during an apply stopped with `412 PreconditionFailed`.
- `kubeconfig_attributes` are base64-encoded, because the `helm` provider installed Flux with the decoded values.
- One `just prod-apply` creates the cluster and installs Flux.
  The `helm` provider needs no `-target` run first.
- Flux from chart `flux2` 2.20.0 runs on Kubernetes 1.36.6, and the leaf became `Ready` in the first apply.
- S3 policies without `Version` and `Principal` work.
  The reader key can list and read the DuckLake bucket, and it gets `403` on a write and on a delete.
  The writer key gets `403` on the state bucket.
- The load balancer reports an IP address, not a hostname, so `just prod-get-values` works.
- OVHcloud released the load balancer 66 seconds after the recipe deleted the Service.
  The first version of `just prod-uninstall` waited 30 seconds, so it now waits 90 seconds.
- A database volume was still there when the first `just prod-uninstall` ended.
  The recipe now waits until the cloud volumes are gone.
- `just prod-destroy` removed all 12 resources in 4 minutes and 15 seconds.
  MKS left a gateway and a private network behind, which OpenTofu does not track.
  The operator deletes both by hand, as `docs/06-deployment.md` describes.

![The SRDP hub after login on the OVHcloud cluster](../images/ovhcloud-hub.jpg)

### HR chain of path A on the cluster of path B

A fresh install on 2026-12-23 ran the HR chain of the demo on the OVHcloud cluster of path B (issue #149).
The state was empty before the apply.
The cluster ran in region `GRA11` (S3 region `gra`) with Kubernetes 1.36.6, provider `ovh/ovh` 2.27.0 and OpenTofu 1.13.13.
`just prod-apply` took about 6 minutes and 50 seconds for 12 resources.
The install used chart `0.1.0-rc.6` from `oci://ghcr.io/ceferonl/charts/srdp-chart` with the project images of the same version, and DuckLake on S3 without the `ducklake-data` volume.
The list below uses current names; in that release the job, the setup image and the recipes `prod-hr-chain` and `prod-full-platform` had older names.

- The job `chain_job` ended with `SUCCESS`, with 12 steps that ended in `STEP_SUCCESS`.
  The recipe `prod-hr-chain` failed at that commit, because the hardened image has no `env`.
  A hand-run of the same `python -c` call that the fixed recipe now runs started this run.
  After the fix, `just prod-hr-chain` started a second run and exited with 0.
- The OEAPI check returned `401` without a token, `403` without the role and `200` with the role.
- The chart changes held on a fresh install.
  `prod-traefik-only`, `prod-full-platform` and `prod-uninstall` worked the first time.
  `prod-auth-only` failed twice.
  The first failure was `BackoffLimitExceeded` of the Job `srdp-setup`, and the pod logs were gone.
  The log of the second failure showed `Invalid setup config (databases.4.ducklake_catalog): Extra inputs are not permitted`.
  The platform image `srdp-setup` of `ghcr.io/srdp-hub` produced that error, because it lacks the changes in `src/srdp/setup`.
  Since #243 the platform release publishes `srdp-platform-setup`.
  With `setup.image.tag` in `values-prod.yaml` set to the platform release, `prod-auth-only` worked the first time.
- The cleanup emptied the bucket (22 objects), and `just prod-uninstall` worked.
  `tofu destroy` then removed 12 resources in 3 minutes and 18 seconds.
  MKS left a gateway and a private network again, and the operator deleted both by hand.
  The project then held no instances, volumes, clusters, networks, gateways, load balancers or floating IPs.
  The state bucket stays by design.
- The cluster lived for about 1 hour and 52 minutes.

## Not verified

- Whether a node flavor smaller than `b3-8` carries SRDP.
- Why Object Storage refused valid keys with `SignatureDoesNotMatch` on the state bucket.
  It lasted about two minutes on 2026-12-22, and it came back once on 2026-12-23 with keys that matched the API.
  A retry a minute later worked.

## More Information

This ADR supersedes [ADR-0019](./0019-scaleway-reference-deployment.md).
It builds on [ADR-0013](./0013-platform-state-and-network-needs.md) (platform state and network needs), [ADR-0014](./0014-ingress-and-login.md) (ingress and login), [ADR-0015](./0015-operator-access.md) (operator access), [ADR-0016](./0016-releases-and-delivery.md) (releases and delivery) and [ADR-0017](./0017-core-platform-and-reference-deployments.md) (core and reference deployments).
The design is in the [deployment architecture](../architecture/deploy.md).
