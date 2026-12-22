# GitOps tree for Flux

This directory holds the Flux tree that all clusters share.
The Flux of each cluster reconciles exactly one leaf.
The OVHcloud OpenTofu stack installs Flux in `deploy/opentofu/ovhcloud/flux.tf`.

```
deploy/gitops/
  platform/
    base/                    # cloud-agnostic platform controllers (External Secrets)
  clusters/
    <cloud>/<env>/           # ONE leaf per cluster, the Flux entry point
      kustomization.yaml     #   pulls in platform/base + the cloud/env bindings
      clustersecretstore.yaml#   cloud-specific: how ESO reaches the secret store
      externalsecrets.yaml   #   env-specific: which secrets sync into the cluster
```

The Flux path of a cluster is `deploy/gitops/clusters/<cloud>/<env>`.
The `flux2-sync` release in `deploy/opentofu/ovhcloud/flux.tf` sets this path.

## Design rules

- **`platform/base` stays cloud-agnostic.** Anything that needs a provider,
  region, project id, or credential goes in the cluster leaf.
- **One leaf = one cluster = one Flux Kustomization.** No leaf references
  another leaf; envs upgrade independently by construction.
- **Secrets are referenced, never inlined.** The leaves map External Secrets
  from the cloud's secret manager. The store credentials come with the leaf's
  ClusterSecretStore in path C. The OVHcloud leaf has no store yet.

## Adding an environment

Copy an existing leaf (e.g. `clusters/ovhcloud/prod` → `clusters/ovhcloud/dev`),
add the bindings of the new env, and point the new cluster's Flux at the new path.

## Adding a cloud

Create `clusters/<cloud>/<env>/` leaves with that cloud's ClusterSecretStore
(ESO supports most providers) and reuse `platform/base` unchanged.

The SRDP application itself (HelmRelease + values) is **not here yet**. The
`just prod-*` recipes install it with Helm. It lands as a sibling of
`platform/` via the shared multi-cloud deployment layer (issue #38).
