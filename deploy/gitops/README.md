# GitOps tree for Flux

This directory holds the Flux tree that all clusters share.
The Flux of each cluster reconciles exactly one leaf.
The OVHcloud OpenTofu stack installs Flux in `deploy/opentofu/ovhcloud/flux.tf`.

```
deploy/gitops/
  platform/
    base/                    # cloud-agnostic platform controllers (External Secrets)
  srdp/
    base/                    # HelmRepository srdp-hhs, HelmChart srdp and HelmRelease srdp
    ovhcloud/                # ExternalSecrets and external-dns for OVHcloud
  monitoring/
    base/                    # Prometheus agent and node-exporter of the operator, for each cluster
  clusters/
    <cloud>/<env>/           # one leaf per cluster
      kustomization.yaml     #   pulls in infra and apps, Flux does not read it
      infra/                 #   Flux Kustomization infra, holds platform/base
      apps/                  #   Flux Kustomization apps, depends on infra
        clustersecretstore.yaml  # how ESO reaches the secret store
```

The pad B leaf `clusters/ovhcloud/demo` is flat and has no `infra/` or `apps/` folder.
The pad C leaves `dev`, `stage` and `prod` have both folders.
The flux module of pad C makes the Flux Kustomizations `infra` and `apps` with the paths `<env>/infra` and `<env>/apps`.
The ClusterSecretStore `ovh-secret-manager` exists for pad C and reads OVHcloud Secret Manager (OKMS) with a token.

One environment can have two leaves, one for each cluster.
The leaf `<env>` is the data cluster of pad C.
The leaf `integration-<env>` is the integration cluster of pad D.
The leaf of pad D has four folders, `infra`, `config`, `network` and `apps`, and the Kustomizations depend on each other in the order `infra`, `config`, `network`, `apps`.
Only `network` has `postBuild.substituteFrom`, so a `${...}` in a HelmRelease under `apps` stays as it is.

Two folders hold the monitoring of dev, and both use `monitoring/base`.

- `clusters/ovhcloud/dev/apps/monitoring` is a Kustomize component.
  It turns on the monitoring of the SRDP chart and adds the secrets, the write route, the NetworkPolicies and the agent of dev.
- `clusters/ovhcloud/integration-dev/monitoring` is a fifth folder in the leaf of the integration cluster.
  It holds the agent that writes the metrics of that cluster to dev.
  It needs a Flux Kustomization of its own with `postBuild.substituteFrom`, for the variable `OPS_LB_IP`.

No Flux Kustomization applies these folders yet, so no cluster runs them.
The rollout waits for #356 and #105.
The section "Pad C: monitoring on dev" in `docs/06-deployment.md` gives the steps.

The Flux path of a cluster is `deploy/gitops/clusters/<cloud>/<env>`.
The `flux2-sync` release in `deploy/opentofu/ovhcloud/flux.tf` sets this path.

## Design rules

- **`platform/base` stays cloud-agnostic.** Anything that needs a provider,
  region, project id, or credential goes in the cluster leaf.
- **One leaf per cluster.** No leaf references
  another leaf; envs upgrade independently by construction.
- **Secrets are referenced, never inlined.** The leaves map External Secrets
  from the cloud's secret manager. The store credentials come with the leaf's
  ClusterSecretStore in pad C. The pad B leaf has no store.

## Adding an environment

Copy an existing leaf (e.g. `clusters/ovhcloud/<env>`),
add the bindings of the new env, and point the new cluster's Flux at the new path.

## Adding a cloud

Create `clusters/<cloud>/<env>/` leaves with that cloud's ClusterSecretStore
(ESO supports most providers) and reuse `platform/base` unchanged.

Pad C installs SRDP as a HelmRelease from `srdp/base`.
The HelmChart `srdp` reads the OCI chart `oci://ghcr.io/ceferonl/charts`, merges four values layers and checks the cosign signature.
The HelmRelease `srdp` installs that HelmChart through `chartRef`.
A chart template in the HelmRelease cannot check the signer, because helm-controller does not copy `matchOIDCIdentity` into its HelmChart.
The HelmRelease sets twelve chart values with `valuesFrom` from seven keys of the Secret `srdp-chart-values`.
`srdp/ovhcloud` adds the ExternalSecrets for namespace `srdp` and two external-dns releases.
Each leaf `clusters/ovhcloud/<env>/apps` references both and patches the chart version, the domain and the external-dns owner ids.
Pad B (`demo`) still installs SRDP with the `just prod-*` recipes.
