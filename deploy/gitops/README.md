# GitOps tree for Flux

This directory holds the Flux tree that all clusters share.
The Flux of each cluster reconciles exactly one leaf.
The OVHcloud OpenTofu stack installs Flux in `deploy/opentofu/ovhcloud/flux.tf`.

```
deploy/gitops/
  platform/
    base/                    # cloud-agnostic platform controllers (External Secrets)
  srdp/
    base/                    # HelmRepository platform, HelmChart srdp and HelmRelease srdp
    ovhcloud/                # ExternalSecrets and external-dns for OVHcloud
  openmetadata/
    base/                    # Component with OpenMetadata and its search index, only in the leaf dev
  integration/
    base/                    # HelmChart integration-chart, HelmReleases integration and gravitee, and their HelmRepositories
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
The leaf `integration-dev` has a fifth folder, `monitoring`, whose Kustomization depends on `config`.
Only `network` has `postBuild.substituteFrom`, and in dev also `monitoring`, so a `${...}` in a HelmRelease under `apps` stays as it is.
In dev, `network` also opens the Kafka port and the traffic inside the namespace `integration`.
The Kafka port comes from the key `kafka-port` of `integration/network`, which `just padd-apply dev` writes.

Two folders hold the monitoring of dev, and both use `monitoring/base`.

- `clusters/ovhcloud/dev/apps/monitoring` is a Kustomize component.
  It turns on the monitoring of the SRDP chart and adds the secrets, the write route, the NetworkPolicies and the agent of dev.
- `clusters/ovhcloud/integration-dev/monitoring` is a fifth folder in the leaf of the integration cluster.
  It holds the agent that writes the metrics of that cluster to dev.
  The Flux Kustomization `monitoring` applies the folder with `postBuild.substituteFrom`, for the variable `OPS_LB_IP`.

The leaf of dev lists the component.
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
The HelmChart `srdp` reads the OCI chart `oci://ghcr.io/ceferonl/charts`, merges five values layers and checks the cosign signature.
The HelmRelease `srdp` installs that HelmChart through `chartRef`.
A chart template in the HelmRelease cannot check the signer, because helm-controller does not copy `matchOIDCIdentity` into its HelmChart.
The HelmRelease sets twelve chart values with `valuesFrom` from seven keys of the Secret `srdp-chart-values`.
`srdp/ovhcloud` adds the ExternalSecrets for namespace `srdp`, two external-dns releases and the ConfigMap `kafka-access-check`.
Each leaf `clusters/ovhcloud/<env>/apps` references both and patches the chart version, the domain and the external-dns owner ids.
Pad B (`demo`) still installs SRDP with the `just prod-*` recipes.

## The integration layer

Pad D installs the integration layer from `integration/base`.
Only the leaf `integration-dev` references this base.

The base has these objects, all in the namespace `integration`.

- The HelmChart `integration-chart` reads `oci://ghcr.io/ceferonl/charts` and checks the cosign signature of `platform-release.yml`.
- The HelmRelease `integration` installs that HelmChart through `chartRef`.
  It waits for the HelmRelease `gravitee`.
- The HelmRelease `gravitee` installs the public chart `apim` with the management API, the gateway and the portal.
- The HelmRepositories `platform` and `graviteeio` are the two chart sources.

`Ready` of the HelmRelease `integration` says nothing about its pods, because the release sets `disableWait`.
The pod of `kafka-connect` is ready only when the Debezium connector runs, and a wait would hold back the hook `gravitee-setup`.

The leaf folder `clusters/ovhcloud/integration-dev/apps` has these files.

| File | Content |
|:---|:---|
| `kustomization.yaml` | The references to `integration/base` and `integration/gateway-edge`, the ExternalSecrets and the patches |
| `integration-values.yaml` | The patch with the chart version, the domain, the URLs of Gravitee and the parts that only dev runs |
| `externalsecret-db.yaml` | `integration-db` with the Postgres address, its CA and the passwords of the database roles |
| `externalsecret-kafka.yaml` | `kafka-cdc-connect`, `kafka-uc3`, `kafka-camel-soap` and `kafka-verify`, each with a client certificate |
| `externalsecret-gravitee.yaml` | `integration-gravitee` with the admin password, the JWT secret, the node password and the encryption secret for API properties |
| `externalsecret-uc3.yaml` | `integration-uc3` with the Zitadel client and the SFTP keys of UC3 |
| `externalsecret-soap.yaml` | `integration-soap` with the keystores of the SOAP integration and their passwords |
| `externalsecret-gateway-edge.yaml` | `gateway-edge-tls` with the server certificate of the edge proxy and the CA of its callers |
| `gateway-edge-values.yaml` | The patch with the domain of dev for the edge proxy |
| `gravitee-public-urls.yaml` | The patch with the public addresses of dev for Gravitee |

### The edge proxy

`integration/gateway-edge` installs a small Traefik in the namespace `gateway-edge`.
It listens on NodePort 30445 of each node and accepts only a client certificate of its own CA.
It routes to the gateway, the portal and the path `/portal/`, and reads these routes from a file.
Only the leaf `integration-dev` uses it.

The other side is the component `clusters/ovhcloud/dev/apps/integration-gateway` in the leaf `dev`.
It adds two ExternalSecrets with the node addresses and the client certificate.
It also patches HelmRelease `srdp`, so the public Traefik forwards both public hosts to the edge.
[The runbook](../../docs/06-deployment.md#public-entry-of-the-gateway-on-dev) describes how to operate this entry.

### Kafka is off by default

The managed Kafka of dev costs money, so it runs only when someone turns it on.
The chart sets `kafka-connect`, `uc3` and `camel-soap` to 0 replicas.
The HelmRelease `integration` reads the replica counts from the ConfigMap `integration-kafka-replicas` through `valuesFrom` with `optional: true`.
This ConfigMap is not in git, so git does not show whether Kafka is on.

- `just padd-kafka-up dev --yes` creates Kafka, makes the ConfigMap with 1 replica for each of the three workloads and restarts them.
- `just padd-kafka-down dev` deletes the ConfigMap, waits until no pod of `kafka-connect` is left and destroys Kafka.

Never set a replica count of these workloads in `spec.values`, because inline values win over `valuesFrom`.
The four `kafka-*` ExternalSecrets are not ready while Kafka is off, because their paths in Secret Manager do not exist then.
[The runbook](../../docs/06-deployment.md#kafka-on-dev) describes both recipes.

### Change the version of the Gravitee chart

CI does not download the chart `apim`, so the tests check only the values.
Render the chart by hand when you change its version.

1. Change the chart version, the three image tags and the three digests in `integration/base/helmrelease-gravitee.yaml`.
2. Change the same images in `deploy/docker/docker-compose.integration.yml` and `GRAVITEE_VERSION` in `tests/deploy/test_gitops.py`.
   A test compares the three files.
3. Render the chart with the values of the release.

   ```bash
   uv run python -c 'import sys, yaml; print(yaml.safe_dump(yaml.safe_load(sys.stdin)["spec"]["values"]))' \
     < deploy/gitops/integration/base/helmrelease-gravitee.yaml > /tmp/gravitee-values.yaml
   helm template gravitee apim --repo https://helm.gravitee.io --version <version> \
     --namespace integration -f /tmp/gravitee-values.yaml > /tmp/gravitee-render.yaml
   ```

4. Check that each Service has the type `ClusterIP` and that the render has no Ingress.
5. Check that the Services are still `gravitee-apim-api` on port 83 and `gravitee-apim-gateway` on port 82, because `integration-values.yaml` names them.
6. Check that `PGHOST` and `PGPORT` come before each `gravitee_*_jdbc_url` in the env lists.
7. Check that the image names still match the names under `postRenderers`, which set the digests.
8. Check that no ConfigMap has a real secret.
   The env variables from the Secrets replace the placeholders in it.
