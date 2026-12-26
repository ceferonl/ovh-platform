---
title: Cloud Deployment
icon: lucide/cloud-cog
---

# Cloud Deployment (OVHcloud)

This runbook deploys SRDP to OVHcloud Managed Kubernetes Service (MKS) with OpenTofu and Helm.
[ADR-0020](adr/0020-ovhcloud-reference-deployment.md) describes the design.
[ADR-0017](adr/0017-core-platform-and-reference-deployments.md) moves this runbook to `reference-deployments/ovhcloud/` later.
The [platform overview](02-platform-overview.md#core-platform-and-reference-deployments) defines which responsibilities belong to the core and which belong to the operator.

Run all `just` commands from the **repository root**.
A step that needs another working directory names it.

If you are new to Kubernetes, read the [Kubernetes primer](10-kubernetes-primer.md) first.
It explains each concept next to its Docker Compose equivalent.

## What OpenTofu provisions

The bootstrap stack in `deploy/opentofu/ovhcloud/bootstrap/` creates these resources once, with local state:

- A versioned bucket for the OpenTofu state of the main stack.
- An S3 user with keys and a policy that only allows that bucket.

The main stack in `deploy/opentofu/ovhcloud/` keeps its state in that bucket and creates:

- An MKS cluster with one node pool that scales from one to three nodes.
- A DuckLake bucket, a writer S3 user and a reader S3 user, each with a policy on that bucket.
- Flux, which installs External Secrets Operator from `deploy/gitops/clusters/ovhcloud/demo`.

PostgreSQL runs **in-cluster** through the Bitnami Helm chart.
The images come from `ghcr.io/srdp-hub` and `ghcr.io/ceferonl`, so you need no registry of your own.
The `srdp-setup` Job and the hub come from `ghcr.io/ceferonl`, and [Tags and versions](#tags-and-versions) explains their tags.

## 1) Prepare the OVHcloud account

1. Create a Public Cloud project in the OVHcloud Control Panel.
2. Add a payment method and a budget alert to the account.
   On a new project, the button for the alert can be disabled.
   Then create the alert with `POST /cloud/project/{serviceName}/alerting` in the OVHcloud API.
3. Create a service account, as the [OVHcloud guide for service accounts](https://docs.ovhcloud.com/en/guides/manage-and-operate/api/manage-service-account) describes.
   Write down its client ID and client secret.
4. Create an IAM policy that gives the service account all actions on the Public Cloud project, and on nothing else.
5. Create the secrets file outside the repository, with mode 600:
   ```bash
   mkdir -p ~/.config/platform
   cp deploy/opentofu/ovhcloud/secrets.sh.example ~/.config/platform/ovhcloud.secrets
   chmod 600 ~/.config/platform/ovhcloud.secrets
   ln -sf ~/.config/platform/ovhcloud.secrets deploy/opentofu/ovhcloud/secrets.sh
   ```
6. In `~/.config/platform/ovhcloud.secrets`, set `OVH_ENDPOINT` to `ovh-eu`.
   Set the client ID in `OVH_CLIENT_ID`, the client secret in `OVH_CLIENT_SECRET` and the project ID in `TF_VAR_service_name`.
   Leave the two `AWS_*` values for section 2.

In the project `platform-demo`, the path B account holds only the storage and user actions of [ADR 0023](adr/0023-dev-integration-cluster-in-demo-project.md).
A fresh `just prod-bootstrap` without a project, or `just iceberg-spike-bucket`, fails on `user/create` there.
The state bucket of that project no longer exists since #356.
The [recovery test](#runbook-recovery-test) needs a state bucket, and [its runbook](#make-a-state-bucket-for-the-test) makes a temporary one.

## 2) Create the state bucket

```bash
just prod-bootstrap
```

The recipe keeps the bootstrap state outside the repository, in `~/.config/platform/ovhcloud-bootstrap.tfstate`.
That state holds the S3 keys of the state user, so keep the file on your machine.

The recipe names a new state bucket `platform-tfstate-<suffix>`.
The recipe cannot rename an existing bucket `srdp-hhs-tfstate-<suffix>`.
For such a bucket, a new run plans a new bucket in place of the old one.
The recipe then stops before it changes anything.
Do not run the recipe again for such a bucket.

Write the S3 keys of the state user into the secrets file.
The commands read the bootstrap outputs and replace the two `AWS_*` lines in `~/.config/platform/ovhcloud.secrets`.
They do not show the keys.
The commands stop when `~/.config/platform/ovhcloud.secrets` has no `AWS_*` lines.
Add the two `export AWS_*` lines from `secrets.sh.example` first.

```bash
cd deploy/opentofu/ovhcloud/bootstrap
tofu init -reconfigure -input=false -backend-config="path=$HOME/.config/platform/ovhcloud-bootstrap.tfstate"
tofu output -json | uv run --no-project python -c '
import json, pathlib, re, sys
outputs = json.load(sys.stdin)
path = pathlib.Path.home() / ".config/platform/ovhcloud.secrets"
text = path.read_text()
for name, key in (("AWS_ACCESS_KEY_ID", "state_access_key_id"), ("AWS_SECRET_ACCESS_KEY", "state_secret_access_key")):
    line = "export %s=\"%s\"" % (name, outputs[key]["value"])
    text, count = re.subn("^export %s=.*$" % name, lambda _: line, text, flags=re.MULTILINE)
    if count != 1:
        sys.exit("%s is not in %s" % (name, path))
path.write_text(text)
'
cd -
```

Do not print these values.
Do not paste them in a chat, an issue or a log.

## 3) Configure the backend

Create the backend file outside the repository, with mode 600.
Then link it into the stack.

```bash
cp deploy/opentofu/ovhcloud/backend.hcl.example ~/.config/platform/ovhcloud-backend.hcl
chmod 600 ~/.config/platform/ovhcloud-backend.hcl
ln -sf ~/.config/platform/ovhcloud-backend.hcl deploy/opentofu/ovhcloud/backend.hcl
```

Read the bootstrap outputs `state_bucket`, `s3_region` and `s3_endpoint` with `tofu output`.
Run it in `deploy/opentofu/ovhcloud/bootstrap`, after the same `tofu init` as in section 2.
`tofu output` hides the two sensitive key outputs.
Fill in the three values in `~/.config/platform/ovhcloud-backend.hcl`.
The symlink `deploy/opentofu/ovhcloud/backend.hcl` is gitignored.

## 4) Provision the cluster

```bash
just prod-apply
just prod-use-kubeconfig
KUBECONFIG=deploy/opentofu/ovhcloud/kubeconfig.yaml kubectl get nodes
```

The node list shows the nodes as `Ready`.
`tofu output kubernetes_version` in `deploy/opentofu/ovhcloud` shows the Kubernetes version.

## 5) Create the DuckLake S3 Secrets

The DuckLake keys come from the outputs of the main stack.
Process substitution keeps the keys out of the process list.
You can run the commands again, because `kubectl apply` replaces a Secret that exists.

```bash
cd deploy/opentofu/ovhcloud
source ./secrets.sh
export KUBECONFIG="$PWD/kubeconfig.yaml"
kubectl create namespace srdp --dry-run=client -o yaml | kubectl apply -f -
kubectl -n srdp create secret generic srdp-ducklake-s3-writer --dry-run=client -o yaml \
  --from-file=key-id=<(tofu output -raw ducklake_writer_access_key_id) \
  --from-file=secret=<(tofu output -raw ducklake_writer_secret_access_key) | kubectl apply -f -
kubectl -n srdp create secret generic srdp-ducklake-s3-reader --dry-run=client -o yaml \
  --from-file=key-id=<(tofu output -raw ducklake_reader_access_key_id) \
  --from-file=secret=<(tofu output -raw ducklake_reader_secret_access_key) | kubectl apply -f -
cd -
```

Set `ducklakeStorage.s3.bucket`, `endpoint` and `region` in `values-prod.yaml` to the outputs `ducklake_bucket`, `s3_host` and `s3_region`.

For a demo cluster, generate the other Secrets after the S3 Secrets exist.
The script keeps every value that exists, so the OVHcloud keys stay.

```bash
KUBECONFIG=deploy/opentofu/ovhcloud/kubeconfig.yaml uv run --no-project python src/srdp/setup/local_secrets.py kind srdp
```

`srdp-postgres` also needs the key `replication-password`, which the script does not create.
Add it with a generated value.
The command only adds the key when it is missing, and the value stays out of the process list.

```bash
export KUBECONFIG=deploy/opentofu/ovhcloud/kubeconfig.yaml
if [ -z "$(kubectl -n srdp get secret srdp-postgres -o jsonpath='{.data.replication-password}')" ]; then
  kubectl -n srdp patch secret srdp-postgres --type merge --patch-file <(
    printf '{"data":{"replication-password":"%s"}}' \
      "$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24 | base64)")
fi
```

## 6) Prepare production Helm values

- Copy `deploy/kubernetes/srdp-chart/values-prod.example.yaml` to `deploy/kubernetes/srdp-chart/values-prod.yaml` if you are starting fresh.
- Fill in `global.domain`, the `oauth2-proxy` cookie and whitelist domains, and the ACME email for Traefik.
  Use a real domain or `<lb-ip>.nip.io` once you know the load balancer IP.
  Let's Encrypt's HTTP and TLS challenges need the machine to be publicly reachable on that domain.
  A machine that isn't reachable can still use Let's Encrypt through a DNS challenge, if the organisation controls the public DNS of a real domain.
  A machine with only an internal name needs the organisation's own certificate.
- Set the registry in `srdp.toml` under `[deploy] registry`.
  The `prod-*` recipes pass it to the chart as `global.srdpRegistry` and as the `cbs-example` repository.
- The values files hold no passwords or keys.
  Before you install, create these Secrets in the `srdp` namespace, for example with External Secrets.
  Every consumer reads them by these fixed names.
  `deploy/secrets.toml` lists the same Secrets and keys, with the format of each value.

  | Secret | Keys |
  |:---|:---|
  | `srdp-postgres` | `password` (superuser), `replication-password` (replication only) |
  | `srdp-zitadel` | `masterkey`, `db-password` (the `zitadel` database role), `admin-password` (first admin) |
  | `srdp-oauth2-proxy` | `client-id`, `client-secret`, `cookie-secret` |
  | `srdp-dagster` | `postgresql-password` |
  | `srdp-marquez` | `db-password` |
  | `srdp-ducklake-pg-writer` | `password` (the `ducklake_writer` role that Dagster uses) |
  | `srdp-ducklake-pg-reader` | `password` (the read-only `ducklake_reader` role of the four apps) |
  | `srdp-ods-pg-writer` | `password` (the `ods_writer` role that Dagster uses, required by the `srdp-setup` Job) |
  | `srdp-ods-pg-reader` | `password` (the read-only `ods_reader` role of the OEAPI router, required by the `srdp-setup` Job) |
  | `srdp-ducklake-s3-writer` | `key-id`, `secret` (only with `ducklakeStorage.backend: s3`) |
  | `srdp-ducklake-s3-reader` | `key-id`, `secret` (only with `ducklakeStorage.backend: s3`) |
  | `srdp-backup-s3-writer` | `key-id`, `secret` (only with `offsiteBackup.enabled`, the key that writes to the backup bucket) |
  | `srdp-grafana` | `admin-password` (only with `monitoring.enabled`, the admin user of a new Grafana volume) |
  | `srdp-postgres-monitoring` | `password` (only with `monitoring.postgresExporter.enabled`, the `monitoring` role of postgres-exporter) |
  | `srdp-monitoring-write` | `username` (`integration`), `password` (only on dev of pad C, type `kubernetes.io/basic-auth`, the login for the metrics from the integration cluster) |
  | `dhi-pull` | `.dockerconfigjson` (only with `monitoring.enabled`, the login for `dhi.io`) |

- `dhi-pull` is not in `deploy/secrets.toml`, because Docker issues its token.
  You can choose another name for this Secret.
  Set the name in `global.imagePullSecrets`.

- The DuckLake catalog has two Postgres roles.
  Dagster writes the catalog as `ducklake_writer`, which owns the `ducklake` database.
  The four apps connect as `ducklake_reader`, which can only read the catalog tables.
  No app gets the writer Secret or the Postgres superuser Secret.
- `values-prod.example.yaml` keeps DuckLake on S3 with no `ducklake-data` volume, so a deploy from it needs both S3 Secrets.
- With `ducklakeStorage.backend: s3`, Dagster and its run pods get the writer key and the four apps get the read-only key.
  The value `ducklakeStorage.s3.keySecrets` names the Secret of each app, and its default is the reader Secret.
  Path C gives each service its own key instead, as [Pad C: one S3 key per service](#pad-c-one-s3-key-per-service) describes.
  Give the reader key read access to the DuckLake bucket only, because a SQL console like duckdb-ui runs with the full authority of its key.

- Zitadel never gets the Postgres superuser password.
  The `srdp-setup` Job creates the `zitadel` role from `db-password` in `srdp-zitadel`, and Zitadel logs in with that same value.
- The `srdp-setup` Job reads `srdp-zitadel`, `srdp-dagster`, `srdp-marquez`, the two `srdp-ducklake-pg-*` Secrets and the two `srdp-ods-pg-*` Secrets, and applies them to their roles on every install and upgrade.
  The Job also gives `ducklake_reader` its read rights, makes `ducklake_writer` the owner of an older catalog, and creates the catalog tables once.
  Set `setup.manageDatabases: false` when someone else creates the databases and roles.
  The Job then only checks that it can connect and that the databases exist, and it creates the catalog tables as `ducklake_writer`.
  In that case create the roles yourself.
  Make `ducklake_writer` the owner of the `ducklake` database, and grant `ducklake_reader` `USAGE` on the `public` schema and `SELECT` on its tables.
  Run `REVOKE CREATE ON SCHEMA public FROM PUBLIC`, because before Postgres 15 every role can create tables there.
  Add `ALTER DEFAULT PRIVILEGES FOR ROLE ducklake_writer IN SCHEMA public GRANT SELECT ON TABLES TO ducklake_reader`, because DuckLake creates tables at run time.
- **Changing an internal password**: these are service-to-service credentials, so change one only as a deliberate rotation.
  Change the value in its Secret, run `helm upgrade`, then restart the services that use it.
  Marquez restarts by itself. For Dagster, run `kubectl -n srdp rollout restart deploy/srdp-dagster-webserver deploy/srdp-dagster-webserver-read-only deploy/srdp-dagster-daemon deploy/srdp-dagster-user-deployments-cbs-example`.
  For Zitadel, run `kubectl -n srdp rollout restart deploy/srdp-zitadel`, because a running pod keeps the old password.
  The new pod waits in an init container until its new password works.
- **Master key format**: ZITADEL expects a 32-character master key string. Generate one, for example, with `tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32`.
- **Password complexity**: Zitadel's first human/admin password must include uppercase, lowercase, digits, and at least one symbol. For example, use `SrdpTest123!` rather than `srdpTest123`.

The production values template enables PostgreSQL replication (`architecture: replication`) with a read replica.
The base `values.yaml` turns on a nightly dump of PostgreSQL to a volume in the cluster.
A nightly backup outside the cluster is off by default.
[Backup and recovery](#backup-and-recovery) describes both.

### Resource requests and limits

Every container and init container of the chart has requests and limits for CPU and memory.
The defaults are in `deploy/kubernetes/srdp-chart/values.yaml`, under keys such as `api.resources`, `zitadel-db.primary.resources` and `waitContainers.resources`.

- Change one value in your values file, for example `api.resources.limits.memory`.
- `waitContainers.resources` does not reach the wait containers of the subcharts, or those in lists in the values files.
  Change those in their own keys, such as `zitadel.tools.wait4x.resources` and `dagster.dagsterWebserver.extraPrependedInitContainers`.
- Repeat the resources when your values file repeats a list, such as `dagster.dagster-user-deployments.deployments`.
  Helm replaces the whole list.
- Keep the limits of a code location equal to those of `BASE_RUN_K8S_CONFIG` in `src/srdp/resources/k8s.py`.
  A run without a `dagster-k8s/config` tag takes the resources of its code location.
- Change `marquez.javaOpts` together with `marquez.resources.limits.memory`.
  Keep the Java heap (`-Xmx`) at half of the limit or less.

A namespace with a `ResourceQuota` on CPU and memory needs no `LimitRange` for the pods of the chart.
The local platform and HR layers with S3 ran on kind under this quota:

```yaml
apiVersion: v1
kind: ResourceQuota
metadata:
  name: srdp
  namespace: srdp
spec:
  hard:
    requests.cpu: "4"
    requests.memory: 12Gi
    limits.cpu: "40"
    limits.memory: 32Gi
```

This quota leaves room for a rollout and three Dagster runs with a memory limit of 1536Mi each.

## 7) Deploy with Helm (staged rollout)

The `prod-*` recipes that upgrade the release `srdp` first apply the CRDs of the subcharts.
Helm never updates a CRD that exists, and the middleware `no-encoded-slash` needs a field of the new Traefik CRD.

Name the Let's Encrypt resolver in `global.certResolver`.
If your `values-prod.yaml` has older Traefik keys, rename them before you deploy:

| Old key | New key |
|:---|:---|
| `traefik.certResolver` | `global.certResolver` |
| `traefik.service.type` | `traefik.service.spec.type` |
| `traefik.service.loadBalancerSourceRanges` | `traefik.service.spec.loadBalancerSourceRanges` |
| `traefik.ports.web.redirections` | `traefik.ports.web.http.redirections` |

A release from before this change ignores `global.certResolver`.
Deploy such an older release with the old values file, or it loses its Let's Encrypt certificates.

### A. Bring up Traefik only (to get the LB IP)

```bash
just prod-traefik-only
```

### B. Update domains once the LB IP exists

```bash
just prod-get-values      # prints LOAD_BALANCER_IP
```
Replace every occurrence of the old LB IP in `values-prod.yaml` with `<LB_IP>.nip.io`. The fields that contain it are:

- `global.domain`
- `zitadel.zitadel.configmapConfig.ExternalDomain`
- `zitadel.zitadel.configmapConfig.FirstInstance.Org.Human.Email.Address` (the `zitadel-admin@auth.…` address)
- `zitadel.login.customConfigmapConfig`: the `CUSTOM_REQUEST_HEADERS` value (`Host:auth.…` and `X-Zitadel-Public-Host:auth.…`)
- `oauth2-proxy.extraArgs`: `cookie-domain`, `whitelist-domain`, `oidc-issuer-url`, `extra-jwt-issuers`, and the `Host:auth.…` header

### C. Enable Zitadel + OAuth2-Proxy

The apps stay off until the final deploy.
The `srdp-setup` Job runs from this step on, because it creates Zitadel's database, so every Secret from sections 5 and 6 must exist before you run it.

```bash
just prod-auth-only
```

### D. Configure the Zitadel app

Production has no recipe for this step yet.
#60 moves it into `srdp-setup`.

This command does the whole step with the admin token that Zitadel stores in the cluster:

```bash
KUBECONFIG=deploy/opentofu/ovhcloud/kubeconfig.yaml \
  uv run --no-project python src/srdp/setup/local_secrets.py oidc-kind srdp <LB_IP>.nip.io
```

Run it again after step E, because it adds a redirect URI only for the hosts that are on.
You can also do the step by hand in the console:

1. In the Zitadel console (`https://auth.<LB_IP>.nip.io/`), create a project and an application of type **Web** with the **Code** flow.
2. In the token settings of the application, set the auth token type to **JWT**.
   OAuth2-Proxy accepts a user's token as a `Bearer` token only when it is a JWT.
3. Add a redirect URI `https://<host>/oauth2/callback` for each app host that `values-prod.yaml` enables.
   The hosts are `<domain>` for the hub, and `api`, `dagster`, `duckdb`, `marimo`, `marquez`, `streamlit` and `quarto` in front of `<domain>`.
   In this step the apps are still off, so `kubectl get ingress auth-routes-ingress -n srdp` lists the hub only.
   After step E, it lists every host, so compare it with the redirect URIs.
4. Put the client ID and the secret in the `srdp-oauth2-proxy` Secret, as the keys `client-id` and `client-secret`.
5. Restart OAuth2-Proxy with `kubectl rollout restart deployment/srdp-oauth2-proxy -n srdp`.

### E. Final deploy with all apps enabled

```bash
just prod-full
```

## Pad C: accounts per environment

Pad C uses one Public Cloud project per environment, in region `RBX-A`.
The state bucket of the bootstrap is in region `GRA`, which is the default of the bootstrap.
The DuckLake bucket is in region `RBX`.
Every environment needs an existing vRack.
The access stack orders no vRack.
The first apply of dev imported the existing attachment of the project once (#124), with a temporary import block.
After a destroy, a new apply of dev attaches the project again.
Stage and prod attach the project on the first apply.

Before the first apply of a project, check if it already has a vRack.
Send `GET /cloud/project/{id}/vrack` to the OVHcloud API.
If the project has a vRack, import the attachment with `tofu import module.network.ovh_vrack_cloudproject.this '<vrack>/<project>'`.

Write these keys in `~/.config/platform/ovhcloud-<env>.secrets` before the first recipe, one line each.

- `TF_VAR_service_name=<project>` is the service name of the Public Cloud project.
- `TF_VAR_vrack_id=pn-<number>` is the service name of the vRack of the project.
- `TF_VAR_break_glass_cidr=<cidr>` is the address that may reach the Kubernetes API.
  An empty value adds no address.
  Keep the key in the file, also with an empty value.
  See [Break-glass](11-operator-mesh.md#break-glass).
- `TF_VAR_atlantis_cidr=<cidr>` is optional.
  It comes from the output `atlantis_public_ips` (`tofu output -json atlantis_public_ips` in `hub/`).
  Set it again after each replacement of the Atlantis VM.
- `TF_VAR_okms_id=<okms>` is the ID of the OKMS of the environment. `just padc-access <env>` writes it.
- `TF_VAR_mesh_router=true` adds the mesh router to the environment.
  Leave it off until `just padc-mesh-key <env>` made the router key.
- `TF_VAR_mesh_login_server=https://mesh.<zone>` is the address of the Headscale hub.
- `TF_VAR_integration_api=true` is optional. Set it after path D wrote the address of the integration API.

The mesh and its operator steps are in the [operator mesh runbook](11-operator-mesh.md).
The runbook also gives the order for a new environment.

Run the recipes in this order.

1. Run `just padc-access <env>`.
2. Run `just padc-bootstrap <env>`.
3. Run `just padc-access <env>` again.
4. Run `just padc-plan <env>`.
5. Run `just padc-apply <env>`.
6. Run `just padc-secrets <env>`.
   Before it, create `~/.config/platform/entra.secrets` and `~/.config/platform/entra-user.secrets`, as [the Entra reference](reference/zitadel-entra.md) describes.
   Create also `~/.config/platform/dhi.secrets` with mode 600 and the keys `DHI_USERNAME` and `DHI_TOKEN`.
   They are the login for the images on `dhi.io`, and every environment needs them.
   The recipe stops when a file or a key is missing.
   Run it again after every apply that changes a value of the outputs `okms_secrets` or `lake_service_secrets`.
   After the merge of the keys per service, dev first needs one `just padc-apply dev`, which creates the output `lake_service_secrets`.
7. Run `just padc-use-kubeconfig <env>`.

The `padc-access` recipe stops with a clear message when `TF_VAR_vrack_id` is missing.
The recipe writes the plan and apply keys to the same secrets file.
The `padc-bootstrap` recipe stops when only the old state file `ovhcloud-bootstrap-srdp-hhs-<env>.tfstate` exists, because an empty state gives a second state bucket.
Rename that file to `ovhcloud-bootstrap-platform-<env>.tfstate`.
A bucket with the old name stays in that state, so [section 2](#2-create-the-state-bucket) also applies to it.

Pad C installs Flux and External Secrets on each cluster.
Flux syncs the leaf `deploy/gitops/clusters/ovhcloud/<env>` with the Kustomizations `infra` and `apps`.
The leaf holds a ClusterSecretStore that reads OVHcloud Secret Manager.
The recipe `just padc-access <env>` creates the Secret Manager domain and the token for External Secrets.
The recipe `just padc-secrets <env>` puts these values in Secret Manager.

- The generated platform secrets.
- The outputs `okms_secrets` and `lake_service_secrets` of OpenTofu.
- The DNS key.
- The Entra values of `srdp-entra`.
- The `dhi.io` login of `srdp-dhi-pull`.

It keeps a generated value that already exists.
It replaces the DNS key, the Entra values and the `dhi.io` login when the local files hold other data.
The recipe `just padc-apply <env>` installs Flux and puts the token in the cluster.
The section [Build and remove an environment](#pad-c-build-and-remove-an-environment) gives the recipes that run these steps in order.

The first `just padc-bootstrap <env>` can fail with "Error waiting for bucket to be ready" (404) while a new S3 user propagates.
The failed apply leaves the bucket in state as tainted.
A new run then plans a replacement, and the recipe stops, because it never deletes the state bucket.
Recover with these steps.

1. Go to `deploy/opentofu/ovhcloud/bootstrap`.
2. Load `OVH_APPLY_CLIENT_ID` and `OVH_APPLY_CLIENT_SECRET` from `~/.config/platform/ovhcloud-<env>.secrets` as `OVH_CLIENT_ID` and `OVH_CLIENT_SECRET`.
3. Set `OVH_ENDPOINT=ovh-eu`.
4. Run `tofu init -reconfigure -backend-config="path=$HOME/.config/platform/ovhcloud-bootstrap-platform-<env>.tfstate"`.
5. Run `tofu state rm ovh_cloud_storage_object_bucket.state`.
6. Run `tofu import ovh_cloud_storage_object_bucket.state '<project>/<REGION>_<bucket>'`.
7. Use the full id, for example `<project>/GRA_platform-tfstate-<suffix>`.
8. Run `just padc-bootstrap <env>` again.

A bucket name without `<project>/<REGION>_` gives the error "expected REGION_NAME".
The command `tofu state rm` writes a `terraform.tfstate.<timestamp>.backup` file with secrets in the current directory.
Delete that file after the import.
Git ignores it.

For path B, these steps differ.

- Replace steps 2 and 3 with `source ../secrets.sh`.
- In step 4, use the state file `ovhcloud-bootstrap.tfstate`.
- In step 8, run `just prod-bootstrap`.

## Pad C: build and remove an environment

The recipes `just padc-up <env>` and `just padc-down <env>` build and remove one environment.
Offline tests cover both recipes.
A live run comes with #134.

First run steps 1 to 4 of [the account section](#pad-c-accounts-per-environment).
Then run `just padc-up <env>`.
The recipe does these steps.

1. It applies `lakehouse/envs/<env>` in two passes and writes the kubeconfig.
2. It runs `just padc-secrets <env>`.
3. With `TF_VAR_mesh_router=true`, it runs `just padc-hub-plan`.
4. It waits until Flux, the secrets and each HelmRelease are ready.
   It does not wait for the secrets in [Secrets that come later](#secrets-that-come-later).
5. It runs `just padc-oidc <env>`, which creates the OIDC client of oauth2-proxy in Zitadel.
   It also sets the identity provider Microsoft and gives the Entra user `hr-demo` the role `hr-reader`.
6. It runs `just padc-openmetadata-setup <env>` if the environment has OpenMetadata, as [Pad C: OpenMetadata](#pad-c-openmetadata) describes.

The recipe stops when the hub plan has changes.
Check the plan, run `just padc-hub-apply`, and run `just padc-up <env>` again.
With a mesh router, `padc-up` stops at the hub plan.
To leave out the DNS policy, run `just padc-hub-plan -exclude=ovh_iam_policy.dns`, and then `just padc-hub-apply`.
Do not leave it out when a change renames the DNS policy, such as the change to `platform-dns-<env>` (#356).
Then run `just padc-hub-plan` without `-exclude`, with a hub account that has `iam/policy/edit`.
You can run the recipe again after each failure.

Do not run `just padc-up <env>` or `just padc-apply <env>` after a change of a resource name.
The plan guard stops a plan that replaces a protected object, but these recipes can still apply false replacements of other types.
Follow [Rename a cloud resource](#pad-c-rename-a-cloud-resource) instead.

The root `hub/` has the switch `TF_VAR_atlantis_enabled`, which is off by default.
Turning it on needs `TF_VAR_github_hook_cidrs`, `TF_VAR_github_apps` and the files `github-app-platform-atlantis-<server>.pem` and `atlantis-<server>.secrets` in `~/.config/platform/`, for each server in `TF_VAR_atlantis_servers`.
Each file `atlantis-<server>.secrets` holds the key `ATLANTIS_GH_WEBHOOK_SECRET`.
`TF_VAR_github_apps` is a map with the keys `nonprod` and `prod`, and each key holds `app_id` and `installation_id`.
`TF_VAR_atlantis_servers` lists the servers to build, for example `["nonprod"]` on dev.
Each entry of `TF_VAR_github_hook_cidrs` must be a prefix of `/20` or longer.
Get the ranges with `gh api meta --jq '[.hooks[] | select(contains("."))]'`.
A new Atlantis pin, a new tailscale pin, a new hook range or a new `operator_ssh_cidr` replaces the VM, and the hub plan shows this.
For a new operator IP or hook range, follow the steps in `docs/11-operator-mesh.md`.
Each hub plan with Atlantis on needs `-exclude=ovh_iam_policy.dns`, except when a change renames the DNS policy, as described above.
After a change of `ovhcloud-dev.secrets`, a hub run copies the new file to the VM (replace of `terraform_data.atlantis_env["nonprod/dev"]`).

The Atlantis UI on port 4141 is reachable only over the mesh.
The VM joins the mesh as `atlantis-<server>`, and the firewall opens port 4141 on `tailscale0` only.
Users in `TF_VAR_operators` open `http://atlantis-<server>.nodes.mesh.internal:4141`.
See [Reach the Atlantis UI](11-operator-mesh.md#reach-the-atlantis-ui).
The public name `atlantis.<zone>` still passes only `POST /events`, and every other path answers 404.
The links to the UI in the comments of Atlantis on a pull request point to the public name, so they give 404.
Open the UI through the mesh name instead.

A plan with Atlantis on needs the file `~/.config/platform/ovhcloud-padc-atlantis-<server>.key` for each server in `TF_VAR_atlantis_servers`.
Run `just padc-atlantis-mesh-key <server>` to make it.
The recipe needs a running Headscale VM, because it reads `mesh_public_ip` and connects over SSH.
On a running hub, make the key before the hub apply that turns the mesh join on.
On a fresh hub, apply with `TF_VAR_atlantis_enabled=false`, make the key, and then turn Atlantis on.
This order for a fresh hub was not tested live.
The key is reusable and valid for 2160 hours.
A new VM logs in again with the same key while the key is valid.

After a replace of the Atlantis VM, remove the old node from Headscale.

1. Run `headscale nodes list` on the Headscale VM.
2. Find the old node `atlantis-<server>`, which is offline.
3. Run `headscale nodes delete --identifier <node-id>`.
4. Run `headscale nodes list` again.
5. Find the new, online node and read its name.
6. If the name is not `atlantis-<server>`, run `headscale nodes rename --identifier <node-id> atlantis-<server>`.

The new VM logs in while the old node still exists, so Headscale can give the new node another name.
Only after step 6 does `atlantis-<server>.nodes.mesh.internal` point to the new node.

A create of the new VM can fail with `No valid host was found`.
The old VM is already gone then, so Atlantis is down.
Run `just padc-hub-plan` and `just padc-hub-apply` again some minutes later.
After the replace, put the new public address in `TF_VAR_atlantis_cidr` and apply the API allow-list, as described in [Operator mesh](11-operator-mesh.md).

On 2026-12-24 Atlantis `nonprod` ran live for `envs/dev` only, as a fresh install.
The run of #338 was an upgrade of the running hub, with a replace of the Atlantis VM.
It used OpenTofu 1.13.13, Headscale 0.29.9 and tailscale 1.106.6, and the probe passed all six checks.
The UI was reached through the mesh IP of the node.
The name `atlantis-<server>.nodes.mesh.internal` was not tested live.
The versions were Atlantis 0.50.0, OpenTofu 1.13.13 and Traefik 3.8.3 on Debian 12, with a Let's Encrypt certificate through DNS-01.
On dev, the plan also held the replace of the mesh router (#326) and drift of the load balancer (#246).
Only the API allow-list was applied there, with `-target=module.cluster.ovh_cloud_project_kube_iprestrictions.this`.

Give the Apps `platform-atlantis-nonprod` and `platform-atlantis-prod` the same repository permissions.

| Permission | Level | Manifest of Atlantis v0.50.0 |
|---|---|---|
| Contents | Read-only | Read and write |
| Pull requests | Read and write | Read and write |
| Issues | Read and write | Read and write |
| Commit statuses | Read and write | Read and write |
| Metadata | Read-only | Read-only |
| Checks | No access | Read and write |
| Administration | No access | Read-only |
| Actions | No access | Read-only |
| Webhooks | No access | Read and write |
| Members (organization) | Read-only | Read-only |
| Workflows | No access | No access |

The manifest is in `server/controllers/github_app_controller.go` of Atlantis v0.50.0.
This demo lowers Contents, Checks, Administration, Actions and Webhooks.
With read-only Contents, the App cannot push a branch or merge a pull request.
Atlantis v0.50.0 writes commit statuses only, and it creates no check runs.
The `mergeable` requirement reads the mergeable state of the pull request through the Pull requests permission.
Only the server flag `gh-allow-mergeable-bypass-apply` reads branch protection, rulesets and workflow runs, and this demo does not set it.
Atlantis reads the teams of the commenting user for `team_authz` on every command, so the App needs Members (organization).
Each App sends its own webhook, so it does not manage repository webhooks.

Subscribe each App to these webhook events.

- Issue comment
- Pull request

The manifest also asks for Check run, Create, Delete, Issues, Pull request review, Pull request review comment and Push.
The events handler of Atlantis v0.50.0 ignores these events, so this demo does not subscribe to them.
Set the webhook URL of each App to `https://atlantis.<zone>/events` of its own server.

### Secrets that come later

Some ExternalSecrets read a path in Secret Manager that another recipe makes or completes after step 4.
Each of them has the label `srdp-made-by`, with the name of that recipe as its value.
`padc-up` asks External Secrets to read these paths, but it does not wait for them.
It prints the name and the recipe of each one that is not ready, and then it continues.
It still stops when an ExternalSecret without the label does not become ready, and the error names that ExternalSecret.

| ExternalSecret | Namespace | Complete after |
|:---|:---|:---|
| `srdp-oauth2-proxy` | `srdp` | `just padc-oidc <env>`, which is step 5 of `padc-up` |
| `integration-gateway-entry`, `integration-gateway-client` | `srdp` | `just padd-apply dev` |
| `kafka-cdc-reader`, `kafka-publisher`, `kafka-lineage`, `kafka-subscriber` | `srdp` | `just padd-kafka-up dev --yes`, and only while Kafka is on |

Stage and prod have no Kafka, so there the `kafka-` ExternalSecrets are never ready.
External Secrets reads each path again every hour.
To read a path immediately, run this command.

```bash
kubectl -n srdp annotate externalsecret <name> force-sync="$(date +%s)" --overwrite
```

Set the label on each new ExternalSecret whose path a later recipe makes.

Before you rebuild an environment without pad D, set `TF_VAR_integration_api=false` in the secrets file, or remove the line.
With `true`, step 1 reads `integration/api-address`, which exists only after `just padd-apply <env>`, and the apply fails.

### When the plan runs

- Autoplan is off in `atlantis-nonprod.yaml` and `atlantis-prod.yaml`, because the `mergeable` requirement fails while `CI` is still running.
- `when_modified` and `plan_requirements: [mergeable]` stay in both files.
- After a green `CI` run on a pull request from this repository, the workflow `Atlantis plan` waits until the pull request is mergeable.
- It waits at most 15 minutes.
- It stops without a comment when a newer push arrives.
- It gives a warning and posts no comment when the pull request is still not mergeable after 15 minutes.
- It then posts `atlantis plan` for dev and stage, `atlantis-prod plan` for prod, or both, as `github-actions[bot]`.
- A change under `lakehouse/modules/` plans both servers.
- Atlantis plans only the environments that `atlantis-nonprod.yaml` and `atlantis-prod.yaml` list.
- `atlantis-nonprod.yaml` lists only dev, because stage does not exist yet (#134).
- A change of `envs/<env>/DESTROY` plans the server of that environment.
- A change in the hub or in the docs posts no comment.
- The authz script on the hub lets `github-actions[bot]` run only `plan`.
- The variable `atlantis_plan_users` lists the users that may run only `plan`.
- Its default is `["github-actions[bot]"]`.
- A manual `atlantis plan` comment still works.
- The workaround with a comment of `platform-deploy-agent` after a green `CI` run is no longer needed.
- The workflow skips a draft pull request without a wait.

Every push to a pull request of an environment shows `atlantis/plan`, `atlantis/policy_check` and `atlantis/apply` as success with "0/0 projects".
This green status is false, because `silence-vcs-status-no-projects` is not set and autoplan is off.
A real plan shows the status `atlantis/plan: deploy/opentofu/ovhcloud/lakehouse/envs/<env>/default` and the plan comment.
Check the per-project status or the plan comment, and ignore the "0/0 projects" status.

The workflow does not check the author of the pull request.
`github-actions[bot]` may run `plan`, so anyone who can run a workflow with `pull-requests: write` in this repository can start a plan of a pull request.
A plan runs the code of the pull request with the plan key.
Today only the maintainer and the Apps have write access.

The workflow is live only after its merge to `main`, because `workflow_run` uses the workflow file of the default branch.
The authz change is live after a hub apply.

### Add an environment to Atlantis

Stage is not in `atlantis-nonprod.yaml`, so a change of a module gives a plan for dev only (#544).
Do these steps after `just padc-access stage` and `just padc-bootstrap stage`.
They were not tested live, because stage does not exist yet.

1. Make sure that `~/.config/platform/` holds `ovhcloud-stage.secrets` and `ovhcloud-stage-backend.hcl`.
2. Add the key `stage` with `service_name` and `okms_id` to `TF_VAR_environments` in `~/.config/platform/ovhcloud-hub.secrets`.
3. Make sure that no open pull request changes a `.tf` file, because the hub apply restarts Atlantis.
4. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns`, and check that the plan creates `terraform_data.atlantis_env["nonprod/stage"]`.
5. Run `just padc-hub-apply`.
6. Add this project to `deploy/opentofu/ovhcloud/lakehouse/atlantis-nonprod.yaml` in a pull request.

   ```yaml
   - dir: deploy/opentofu/ovhcloud/lakehouse/envs/stage
     workflow: stage
     autoplan:
       enabled: false
       when_modified: ["*.tf", "../../modules/**/*.tf", "DESTROY"]
   ```

7. Add stage to `test_nonprod_projects_dev_only` in `tests/deploy/test_atlantis_repo_config.py`, and give the test a new name.
8. Merge the pull request.

The server already knows the workflow `stage`, so the hub code needs no change.
Atlantis reads `atlantis-nonprod.yaml` from the branch of the pull request.
Merge `main` into a branch that is older than a change of this file.

Do not do step 6 before step 5.
A listed environment without files on the VM gives a red check with this message:

```text
padc-run: environment stage is not set up on this Atlantis server. See "Add an environment to Atlantis" in docs/06-deployment.md.
```

The pull request shows only the fixed messages of `padc-run`.
The output of `padc-tofu` and OpenTofu stays hidden, because it can hold output of the code of the pull request.
A change of `padc-run` or `padc-tofu` is live on the VM only after `just padc-hub-apply`.

### Remove an environment

**Caution:** `just padc-down <env>` deletes all data in the volumes of the environment.
The recipe does these steps.

1. It reads the state of `integration/envs/<env>` and stops while that state has resources.
2. It checks the DNS key of the environment.
3. It suspends the Flux Kustomizations `infra` and `apps`.
4. It deletes the HelmReleases of OpenMetadata, SRDP and the private Traefik.
5. It waits until the load balancers and the DNS records are gone.
6. It deletes the HelmReleases of external-dns.
7. It deletes the volumes.
   The drain also stops each remaining HelmRelease and deletes the `HelmChart` and `HelmRepository` objects of Flux.
8. It checks that `origin/main` and origin hold no open destroy of the environment.
   It copies the lake bucket to `~/.local/share/platform/lake-<env>-<UTC>/<bucket>/`, with the key of the bucket owner.
   It empties the bucket.
   It opens a pull request from `platform-deploy-agent` that adds `envs/<env>/DESTROY`.

Each run of `just padc-down <env>` makes a new copy folder.
Keep the folders of earlier runs, because an earlier run can already have emptied the bucket.

Both `padc-down` and `padc-up` stop with a clear message when `git fetch origin main` fails.
After step 8, the cluster, the gateway, the public load balancer with its Floating IP and Postgres still run and cost money.
They stay until Atlantis applies the destroy, as [Destroy through Atlantis](#destroy-through-atlantis) describes.
To keep the environment and install SRDP again, first stop the destroy.
Close the destroy pull request and delete the branch `padc-destroy-<env>` on origin.
An apply on that pull request would destroy the rebuilt environment, and the next `just padc-down <env>` stops at its check while the branch exists.
The bucket is empty, but the Postgres that still runs holds a DuckLake catalog that points to the deleted files.
Restore the lake objects from the copy, or accept that Dagster builds the synthetic lake again.
Then run `just padc-up <env>` to install SRDP again.
The recipe keeps each value in Secret Manager.

Run `just padc-up <env>` to rebuild the environment.
The recipe runs `just padc-secrets <env>` after the apply, so each OpenTofu path whose data changed gets a new version.

If path D runs in the environment, step 1 stops the recipe before any change.
Run `just padd-down <env>` first, as [the pad D section](#pad-d-integration-cluster-per-environment) describes.
The recipe also stops when it cannot read the state of path D.
Run `just padc-access <env>` first if the access state of the environment predates the pad D policy.
The PLAN account reads `integration/<env>.tfstate` only after that run.
A state that does not exist yet counts as empty.

### Destroy through Atlantis

The pull request of step 8 holds one new file, `deploy/opentofu/ovhcloud/lakehouse/envs/<env>/DESTROY`.
The file must be a regular file.
A symlink is refused.
Atlantis then runs `plan -destroy` and a destroy apply for this root.
The recipe prints the commands for the next steps.
Use `atlantis-prod` instead of `atlantis` for prod.

1. Wait until the checks of the pull request are green.
   The workflow `Atlantis plan` then posts the plan comment, as [When the plan runs](#when-the-plan-runs) describes.
2. If no plan appears, comment `atlantis plan -d deploy/opentofu/ovhcloud/lakehouse/envs/<env>`.
3. Read the plan in the pull request.
   The destroy guard accepts only delete, forget, no-op and read of a data source.
   It stops the plan on a delete of `ovh_okms_secret`.
   When the guard stops a destroy plan, the pull request shows only a generic message, because `padc-run` drops the error output of `padc-tofu`.
   To see the addresses, run `just _padc-tofu <env> PLAN plan -destroy -input=false` on your own machine.
4. Comment `atlantis apply -d deploy/opentofu/ovhcloud/lakehouse/envs/<env>`.
   For prod, only an approver from `atlantis_destroy_approvers` can apply.
   The hub variable defaults to `["CorneeldH"]`.
   Each name must match `^[A-Za-z0-9-]+$`, so a `[bot]` name or a glob is refused.
5. Merge the pull request after the apply.
   Delete the branch `padc-destroy-<env>`, because the repository does not delete a head branch at the merge.
   The next `just padc-down <env>` stops at its check while this branch exists on origin.
6. Open a second pull request that removes `DESTROY` and merge it without an apply.
7. Run `just padc-up <env>` to build the environment again.
   The recipe stops while `origin/main` holds `DESTROY`.

The copy of the bucket holds the objects but no DuckLake catalog.
A destroy that stops after the recipe empties the bucket and before the apply finishes leaves a catalog that points to objects that are gone.
Copy the objects back into the bucket, as step 5 of [Restore in an empty environment](#restore-in-an-empty-environment) does.
That step was tested on the cluster of the recovery test.
Nobody has tested it for path C.

If the guard stops the plan on a delete of `ovh_okms_secret`, run `tofu state rm <address>` for each secret on your own machine.
Then comment `atlantis plan -d deploy/opentofu/ovhcloud/lakehouse/envs/<env>` on the pull request again.
Use `atlantis-prod` for prod.

The hub change for `atlantis_destroy_approvers` is live on the VM only after `just padc-hub-apply`.

If `just padc-down <env>` stops after the drain, run `just padc-down <env>` again.
`just padc-up <env>` resumes each suspended HelmRelease.

If the destroy stops halfway, the cluster can be gone while the state still lists it.
Then every plan fails on `data.kubernetes_nodes.all`.
Finish the destroy with `-target=module.network`.

The apply account of stage and prod has no delete action on Secret Manager.
The apply account of dev has that action, because `padd-kafka-down` deletes the Kafka paths.
The guard stops a destroy plan of this root that deletes `ovh_okms_secret`, also on dev.
For that reason each path stays in place after the destroy, and the destroy does not remove any value.
Run `just padc-secret-paths <env>` to list each known path with its current version, without data.
Run it before and after the destroy and compare the versions.

## Pad D: integration cluster per environment

Pad D gives each environment a second Kubernetes cluster for the integration layer.
The cluster runs in the Public Cloud project of the environment, next to the data cluster of pad C.
[ADR 0022](adr/0022-integratiecluster-per-omgeving.md) explains the design.
For dev, the cluster goes into the project `platform-demo`, as [ADR 0023](adr/0023-dev-integration-cluster-in-demo-project.md) describes.
The root `integration/envs/dev` builds the network, the subnet, the gateway and the cluster in `platform-demo`.
Its state stays in the bucket of dev.
The key `TF_VAR_integration_service_name` in `ovhcloud-dev.secrets` holds the project ID of demo.
Set this key before you run `just padc-access dev`.
`padc-access` creates the demo policies only when the key is set, and it gives no error without the key.
`_padd-tofu dev` stops when that key is missing.
`just padc-access dev` gives the PLAN and APPLY accounts of dev only the cluster actions in demo.
The APPLY key of dev also runs on the Atlantis server of nonprod, so that server now has rights in demo.
The smaller pool of dev must be live before the cluster uses an address.
Run `just padc-apply dev` before `just padd-apply dev`.
A smaller pool does not move a dev port that already has an address in the top quarter.
Issue #246 checks that no port of dev has an address in `10.10.12.0/22` before `just padd-apply dev`.
Issue #246 ran these steps live on 2026-12-24.
The target was the dev integration cluster in the project `platform-demo`.
The run was a fresh install on Kubernetes 1.35.11 (MKS 1.35.11-1) in region RBX-A, with one node of flavor b3-8.
The results of the Kustomizations, the NetworkPolicy and the netcheck below are measured results.

Pad D uses the secrets file of pad C, `~/.config/platform/ovhcloud-<env>.secrets`.
Run `just padc-access <env>` first.
It adds an own Secret Manager domain for the integration layer and these keys to the file.

- `INTEGRATION_OKMS_ID` is the ID of the integration domain.
- `INTEGRATION_OKMS_REST_ENDPOINT` is the REST endpoint of that domain.
- `TF_VAR_integration_eso_okms_token` is the token that External Secrets on the integration cluster uses.
  The token reads only the integration domain.

Pad C must be applied before pad D, because pad D reads its outputs.
Run the recipes in this order.

1. Run `just padc-access <env>`.
2. Run `just padc-apply <env>`.
3. Run `just padd-apply <env>`.
4. Set `okmsid` in `deploy/gitops/clusters/ovhcloud/integration-<env>/config/clustersecretstore.yaml` to `INTEGRATION_OKMS_ID`.
5. Merge that change to `main`, because Flux reads `main`.
6. Run `just padd-use-kubeconfig <env>`.
7. Run `just padc-secrets <env>`.
8. Wait until `srdp-setup` has created the roles.
9. Run `just padd-secrets <env>`.
10. Run `just padc-use-kubeconfig <env>`.
11. Run `just padd-netcheck <env>`.

Use `just padd-plan <env>` before step 3 to see the plan.

The order of the dev run puts `okmsid` on a branch.
Flux reads the branch until the merge.
In dev, Flux reconciled at the branch `issue-246-…@sha1:bf55af7`.
Steps 4 to 6 follow after the merge and have no result yet.

1. Run `just padc-access <env>` and `just padc-apply <env>`.
2. Commit `okmsid` on a branch and push it.
3. Run `TF_VAR_git_branch=<branch> just padd-plan <env>` and `TF_VAR_git_branch=<branch> just padd-apply <env>`.
4. Merge the branch to `main`.
5. Run `just padd-apply <env>` again without `TF_VAR_git_branch`.
   The default is `main`.
6. Delete the branch only after step 5, because Flux reads it until then.

In dev, the four Kustomizations `infra`, `config`, `network` and `apps` were Ready.
This shows that `postBuild.substituteFrom` reads the Secret that External Secrets made.

The recipes `padd-plan` and `padd-apply` use the same keys as the recipes of pad C.
Each stack sees only its own External Secrets token.

The recipe `padd-apply` makes the subnet, the gateway, the cluster and Flux.
For dev it also makes the network.
It writes the secrets `integration/network`, `integration/postgres` and `integration/api-address` in Secret Manager.
For dev, it also writes `integration/gateway-edge` and `integration/gateway-entry` for [the public entry of the gateway](#public-entry-of-the-gateway-on-dev).
For dev, `integration/network` also has the key `ops-lb-ip`, which [the monitoring of dev](#pad-c-monitoring-on-dev) needs.
The ExternalSecret `integration-network` reads that key as `OPS_LB_IP`.
The Flux Kustomization `monitoring` of `integration-dev` uses this variable.
The Postgres CA has the key `ca-crt`, because the OVHcloud provider of External Secrets reads a dot in a key name as a path.
Flux then syncs the leaf `deploy/gitops/clusters/ovhcloud/integration-<env>`.
The ClusterSecretStore in the leaves for stage and prod has the ID `CHANGE_ME_OKMS_ID` until you set the ID of the integration domain in it.
The leaf `integration-dev` has its ID already.
Set the `okmsid` field in `config/clustersecretstore.yaml` of the leaf for stage or prod before the Kustomization `config` can become ready.

The recipe `padd-secrets` fills the integration domain from the data domain.
It writes these paths outside OpenTofu.

| Path | Content |
|:---|:---|
| `integration/srdp-ods-pg-reader` | The password of the role `ods_reader` |
| `integration/srdp-uc3` | The password of the role `uc3` |
| `integration/srdp-hr-cdc` | The password of the replication role `hr_cdc`. The recipe skips it with a warning when `srdp/srdp-hr-cdc` does not exist. Only the pad C root of dev makes that path |
| `integration/srdp-gravitee` | The database password, the admin password, the JWT secret, the node password and the encryption secret for API properties of Gravitee |
| `integration/srdp-uc3-sftp` | The private SFTP keys of the client and the host |
| `integration/srdp-uc3-sftp-public` | The files `known_hosts` and `authorized_keys`, made from the private SFTP keys |
| `integration/srdp-soap` | The passwords of the SOAP keystores |
| `integration/srdp-soap-keys` | The SOAP keystores. The recipe makes them one time and never replaces them |
| `integration/dhi-pull` | The login for `dhi.io`, a copy of `srdp/srdp-dhi-pull` |
| `integration/monitoring-write` | The password for the metrics of the integration cluster, a copy of `srdp/srdp-monitoring-write` |

The recipe needs `ssh-keygen` from [OpenSSH](https://www.openssh.com/portable.html) for the public SFTP keys.
It needs [OpenSSL](https://openssl-library.org/source/) 3.2 or newer for the SOAP keystores.
It keeps a value that is the same, and it never prints a value.
Run it after `just padc-secrets <env>` and after `srdp-setup` has created the roles.
It writes nothing and stops when a required source path is missing.
An environment from before #378 has no `srdp/srdp-dhi-pull` and no `srdp/srdp-monitoring-write`.
Run `just padc-secrets <env>` again there first.

An environment from before #508 has no key `properties-encryption-secret` in `srdp/srdp-gravitee`.
Run `just padc-secrets <env>` there before Flux syncs the new HelmRelease.
Then run `just padd-secrets <env>`, also before Flux syncs the new HelmRelease.
Without the key, the new pods of Gravitee do not start.
After a failed upgrade, helm-controller tries no more, so `just padd-secrets <env>` does not repair the HelmRelease `gravitee`.
The ExternalSecret `integration-gravitee` also refreshes only every hour.
Do these steps to recover.

1. Run `just padc-secrets <env>`.
2. Run `just padd-secrets <env>`.
3. Run `just padd-use-kubeconfig <env>`.
4. Refresh the ExternalSecret and reset the HelmRelease with these commands.
   The wait of `flux` is longer than the time limit of 15 minutes of the HelmRelease.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-<env>.yaml -n integration \
     annotate externalsecrets.external-secrets.io integration-gravitee "force-sync=$(date +%s)" --overwrite
   flux --kubeconfig ~/.config/platform/kubeconfig-padd-<env>.yaml \
     reconcile helmrelease gravitee -n integration --reset --timeout=16m
   ```

Do not change this key later, because Gravitee cannot decrypt the existing encrypted API properties with a new key.
Enter each API property that was encrypted before #508 again.

The recipe `padc-oidc` writes the Zitadel client of UC3 to `integration/uc3-client`.

The recipe `padd-netcheck` starts a pod in the namespace `integration` and prints the expected and the measured result for each destination.
The pod must reach the OEAPI router, the database `ods` and the database `uc3`.
It must not reach the database `ducklake`, the Dagster UI, a node of the data cluster or the API of the data cluster.
While Kafka is on, the recipe also checks Kafka, as [Kafka on dev](#kafka-on-dev) describes.
In dev, all measured results matched the expected results and the recipe exited with 0.
The NodePort check was skipped, because the ops load balancer had no private Traefik Service (#132).
Cilium in MKS enforces the Kubernetes NetworkPolicy, so the namespace `integration` needs no `CiliumNetworkPolicy`.
The monitoring agent of `integration-dev` does need one, because it must reach the kubelet of each node.
Cilium does not match the address of a node with the `ipBlock` of a NetworkPolicy.
A comparison pod in the namespace `default` reached the kubelet port 10250 of the node.
The same pod in the namespace `integration` did not reach it.
The recipe exits with a non-zero code on any difference.
It needs the kubeconfig of both clusters, so run `just padc-use-kubeconfig <env>` first.
The pod uses a community image, which the ADR records as an exception.

#### Repair a tainted OKMS domain

`just padc-access <env>` can end with the error 403 on `account:apiovh:me/order/details/extension/get`.
The order of the OKMS domain needs this action in the temporary admin policy.
Without it, the provider fails after the order.
The state then has a tainted domain.
Provider `ovh/ovh` 2.27.0 can set the display name `<name>-integration` on the existing domain of the environment.
Do not identify the new domain by its display name.
Identify it by its ID.
It is the domain that is not in the state as `ovh_okms.this`.
The resource `ovh_okms.integration` is in the root `deploy/opentofu/ovhcloud/lakehouse/access`, not in `lakehouse/envs/<env>`.

1. Unset the other `OVH_*` and `AWS_*` variables in the shell.
2. Run `set -a; . ~/.config/platform/ovhcloud-admin.secrets; . ~/.config/platform/ovhcloud-<env>.secrets; set +a`.
3. Run `export OVH_ENDPOINT=ovh-eu TF_VAR_env=<env>`.
4. Go to `deploy/opentofu/ovhcloud/lakehouse/access`.
5. If only `~/.config/platform/ovhcloud-access-srdp-hhs-<env>.tfstate` exists, first rename it to `ovhcloud-access-platform-<env>.tfstate`.
   The recipe `padc-access` refuses to run without this rename.
   Then run `tofu init -reconfigure -input=false -backend-config="path=$HOME/.config/platform/ovhcloud-access-platform-<env>.tfstate"`.
6. Run `tofu state rm ovh_okms.integration`.
7. Run `tofu import ovh_okms.integration '<new-domain-id>'`.
8. Run `tofu plan -input=false -lock=false` in `deploy/opentofu/ovhcloud/lakehouse/access`.
    It can show a change of `display_name`.
    Stop when it shows a destroy or a replace of `ovh_okms.integration`.
9. Run `just padc-access <env>` from the repo root.
    It sets both display names back.
10. Run `tofu plan -input=false -lock=false` in `deploy/opentofu/ovhcloud/lakehouse/access` again.
    It must show `No changes.`

#### Repair a nodepool that is not in the state

`padd-apply` can stop while it creates the nodepool.
The nodepool can then exist at OVHcloud without an entry in the state.
Import it, and then plan again.
Only dev is tested.

```bash
just _padd-tofu <env> APPLY import 'module.cluster.ovh_cloud_project_kube_nodepool.this' '<project>/<kube-id>/<nodepool-id>'
```

In dev, `<project>` is the project `platform-demo` (`TF_VAR_integration_service_name`), not the project of dev.

After pad D wrote `integration/api-address`, give the address to the mesh.

1. Set `TF_VAR_integration_api=true` in the secrets file.
2. Run `just padc-apply <env>`.
3. If the mesh router is on, apply the hub again, because it reads `mesh/routes`.

In an earlier run on dev, `just padc-apply dev` replaced the router VM and ended with an `auto_assign_public_ip` error.
The router module now ignores that field.
If the apply ends with `Provider produced inconsistent result after apply` for the router, untaint the router as [the mesh page](11-operator-mesh.md) describes.
After such an error, OpenTofu does not write new outputs such as `mesh_router_private_ip`.
Write them with `just _padc-tofu dev APPLY apply -refresh-only -input=false -auto-approve`.
Then run `just padc-secrets dev`, which writes `mesh/routes`.
Then run `just padc-hub-plan` and `just padc-hub-apply`.
Apply the hub plan only when it changes `terraform_data.headscale_files` and nothing else.
The hub plan can also show no change of `terraform_data.headscale_files`.
In the region `eu-west-rbx` the API of each Managed Kubernetes cluster resolves to one shared address.
The route of the integration cluster is then the same /32 as the route of the pad C cluster.
`local.all_routes` in `deploy/opentofu/ovhcloud/lakehouse/hub/headscale.tf` removes the duplicate, so the ACL does not change.
Run `headscale nodes list-routes` on the hub to check that the router serves the route.

In dev the hub step is applied, and the route works through the mesh (tested on 2026-12-24, #393).
While the break-glass of dev is open, `just padc-mesh-probe dev` reports step 0 as an error, runs the other checks and exits with 1.
The probe then also tests the route to the data cluster.
To test the address of the integration API, use the SOCKS5 port of a separate `tailscaled`, as [the mesh page](11-operator-mesh.md#use-a-separate-tailscaled) describes.

1. Add `probe` to `TF_VAR_operators` in `~/.config/platform/ovhcloud-hub.secrets`.
   Without an operator, the ACL lets no client reach the route.
2. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns`.
   If a change renames the DNS policy, follow [the rule for the DNS policy](#pad-c-build-and-remove-an-environment) instead.
   The plan replaces only `terraform_data.headscale_files`.
3. Run `just padc-hub-apply`.
4. Join the mesh as `probe@` with a separate `tailscaled` and `--accept-routes`.
5. Run `curl -sk --socks5-hostname localhost:<port> https://<integration-api-host>/version`.
   It must answer HTTP 200.
6. Delete the node and the Headscale user `probe`.
7. Remove `probe` from `TF_VAR_operators`.
8. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns`, check the plan, and run `just padc-hub-apply`.
   If a change renames the DNS policy, follow [the rule for the DNS policy](#pad-c-build-and-remove-an-environment) instead.

Before any teardown of pad C, remove pad D first.
Run `just padd-down <env>` before you destroy pad C.
For dev, `padd-down` first runs `just padd-kafka-down dev` when the Kafka state has resources.
The recipe `padd-down` leaves the paths of `padd-secrets` and `integration/uc3-client` in the integration domain, because they are outside OpenTofu.
The recipe `padc-down` stops while the state of pad D has resources.
The recipe suspends the Flux Kustomizations and deletes the HelmReleases.
It waits until no LoadBalancer Service is left, and then it runs `tofu destroy`.
It skips these steps only when the state has no cluster.
It stops without a destroy when a `kubectl` command fails.
It also stops when the `flux` CLI is missing and the state has `module.cluster.*` resources.
Then use `kubectl` with the kubeconfig of the integration cluster.

1. Suspend the Kustomizations `infra`, `config`, `network` and `apps`.
   Suspend `monitoring` too when it exists.
   Use `kubectl patch kustomization <name> -n flux-system --type merge -p '{"spec":{"suspend":true}}'`.
2. Delete each HelmRelease outside the namespaces `flux-system` and `external-secrets`.
3. Wait until no Service of type LoadBalancer is left.
   Wait at most 600 s.
4. Run `just _padd-tofu <env> APPLY destroy -input=false -auto-approve`.

After the destroy, `integration/api-address` is gone.
Set `TF_VAR_integration_api=false` in the secrets file, or remove the line.
The recipes read that file, so an inline variable does not override it.
Then run `just padc-apply <env>`.

### Resource requests and limits of the integration layer

Every container of the chart `integration-chart` has requests and limits for CPU and memory.
The defaults are in `deploy/kubernetes/integration-chart/values.yaml`.
Each component has its own key: `kafkaConnect`, `uc3`, `camelSoap`, `soapStub`, `kafkaVerify`, `uc3SftpReceiver` and `graviteeSetup`.

- Change one value in your values file, for example `kafkaConnect.resources.limits.memory`.
  With Flux, change it in git, because Flux reverts a live edit.
  Set it in `spec.values` of the HelmRelease `integration`.
  For dev, edit `deploy/gitops/clusters/ovhcloud/integration-dev/apps/integration-values.yaml`.
- Change the `uc3` key to change `uc3-replay`, because both use its resources and heap.
- Change `<component>.javaOpts` together with `<component>.resources.limits.memory`.
  Keep the Java heap (`-Xmx`) at half of the limit or less.

A namespace with a `ResourceQuota` on CPU and memory needs no `LimitRange` for the pods of this chart.
For example, use this quota:

```yaml
apiVersion: v1
kind: ResourceQuota
metadata:
  name: integration
  namespace: integration
spec:
  hard:
    requests.cpu: "2"
    requests.memory: 4Gi
    limits.cpu: "10"
    limits.memory: 8Gi
```

The chart ran under this quota on kind 0.33.0 with Kubernetes 1.37.0, without Gravitee.
The run was a fresh install, followed by a `helm upgrade` that raised the memory request of Camel.
The quota includes room for Gravitee.
We computed that room from the requests and limits of chart `apim` 4.14.17.
No test ran the Gravitee pods under this quota.

### Public entry of the gateway on dev

Only dev has a public entry for the gateway and the developer portal.
The start page of dev shows the portal when dev pins a chart release that has the value `hub.portal.enabled` ([#531](https://github.com/ceferonl/polder/issues/531)).
The [design](https://github.com/ceferonl/polder/blob/main/docs/specs/2026-12-25-issue-444-publieke-ingang-gateway-design.md) gives the reasons.

On 2026-12-25, an upgrade of dev with this entry was tested through the public hosts.
That test used the previous host names, and nobody has tested the entry on the present host names.
The [test note](https://github.com/ceferonl/polder/blob/main/docs/research/2026-12-25-issue-444-publieke-ingang-dev.md) gives the results and the parts that are not tested.

A call passes these steps.

1. DNS points `gateway.dev.platform.cefero.nl` and `portal.dev.platform.cefero.nl` to the public load balancer of dev.
2. The public Traefik of the data cluster ends TLS with a certificate of Let's Encrypt.
3. The public Traefik limits the calls of each client address.
4. It calls NodePort 30445 of the integration nodes with mutual TLS (mTLS).
5. The edge proxy `gateway-edge` sends the call to Gravitee over HTTP, inside the integration cluster.

Both proxies refuse encoded characters in the path with `400 Bad Request` ([CVE-2025-66490](04-architecture.md#traefik)).
The public Traefik refuses `%2F` with the middleware `no-encoded-slash` and the other six on its entrypoints, and `gateway-edge` refuses all seven on its entrypoints.

| Host | Open |
|:---|:---|
| `gateway.dev.platform.cefero.nl` | The gateway of Gravitee |
| `portal.dev.platform.cefero.nl` | The developer portal and its API under `/portal/` |

The edge has no route for `/management`, `/_node` or the console.
The edge removes `Cookie` on both hosts, and `Authorization` on the portal host.
Thus you cannot sign in to the portal from the internet.
Nobody on the internet can then guess the password of `admin`.
The catalogue stays readable without a login, because both APIs are public.

| Host | Average per client address | Burst |
|:---|:---|:---|
| Gateway | 120 calls per minute | 60 |
| Portal | 20 calls per second | 100 |

Above a limit, the public Traefik answers 429.

The parts come from three places.

- `just padd-apply dev` makes the certificates and writes the node addresses to Secret Manager.
  It writes `integration/gateway-entry` for the data cluster and `integration/gateway-edge` for the integration cluster.
- Flux installs the edge from `deploy/gitops/integration/gateway-edge`.
- Flux adds the routes to HelmRelease `srdp` with the component `deploy/gitops/clusters/ovhcloud/dev/apps/integration-gateway`.

The commands below use the kubeconfigs of both clusters.
Run `just padc-use-kubeconfig dev` and `just padd-use-kubeconfig dev` first.

#### If the certificate is `TRAEFIK DEFAULT CERT`

At the first rollout, Traefik can ask Let's Encrypt for a certificate before the DNS names exist.
Let's Encrypt then answers `NXDOMAIN`.
After five failures for a host name in one hour, it refuses new requests with `rateLimited`.
Traefik does not try again at a fixed time.
This occurred on dev on 2026-12-25, and one restart was necessary.

1. Show the issuer of the certificate of both hosts.
   Continue only if a host shows `TRAEFIK DEFAULT CERT`.

   ```bash
   for h in gateway portal; do
     openssl s_client -connect $h.dev.platform.cefero.nl:443 -servername $h.dev.platform.cefero.nl </dev/null 2>/dev/null |
       openssl x509 -noout -issuer
   done
   ```

2. Check that both host names resolve.
   Each command must show an address.

   ```bash
   dig +short gateway.dev.platform.cefero.nl
   dig +short portal.dev.platform.cefero.nl
   ```

3. Find the time after `retry after` in the log of Traefik.
   If the command shows no line, go to step 5.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     logs deploy/srdp-traefik -c srdp-traefik | grep rateLimited
   ```

4. Wait until the latest of those times.
5. Restart Traefik one time.
   All public hosts of dev are unavailable for a short time.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp rollout restart deploy/srdp-traefik
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp rollout status deploy/srdp-traefik --timeout=5m
   ```

6. Wait one minute, and do step 1 again.
   Both hosts must show `Let's Encrypt`.
   If a host does not, read the ACME error in the log of Traefik.
   Do not restart Traefik again before you know the cause.

Traefik keeps the certificates in `acme.json` on the persistent volume `srdp-traefik`.
On dev, both certificates were still in that file after the entry was removed.
Never print that file, because it contains private keys.

#### After a change of an integration node

The autoscaler or an upgrade can give the integration cluster other node addresses.

1. Run `just padd-apply dev`.
2. Wait at most one hour, until External Secrets reads the new addresses.
   To skip the wait, run this command.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     annotate externalsecrets.external-secrets.io integration-gateway-entry "force-sync=$(date +%s)" --overwrite
   ```

3. Check the addresses in the EndpointSlice.
   A label on the Secret starts an upgrade of HelmRelease `srdp`.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     get endpointslices.discovery.k8s.io integration-gateway -o jsonpath='{.endpoints[*].addresses[*]}'
   ```

4. If the addresses are old, start the upgrade with this command.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     annotate helmreleases.helm.toolkit.fluxcd.io srdp "reconcile.fluxcd.io/requestedAt=$(date +%s)" --overwrite
   ```

#### Renew the certificates

The server and client certificates are valid for one year.
`just padd-apply dev` renews them only in the last 30 days.
Nothing renews them automatically.
The [alerts of dev](#alerts) watch the expiry dates ([#535](https://github.com/ceferonl/polder/issues/535)).
The alerts need chart `0.1.0-rc.14` or newer, and dev pins `0.1.0-rc.14`.

When the alert `GatewayCertificateMetricMissing` fires, Prometheus has no expiry date of that certificate.
Check `up{job="gateway-edge"}` for the server certificate.
Check `up{job="traefik"}` for the client certificate.
The expected value is `1`.
If the value is not `1`, or there is no result, repair the scrape.
[Check each target](#check-each-target) lists the expected series of each job.
If `up{job="traefik"}` is `1`, check `tls.secretName` of the IngressRoute `integration-gateway` in namespace `srdp`.
Then check that its Secret `integration-gateway-client` exists in that namespace.

When the alert `GatewayCertificateExpiresSoon` fires, do the steps below.
The alert gives the certificate in its label `cn`.
The server certificate has the name `gateway-edge.internal`, and the client certificate has the name `srdp-traefik`.

1. Run `just padd-apply dev` in the last 30 days.
2. Refresh the two ExternalSecrets.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n gateway-edge \
     annotate externalsecrets.external-secrets.io gateway-edge-tls "force-sync=$(date +%s)" --overwrite
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     annotate externalsecrets.external-secrets.io integration-gateway-client "force-sync=$(date +%s)" --overwrite
   ```

3. Check that `status.refreshTime` of both ExternalSecrets is new.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n gateway-edge \
     get externalsecrets.external-secrets.io gateway-edge-tls -o jsonpath='{.status.refreshTime}'
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     get externalsecrets.external-secrets.io integration-gateway-client -o jsonpath='{.status.refreshTime}'
   ```

4. Restart the edge, because Traefik reads the certificate files when it starts.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n gateway-edge \
     rollout restart daemonset/gateway-edge-traefik
   ```

#### After a destroy of the integration cluster

`just padd-down dev` followed by `just padd-apply dev` gives the integration cluster a new CA.
The data cluster reads the new certificates at most one hour later.
Until then, the public entry can fail.

1. Refresh the two ExternalSecrets in `srdp`.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     annotate externalsecrets.external-secrets.io integration-gateway-entry integration-gateway-client \
     "force-sync=$(date +%s)" --overwrite
   ```

#### Troubleshoot the public entry

First check that `https://api.dev.platform.cefero.nl/persons` answers 401 without a token.
A different result points to a fault in the public Traefik or the load balancer.

| Symptom | Cause | Action |
|:---|:---|:---|
| The hosts do not resolve, or the EndpointSlice is missing | HelmRelease `srdp` did not upgrade | Check `.spec.suspend`, as described below |
| 503 on both hosts | Traefik keeps the routes, but knows no node address | [Update the node addresses](#after-a-change-of-an-integration-node) |
| 404 on a host | A route is absent, or the edge or Gravitee does not know the host or path | Check that the component `integration-gateway` is applied and `.spec.suspend` is not `true`. Then check the host and path |
| 502 or 504 on both hosts, sometimes only on some calls | A node address is old, or the client certificate expired. With two nodes and one gone, only some calls fail | Update the node addresses, then [renew the certificates](#renew-the-certificates) |
| 500 on both hosts | The public Traefik rejects the certificate of the edge | [Renew the certificates](#renew-the-certificates) |
| `TRAEFIK DEFAULT CERT` on a host | Traefik asked Let's Encrypt before the DNS name existed | Restart the public Traefik one time |

A suspended HelmRelease still shows `Ready=True`, but it gets no changes.
Check `.spec.suspend` when the entry does not appear.

```bash
kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
  get helmreleases.helm.toolkit.fluxcd.io srdp -o jsonpath='{.spec.suspend}'
```

If the output is `true`, find out who suspended the release before you resume it.

Restart the public Traefik with this command.

```bash
kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
  rollout restart deploy/srdp-traefik
```

If the certificate stays wrong, read the ACME error in the log of Traefik.
Do not restart again, because Let's Encrypt limits failed requests for each host name.

### Kafka on dev

Only dev has a managed Kafka.
The root `deploy/opentofu/ovhcloud/integration/envs/dev-kafka` makes it in `platform-demo`, on the private network of dev.
Its state key is `integration/dev-kafka.tfstate`.
Kafka has the plan `production` with three `b3-8` nodes in `RBX`.
It costs € 609.26 per month without VAT while it exists, so turn it off after use.
A client signs in with its own certificate (mTLS).

While Kafka is off, Kafka Connect, UC3 and Camel have 0 replicas.
Dagster then reads the HR source without Kafka.
[The GitOps README](https://github.com/ceferonl/polder/blob/main/deploy/gitops/README.md#kafka-is-off-by-default) describes how Flux reads the replica counts.

#### After a change of the network policies

The NetworkPolicy `allow-kafka` reads its port from the key `kafka-port` of `integration/network`.
Run `just padd-apply dev` right after a merge that changes `config` or `network` of the leaf `integration-dev`.
A change can add a key to `integration/network`, as the change that added `kafka-port` did.
Until that run, the ExternalSecret `integration-network` then misses the new key and the Kustomization `config` is not ready.
The Kustomizations `network` and `apps` then wait for `config`.
The existing NetworkPolicies stay in place.
A change that adds no key does not stop these Kustomizations.

#### Prepare dev

Do these steps one time, before you turn on Kafka for the first time.

1. Check that the leaves of dev use a published release with both charts.
   `srdp-chart` has the Kafka settings of `hr` from `0.1.0-rc.9`.
2. Run `just padc-access dev`, which gives the accounts of dev their Kafka actions in `platform-demo`.
   This step ran on dev on 2026-12-24 (#105), so skip it there unless `lakehouse/access` changed.
3. Run `just padc-apply dev`, which makes the role `hr_cdc`.
4. Run `just padc-secrets dev`.
5. Run `just padd-apply dev`, which writes `kafka-port`.
6. Run `just padd-secrets dev`.
7. Run `just padc-use-kubeconfig dev` and `just padd-use-kubeconfig dev`.
8. Run `just padc-oidc dev`.
   It uses the kubeconfig of the data cluster from step 7, and it needs the mesh or the break-glass address.

#### Turn on Kafka

The recipe needs the `flux` CLI.
Install it as [the Flux documentation](https://fluxcd.io/flux/installation/#install-the-flux-cli) describes.

1. Run `just padd-kafka-plan dev` and review the plan.
2. Run `just padd-kafka-up dev --yes`.
   Add `--issue <number>` to put the price and the start time on that issue.

Without `--yes` the recipe prints the price and stops.
The recipe does these steps.

1. It checks its tools and reads the Kafka ExternalSecrets of both clusters.
   When this check fails, nothing was changed.
2. It applies the Kafka root.
3. It compares the port of Kafka with the port in the NetworkPolicy, and stops when they differ.
4. It syncs the Kafka Secrets in both clusters.
5. It sets Kafka Connect, UC3 and Camel to 1 replica.
6. It restarts these three Deployments, because a running client keeps its old certificate.
7. It waits until the Debezium connector and the three Deployments run.
8. It runs the seed command `cdc-reset`, because each new Kafka starts at offset 0.
9. It restarts `hr`, which reads the Kafka Secrets only at its start.

The Dagster UI keeps its old list of sensors after the restart of `hr`.
Select **Reload** for the code location `hr` to see `gold_event_sensor`, `uc3_delivery_sensor` and `uc3_lineage_sensor`.
The sensors run without that reload.

If the recipe stops after step 1, Kafka can be on and cost money.
Repair the error and run the recipe again, or run `just padd-kafka-down dev`.

Before you run the recipe again, make sure that no run of `chain_job` is active.
After an earlier run of the recipe, `hr` can read the source through CDC.
The seed command `cdc-reset` clears the stored offsets, and an active run in CDC mode writes its old offsets back.

1. Stop the schedule `chain_schedule` in Dagster.
2. Wait until `chain_job` has no active run.
3. Run `just padd-kafka-up dev --yes`.
4. Start the schedule again.

#### Check the chain

Run these checks while Kafka is on.

| Recipe | What it proves | What it does not prove |
|:---|:---|:---|
| `just padd-kafka-probe dev` | A pod in the namespace `default` of each cluster reaches Kafka with a client certificate. A Java client with PEM files does so from the integration cluster | That the NetworkPolicies of `integration` allow Kafka |
| `just padd-netcheck dev` | A pod in `integration` reaches Kafka with the certificate of the user `verify`. Kafka refuses a client without a certificate | That a workload produces or reads messages |
| `just padd-soap-send dev` | Camel accepts one signed SOAP message, and a new event is on `srdp.hr.contract.changed`. The user `verify` reads it | That the content of the event is correct, because the log holds only timestamps |
| `just padd-uc3-check dev` | After a change in the HR source, a new `.csv` with its `.done` file is on the SFTP receiver | That the file holds the changed surname |
| `just padd-uc3-replay dev` | The Job that delivers failed UC3 events again ends without an error | That there was a failed event to deliver |

`padd-netcheck` skips the Kafka checks when the Secret `kafka-verify` does not exist.
`padd-soap-send` sends nothing when `camel-soap` is not ready.
`padd-uc3-check` does not change the source when `kafka-connect` or `uc3` is not ready.
`padd-uc3-check` waits at most 20 minutes, because the chain runs every ten minutes.

#### Turn off Kafka

The recipe needs these things before it can drop the slot and destroy Kafka.

- It needs the `flux` CLI, as [Turn on Kafka](#turn-on-kafka) describes.
- It needs the kubeconfigs of both clusters.
  Run `just padc-use-kubeconfig dev` and `just padd-use-kubeconfig dev` to write them.
- It needs an integration cluster without a pod of `kafka-connect`.
  The recipe asks Flux to reconcile the HelmRelease `integration`, which sets that Deployment to 0 replicas.

Run `just padd-kafka-down dev`.

The reconcile can take 21 minutes.
When it fails, the recipe prints a warning and goes on.
The recipe then waits at most 5 minutes until no pod of `kafka-connect` is left.
Helm sets the replicas before it runs its hook, so a failed upgrade can still remove the pod.
Flux does not reconcile `integration` while the HelmRelease `gravitee` is not ready, because `integration` depends on it.
The pod then stays, and the recipe stops before it drops the slot.

If the recipe stops, Kafka can still be on and cost money.
Repair the error and run the recipe again.
If it keeps stopping, [remove Kafka by hand](#remove-kafka-by-hand).

A second run is safe.
The recipe stops the Kafka workloads, drops the replication slot `hr_cdc` and destroys Kafka.
Then it deletes the Kafka Secrets in both clusters and restarts `hr`.
At the end it prints the resources of `integration/envs/dev` that still exist.

The slot goes first, because Postgres keeps its WAL for a slot without a reader until the disk is full.
If the recipe cannot drop the slot, it stops before the destroy and prints the SQL.

#### Remove Kafka by hand

Use these steps in two cases.

- The integration cluster is gone and the Kafka state still has resources.
  `padd-kafka-down` then stops, because it works in that cluster.
- The integration cluster exists and `padd-kafka-down` keeps stopping, for example because a pod of `kafka-connect` stays.
  A failed reconcile alone does not stop the recipe.

In both cases `padd-down dev` stops too while the Kafka state has resources.
These steps are not tested on dev.

1. If the integration cluster exists, stop the Kafka workloads.
   Delete the ConfigMap first, so that a later reconcile keeps them at 0 replicas.
   The scale command is necessary, because Flux does not read the change while `integration` cannot reconcile.
   If the scale command reports `NotFound` for all three, Flux never installed them, so continue.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n integration \
     delete configmap integration-kafka-replicas --ignore-not-found
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n integration \
     scale deployment/kafka-connect deployment/uc3 deployment/camel-soap --replicas=0
   ```

2. If the integration cluster exists, repeat this command until it prints no pod.
   A running `kafka-connect` pod keeps the slot in use, and the SQL of the next step then fails.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n integration \
     get pods -l app=kafka-connect -o name
   ```

3. Drop the replication slot as the role `hr_cdc`, from the pod of `hr` on the data cluster.
   Run the command from the root of the repository.
   The password goes through a pipe, so it is not in an argument or in the shell history.

   ```bash
   just _padc-tofu dev PLAN output -json okms_secrets \
     | jq -ej '."srdp/srdp-hr-cdc".password' \
     | kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
       exec -i deploy/srdp-dagster-user-deployments-hr -c dagster-user-deployments -- python -c '
   import os, sys, psycopg2
   with psycopg2.connect(os.environ["HR_SOURCE_DSN"], user="hr_cdc", password=sys.stdin.read()) as conn:
       cursor = conn.cursor()
       cursor.execute("SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = $$hr_cdc$$")
       print("slots dropped:", len(cursor.fetchall()))
   '
   ```

   The command prints `slots dropped: 1`, or `slots dropped: 0` when the slot was gone already.
   Do not go on after an error, because Postgres then keeps its WAL until the disk is full.

4. Run `just _padd-kafka-tofu dev APPLY destroy -input=false -auto-approve`.
   Add `-refresh=false` when it stops with `Unsupported attribute`, because the state of `integration/envs/dev` then has no outputs.
5. Run `just _padd-kafka-tofu dev APPLY state list` and check that the output is empty.
6. If the integration cluster exists, delete its Kafka Secrets.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n integration \
     delete secrets kafka-cdc-connect kafka-uc3 kafka-camel-soap kafka-verify --ignore-not-found
   ```

7. Delete the Kafka Secrets of the data cluster and restart `hr`.

   ```bash
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     delete secrets kafka-cdc-reader kafka-publisher kafka-lineage kafka-subscriber --ignore-not-found
   kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     rollout restart deployment/srdp-dagster-user-deployments-hr
   ```

#### After a reset of the HR source

The seed command `reset` drops the source tables, and the publication `hr_cdc` then has no tables.
Run the seed commands in this order.

```bash
for command in reset init cdc-publication; do
  kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
    exec deploy/srdp-dagster-user-deployments-hr -c dagster-user-deployments -- python -m seed "$command" || break
done
```

#### Restart `hr` by hand

`hr` reads Kafka only when the Kafka Secrets exist at its start.
`padd-kafka-up` and `padd-kafka-down` restart `hr` themselves.
Restart `hr` by hand when the Kafka Secrets appear in another way, for example after a manual sync.

#### After a change of the SOAP password

`padd-secrets` never replaces the keystores, so a new password does not fit the old keystores.

1. Change the password in `srdp/srdp-soap`.
2. Delete the secret `integration/srdp-soap-keys` in the integration domain, with all its versions.
   Run this command from the root of the repository.
   It uses the apply account of dev and is not tested on dev.

   ```bash
   (
     set -a; . ~/.config/platform/ovhcloud-dev.secrets; set +a
     PYTHONPATH=src uv run --no-project python -c '
   import os, urllib.request
   from srdp.setup.okms_secrets import fetch_token
   token = fetch_token(os.environ["OVH_APPLY_CLIENT_ID"], os.environ["OVH_APPLY_CLIENT_SECRET"])
   domain = "https://eu.api.ovh.com/v2/okms/resource/" + os.environ["INTEGRATION_OKMS_ID"]
   headers = {"Authorization": "Bearer " + token}
   request = urllib.request.Request(domain + "/secret/integration%2Fsrdp-soap-keys", method="DELETE", headers=headers)
   print("HTTP", urllib.request.urlopen(request).status)
   '
   )
   ```

   The command prints a status that starts with 2, such as `HTTP 204`.
   You can also delete the secret in the OVHcloud Control Panel, in the secret list of the integration domain.
3. Run `just padc-secrets dev`, which keeps the changed password, and then `just padd-secrets dev`.
4. Wait until External Secrets has synced `integration-soap`, which takes at most one hour.
5. If Kafka is on, restart the Deployment `camel-soap`.

#### Measured results

The trial ran on dev on 2026-12-24 (#105).
The target was a fresh install of managed Kafka 4.3 with the plan `production` and three `b3-8` nodes in `RBX`.
The clients were `apache/kafka:4.4.0` and `openssl` in temporary pods.

| Question | Result |
|:---|:---|
| Port of the listener | `20186` |
| Format of a client key | PKCS#8, the PEM header has no `RSA` in it |
| mTLS from the data cluster | Accepted |
| mTLS from the integration cluster | Accepted, also with a check of the host name |
| Java client with PEM files from the integration cluster | Accepted |
| Client without a certificate | Refused with TLS alert 116 |
| `cleanup.policy` of `hr-cdc.public.contract` and `srdp.hr.contract.changed` | `delete`, the default of the broker |
| `cdc-connect` makes `hr-cdc.connect-configs` with `compact` | Accepted |
| `cdc-reader` writes to a CDC topic | Refused with `ClusterAuthorizationException` |
| Duration of the apply | 470 s for 36 resources |
| Duration of the destroy | 82 s, and the state and the API were empty after it |

The Postgres of dev ran version 18.7 with the plan `discovery`.
It had `wal_level = logical`, `max_replication_slots = 20` and `max_wal_senders = 20`.
It used 31 of its 100 connections before Gravitee was installed.

The trial did not measure Kafka Connect with Debezium, UC3 or Camel against this Kafka.

The whole chain ran on dev on 2026-12-25, as a fresh install of the integration layer with `integration-chart` `0.1.0-rc.9`.
[The verification note](research/2026-12-25-issue-105-verificatie-dev.md) has the versions and all results.

| Question | Result |
|:---|:---|
| Duration of `padd-kafka-up` | 9 min 22 s, of which 6 min 39 s for the Kafka service |
| Duration of `padd-uc3-check` | 8 min 22 s, because the chain starts every ten minutes |
| Duration of `padd-kafka-down` | 2 min 21 s, and the state was empty after it |
| Memory of the integration node while Kafka is on | 4006 Mi, which is 67 % |
| Connections on Postgres before and after `padd-kafka-up` | 62 and 67 of 100 |

The recipe `padd-uc3-replay` ended without an error, but there was no failed event to deliver.

## Pad C: SRDP through Flux

Pad C installs SRDP as a HelmRelease of Flux.
The files are in `deploy/gitops/srdp/`.
The HelmChart `srdp` reads the chart from `oci://ghcr.io/ceferonl/charts` and checks its cosign signature.
The HelmRelease `srdp` installs that HelmChart.
The leaf `deploy/gitops/clusters/ovhcloud/<env>/apps` sets the chart version, the domain and the prefix.
Flux replaces the CRDs of the chart on each upgrade, because the HelmRelease sets `upgrade.crds: CreateReplace`.
A values patch of a leaf uses `global.certResolver` for the ACME resolver.
Two external-dns releases create the DNS records, one for the ingress and one for Traefik.
Each release has its own `txtOwnerId`.
Each DNS record gets a TXT record with the owner, such as `extdns-a.<domain>`.
Do not change `txtPrefix` while the zone holds these TXT records, because external-dns then loses its ownership.

Run these steps in this order.

1. Run `just padc-secrets <env>`.
2. Let Flux install the HelmRelease.
3. Run `just padc-oidc <env>`.

The recipe `just padc-oidc <env>` waits until `auth.<domain>` has a valid certificate.
It creates the OIDC client in Zitadel and writes `client-id` and `client-secret` to `srdp/srdp-oauth2-proxy` in Secret Manager.
It keeps other keys in that secret.
It also creates the demo project in Zitadel and writes its ID to the ConfigMap `srdp-oeapi`, so the API pod can start.
The service accounts go to `~/.config/platform/padc-<env>-accounts` with mode 600.
The recipe renames an accounts file that still has a prefix.
It removes only the old accounts that this file names.
It refreshes the ExternalSecret `srdp-oauth2-proxy` and restarts oauth2-proxy.
You can run the recipe again.
It makes a new client only when the stored client is not usable.

## Pad C: public load balancer

An MKS cluster with `disable_public_networking` makes only private load balancers.
So OpenTofu makes the public load balancer of each environment in the module `lakehouse/modules/public-lb`.
The load balancer has its own Floating IP, TCP listeners on 80 and 443, and one pool per port.
Each node is a member of each pool, on the NodePorts 30080 and 30443 of the public Traefik.
The pools send a PROXY v2 header, and Traefik trusts that header only from the subnet of the environment.
The Service of the public Traefik has `externalTrafficPolicy: Local`.
So only the node with the Traefik pod takes traffic, and the members of the other nodes show `ERROR`.
That status is normal.

Traefik trusts the whole subnet for the PROXY header.
The load balancer connects from the address of its amphora, and the OVHcloud API and the OpenTofu state do not give that address.
The address can change when OVHcloud rebuilds or replaces the amphora.
A pod cannot forge the header, because Cilium keeps the address of the pod as the source, also for a node address on 30080 or 30443.
A host with its own address on the subnet can forge the header, such as a node or the mesh router.
No public route uses the client IP for access, so a forged header changes only the logs and the forwarded headers.

Traefik writes the Floating IP into the status of each Ingress of class `srdp-traefik`.
external-dns publishes the DNS records from that status.
The IP comes from the key `public-ip` of `srdp/srdp-chart-values`, which `just padc-secrets <env>` writes.

The recipe `just padc-apply <env>` runs two passes.
The first pass applies only the network and the cluster.
The second pass reads the nodes of the cluster and saves a plan of the rest.
Both passes apply a saved plan that the recipe checks first.
The recipe stops when the plan creates an object that is already in the state.
It also stops when the plan deletes anything in `module.storage_per_service`, as part of a replace too.
Each recipe with the plan guard also stops when the plan deletes or replaces a protected object.
The protected types are cluster, database, network, subnet, load balancer and bucket.
`PROTECTED_TYPES` in `src/srdp/setup/plan_guard.py` is the list.
Atlantis has the same guard, and the VM knows `module.storage_per_service` only after a `just padc-hub-apply`.
Only `just padc-s3-key-replace <env> <service>` can replace the S3 user of one service, as the [runbook for a leaked key](12-leaked-s3-key.md) describes.
In a new environment the state holds no objects, so the first create goes on.
The recipes `just padd-apply <env>` and `just padc-hub-apply` also apply a saved plan.
They have no protected prefix.
So a deletion of another type, such as an S3 key, does not stop them.
For `just padc-hub-apply`, run `just padc-hub-plan` first.

**Write an address that holds a key.**
The address of an S3 user of a service ends with a key, such as `service["hr"]`.
The nested `just` recipes remove normal double quotes, and OpenTofu then cannot read the address.
Put three backslashes before each double quote, and put single quotes around the address.

```bash
just _padc-tofu <env> APPLY untaint 'module.storage_per_service.ovh_cloud_project_user.service[\\\"hr\\\"]'
```

Use the same form with `state rm`.
For a direct `tofu` command, keep the normal double quotes and use only the single quotes around the address.

**Caution:** each destroy recipe removes a whole stack and its data.
No recipe removes a single protected object.
To remove a whole stack on purpose, use its destroy recipe:

- `just padc-down <env>` deletes the volumes, empties the lake bucket and opens a destroy pull request.
  The cluster, network, load balancer and Postgres stay until Atlantis applies it, see [Destroy through Atlantis](#destroy-through-atlantis).
- `just padd-down <env>` removes the integration cluster of pad D and its network. On dev, it also removes Kafka.
- `just padd-kafka-down dev` removes the managed Kafka of dev, with its topics and users.
- `just ops-lb-down <env>` removes the ops load balancer.

Remove the stacks in this order: `ops-lb-down` (dev only), `padd-down`, then `padc-down`.

**Recover tainted DuckLake storage.**
The first create of the bucket can fail while a new S3 user propagates.
The bucket or a user is then in the state as tainted, and each next `just padc-apply <env>` stops with `tainted` in the message.
Do these steps. They are not tested live.

1. Look in the OVHcloud console whether the object exists.
2. If the object exists, run `just _padc-tofu <env> APPLY untaint <address>` with the address from the message.
3. If the object does not exist, run `just _padc-tofu <env> APPLY state rm <address>`.
4. Run `just padc-apply <env>` again.

The same steps apply to another tainted protected object, such as a cluster.
In steps 2 and 3, use the command for your stack from step 3 of "Recover a falsely deleted object".
In step 2, replace `state rm <address>` with `untaint <address>`.
In step 4, run the apply recipe of that stack, such as `just padd-kafka-up dev --yes` for Kafka.

**Caution:** the deletion of a database or a bucket loses its data for good.
If the tainted object exists but is broken, delete it in the OVHcloud console.
Then do steps 3 and 4.

In a new environment `just padc-plan <env>` fails until the cluster exists, with `Invalid for_each argument`.
Run `just padc-up <env>` or `just padc-apply <env>` for the first build.

OpenTofu updates the members only during an apply.
A new node gets no traffic until the next apply.
The health monitor takes a removed node out of the pools without an apply.
Run `just padc-apply <env>` after each change of the nodes.

- Run it after the autoscaler adds or removes a node.
- Run it after an MKS upgrade, when all nodes are `Ready`.
- Run it after a node replacement.
- For dev, run `just ops-lb-apply dev` after it, as [the dev route section](#dev-temporary-route-through-the-demo-project) describes.

**Caution:** an MKS upgrade replaces every node.
After the last old node is gone, all members are `ERROR` and the public sites are down.
They come back after the next `just padc-apply <env>`.

A full plan can show any object as deleted and created again, such as the lake bucket or the S3 user of a service.
The OVHcloud API sometimes answers 404 for an object that exists, and the provider then removes the object from its state (#261).
An apply of such a plan tries to create the object again.
So `just padc-apply <env>`, `just padd-apply <env>`, `just padc-up <env>`, `just padc-hub-apply`, `just padc-access <env>`, `just padc-bootstrap <env>` and `just prod-bootstrap` stop with an error that names the object.
An Atlantis apply (`padc-tofu`) stops too, and `padc-run` reports this message:

```text
padc-run: the plan of <env> creates an object that is already in the state, or deletes or replaces a protected object (#261, #483). To see the addresses, run just _padc-tofu <env> PLAN plan -input=false on your own machine, from the branch of the pull request. See "Recover a falsely deleted object", "Recover tainted DuckLake storage" and "Pad C: rename a cloud resource" in docs/06-deployment.md.
```

For a false 404, run the recipe again, because the next plan usually has no such change.
For Atlantis, comment `atlantis plan` and then `atlantis apply`.
Never run `tofu apply` without the recipe.
The exception is a change of a resource name.
Then do not run these recipes, and follow [Rename a cloud resource](#pad-c-rename-a-cloud-resource).
Its separate steps run outside the plan guard, so they check each saved plan themselves.

**Recover a falsely deleted object.**
Use these steps when the recipe stops again with the same address.
Do these steps. They are not tested live.

1. Look in the OVHcloud console whether the object exists.
2. If the object exists, wait a few minutes and run the recipe again.
3. If the object does not exist, remove the address from the state with the command for your stack.
   An address with a key needs the quotes that "Write an address that holds a key" shows.
   If the address is the S3 user of a leaked key, first follow the [runbook for a leaked key](12-leaked-s3-key.md#the-recipe-stops).
   - Pad C: `just _padc-tofu <env> APPLY state rm <address>`
   - Pad D: `just _padd-tofu <env> APPLY state rm <address>`
   - Kafka: `just _padd-kafka-tofu dev APPLY state rm <address>`
   - Ops load balancer: `just _ops-lb-tofu <env> APPLY state rm <address>`
   - Hub: `tofu state rm <address>` in `deploy/opentofu/ovhcloud/lakehouse/hub`
   - Access: if only `~/.config/platform/ovhcloud-access-srdp-hhs-<env>.tfstate` exists, first rename it to `ovhcloud-access-platform-<env>.tfstate`.
     Go to `deploy/opentofu/ovhcloud/lakehouse/access`.
     Run `tofu init -reconfigure -input=false -backend-config="path=$HOME/.config/platform/ovhcloud-access-platform-<env>.tfstate"`.
     Then run `tofu state rm <address>`.
   - Bootstrap: go to `deploy/opentofu/ovhcloud/bootstrap`.
     Run the same `tofu init` with the file `ovhcloud-bootstrap-platform-<env>.tfstate`, or `ovhcloud-bootstrap.tfstate` for pad B.
     Then run `tofu state rm <address>`.
   - Atlantis: run `just _padc-tofu <env> APPLY state rm <address>` on the machine of the operator, because Atlantis does not run `state rm`.
4. Run the recipe again.
   For the hub, run `just padc-hub-plan` before each new `just padc-hub-apply`, because the saved hub plan is stale after `state rm`.

## Pad C: private Traefik for operator routes

Each pad C environment gets a second Traefik, the HelmRelease `srdp-traefik-private` in the namespace `traefik-private`.
Its IngressClass is `srdp-traefik-private`, and it is the default class of the cluster.
The public Traefik reads only the class `srdp-traefik`, and its IngressClass is no longer the default.
The Service of the private Traefik is an internal load balancer with a fixed address from the key `ops-lb-ip` of `srdp/srdp-chart-values`.
Only the pad C subnet can reach that address.
Traefik gets a wildcard certificate through DNS-01 with the resolver `le-dns`.
The OVHcloud key for DNS-01 comes from `srdp/srdp-external-dns`, through the ExternalSecret `srdp-traefik-private-dns`.
The HelmRelease sets CPU and memory requests and limits on the containers `srdp-traefik-private` and `fix-acme-perms`.

The layer is in the folder `apps/ops/` of each leaf under `deploy/gitops/clusters/ovhcloud/`.
The leaf of dev lists that folder in `apps/kustomization.yaml`, so Flux applies the layer on dev.
The leaves of stage and prod do not list it yet.
The layer serves `dagster.ops.<domain>` and gives a read-write Dagster webserver to operators only.
A NetworkPolicy keeps the read-write webserver away from all other pods.
The pad C layer `values-padc.yaml` sets `api.dagsterReadOnlyWebserver`, so the API uses the read-only webserver.
The core chart keeps the read-write webserver as the default.

To add the layer to a leaf, do these steps.

1. Release a chart with the class filters and the pad C API switch.
   Chart `0.1.0-rc.7` has both, so skip this step for that pin or a newer one.
2. Set the chart pin in the leaf.
3. Add `ops` to `apps/kustomization.yaml` of the leaf.
   Do this only after step 2. Without the new chart release, the public Traefik also serves `dagster.ops`, the cluster has two default IngressClasses, and the API calls the blocked read-write webserver.
4. Run `just padc-oidc <env>` again, so that Zitadel knows the callback of `dagster.ops.<domain>`.

The live proof on dev is in [#236](https://github.com/ceferonl/polder/issues/236#issuecomment-8043956341).
It ran on 2026-12-24 on Kubernetes 1.35.11, as an upgrade of an existing installation.

### Dev: temporary route through the demo project

Dev has a quota of one load balancer, and the public Traefik uses it ([#264](https://github.com/ceferonl/polder/issues/264)).
Dev therefore has no private load balancer of its own yet.
Until #278, the operator route of dev runs through a load balancer in `platform-demo`.
The OpenTofu root is `deploy/opentofu/ovhcloud/ops-lb/envs/dev`, with the state key `ops-lb/dev.tfstate`.

The route is this.

1. The laptop joins the mesh, and the mesh router replaces the source address with its own.
2. The mesh router connects to port 443 of the load balancer at `10.10.15.253`.
3. The load balancer sends the connection to NodePort `30444` of a node of dev.
4. The private Traefik on that node serves the request, and `oauth2-proxy` asks for a login.

The load balancer has size `SMALL`, no Floating IP and one TCP listener on port 443.
The listener allows the `/32` of the mesh router and `integration_range` (`allowed_cidrs`).
The mesh router brings the operators.
The nodes of `integration-dev` have their addresses in `integration_range`, and the monitoring agent there writes its metrics to dev.
Therefore these nodes can connect to every host on the private Traefik, such as `dagster.ops.<domain>` and `openmetadata.ops.<domain>`.
Each host keeps its own login or basic auth.
The NetworkPolicies of the namespace `integration` still block this address for the pods there, so `padd-netcheck` expects a time-out.
The range is in the code since #378, and the listener of dev already allows it.
A plan on 2026-12-25 showed no changes.
The pool uses TCP with ROUND_ROBIN, and its members are the nodes of dev.
The Service uses `externalTrafficPolicy: Local`.
Therefore only the node with the Traefik pod is `ONLINE`.
The other members show `ERROR`, and that is normal.
An apply without `mesh_router_private_ip` stops at a precondition.
A destroy works without it.

The dev patch `deploy/gitops/clusters/ovhcloud/dev/apps/ops/traefik-private-nodeport.yaml` changes the private Traefik for this route.
It sets the Service to NodePort `30444` with `externalTrafficPolicy: Local` and removes the web port.
It adds a NetworkPolicy through `extraObjects`.
The policy takes its CIDR from the key `ops-lb-source-cidr` of `srdp/srdp-chart-values`, which holds `integration_range`.
The dev leaf lists `ops`.

**Rights.**
These steps are step 1 of "Build it the first time".
The policy `platform-dev-apply-ops-lb` in `lakehouse/access` gives the apply account of dev 16 actions in `platform-demo`.
They are create, get, edit and delete for the load balancer, the listener, the pool and the member.
The list is the local `ops_lb_apply_actions` in `deploy/opentofu/ovhcloud/lakehouse/access/main.tf`.
The policy is off by default.
To turn it on, do these steps.

1. Set `TF_VAR_ops_lb_access=true` in `~/.config/platform/ovhcloud-dev.secrets`.
2. Make sure that `TF_VAR_integration_service_name` is set, because the switch needs it.
3. Run `just padc-access dev`.

**Build it the first time.**
All steps ran live on dev on 2026-12-24.
In that run, `apply -refresh-only` replaced step 2, because only the outputs had to change.
Pad C and pad D of dev must exist, and the mesh router must be on.
Do these steps in this order.

1. Turn on the policy with the steps under "Rights".
2. Run `just padc-apply dev`.
   If it ends with `Provider produced inconsistent result after apply` for the router, do steps 2 and 3 of "After a new mesh router".
3. Run `just padd-apply dev`, which writes the network outputs of demo.
4. Run `just ops-lb-apply dev`.
   Until step 10, expect no healthy member.
5. Run `just padc-secrets dev`, which writes `ops-lb-source-cidr`, `ops-lb-ip` and `mesh/routes`.
6. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns` and review the plan.
   If a change renames the DNS policy, follow [the rule for the DNS policy](#pad-c-build-and-remove-an-environment) instead.
   Expect a replace of `terraform_data.headscale_files`, which holds the new DNS record.
   Expect also a replace of `terraform_data.atlantis_env["nonprod/dev"]`, because step 1 changed `ovhcloud-dev.secrets`.
7. If the plan changes the hub, run `just padc-hub-apply`.
8. Run `just padc-use-kubeconfig dev` and `just padd-use-kubeconfig dev`.
9. Run `just padd-netcheck dev`.
10. Do the steps under "To add the layer to a leaf" for the dev leaf.
    The public Traefik needs the class filter of [#297](https://github.com/ceferonl/polder/issues/297) first.
    Chart `0.1.0-rc.7` and newer versions have the filter.
    The chart also points the API at the read-only Dagster webserver.
    Check that the arguments of the Deployment `srdp-traefik` contain `--providers.kubernetesingress.ingressClass=srdp-traefik`.
    Check that `DAGSTER_GRAPHQL_URL` of the Deployment `api` names `srdp-dagster-webserver-read-only`.
    Merge `ops` last, in a separate change.
11. Run `just padd-netcheck dev` again, which now checks the NodePort.

Step 4 can fail because another port in demo already has `10.10.15.253`.

1. Choose a free address in the integration pool.
2. Change `ops_lb_ip` in `deploy/opentofu/ovhcloud/lakehouse/envs/dev/mesh.tf` through a pull request.
   Change the tests that expect `10.10.15.253` in the same pull request.
3. Do "Build it the first time" again from step 2.

`just padd-down dev` needs `just ops-lb-down dev` first.
After the next `just padd-apply dev`, run `just ops-lb-apply dev` again.

**Recipes.**

- `just ops-lb-apply dev` shows the plan and then applies it with the APPLY account.
  There is no plan recipe, because the plan account has no extra rights.
- `just ops-lb-down dev` destroys the load balancer.
- `just padd-down dev` stops with `run just ops-lb-down dev first` while `ops-lb/dev.tfstate` has resources.
- `just padd-netcheck dev` finds the Service `srdp-traefik-private` by name and probes the node of the Traefik pod.
  It skips the NodePort check while the namespace `traefik-private` does not exist.
  It fails when that namespace exists and the Service has no NodePort for port 443.

**After a node change of dev.**
The members of the load balancer follow the nodes only at an apply.
Do these steps after each node change, such as an MKS upgrade or a node replacement.

1. Run `just padc-apply dev`.
   Expect the recipe to end without an error.
   It replaces the members of the public load balancer.
   If it also replaced the mesh router, do steps 2 to 5 of "After a new mesh router".
2. Run `just _padc-tofu dev PLAN output node_addresses`.
   Check that the list holds the addresses of the current nodes.
   If the list is old, do step 3 of "After a new mesh router".
3. Run `just ops-lb-apply dev`.

After step 1 the public route works again.
After step 3 the operator route works again.

The live run on 2026-12-24 replaced one node and moved the Traefik pod to the new node.
The operator route failed until step 3.
In that run the recipe ended with an `auto_assign_public_ip` error.
The router was not tainted after it, and it kept its address.

**Replace one node of dev.**
The delete of a node through the OVHcloud API also lowers `desiredNodes` of the node pool by one.
`just padc-apply dev` does not set that value back, because OpenTofu ignores it.

1. Delete the node with `DELETE /cloud/project/{serviceName}/kube/{kubeId}/node/{nodeId}`.
2. Set `desiredNodes` back to 2 with `PUT /cloud/project/{serviceName}/kube/{kubeId}/nodepool/{nodePoolId}`.
3. Wait until the new node is `Ready`.
   This took about 3 minutes in the live run.
4. Do the steps under "After a node change of dev".

**After a new mesh router.**
A new mesh router has a new private address.
A [rename](#pad-c-rename-a-cloud-resource) also replaces the router.
In a rename, follow the steps of that section.
Do not use the steps below then, because steps 1 and 4 apply a full plan.
The listener allows the old address until `ops-lb-apply` reads the new one.

1. Run `just padc-apply dev`.
2. If it ends with `Provider produced inconsistent result after apply` for the router, untaint the router.
   [The mesh page](11-operator-mesh.md#recover-a-router-that-did-not-join) describes how.
3. After that error, run `just _padc-tofu dev APPLY apply -refresh-only -input=false -auto-approve`.
4. Run `just ops-lb-apply dev`.
5. Check that the plan shows the new `/32` in `allowed_cidrs`, next to `integration_range`.

Do not skip step 3.
After the error, the pad C state keeps the old `mesh_router_private_ip`.
`ops-lb-apply` then reads the old address and exits green, while the listener blocks the new router.
The output `node_addresses` can be stale in the same way.

**Roll back.**

1. Remove `ops` from the dev leaf.
2. Run `just ops-lb-down dev`.
3. Set `TF_VAR_ops_lb_access` to `false` and run `just padc-access dev`.

## Pad C: rename a cloud resource

The provider renames a resource in place, but its plan shows the `id` as `known after apply`.
Each dependent resource then looks like a replacement in a full plan.
This includes the cluster, the node pool, the subnet and the load balancer.

**Warning:** never apply such a full plan, because it deletes the cluster.
The plan guard stops a recipe or an Atlantis apply when its plan replaces a protected object, such as the cluster ([#483](https://github.com/ceferonl/polder/issues/483)).
The separate steps of this section use `-target` and run outside the plan guard.
Read each saved plan yourself before you apply it.

The plan guard does not stop the replacement of other types, such as the gateway or the node pool.
Therefore these commands can still apply a false replacement of those types.
Do not use them until the full plan of each root shows `No changes`.
This is also true when another section or page tells you to run one of them.

- `just padc-up <env>`
- `just padc-apply <env>`, because its first pass also takes the network and the cluster
- `just padd-apply <env>`
- `just ops-lb-apply dev`
- `atlantis apply` and `atlantis-prod apply` in a comment on a pull request

The workflow `Atlantis plan` posts `atlantis plan` by itself on a pull request that changes a name.
That plan changes nothing, so you can leave it there.

These facts come from the live run of 2026-12-25.
The commands with a check are newer, and only offline tests cover them.

### Order

Rename one resource in each step, in this order.

| Root | Recipe | Order of the `-target` addresses |
|:---|:---|:---|
| `lakehouse/envs/<env>` | `just _padc-tofu <env> APPLY` | 1. `module.network.ovh_cloud_network_private_vrack.this`<br>2. `module.network.ovh_cloud_network_private_vrack_subnet.this`<br>3. `module.network.ovh_cloud_gateway.this`<br>4. `module.public_lb.ovh_cloud_floating_ip.this`<br>5. `module.public_lb.ovh_cloud_loadbalancer.this`<br>6. `module.cluster.ovh_cloud_project_kube.this`<br>7. `module.cluster.ovh_cloud_project_kube_nodepool.this`, then `module.public_lb.ovh_cloud_loadbalancer_pool.this`<br>8. `module.public_lb.ovh_cloud_loadbalancer_listener.this`<br>9. `module.postgres.ovh_cloud_project_database.this` |
| `integration/envs/<env>` | `just _padd-tofu <env> APPLY` | 1. `ovh_cloud_network_private_vrack.integration` (dev only)<br>2. `ovh_cloud_network_private_vrack_subnet.integration`<br>3. `ovh_cloud_gateway.integration`<br>4. `module.cluster.ovh_cloud_project_kube.this` |
| `ops-lb/envs/dev` | `just _ops-lb-tofu dev APPLY` | 1. `ovh_cloud_loadbalancer.this`<br>2. `ovh_cloud_loadbalancer_pool.this`<br>3. `ovh_cloud_loadbalancer_listener.this` and `ovh_cloud_loadbalancer_pool_member.this` |

The root `ops-lb` exists only for dev.
Do it after the mesh router step of `lakehouse`, because its listener names the `/32` of the router.

Give each address without an index, so that the step covers all instances.
`just` drops the quotes of an address such as `-target='x["80"]'`.

### Before the first step

1. Before you change a name, make a full plan of each root.
   Use `just padc-plan <env>`, `just padd-plan <env>` and, for dev, `just _ops-lb-tofu dev APPLY plan -input=false`.
   Continue only when each plan shows `No changes`.
   After a node change, for example, a plan creates pool members, and the check of "Each step" refuses that.
2. Run the recipes from the repo root, on your own machine.
3. Save the IDs of the network, subnet, gateway, cluster and load balancer of each root with the command below.
   Use the recipe and the account of the root.

| Root | Recipe and account |
|:---|:---|
| `lakehouse/envs/<env>` | `just _padc-tofu <env> PLAN` |
| `integration/envs/<env>` | `just _padd-tofu <env> PLAN` |
| `ops-lb/envs/dev` | `just _ops-lb-tofu dev APPLY` |

The S3 key of the plan account cannot read `ops-lb/dev.tfstate`.
Therefore `ops-lb` needs `APPLY` here, although the command only reads.

```bash
just _padc-tofu <env> PLAN show -json | jq -r '.values.root_module | recurse(.child_modules[]?) | .resources[]?
  | select(.type | test("^ovh_cloud_(network_private_vrack(_subnet)?|gateway|loadbalancer|project_kube)$"))
  | "\(.address) \(.values.id)"'
```

### Each step

The first block makes a plan of one address and checks it.
The second block checks the same plan file again and applies it.
Run the blocks one at a time, because you read the plan between them.

#### Plan one address

Set `tf` to the recipe of the root in the table of [Order](#order).
Give one `-target` for each address, when a step names two addresses together.

```bash
umask 077
tf=(just _padc-tofu <env> APPLY)
dir=$(mktemp -d)
"${tf[@]}" plan -input=false -target=<address> -out="$dir/plan.tfplan" &&
  "${tf[@]}" show -json "$dir/plan.tfplan" | jq -er '
    (.resource_changes[] | select(.change.actions != ["no-op"]) | "\(.address) \(.change.actions | join(","))"),
    (if [.resource_changes[].change.actions] - [["no-op"], ["read"], ["update"]] == []
     then "check: ok"
     else error("STOP, the plan creates, deletes or replaces a resource") end)' ||
  { rm -rf "$dir"; false; }
```

The directory is private, because a saved plan holds secrets.
The check fails on each action other than `update`, `no-op` and `read`.
The block then removes the plan and ends with an error.

1. Stop if the block does not end with `check: ok`.
2. Read the lines above `check: ok`.
   Stop if a line names an address that you did not give.
3. Read the plan itself.
   Stop if it changes something other than the name.
   Only the listener of `ops-lb` also gets another value, as [Mesh router](#mesh-router) describes.

If you stop after `check: ok`, run `rm -rf "$dir"`.

#### Apply the checked plan

Run this block in the same shell.

```bash
"${tf[@]}" show -json "$dir/plan.tfplan" | jq -er '
    (.resource_changes[] | select(.change.actions != ["no-op"]) | "\(.address) \(.change.actions | join(","))"),
    (if [.resource_changes[].change.actions] - [["no-op"], ["read"], ["update"]] == []
     then "check: ok"
     else error("STOP, the plan creates, deletes or replaces a resource") end)' &&
  "${tf[@]}" apply -input=false "$dir/plan.tfplan"
rm -rf "$dir"
```

Then run the first block again with the same address.
Expect no lines above `check: ok`.
Run `rm -rf "$dir"` after it.

#### When the check stops

1. Do not apply the plan in another way.
2. If a line holds only `create`, the API probably answered 404 for an object that exists (#261).
   Wait a few minutes and run the first block again.
3. If a line holds `delete`, check the address that you gave.
   Check also that you did each earlier address in the table.
4. If the check stops again, stop the rename and find the cause.

### Check after each step

1. Run the command of "Before the first step" again.
2. Compare the IDs with the saved IDs.
3. Run `just padc-use-kubeconfig <env>`, or `just padd-use-kubeconfig <env>` for `integration`.
4. Run `kubectl get nodes` with that kubeconfig.
5. Stop if an ID is missing or differs, or if a node is not `Ready`.

### The rest of each root

A plan with `-target` does not show the resources that depend on the address.
Only a full plan shows that no false replacement is left.

1. After the last address, run the first block of "Each step" for the whole root.
   Change only the option `-target=<address>`.
    - In `lakehouse`, put `-exclude=module.mesh_router` in its place.
    - In `integration` and `ops-lb`, leave the option out.
2. If the block ends with `check: ok`, read the plan.
   Here it can hold more than one address.
3. Run the second block of "Each step".
4. Run the first block again in the same way.
   Expect no lines above `check: ok`.
   Run `rm -rf "$dir"` after it.

### Mesh router

The rename changes the `cloud_init` of the mesh router, so OpenTofu replaces the router.
Do this as the last, separate step of `lakehouse`.
Skip this section when the environment has no mesh router.

This step has its own check.
The check accepts only a replace of `module.mesh_router[0].ovh_cloud_instance.this` and `module.mesh_router[0].terraform_data.cloud_init`.

```bash
umask 077
tf=(just _padc-tofu <env> APPLY)
dir=$(mktemp -d)
"${tf[@]}" plan -input=false -target=module.mesh_router -out="$dir/plan.tfplan" &&
  "${tf[@]}" show -json "$dir/plan.tfplan" | jq -er '
    (.resource_changes[] | select(.change.actions != ["no-op"]) | "\(.address) \(.change.actions | join(","))"),
    (if [.resource_changes[] | select(.change.actions != ["no-op"] and .change.actions != ["read"]) | [.address, .change.actions]]
        - [["module.mesh_router[0].ovh_cloud_instance.this", ["delete", "create"]],
           ["module.mesh_router[0].terraform_data.cloud_init", ["delete", "create"]]] == []
     then "check: ok"
     else error("STOP, the plan changes more than the mesh router") end)' ||
  { rm -rf "$dir"; false; }
```

Stop if the block does not end with `check: ok`, and follow "When the check stops".
Otherwise, read the plan and run this block in the same shell.

```bash
"${tf[@]}" show -json "$dir/plan.tfplan" | jq -er '
    (.resource_changes[] | select(.change.actions != ["no-op"]) | "\(.address) \(.change.actions | join(","))"),
    (if [.resource_changes[] | select(.change.actions != ["no-op"] and .change.actions != ["read"]) | [.address, .change.actions]]
        - [["module.mesh_router[0].ovh_cloud_instance.this", ["delete", "create"]],
           ["module.mesh_router[0].terraform_data.cloud_init", ["delete", "create"]]] == []
     then "check: ok"
     else error("STOP, the plan changes more than the mesh router") end)' &&
  "${tf[@]}" apply -input=false "$dir/plan.tfplan"
rm -rf "$dir"
```

Then do these steps.
Do not follow "After a new mesh router" here, because it runs `just padc-apply dev` and `just ops-lb-apply dev`.

1. If the apply ended with `No valid host was found`, OVHcloud has no capacity for the router.
   Run the first block of this section again later.
2. Run `headscale nodes list` on the Headscale VM, and check that the new router is online.
3. If the apply ended with `Provider produced inconsistent result after apply` for the router, OpenTofu marked the router as tainted.
   Run `just _padc-tofu <env> APPLY untaint 'module.mesh_router[0].ovh_cloud_instance.this'`.
4. After that error, also run `just _padc-tofu <env> APPLY apply -refresh-only -input=false -auto-approve`.
   This command changes only the state, and it writes the new router address to the outputs.
5. Run `just _padc-tofu <env> PLAN output mesh_router_private_ip`.
   Compare it with the address of the new router in the OVHcloud console.
   If the two addresses differ, do step 4.
6. Delete the old node of the router with `headscale nodes delete --identifier <node-id>`.
7. Do the steps of "Check after each step".
8. Make a full plan with `just padc-plan <env>`.
   Expect `No changes`.
   If the plan shows a change, follow "The rest of each root" without `-exclude`.
9. For dev, do the three `ops-lb` steps in the table of [Order](#order), each as in "Each step".
   In the plan of the listener, check that `allowed_cidrs` holds the `/32` of the new router, next to `integration_range`.
   Then do "The rest of each root" for `ops-lb`.

On dev, the operator route does not work between the replacement of the router and the apply of the listener.

### Display name of an OKMS domain

A new `display_name` of `ovh_okms` needs more actions on the domain than other changes.
Give the temporary admin policy of `just padc-access <env>` these actions on the domain.

- `okms:apiovh:resource/update`
- `okms:apiovh:services/get`
- `okms:apiovh:services/edit`

The last two actions are necessary only for a rename.
Without them, the provider gives a 404 `Service not found`.

## Pad C: change the domain

This runbook moves the hostnames of path C to `<env>.platform.cefero.nl` ([#358](https://github.com/ceferonl/polder/issues/358)).
The change happens during the rebuild of dev in [#387](https://github.com/ceferonl/polder/issues/387).
Only dev exists, so the steps cover dev and the hub.

**Warning:** remove dev before you merge the pull request of #358.
Flux applies `main` directly, so a merge changes a running dev immediately.

Nobody has tested this procedure live.
If dev must keep running, do not use this runbook as it is.
Extend it first with section 6.3 of the [design](specs/2026-12-24-issue-356-live-namen-en-hostnamen-design.md).

Open this page at the commit of the pull request of #358, and keep that copy open until the end.
Before the pull request exists, use the last commit of its branch.
A checkout of the old `main` does not have this section, and a revert removes it from `main`.

### Before you start

1. Run `dig +short NS platform.cefero.nl`.
   It must show `dns17.ovh.net.` and `ns17.ovh.net.`.
2. Check in the OVHcloud console that the three new environment zones exist.
   They are `dev.platform.cefero.nl`, `stage.platform.cefero.nl` and `prod.platform.cefero.nl`.
3. Check that the app registration in Entra has the two redirect URIs of dev on the new domain.
   The [Entra reference](reference/zitadel-entra.md#entra-instellen) gives their form.
   Keep the old redirect URIs.
4. Put a temporary hub key in `~/.config/platform/ovhcloud-hub.secrets`.
   Give it the rights from `deploy/opentofu/ovhcloud/lakehouse/hub/secrets.sh.example`, which include `iam/policy/edit`.
   Give it the zone rights on these eight zones.
    - `platform.cefero.nl` and its three environment zones
    - `demo-platform.eu` and the three old environment zones
5. Write down the old value of `TF_VAR_mesh_login_server` in `~/.config/platform/ovhcloud-dev.secrets`.
6. Write down the old webhook URL of the GitHub App `platform-atlantis-nonprod`.
7. Use a checkout of `main` from before the merge.
   Do steps 1 to 4 of [Close break-glass](11-operator-mesh.md#close-break-glass), which add `probe` to the mesh.
   Keep `probe` until the end of [Check dev](#check-dev).
8. Check the age of the mesh keys of the dev router and the Atlantis VM.
   Each key is valid for 2160 hours, which is 90 days, and both VMs log in again with their key.
   The date of each file shows when the recipe made the key.

   ```bash
   ls -l ~/.config/platform/ovhcloud-padc-router-dev.key ~/.config/platform/ovhcloud-padc-atlantis-nonprod.key
   ```

   If a key expires before the end of the rebuild, make a new one.
    - For the router, do steps 2 to 6 of [Make a new router key](11-operator-mesh.md#make-a-new-router-key) for dev.
    - For Atlantis, do the steps of [Make a new Atlantis mesh key](11-operator-mesh.md#make-a-new-atlantis-mesh-key) for `nonprod`.
9. Film the running old dev for the demo video of [#387](https://github.com/ceferonl/polder/issues/387).
   You cannot film it after the destroy.
10. Measure the old dev, so that you can compare it with the new dev.
    - Call `/persons` with a valid token, and write down the status code.
    - Write down the number of rows of each table after two runs of `chain_schedule`.
    - Run `just padc-mesh-probe dev`, and write down the result.

Without rights on the old dev zone, the provider reads the old Atlantis record as absent.
The plan guard then refuses the hub plan.

### Remove dev with the old names

Use the checkout of `main` from before the merge for all these steps.
The recipes then use the old zone, and Atlantis still listens on its old hostname.
Both clusters refuse direct traffic, so the first steps open break-glass.

1. [Open break-glass](11-operator-mesh.md#open-break-glass) on the data cluster of dev.
2. Save a plan that opens break-glass on the integration cluster.
   This step was not tested live.

   ```bash
   f="$HOME/.config/platform/ovhcloud-padd-dev-access"
   (umask 077; just _padd-tofu dev APPLY plan -input=false -target=module.cluster -out="$f.tfplan")
   ```

3. [Apply the saved access plan](11-operator-mesh.md#apply-a-saved-access-plan), with `_padd-tofu` instead of `_padc-tofu`.
4. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns`.
   Check that the plan changes only the [expected addresses](11-operator-mesh.md#expected-addresses-in-the-hub-plan).
5. Run `just padc-hub-apply`.
   Without this step, an Atlantis apply can close the access again.
6. Run `just padc-use-kubeconfig dev`, and then `just padd-use-kubeconfig dev`.
7. Run `just padc-check-openmetadata dev`, and write down the result.
8. Run `just ops-lb-down dev`.
   The recipe `padd-down` stops while the ops load balancer exists.
9. Run `just padd-down dev`.
   It also removes Kafka and the path `integration/api-address`.
10. Set `TF_VAR_integration_api=false` in `~/.config/platform/ovhcloud-dev.secrets`.
11. Run `just padc-apply dev`, and then `just padc-secrets dev`.
    If the apply ends with an error for the mesh router, use [the dev route section](#dev-temporary-route-through-the-demo-project).
    Do steps 2 and 3 of "After a new mesh router" there, before you run `just padc-secrets dev`.
12. Do steps 4 and 5 again, so that Atlantis also gets `TF_VAR_integration_api=false`.
    The plan can also replace `terraform_data.headscale_files`, because the routes of dev can change.
13. Run `just padc-down dev`.
14. Do steps 1 to 5 of [Destroy through Atlantis](#destroy-through-atlantis).
    Leave the file `DESTROY` on `main`.

**Caution:** do not skip step 12.
Without it, the destroy plan of Atlantis fails on the absent secret after `padc-down` emptied the lake bucket.

### Change the hub

**Warning:** the agent that works on #358 merges a green pull request without a question.
Do not open the pull request before the destroy of dev is complete.

1. Open the pull request of #358.
   Do not apply a plan that Atlantis posts on it.
2. Wait for the merge.
   Use a checkout of the new `main` from here.
3. Set `TF_VAR_mesh_login_server=https://mesh.platform.cefero.nl` in `~/.config/platform/ovhcloud-dev.secrets`.
4. Log in to the Atlantis VM with `ssh -i ~/.config/platform/padc-hub-ssh debian@<atlantis-ip>`.
   The output `atlantis_public_ips` of `hub/` holds the address.
5. Run `sudo tailscale logout` on that VM.
   The hub apply skips the join of a VM that is still logged in.
6. Run `just padc-hub-plan` without `-exclude`, because `ovh_iam_policy.dns` must change.
7. Compare the plan with this table.
   Stop at any other address, and always stop at a change of `ovh_cloud_instance`.
   After a stop, run `rm ~/.config/platform/ovhcloud-padc-hub.tfplan`.

   | Action | Address |
   |:---|:---|
   | Replace | `ovh_domain_zone_record.env_delegation` (six) |
   | Replace | `ovh_domain_zone_record.mesh` |
   | Replace | `ovh_domain_zone_record.atlantis["nonprod"]` |
   | Replace | `terraform_data.headscale_files` |
   | Replace | `terraform_data.atlantis_files["nonprod"]` |
   | Replace | `terraform_data.atlantis_env["nonprod/dev"]` |
   | Replace | `terraform_data.atlantis_mesh["nonprod"]` |
   | Update | `ovh_iam_policy.dns` (three) |
   | Update | `ovh_iam_policy.atlantis_dns["nonprod"]` |
   | Update of the description | `ovh_me_api_oauth2_client.dns` (three) |
   | Update of the description | `ovh_me_api_oauth2_client.atlantis_dns["nonprod"]` |

8. Run `just padc-hub-apply`.
   The mesh join waits at most 120 seconds.
   If it fails, check the DNS record of the login server.

   ```bash
   dig +short mesh.platform.cefero.nl
   ```

   Repeat the command until it shows the address in the output `mesh_public_ip` of `hub/`.
   Then do steps 6 to 8 again.
   The new plan holds only the addresses that are left.
   If the join fails again while the DNS is correct, the certificate can be the cause.
9. Run `just padc-dns-key-check`.
   It must exit with code 0.
10. Check that the new names resolve.
    Repeat the commands until the first shows two name servers and the second shows an address.

    ```bash
    dig +short NS dev.platform.cefero.nl
    dig +short atlantis.dev.platform.cefero.nl
    ```

11. Log in to the Atlantis VM as in step 4, and show the issuer of its certificate.
    Port 443 is open only to GitHub, so run the command on the VM.

    ```bash
    openssl s_client -connect 127.0.0.1:443 -servername atlantis.dev.platform.cefero.nl </dev/null 2>/dev/null |
      openssl x509 -noout -issuer
    ```

    The issuer must be `Let's Encrypt`.
    If it is `TRAEFIK DEFAULT CERT`, Traefik asked for the certificate before the DNS or the rights worked.
    Then do these steps on the VM.

    1. Run `sudo journalctl -u traefik --since "1 hour ago" | grep -i acme`, and read the error.
       If it shows `rateLimited`, wait until the time after `retry after`.
    2. Run `sudo systemctl restart traefik` one time.
    3. Wait one minute, and show the issuer again.
    4. If the issuer is still wrong, read the new ACME error with the command of the first step.
       Do not restart Traefik again before you know the cause.

12. Run `headscale nodes list` on the Headscale VM.
    If it shows an old, offline node `atlantis-nonprod`, remove that node.
    Use the steps for the old node in [Build and remove an environment](#pad-c-build-and-remove-an-environment).
13. Set the webhook URL of the GitHub App `platform-atlantis-nonprod` to `https://atlantis.dev.platform.cefero.nl/events`.
    The App for prod follows in [#279](https://github.com/ceferonl/polder/issues/279).
14. Run `just padc-atlantis-probe nonprod`.

### Build dev with the new names

`just padc-up dev` does not wait for the secrets in [Secrets that come later](#secrets-that-come-later).
It prints the name of each one that is not ready.
Nobody has tested the recipe live on a new dev.
The steps below do the same work one by one.

1. Open the pull request that removes `DESTROY`, as step 6 of [Destroy through Atlantis](#destroy-through-atlantis) describes.
2. Check that Atlantis answers on that pull request.
   Its plan can fail, because the cluster does not exist.
   Each answer shows that the new webhook URL works.
3. Merge the pull request without an apply, and update your checkout of `main`.
4. Run `just padc-apply dev`.
   If the apply ends with an error for the mesh router, use [the dev route section](#dev-temporary-route-through-the-demo-project).
   Do steps 2 and 3 of "After a new mesh router" there, before step 5.
5. Run `just padc-use-kubeconfig dev`.
6. Run `just padc-secrets dev`.
7. Run `just padd-apply dev`, and then `just padd-use-kubeconfig dev`.
   The leaf `integration-dev` already has the ID of its Secret Manager domain.
8. Set `TF_VAR_integration_api=true` in `~/.config/platform/ovhcloud-dev.secrets`.
   Steps 8 to 11 follow [Order after path D](11-operator-mesh.md#order-after-path-d).
9. Run `just padc-apply dev`, and then `just padc-secrets dev`.
   If the apply ends with an error for the mesh router, use [the dev route section](#dev-temporary-route-through-the-demo-project).
   Do steps 2 and 3 of "After a new mesh router" there, before you run `just padc-secrets dev`.
10. Run `just padc-hub-plan`.
    Check that the plan changes only `terraform_data.headscale_files` and `terraform_data.atlantis_env["nonprod/dev"]`.
11. Run `just padc-hub-apply`.
12. Delete each old, offline node `router-dev`, as step 8 of [Make a new router key](11-operator-mesh.md#make-a-new-router-key) describes.
    The mesh probe reads the first node with the tag `tag:router-dev`, which can be an old node.
13. Let External Secrets read each path again.

    ```bash
    export KUBECONFIG="$HOME/.config/platform/kubeconfig-padc-dev.yaml"
    kubectl annotate externalsecrets.external-secrets.io --all --all-namespaces \
      "force-sync=$(date +%s)" --overwrite
    kubectl get externalsecrets.external-secrets.io --all-namespaces
    ```

    Repeat the last command until each ExternalSecret is ready.
    Ignore `srdp-oauth2-proxy`.
    While Kafka is off, also ignore the names that start with `kafka-`.
14. Reconcile each HelmRelease with a reset, because a release can hold values from before step 6.

    ```bash
    stamp="$(date +%s)"
    kubectl annotate helmreleases.helm.toolkit.fluxcd.io --all --all-namespaces \
      "reconcile.fluxcd.io/requestedAt=$stamp" "reconcile.fluxcd.io/resetAt=$stamp" --overwrite
    kubectl get helmreleases.helm.toolkit.fluxcd.io --all-namespaces
    ```

    Repeat the last command until each HelmRelease is ready.
15. Run `just padc-oidc dev`.
16. Run `just padc-openmetadata-setup dev`.
17. Run `just padd-secrets dev`.
18. Refresh the ExternalSecret of UC3 on the integration cluster.
    Step 15 wrote a new client for UC3, and External Secrets reads it only every hour.

    ```bash
    kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n integration \
      annotate externalsecrets.external-secrets.io integration-uc3 "force-sync=$(date +%s)" --overwrite
    ```

19. Run `just ops-lb-apply dev`.
20. Run `just padd-netcheck dev`.
21. If you need Kafka, follow [Turn on Kafka](#turn-on-kafka).

### Check dev

Do steps 1 to 8 before you close break-glass.
Compare the results with the measurements of the old dev.

1. Join your own laptop to the mesh with the steps of [Join the laptops again](#join-the-laptops-again).
   Steps 5 and 10 need the mesh, and the old login server no longer exists.
2. Run the Entra check with the project ID of the new Zitadel.

   ```bash
   SRDP_PROJECT_ID="$(kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml -n srdp \
     get configmap srdp-oeapi -o jsonpath='{.data.project-id}')" just entra-check dev
   ```

3. Call `https://api.dev.platform.cefero.nl/persons`.
   It must answer 401 without a token and 200 with a valid token.
4. Check that `gateway.dev.platform.cefero.nl` and `portal.dev.platform.cefero.nl` have a valid certificate.
   If not, follow [the steps for the default certificate](#if-the-certificate-is-traefik-default-cert).
5. Do the steps of [Check each target](#check-each-target).
   With a separate `tailscaled`, add `--socks5 localhost:<port>` to each `curl` command.
   Check that Prometheus gets new metrics of `integration-dev` through remote write.
6. Wait for two runs of `chain_schedule`, and compare the number of rows of each table.
7. Run `just padc-check-openmetadata dev`.
8. Open a test pull request that changes a `.tf` file in `envs/dev`.
   Check that Atlantis posts a plan, and close the pull request without an apply.
9. Do steps 5 to 12 of [Close break-glass](11-operator-mesh.md#close-break-glass).
   They run `just padc-mesh-probe dev` before and after the change.
10. [Close break-glass of the integration cluster](11-operator-mesh.md#close-break-glass-of-the-integration-cluster).
11. [Remove `probe` from the mesh](11-operator-mesh.md#remove-probe-from-the-mesh).
    This hub apply also gives Atlantis the empty `TF_VAR_break_glass_cidr`.

### Join the laptops again

Do these steps for each other operator.
You joined your own laptop in step 1 of [Check dev](#check-dev).

1. Make a new key with steps 2 to 4 of [Join the mesh](11-operator-mesh.md#join-the-mesh).
   The user still exists in Headscale.
2. The operator runs `tailscale logout`.
3. The operator does steps 5 to 8 of [Join the mesh](11-operator-mesh.md#join-the-mesh).
   The login server is `https://mesh.platform.cefero.nl`.
4. Run `headscale nodes list`, and delete the old node of the laptop if it is still there.

If the laptop is in another tailnet, use [a separate `tailscaled`](11-operator-mesh.md#use-a-separate-tailscaled) for these commands.

### Go back

Keep the old zones and the old redirect URIs until each check of [Check dev](#check-dev) succeeds.
Old links get no redirect.

Before the hub apply of [Change the hub](#change-the-hub), do these steps.

1. Revert the pull request of #358 on `main`, and use a checkout of that `main`.
2. Restore the old value of `TF_VAR_mesh_login_server`.
3. If you already logged out the Atlantis VM, join it again with this plan and `just padc-hub-apply`.

   ```bash
   just padc-hub-plan '-replace=terraform_data.atlantis_mesh[\"nonprod\"]' -exclude=ovh_iam_policy.dns
   ```

4. Build dev with the steps of [Build dev with the new names](#build-dev-with-the-new-names).
   The recipes then use the old names.
5. Do steps 2 to 11 of [Check dev](#check-dev) with the old host names.
   They close break-glass and remove `probe`.
   If `probe` is not in the mesh, first do steps 1 to 4 of [Close break-glass](11-operator-mesh.md#close-break-glass).

After the hub apply, do these steps in this order.

1. If any part of dev exists with the new names, do [Remove dev with the old names](#remove-dev-with-the-old-names) again.
   Use the checkout with the new names for it.
   Flux applies the revert directly, so dev must be gone before the revert.
   Break-glass is open until step 9 of [Check dev](#check-dev) for the data cluster, and until step 10 for the integration cluster.
   The access plan of an open cluster is empty, and [Apply a saved access plan](11-operator-mesh.md#apply-a-saved-access-plan) stops at an empty plan.
   Therefore, change the steps of [Remove dev with the old names](#remove-dev-with-the-old-names) in this way.
    - Skip step 1 if the data cluster is already open or does not exist.
    - Skip steps 2 and 3 if the integration cluster is already open or does not exist.
    - Skip steps 4 and 5 if you skipped steps 1 to 3.
      Step 12 still does them.
    - In step 6, skip the recipe of a cluster that does not exist.
    - Skip step 7, because a half-built dev can have no metadata to check.
    - Step 11 first builds the missing parts of a half-built data cluster, because `just padc-down dev` needs them.
2. Revert the pull request of #358 on `main`, and use a checkout of that `main`.
3. Restore the old value of `TF_VAR_mesh_login_server`.
4. Run `sudo tailscale logout` on the Atlantis VM.
5. Run `just padc-hub-plan` without `-exclude`.
   Expect the same addresses as in [Change the hub](#change-the-hub).
6. Run `just padc-hub-apply`.
7. Run `just padc-dns-key-check`.
   It must exit with code 0.
8. Do steps 10 and 11 of [Change the hub](#change-the-hub) with the old host names.
   They check the DNS and the certificate of Atlantis.
9. Do step 12 of [Change the hub](#change-the-hub), which removes an old node `atlantis-nonprod`.
10. Restore the old webhook URL of the GitHub App.
11. Run `just padc-atlantis-probe nonprod`.
12. Build dev with the steps of [Build dev with the new names](#build-dev-with-the-new-names).
    The recipes then use the old names.
13. Do the steps of [Join the laptops again](#join-the-laptops-again) for each laptop, also your own, with the old login server.
14. Do steps 2 to 11 of [Check dev](#check-dev) with the old host names.
    They close break-glass and remove `probe`.
    If `probe` is not in the mesh, first do steps 1 to 4 of [Close break-glass](11-operator-mesh.md#close-break-glass).

### Clean up

The maintainer does these steps after each check succeeds.

1. Remove the old redirect URIs in Entra.
2. Remove the six zones with the old label in the OVHcloud console.
   Three are under `demo-platform.eu`, and three are under `platform.cefero.nl`.
   Keep the zones without the old label.
3. Delete the service account of the temporary hub key.

Keep `demo-platform.eu` until [#425](https://github.com/ceferonl/polder/issues/425).

## Pad C: monitoring on dev

Dev runs the monitoring ([#378](https://github.com/ceferonl/polder/issues/378)).
The dev leaf lists the component, and the Flux Kustomization `monitoring` applies the folder of `integration-dev`.
Dev pins chart `0.1.0-rc.14`, which has the monitoring and the alerts.

This state was measured on 2026-12-25, before the pin moved to `0.1.0-rc.13` and then to `0.1.0-rc.14`.

- Both clusters ran Kubernetes v1.35.11.
- Dev ran `srdp-chart` `0.1.0-rc.12`, and `integration-dev` ran `integration-chart` `0.1.0-rc.9`.
- The monitoring was a fresh install, and the release `srdp` was an upgrade.
- All 15 targets had `up` = 1, also after the restart of Prometheus, Loki, Alloy and Grafana at 17:06 UTC.
- All ExternalSecrets of the monitoring were synced, 5 on dev and 3 on `integration-dev`.
- Loki had the logs of each running pod of `srdp`.
- `/grafana/` without a cookie answered HTTP 302 to the login.
- From a pod on `integration-dev`, remote write without a password answered HTTP 401.
- From that pod, `/api/v1/query` on the metrics host answered HTTP 404.
- A pod in the namespace `default` got a time-out on Prometheus and on Loki.

Memory was measured from 17:08 to 18:15 UTC, with a sample every 30 seconds.
Each node has 5912Mi for pods, and the limit is 85% of it (5025Mi).

| Node | Median memory | Share |
|:---|:---|:---|
| dev, with the search index | 4233Mi | 72% |
| dev, with the monitoring pods and the OpenMetadata server | 4755Mi | 80% |
| `integration-dev` | 3135Mi | 53% |

The memory of the node with the search index passes 85% for a short time when Dagster runs overlap.
This happened in 2 of 135 samples, at 17:12 UTC (5065Mi) and 18:12 UTC (5048Mi), and it can happen again each hour.
The other dev node had a maximum of 4887Mi (83%).
No node had memory pressure or disk pressure, and no pod was evicted or `Pending`.

[Some panels have no data](#panels-without-data).

### Parts

The chart runs the monitoring of the platform in the namespace `srdp`, without a ClusterRole.
The operator part runs in the namespace `monitoring` and reads the nodes.
[ADR 0017](adr/0017-core-platform-and-reference-deployments.md) gives this boundary.

| Part | Source | Cluster |
|:---|:---|:---|
| Prometheus, Loki, Alloy and Grafana | the chart, with `monitoring.enabled` | dev |
| `monitoring-postgres-exporter` | the chart, with `monitoring.postgresExporter.enabled` | dev |
| `monitoring-agent`, a Prometheus in agent mode | `deploy/gitops/monitoring/base` | dev and `integration-dev` |
| `node-exporter`, one pod on each node | `deploy/gitops/monitoring/base` | dev and `integration-dev` |

Prometheus, Loki, Alloy and Grafana prefer a node without the search index of OpenMetadata.
The node of the search index has little free memory.
When there is no other node, the four pods start on the same node as the search index.
On 2026-12-25, the four pods ran on the node without the search index.
OpenMetadata was Ready at that time.

The Kustomize component `deploy/gitops/clusters/ovhcloud/dev/apps/monitoring` sets the chart values of dev.
It also adds the secrets, the write route, the NetworkPolicies and the agent of dev.
The folder `deploy/gitops/clusters/ovhcloud/integration-dev/monitoring` holds the agent of the integration cluster.

The chart has these values for monitoring.

| Value | Default | Effect |
|:---|:---|:---|
| `monitoring.<part>.resources` | requests and limits for CPU and memory | Sets the resources of `prometheus`, `loki`, `alloy`, `grafana` or `postgresExporter`. |
| `monitoring.prometheus.remoteWriteReceiver` | `false` | Lets Prometheus accept metrics on `/api/v1/write`. |
| `monitoring.prometheus.alertGroups` | `[]` | Gives Prometheus rule groups with [alerts](#alerts). |
| `monitoring.postgresExporter.enabled` | `false` | Runs postgres-exporter for an external Postgres. |
| `monitoring.postgresExporter.pgMonitor` | `true` | Makes the role `monitoring` a member of `pg_monitor`. |

Dev raises the memory limit of Alloy to 256Mi and of Grafana to 512Mi.
Each of the two used more than 80% of the limit of the chart.
Dev first gave Alloy 192Mi.
Alloy then used 147 to 183Mi for more than an hour.
With 256Mi, Alloy had a median of 209Mi (82%) and a maximum of 224Mi (88%) over three hours on 2026-12-25.
A large part of this memory comes from finished Dagster runs, as [Finished Dagster runs](#finished-dagster-runs) describes.

The chart refuses `monitoring.postgresExporter.enabled` together with `zitadel-db.enabled`.
For the bundled Postgres, set `zitadel-db.metrics.enabled` instead.
With the exporter on, `srdp-setup` creates the role `monitoring`.
With `pgMonitor` on `true`, it also makes this role a member of `pg_monitor`.
Restart the Deployment `monitoring-prometheus` after you turn on the exporter in a running installation.
Prometheus does not reload its configuration by itself.

Grafana has the three dashboards of Compose and the dashboard "SRDP logs per pod".
It runs on `/grafana` of the platform domain, behind the login of the platform.

### Postgres metrics on OVHcloud

On the managed Postgres of OVHcloud, `avnadmin` cannot give `pg_monitor` to another role.
With `monitoring.postgresExporter.pgMonitor` on `false`, `srdp-setup` creates the role `monitoring` without that membership.
The exporter then skips the collectors `database` and `wal`.
The metrics therefore miss the size of the databases and of the WAL.
The role can read the statistics views.
Postgres hides the details of the sessions of other roles, such as the query text.
The role cannot connect to a database of the platform.
`srdp-setup` does not remove a membership that already exists.
This setup is measured with PostgreSQL 18.7 in a container and on dev.

Dev turns on the exporter with `pgMonitor` on `false` ([#564](https://github.com/ceferonl/polder/issues/564)).
On 2026-12-25, `up{job="postgres"}` and `pg_up` were both 1 on dev, after a restart of `monitoring-prometheus`.
The panel "Postgres connections" of the dashboard `srdp-platform` showed data.
The role `monitoring` was not a member of any role.
It had no `CONNECT` on the databases of the platform.
It can connect to `defaultdb`, which had no user tables.

### Storage and retention

Prometheus and Loki each have a volume of 4Gi.
The chart sets no storage class, so the volumes get the default class `csi-cinder-high-speed-gen2` of MKS.
The retention is 7 days, which Loki gets as `168h`.
Prometheus also removes its oldest data above 2 GB.
Grafana and the agents keep no data after a restart of the pod.
On 2026-12-25, both volumes were `Bound`.

### Scrape targets

| Job | Scraped by | Target |
|:---|:---|:---|
| `prometheus` | Prometheus | itself |
| `traefik` | Prometheus | `srdp-traefik-metrics:9100` |
| `zitadel` | Prometheus | `srdp-zitadel:8080`, path `/debug/metrics` |
| `postgres` | Prometheus | `monitoring-postgres-exporter:9187`, only with the exporter on |
| `monitoring-agent` | each agent | itself |
| `node` | each agent | `node-exporter` on each node, port 9100 |
| `kubelet` | each agent | the kubelet of each node, port 10250 |
| `cadvisor` | each agent | the kubelet of each node, path `/metrics/cadvisor` |
| `gateway-edge` | agent of `integration-dev` | `gateway-edge-metrics.gateway-edge.svc.cluster.local:9100` |
| `gravitee-gateway` | agent of `integration-dev` | `gravitee-gateway-metrics.integration.svc.cluster.local:18082`, path `/_node/metrics/prometheus`, basic auth user `admin` |
| `uc3-camel` | agent of `integration-dev` | `uc3-metrics.integration.svc.cluster.local:9876`, path `/observe/metrics` |

Each agent adds the label `cluster`, with the value `dev` or `integration-dev`.
The agents keep only the kubelet and cAdvisor metrics that `scrape-config.yaml` names.
The kubelet of MKS has a self-signed certificate on port 10250, which the CA of the ServiceAccount does not verify.
The jobs `kubelet` and `cadvisor` therefore set `insecure_skip_verify`.
The base of the integration layer turns on the metrics of the gateway, as Compose does.
They have the labels `code` and `local`, as [the check of the gateway metrics](#check-the-gateway-metrics) describes.
UC3 has 0 replicas while [Kafka](#kafka-on-dev) is off, so the job `uc3-camel` then has no target.

`node-exporter` runs in the pod network.
The metrics `node_network_*` therefore show the interface of the pod.
They do not show the traffic of the node.

### Route of remote write

The agent of dev writes to `http://monitoring-prometheus.srdp.svc:9090/api/v1/write` in the cluster.
The agent of `integration-dev` writes to dev through this route.

1. The agent connects to `metrics.ops.dev.platform.cefero.nl` on port 443.
   A host alias in the pod gives this name the address of the ops load balancer.
2. The load balancer sends the connection to the private Traefik of dev.
3. Traefik serves only the exact path `/api/v1/write` on this host, and it asks for basic auth.
4. Traefik sends the request to Prometheus.

The write uses the user `integration`.
Prometheus and Loki have no login, so NetworkPolicies limit their clients on dev.
Prometheus accepts only Grafana, the agent of dev and the private Traefik.
Loki accepts only Grafana and Alloy.

On `integration-dev`, all pods in the namespace `monitoring` start without egress.
A `CiliumNetworkPolicy` gives the agent its egress to these targets:

- DNS in `kube-system`
- the API server
- the kubelet of each node and `node-exporter`
- ports 18082 and 9876 in the namespace `integration`
- port 9100 in the namespace `gateway-edge`
- the ops load balancer

The variable `OPS_LB_IP` holds the address of the load balancer.
Without a value, the API server rejects the policy and the Deployment.

### Alerts

The component of dev sets two alerts in `monitoring.prometheus.alertGroups`.
They watch the certificates of the [public entry of the gateway](#public-entry-of-the-gateway-on-dev).

| Alert | Fires when |
|:---|:---|
| `GatewayCertificateExpiresSoon` | The server or client certificate expires within 30 days, for 15 minutes. |
| `GatewayCertificateMetricMissing` | Prometheus has no expiry date of one of these certificates, for one hour. |

`just padd-down dev` removes the integration cluster.
About one hour later, `GatewayCertificateMetricMissing` fires for `gateway-edge.internal`.
This alert is expected.

Nobody gets an e-mail or a message, because no Alertmanager runs.
The panel `Firing alerts` of the platform dashboard on `/grafana` shows the alerts.
[Renew the certificates](#renew-the-certificates) gives the steps for each alert.

The rules and the panel need a chart that knows `monitoring.prometheus.alertGroups`.
Chart `0.1.0-rc.13` and older charts ignore this value.
Dev pins chart `0.1.0-rc.14`, which reads this value.
The server certificate also needs the agent of `integration-dev`.
Without this agent, `GatewayCertificateMetricMissing` fires for `gateway-edge.internal`.

### Secrets

The recipe `just padc-secrets dev` writes the first three paths.
The recipe `just padd-secrets dev` copies the login, the write password and the node password to the integration domain.

| Path in Secret Manager | Keys | Kubernetes Secret |
|:---|:---|:---|
| `srdp/srdp-postgres-monitoring` | `password` | `srdp-postgres-monitoring` in `srdp` |
| `srdp/srdp-monitoring-write` | `password` | `srdp-monitoring-write` in `srdp` |
| `srdp/srdp-dhi-pull` | `username`, `token` | `dhi-pull` in `srdp` and `monitoring` of dev |
| `integration/monitoring-write` | `password` | `monitoring-write` in `monitoring` of `integration-dev` |
| `integration/dhi-pull` | `username`, `token` | `dhi-pull` in `monitoring` of `integration-dev` |
| `integration/srdp-gravitee` | `node-password` | `gravitee-node` in `monitoring` of `integration-dev` |

The registry `dhi.io` refuses a pull without a login, so each monitoring pod needs `dhi-pull`.
Dev sets this Secret in `global.imagePullSecrets`.

### Roll out

Start only when all Flux Kustomizations of both clusters are `Ready`.

1. Create `~/.config/platform/dhi.secrets`, as [the account section](#pad-c-accounts-per-environment) describes.
2. Run `just padc-secrets dev`.
3. Run `just padc-secret-paths dev`.
   Check the three `srdp/` paths of the table above.
4. Run `just padd-secrets dev`.
   Check that its log has these two lines.

   ```text
   wrote integration/dhi-pull with keys username, token
   wrote integration/monitoring-write with keys password
   ```

   The recipe prints no line for a path that already holds the same values.
   A run without an error and without a line then also shows that the path is correct.
5. Run `just padd-apply dev` on `main`.
   It writes the key `ops-lb-ip` to `integration/network` and makes the Flux Kustomization `monitoring`.
6. Run `just ops-lb-apply dev`.
   The listener of the ops load balancer then allows `integration_range`.
   Stop when a plan destroys or replaces a resource.
7. Wait until Flux applied the component on dev.
   Do not run `helm install`.
8. Wait until the Secret `integration-network` in `flux-system` of `integration-dev` has the key `OPS_LB_IP`.
9. Check that the Flux Kustomization `monitoring` of `integration-dev` becomes `Ready`.

### Check the gateway metrics

Run `just padd-use-kubeconfig dev` first.
The block reads the password from the key `node-password` of the Secret `integration-gravitee`.
It gives the password to `curl` on stdin, so it is not in the output or the process arguments.

```bash
kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n integration \
  port-forward deploy/gravitee-apim-gateway 18082:18082 >/dev/null &
forward=$!
sleep 3
password="$(kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml -n integration \
  get secret integration-gravitee -o jsonpath='{.data.node-password}' | base64 -d)"
printf 'user = "admin:%s"\n' "$password" \
  | curl --config - -sS -w '\nHTTP %{http_code}\n' http://127.0.0.1:18082/_node/metrics/prometheus \
  | grep -E '^(HTTP|http_server_requests_total)'
unset password
kill "$forward"
```

Expect `HTTP 200` and series `http_server_requests_total` with these labels.

| Label | Value |
|:---|:---|
| `code` | the status code of the answer |
| `local` | the address and port that received the request |
| `application` | always `gio-apim-gateway` |
| `instance` | the host name of the gateway pod |

The metrics have no label for the path, the method or the API.
A visitor chooses the path and the method, so each new value would make new series.
The gateway of Gravitee has no label for the name of the API.
Port `8082` in `local` receives the requests to the APIs.
Port `18082` receives the requests for the metrics.
Look for a series with port `8082`.
If there is none, send a request to an API of the gateway and run the block again.

### Check each target

Connect to Prometheus with `kubectl -n srdp port-forward svc/monitoring-prometheus 9090`.
Run each query on `http://localhost:9090`.
Each series in a result must have the value 1.

| Query | Expected series |
|:---|:---|
| `up{job="prometheus"}` | one |
| `up{job="traefik"}` | one |
| `up{job="zitadel"}` | one |
| `up{job="postgres"}` | one, and `pg_up` must also be 1 |
| `up{job="monitoring-agent"}` | one for each cluster |
| `up{job="node"}` | one for each node of both clusters |
| `up{job="kubelet"}` | one for each node of both clusters |
| `up{job="cadvisor"}` | one for each node of both clusters |
| `up{job="gateway-edge"}` | one for each edge pod |
| `up{job="gravitee-gateway"}` | one |
| `up{job="uc3-camel"}` | one while [Kafka](#kafka-on-dev) is on, none while UC3 has 0 replicas |

Then check the pods, the logs and the access.

1. Check that each Deployment in `srdp` is available.
2. Open the dashboard "SRDP logs per pod" and check that it lists each running pod of `srdp`.
3. Open `https://dev.platform.cefero.nl/grafana/` without a cookie.
   It must send you to the login.
4. Connect to the mesh and get the address of the ops load balancer.
   It is the output `ops_lb_ip` of OpenTofu, which the recipe `padd-netcheck` reads in the same way.

   ```bash
   ops_lb_ip="$(just _padc-tofu dev PLAN output -raw ops_lb_ip)"
   ```

5. Send a request without a password over the mesh.
   The host name does not resolve on your machine, so `--resolve` gives `curl` the address.

   ```bash
   curl -i --resolve "metrics.ops.dev.platform.cefero.nl:443:$ops_lb_ip" \
     https://metrics.ops.dev.platform.cefero.nl/api/v1/write
   ```

   It must answer HTTP 401.
6. Run the same command with the path `/api/v1/query`.
   It must answer HTTP 404.
7. Connect to Prometheus and Loki from a pod in the namespace `default`.
   Both connections must time out.

### Panels without data

On 2026-12-25, all four dashboards opened, and the three API panels showed data.
The table lists the panels without data.

| Dashboard | Panel | Reason |
|:---|:---|:---|
| `Pad D: API gateway` | The three API panels, after [#567](https://github.com/ceferonl/polder/issues/567) | Flux applies the new labels at once, but the dashboard comes from the chart. The panels show data again when the chart pin of dev has a release with the new dashboard. |
| `Pad D: API gateway` | The three UC3 panels | While [Kafka](#kafka-on-dev) is off, there is no `uc3-camel` target. |

On 2026-12-25 at 21:10 UTC, Kafka on dev was on for a short time.
The target `uc3-camel` was then up, and the queries of the three UC3 panels returned data in Prometheus.
The panels themselves were not opened in the browser.

### Alloy after a restart

Alloy keeps its read positions in an `emptyDir`.
A new pod therefore reads the logs of all pods in `srdp` again.
This includes finished Dagster runs.
On dev, Kubernetes keeps their pods for [one hour](#finished-dagster-runs).

Loki stores a repeated line once.
Loki refuses a line that is more than about one hour older than the newest line of its stream.
Alloy then logs `entry too far behind`.
You lose no logs, because Loki already has these lines.

Alloy uses more memory while it reads the logs again.

### Finished Dagster runs

Dev removes the Job and the pod of a Dagster run one hour after the run ends.
The value `ttlSecondsAfterFinished` in `deploy/gitops/clusters/ovhcloud/dev/apps/monitoring/srdp-values.yaml` sets this time.
Without this value, Dagster uses 24 hours.
On 2026-12-25, dev had 278 run pods in 24 hours, each with three containers.

Alloy stops reading the logs of a finished run.
It still keeps the pod and its three containers in memory until Kubernetes removes the pod.
A local test ran the Alloy image of the chart against a simulated Kubernetes API with 24 running pods.

| Finished pods | Memory of Alloy without the program file | Goroutines |
|:---|:---|:---|
| 278 | 107MiB | 1006 |
| About 4, removed after one minute | 57MiB | 219 |
| 278, hidden by a field selector on `status.phase` | 56MiB | 210 |

A lower `GOMEMLIMIT` or `GOGC` saved less than 10MiB in the same test.
Do not use the field selector, because it loses logs.
With runs of three seconds, Alloy sent no logs of 7 of the 15 runs.
With the removal after one minute, it sent the last line of all 15 runs.

Read the logs of an older run in the Grafana dashboard "SRDP logs per pod".
`kubectl logs` works only in the first hour after the run.

A Job keeps the value that it had at its start.
After the rollout of a new value, the old Jobs therefore stay for up to 24 hours.
Measure the memory of Alloy again after that time.

## Pad C: OpenMetadata

OpenMetadata is the data catalog for administrators, next to Marquez.
The files are a Kustomize Component in `deploy/gitops/openmetadata/base/`.
The Component installs the HelmReleases `openmetadata` and `openmetadata-search` in the namespace `srdp`.
It adds the database `openmetadata` and the settings of the `hr` code location to the HelmRelease `srdp`.
The UI is at `openmetadata.ops.<domain>`, which only the [private Traefik](#pad-c-private-traefik-for-operator-routes) serves.
Only the leaf of dev has the Component.

The server never shares a node with the search index.
With one node, one of the two pods stays `Pending` until a second node is there.
The reindex job does not have this rule, so it can run on the node of the search index.
An update makes no extra server pod.
OpenMetadata is down until the new pod is ready.

To turn it on in a leaf, do these steps in `apps/kustomization.yaml` of the leaf.

1. Make sure that the leaf lists the folder `ops`.
2. Add `../../../../openmetadata/base` under `components`.
3. Add a patch that sets the real host on each Ingress `openmetadata-ops-.*`.
   Copy `openmetadata-hosts.yaml` of the dev leaf.

### Install

Run these steps in this order.
Run steps 1 to 3 from a checkout that holds the change of the leaf.

1. Run `just padc-secrets <env>` before the merge.
   The pod of the code location reads its password from the Secret that this recipe fills.
2. Run `just padc-hub-plan` and review the plan.
   The hub holds the DNS record of `openmetadata.ops.<domain>`.
3. Run `just padc-hub-apply`.
4. Merge the change and let Flux install the HelmReleases.
5. Run `just padc-oidc <env>`, so that Zitadel knows the callback of `openmetadata.ops.<domain>`.
6. Run `just padc-openmetadata-setup <env>`.
7. Wait for one successful run of the chain.
8. Run `just padc-check-openmetadata <env>`.
   It checks that OpenMetadata holds every `hr` table and the lineage of the platinum table.

Steps 5, 6 and 8 need the kubeconfig of `just padc-use-kubeconfig <env>`.
They also need the mesh or the break-glass address.

If you merged before step 1, the HelmRelease `srdp` fails, because a Secret is missing.
To recover, run `just padc-up <env>`.
It runs `just padc-secrets <env>`, forces a new read of each ExternalSecret and reconciles each HelmRelease with a reset.
With a mesh router, it stops when the hub plan has changes.
Then run `just padc-hub-apply` and `just padc-up <env>` again.

The recipe `just padc-openmetadata-setup <env>` does these steps.

1. It stops the OpenMetadata sensor in Dagster.
2. It waits for the HelmRelease `openmetadata`.
3. It runs the setup module, which replaces the default admin password and registers the tables and lineage.
4. It starts the sensor.

The recipe tries the setup module up to 30 times, with 60 seconds between two attempts.
The sensor stays stopped when the setup does not succeed.
You can run the recipe again.

After three failed logins, OpenMetadata blocks the admin account for ten minutes.
The recipe keeps trying, and the block ends by itself.
Dev pins chart `0.1.0-rc.14`, whose image reads `OPENMETADATA_SENSOR_AUTOSTART` and starts the sensor stopped.
The image of chart `0.1.0-rc.7` ignores that setting, so its sensor can cause this block before the setup.

The upgrade from chart `0.1.0-rc.5` renames the code location and therefore the sensor.
Run `just padc-openmetadata-setup dev` again after that upgrade.

The upgrade from chart `0.1.0-rc.7` to `0.1.0-rc.9` renames the sensor to `openmetadata_sensor`.
Before that upgrade, start with [Upgrade to the new Dagster names](#upgrade-to-the-new-dagster-names).
The new sensor starts stopped, so run `just padc-openmetadata-setup dev` again after the upgrade.

### Log in

The UI asks for two logins.

1. Join [the mesh](11-operator-mesh.md) and open `https://openmetadata.ops.<domain>`.
2. Log in with your account of the environment.
3. Log in to OpenMetadata as `admin@open-metadata.org`.
   Read the password from the key `admin-password` of `srdp/srdp-openmetadata` in Secret Manager.

### Rebuild the search index

The search index has no backup, because Postgres holds all its data.
After a loss of the index, start a reindex job from the CronJob of the chart.

```bash
export KUBECONFIG="$HOME/.config/platform/kubeconfig-padc-<env>.yaml"
kubectl -n srdp create job --from=cronjob/cron-reindex reindex-<date>
```

## Pad C: managed PostgreSQL

Each Pad C environment gets one managed PostgreSQL 18 service on the private subnet.
The OpenTofu module `deploy/opentofu/ovhcloud/lakehouse/modules/postgres` creates it.
Dev and stage use plan `discovery` and flavor `b3-4`.
Prod uses plan `production` and flavor `b3-8` with 2 nodes.
The service runs in region `RBX`.
The module accepts only RFC 1918 addresses in `allowed_cidrs`.
The service therefore has no public access.
In stage and prod, the variable `postgres_allow_integration_subnet` adds the integration subnet of pad D (#104).
The default is `true`, and the database roles limit what that subnet can reach.
Dev has no such variable, because the subnet of dev already covers the pool of the integration cluster (#275).

The root module has these outputs.

- `postgres_host`, `postgres_port` and `postgres_network_type`.
- `postgres_admin_user`, which is `avnadmin`.
- `postgres_admin_password`, which is sensitive.
- `postgres_ca_certificate`.

The module `deploy/opentofu/ovhcloud/lakehouse/modules/secrets` builds the data of the Postgres secrets of the environment.
Secret `srdp/srdp-postgres` has the keys `password`, `username` and `host`.
Secret `srdp/postgres-ca` has the key `ca.crt`.
The same module builds `srdp/srdp-chart-values` with the keys `postgres-host`, `postgres-port`, `s3-host`, `s3-region`, `ducklake-bucket`, `public-ip` and `subnet-cidr`.
The `valuesFrom` of the HelmRelease `srdp` reads this secret (#131).
OpenTofu does not write these secrets.
It gives their data in the sensitive output `okms_secrets`, and `just padc-secrets <env>` writes them to Secret Manager.
The recipe also writes the S3 keys per service from the output `lake_service_secrets`.
A secret with new data gets a new version, and a secret with equal data stays as it is.
Only `mesh_router` needs `TF_VAR_okms_id`, because the mesh router reads data sources of the OKMS.

To use the service, deploy the chart with `values-external-postgres.example.yaml` on top of `values-prod.yaml`.
Replace `CHANGE_ME_POSTGRES_HOST` with `postgres_host`.
Replace the port `20184` with `postgres_port`, because the service does not listen on 5432.
The overlay sets `zitadel-db.enabled: false`, `setup.pgUser: avnadmin`, `setup.pgDatabase: defaultdb` and the `verify-full` SSL mode.
The `srdp-setup` Job connects as `avnadmin` to database `defaultdb`, because the OVHcloud service has no database `postgres`.
From there the Job creates the databases and roles.

## Pad C: one S3 key per service

Each service that reads or writes the lake has its own S3 user.
A leaked key therefore opens only the layers of that service.
For a leaked key, follow the [runbook for a leaked key](12-leaked-s3-key.md).
Its table shows the layers of each service.

The module `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service` creates these objects.

- One lake bucket, with a separate user as its owner.
- One S3 user, one credential and one policy for each service.

The sensitive output `lake_service_secrets` holds six paths of Secret Manager, each with the keys `key-id` and `secret`.

- `srdp/srdp-ducklake-s3-hr`
- `srdp/srdp-ducklake-s3-cbs-example`
- `srdp/srdp-ducklake-s3-api`
- `srdp/srdp-ducklake-s3-duckdb-ui`
- `srdp/srdp-ducklake-s3-streamlit`
- `srdp/srdp-ducklake-s3-marimo`

The recipe `just padc-secrets <env>` writes these paths, and an ExternalSecret reads each path.
The chart layer `values-padc.yaml` gives each app and each code location its own Secret.
The key of the bucket owner does not go to Secret Manager.
It is in the sensitive outputs `lake_owner_access_key_id` and `lake_owner_secret_access_key`.
Only `just padc-down <env>` and `just padc-s3-key-check <env>` use it.

The recipe `just padc-s3-key-check <env>` measures which layers each key opens.
It reads, lists and writes test objects with each key.
It succeeds when all answers match the rights for five minutes, and it fails after 20 minutes.

Dev, stage and prod use only this module.

Dev switched to these keys on 2026-12-25, as an upgrade from chart `0.1.0-rc.9` to `0.1.0-rc.11`.
The switch moved the data files to the new lake bucket.

- The writers stood still from 11:14 to 11:29 UTC.
- The copy held 1281 objects and 13552255 bytes, with equal checksums.
- The 27 lake tables were equal before and after the switch.
- The job `chain_job` of `hr` succeeded in run `f2836096-8ff5-4415-abcb-58e859e050be`.
- `just padc-s3-key-check dev` passed after the switch.

Stage and prod did not run live.

The stacks on other clouds also load `values-padc.yaml`, and they keep one writer key and one reader key.
There, `ducklakeStorage.s3.keySecrets` names the reader Secret for each app.
The ExternalSecrets `srdp-ducklake-s3-cbs-example` and `srdp-ducklake-s3-hr` are aliases that read the writer key.

## Quick reference: full deployment flow

```bash
# 1. Account, service account and secrets file (first time only, section 1)

# 2. State bucket and backend (first time only, sections 2 and 3)
just prod-bootstrap
# → Write the state keys into the secrets file and fill in the backend file (sections 2 and 3)

# 3. Cluster (from repo root)
just prod-apply
just prod-use-kubeconfig
# → Create the Secrets (section 5)

# 4. Staged Helm rollout (from repo root)
just prod-traefik-only
just prod-get-values                    # note the LOAD_BALANCER_IP
# → Update values-prod.yaml with LB IP in domain fields
# → Set setup.image.tag and hub.image.tag in values-prod.yaml to the platform release tag
just prod-auth-only
# → Create the Zitadel app and store its client in the srdp-oauth2-proxy Secret (step D)
just prod-full

# 5. platform layer on path B (instead of just prod-full)
just prod-full-platform <version>
just prod-demo-accounts
KUBECONFIG=deploy/opentofu/ovhcloud/kubeconfig.yaml \
  uv run --no-project python src/srdp/setup/local_secrets.py oidc-kind srdp <LB_IP>.nip.io
just prod-hr-chain
just prod-oeapi-check

# 6. Nightly backup outside the cluster (optional)
just prod-backup-bucket
# → Follow the steps in "Turn on the nightly backup"
```

## Verifying published images

From the first release that includes the images workflow, every release publishes SRDP's platform images (`srdp-setup`, `dagster-webserver`, `duckdb-ui` and `hub`) to `ghcr.io/srdp-hub/<image>:<version>`.
From v0.4.0, it also publishes the example project images (`cbs-example`, `srdp-api`, `marimo` and `streamlit`) there, so the chart's defaults work without your own registry.
Each image is scanned for critical vulnerabilities before it gets a version tag, signed with cosign through GitHub's OIDC identity, and carries a build provenance attestation and an SBOM.
Each image gets its exact version as a tag, which never moves, and `latest` points at the newest stable release.
Use `latest` for trying SRDP out, and pin the exact version (or the digest) in a deployment, so it only changes when you change it.
The Helm chart pulls `dagster-webserver`, `duckdb-ui` and the example project images from `ghcr.io/srdp-hub` at its `appVersion`, which is the release version.
The Dagster webserver and daemon run the same `dagster-webserver` image.
The chart does not take `hub` and `srdp-setup` from there.
It pulls `platform-hub` and `srdp-platform-setup` from the project registry at the chart version, as [Tags and versions](#tags-and-versions) describes.
`just docker-up-release <version>` starts Compose with the published images of that release, the example project images included, and `just docker-up` builds them all from source and tags them `dev`.
With `just docker-up-release`, the hub is the upstream nginx image `ghcr.io/srdp-hub/hub`.
That image shows the old start page and ignores the `HUB_*` variables.
The images of your own project still come from your registry, which is set by `[deploy] registry` in `srdp.toml`.

Check an image before you deploy it, with [cosign](https://docs.sigstore.dev/cosign/system_config/installation/) and the [GitHub CLI](https://cli.github.com/):

```bash
# The signature comes from this repo's images workflow
cosign verify ghcr.io/srdp-hub/srdp-setup:<version> \
  --certificate-identity-regexp '^https://github.com/srdp-hub/srdp/.github/workflows/images.yml@' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com

# The image was built from this repo, with a traceable commit and workflow run
gh attestation verify oci://ghcr.io/srdp-hub/srdp-setup:<version> --repo srdp-hub/srdp
```

## Releasing the platform

The platform has its own releases, apart from the SRDP releases.
A release publishes eleven project images and two Helm charts to `ghcr.io/ceferonl`.
The registry comes from `[deploy] project_registry` in `srdp.toml`.

### Tags and versions

Push a tag with the form `platform-vX.Y.Z` for a stable release.
Push a tag with the form `platform-vX.Y.Z-rc.N` for a release candidate.
The workflow refuses any other tag that starts with `platform-v`.
A stable tag must point at a commit on `main`.
The workflow runs this check from the tagged commit, so protect stable `platform-v*` tags with a GitHub tag ruleset.
A release candidate tag can point at a commit on a branch.
A version tag never moves.
A fix gets a new version, for example `-rc.2` after `-rc.1`.

The version after `platform-v` is the chart version and the platform version.
The chart `appVersion` stays the SRDP version.
The `srdp.image` helper renders the images of the chart's own templates, such as `api`, `hub` and `srdp-setup`.
For these images, an image with `project: true` takes the chart version as its tag.
The hub is such an image, with the name `platform-hub`.
The other images of the helper take `appVersion` as their tag.
Set `global.imageTag` to replace both defaults.
An explicit `image.tag` of an image wins over `global.imageTag` and over both defaults.

The `srdp-setup` Job always runs the platform setup image, because the SRDP image does not know every key of `setup.databases`.
The chart in a checkout has the SRDP version, and no project image exists with that version.
Set `setup.image.tag` in `values-prod.yaml` to a published platform version before you run `just prod-auth-only` or `just prod-full`.

The hub needs `hub.image.tag` for the same reason.
Set it next to `setup.image.tag`.
The image `platform-hub` exists from the first release after `0.1.0-rc.10`.
Until that release exists, the hub pod of a `prod-*` deploy from a checkout cannot pull its image.
A kind deploy builds and loads `platform-hub:dev`.

The Dagster subchart does not use the helper and takes explicit tags from the `dagster` values, so `global.imageTag` does not reach it.

### What the workflow publishes

The workflow `.github/workflows/platform-release.yml` runs on a pushed `platform-v*` tag.
It publishes these artifacts:

| Artifact | Location |
|:---|:---|
| HR code location image | `ghcr.io/ceferonl/hr:<version>` |
| OEAPI image | `ghcr.io/ceferonl/srdp-oeapi-api:<version>` |
| HR dashboard image | `ghcr.io/ceferonl/srdp-hr-dashboard:<version>` |
| Platform setup image | `ghcr.io/ceferonl/srdp-platform-setup:<version>` |
| Start page image | `ghcr.io/ceferonl/platform-hub:<version>` |
| Kafka Connect image with Debezium | `ghcr.io/ceferonl/kafka-connect:<version>` |
| UC3 image | `ghcr.io/ceferonl/uc3:<version>` |
| SOAP integration image | `ghcr.io/ceferonl/camel:<version>` |
| SOAP stub image | `ghcr.io/ceferonl/soap-stub:<version>` |
| Demo SFTP receiver image | `ghcr.io/ceferonl/uc3-sftp-receiver:<version>` |
| Gravitee setup image | `ghcr.io/ceferonl/gravitee-setup:<version>` |
| Helm chart of SRDP | `oci://ghcr.io/ceferonl/charts/srdp-chart`, version `<version>` |
| Helm chart of the integration layer | `oci://ghcr.io/ceferonl/charts/integration-chart`, version `<version>` |

The workflow runs these jobs in order:

1. `version` derives the version and checks that a stable tag is on `main`.
2. `build` pushes each image by digest, scans it for critical vulnerabilities, signs it with cosign and attests its build provenance.
3. `tag` gives every image its version tag, only when all images passed.
4. `chart` packages both charts with `helm package --version`, pushes them and signs them.
   It checks that both versions are free before the first push.
5. `verify` pulls every image and both charts without a login, runs `cosign verify` and runs `helm show chart`.

A new package on ghcr.io is private, so `verify` fails on the first release that has it.
This applies to `platform-hub`.
Set the visibility of the package to public once, then run the job again.

The Dockerfiles build on `dhi.io`.
The workflow logs in with the repository secrets `DHI_USERNAME` and `DHI_TOKEN`.

The workflow treats any registry error other than `manifest unknown` or `name unknown` as a failure.
It never reads such an error as a free tag.
A re-run of the `tag` job skips an image that has its version tag on the right digest.
It refuses an image whose version tag points at another digest.
The `tag` and `verify` jobs fail when the digest artifact of an image in `PROJECT_IMAGES` is missing.

A chart push can succeed while the signing fails.
That chart version then stays unsigned, and a re-run refuses it because the version exists.
The push of the second chart can also fail after the push of the first chart, and a re-run then refuses the first chart.
In both cases, push a tag with a new version number, because a published version never moves.

### Choosing the project images

Two files in `deploy/kubernetes/srdp-chart/` turn the platform on.
The file `values-platform.yaml` is the platform layer.
It sets `api.image.repository` to `srdp-oeapi-api`, `api.image.project` to `true` and `api.oeapi.enabled` to `true`.
With `api.oeapi.enabled`, `/persons` and `/organisations` skip the login, as [Who Can Sign In](security.md#who-can-sign-in) describes.
The file `values-hr.yaml` is the layer of the HR domain.
Load it after `values-platform.yaml`.
It sets `streamlit.image.repository` to `srdp-hr-dashboard`, `streamlit.image.project` to `true` and `hrSource.enabled` to `true`.
It adds `hr` as a Dagster user deployment next to `cbs-example`.
The `srdp.image` helper takes an image with `project: true` from `global.projectRegistry`.
The Dagster user deployments of the HR layer use the Postgres host `db-postgresql` of the single-node database.
Do not load `values-hr.yaml` with `values-prod.example.yaml` without the path B overlay.
The example file uses a replicated database with the host `db-postgresql-primary`.
It also has its own list of user deployments.
On the OVHcloud cluster of path B, load `values-ovhcloud-hr.yaml` after `values-hr.yaml`.
The overlay sets the host `db-postgresql-primary` for the code locations and keeps DuckLake in the bucket, without the `ducklake-data` volume.
The overlay repeats the `cbs-example` item of `values-prod.example.yaml`, because Helm replaces lists.
A custom `cbs-example` item in `values-prod.yaml` therefore has no effect.
Keep `cbs-example` as the first item.
Pad C adds its own layer, `values-padc.yaml`, for its environments.
The files are part of the chart package.
Pull the chart of the release to get the files that match it, then add them with `-f`.
Apply the CRDs before the upgrade, because Helm never updates a CRD that exists:

```bash
helm pull oci://ghcr.io/ceferonl/charts/srdp-chart --version <version> --untar
helm show crds srdp-chart | kubectl apply --server-side --force-conflicts -f -
helm upgrade --install srdp oci://ghcr.io/ceferonl/charts/srdp-chart \
  --version <version> --namespace srdp \
  -f srdp-chart/values-platform.yaml -f srdp-chart/values-hr.yaml
```

Before you install, create two objects in the namespace `srdp`.
The Secret `srdp-hr-source` has the key `password`.
It holds the password of the owner of the `hr` database.
Use only letters and digits in this password, because the chart puts it into the DSN.
The ConfigMap `srdp-oeapi` has the key `project-id`.
It holds the ID of the demo project in Zitadel.
The API reads `OEAPI_PROJECT_ID` from this key.
Without the ConfigMap, the API pod does not start.

The release pins the tag of `hr` in the chart with `scripts/platform_release.py pin-chart`.
It pins `global.tag` of `integration-chart` in the same way.
Both tags then follow the platform version.

### Run the platform layer on path B

Four recipes run the platform layer on the OVHcloud cluster of path B.
The Job `srdp-setup` runs at `just prod-auth-only`, before the four recipes.
The Job uses the image `srdp-platform-setup`.
Follow these steps in order.

1. Set `setup.image.tag` and `hub.image.tag` in `values-prod.yaml` to the platform release tag.
   Do this before `just prod-auth-only`.
   Use a release after `0.1.0-rc.10`, because the releases up to that one have no `platform-hub`.
   Both tags default to the SRDP version, which has no project images.
   `values-prod.yaml` also overrides the released chart, so use the `<version>` of step 3.
2. Run `just prod-traefik-only`, `just prod-auth-only` and the Zitadel app step, as the quick reference shows.
3. Run `just prod-full-platform <version>`.
   The recipe installs the released chart with `values-prod.yaml`, `values-platform.yaml`, `values-hr.yaml` and `values-ovhcloud-hr.yaml`.
4. Run `just prod-demo-accounts`.
   The recipe creates the demo project, the roles and the service accounts in Zitadel, and the ConfigMap `srdp-oeapi`.
5. Run the command `oidc-kind` of `src/srdp/setup/local_secrets.py` again, as step D of section 7 shows.
   This adds the redirect URIs of the apps `api`, `dagster`, `duckdb`, `marimo`, `marquez` and `streamlit`, which login needs.
6. Run `just prod-hr-chain`.
   The recipe starts the job `chain_job` and waits for its result.
   The recipe logs the launched run and each status change at INFO.
7. Run `just prod-oeapi-check`.
   The recipe prints the status code of the OEAPI for three calls.
   A call without a token returns `401`, a call without the role returns `403`, and a call with the role returns `200`.
   If the recipe cannot get a token, it stops and names the account (`NO_ROLE` or `WITH_ROLE`).
   Each call stops after 20 seconds without an answer.

Until `just prod-demo-accounts` runs, the `api` pod stays in `CreateContainerConfigError`, because the ConfigMap `srdp-oeapi` does not exist yet.
This state is expected.
The API restarts when the recipe creates the ConfigMap.
The recipe `prod-demo-accounts` writes the service accounts to `~/.config/platform/ovhcloud/zitadel-service-accounts-kind.secrets`.

To run the platform layer in kind, run `just local-deploy-platform`.
The recipe loads the project images, deploys the chart with the platform and HR layers and their kind variants, and runs `just local-demo-accounts`.
The recipe `local-demo-accounts` creates the demo project, the roles and the service accounts in Zitadel.
It also creates the ConfigMap `srdp-oeapi`.
It writes the service accounts to `~/.config/platform/zitadel-service-accounts-kind.secrets`.

An image cannot set both `platform: true` and `project: true`.
The chart fails the render when it does.

### Upgrade to the new Dagster names

Follow these steps once, when a cluster upgrades to the first release with the job `chain_job`.
Older releases have the schedule `hr_chain_schedule`, and the oldest releases have `hhs_hr_chain_schedule`.
The sensor names of an older release have the same prefix, `hr_` or `hhs_hr_`.
These steps matter because a new run-status sensor starts at the latest event, and `chain_schedule` does not see a run of the old job.

1. Write down which sensors are on and which are off in the Dagster UI.
2. Turn off the old schedule in the Dagster UI.
3. Wait until no run is active.
4. Wait until the event sensor `hr_gold_event_sensor` has a tick after the end of the last run.
   Skip this step if the sensor is off or absent.
5. Wait until the lineage sensor `hr_openlineage_sensor` has a tick after the end of the last run.
   Skip this step if the sensor is off.
6. Wait until the OpenMetadata sensor `hr_openmetadata_sensor` has a tick after the end of the last run.
   Skip this step if the sensor is off or absent.
7. Upgrade the cluster to the new release.
   On path B, do steps 1 and 3 of [Run the platform layer on path B](#run-the-platform-layer-on-path-b).
   On pad C, set the chart version in the leaf that [Pad C: SRDP through Flux](#pad-c-srdp-through-flux) names.
8. Check in the Dagster UI that `chain_schedule` is on.
9. Set each renamed sensor to the status that you wrote down.
   Dagster gives every renamed schedule and sensor its default status.

### Roll back to the old Dagster names

Follow these steps when a cluster goes back from the job `chain_job` to an older release.
These steps matter because each run has its own pod, and the old schedule does not see an active run of `chain_job`.
Two chains can then load the same rows.

1. Turn off `chain_schedule` in the Dagster UI.
2. Wait until no run is active.
3. Roll back the cluster to the older release.
   On path B, do steps 1 and 3 of [Run the platform layer on path B](#run-the-platform-layer-on-path-b) with the older version.
   On pad C, set the older chart version in the leaf that [Pad C: SRDP through Flux](#pad-c-srdp-through-flux) names.
4. Check in the Dagster UI that the old schedule is on.
   Turn it on if it is off.

### Make a release

1. Check that the commit to release is on `origin`.
   For a stable release, check that it is on `main`.
2. Create the tag and push it:

   ```bash
   git tag -a platform-v<version> -m "Platform <version>"
   git push origin platform-v<version>
   ```

3. Follow the run with `gh run watch <run-id> --exit-status`.
4. After the first release, set each new package to public.
   GitHub has no API for this step.
   Open `https://github.com/orgs/ceferonl/packages/container/<package>/settings` and choose **Change visibility**.
   Do this for `hr`, `srdp-oeapi-api`, `srdp-hr-dashboard` and `charts/srdp-chart`.
   The first release with the integration layer adds seven new packages.
   They are `kafka-connect`, `uc3`, `camel`, `soap-stub`, `uc3-sftp-receiver`, `gravitee-setup` and `charts/integration-chart`.
   Write the `/` in a chart name as `%2F` in the URL.
5. Run `gh run rerun <run-id> --failed`.
   The `verify` job fails on the anonymous pull until every new package is public.
   The rerun needs the digest artifacts of that run, which stay for 30 days.

### Verify a release

Check the signature of an image or of a chart.
The identity is the release workflow at the release tag.
A release `hhs-v*` was signed in the repository `ceferonl/srdp-hhs-demo`, before it became `ceferonl/polder`.
A release `platform-v*` is signed by `platform-release.yml` in `ceferonl/polder`.

```bash
cosign verify ghcr.io/ceferonl/hhs-hr:<version> \
  --certificate-identity https://github.com/ceferonl/srdp-hhs-demo/.github/workflows/hhs-release.yml@refs/tags/hhs-v<version> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com

cosign verify ghcr.io/ceferonl/<image>:<version> \
  --certificate-identity https://github.com/ceferonl/polder/.github/workflows/platform-release.yml@refs/tags/platform-v<version> \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com

helm show chart oci://ghcr.io/ceferonl/charts/srdp-chart --version <version>
helm show chart oci://ghcr.io/ceferonl/charts/integration-chart --version <version>
```

A release `platform-v*` has the eleven images and the two charts of [What the workflow publishes](#what-the-workflow-publishes).
The image `platform-hub` exists from the first release after `0.1.0-rc.10`.
The release `platform-v0.1.0-rc.7` has only `hr`, `srdp-oeapi-api`, `srdp-hr-dashboard`, `srdp-platform-setup` and `charts/srdp-chart`.
A release `hhs-v*` has the images `hhs-hr`, `srdp-hhs-api`, `srdp-hhs-streamlit` and `srdp-hhs-setup`.
Use the same `cosign verify` call for `charts/srdp-chart` and `charts/integration-chart`.
The `helm show chart` output has the `name` of the chart and `version: <version>`.
The log of the `verify` job is the evidence of a release.

## Secrets management

Secrets are managed through environment-specific mechanisms and are never committed to Git.

| Environment | Mechanism | Example |
|:---|:---|:---|
| Docker Compose | `.env` file (copied from `.env.example`) | Database passwords, OIDC credentials |
| Kubernetes | `values-prod.yaml` (gitignored) | Same, plus Zitadel master key |
| OpenTofu | `secrets.sh` (sourced before `tofu apply`) | Cloud provider API keys |
| CI/CD | GitHub Actions secrets | Registry credentials, kubeconfig |

`.env.example`, `secrets.sh.example`, and `values-prod.example.yaml` document all required variables without values. Pre-commit hooks scan for common secret patterns to catch accidental commits.

## Backup and recovery

### What the chart backs up

The chart has two nightly CronJobs for backups.
The schedules are in UTC.

| CronJob | What it saves | Where | Default |
|:---|:---|:---|:---|
| `db-postgresql-primary-pgdumpall` | A dump of PostgreSQL | A volume in the cluster | On, at 02:00 |
| `srdp-offsite-backup` | A dump of PostgreSQL and the data files of DuckLake | An S3 bucket outside the cluster | Off, at 01:00 when you turn it on |

The first name applies with `architecture: replication`, which `values-prod.example.yaml` sets.
Without replication, the name is `db-postgresql-pgdumpall`.
The volume has the same name as its CronJob.

If you lose the cluster, you also lose the dump on the volume.
That dump also has no data files of DuckLake.
Turn on the [nightly backup outside the cluster](#nightly-backup-outside-the-cluster) for a backup that survives this loss.

Both dumps hold all roles and all six databases: `zitadel`, `dagster`, `marquez`, `ducklake`, `ods` and `hr`.
The database `hr` exists only with the HR layer.
With `lakekeeper.enabled: true`, the dumps also hold the databases `lakekeeper` and `openfga`.
No backup of the chart holds the files of the Iceberg warehouse.
The databases share one PostgreSQL instance.

The rest of this section is about the dump on the volume.
Its settings are in `values.yaml`, under `zitadel-db`:

```yaml
backup:
  enabled: true
  cronjob:
    schedule: "0 2 * * *"
    retentionDays: 14
    storage:
      size: 8Gi
      resourcePolicy: "keep"   # PVC survives helm uninstall
```

A Job deletes dumps that are `retentionDays` old or older.
It does this only after its own dump is complete.
The first good run after an upgrade to this version therefore deletes all dumps of 14 days and older.
Set `retentionDays` to a whole number of 1 or more.
The chart refuses any other value.

One dump can take at most 1 hour.
After 1 hour, the script stops `pg_dumpall` with an error and keeps the old dumps.
Kubernetes then tries the dump again some times, so the Job can run for several hours before it fails.
The chart has no setting for this limit.

Make sure that the volume has room for all dumps of the retention period.
The volume must be larger than `(retentionDays + 2) × the size of one dump`.
The 2 extra dumps are the new dump and a margin of one day.
With 14 days and 8Gi, one dump can be at most 512 MiB.
On a full volume, each dump fails, and the Job then deletes nothing.
The volume does not recover by itself.
[Troubleshooting](07-troubleshooting.md#the-dump-on-the-volume-fails-with-no-space-left-on-device) gives the manual recovery.

Without a copy of the data files, a dump restores reliably only within 2 days, and only while the original data files exist.
After that, the [DuckLake maintenance](#ducklake-maintenance) can have deleted files that the dump names.
An older dump needs a copy of the data files from the same moment, as the nightly backup outside the cluster makes.

These 2 days hold only while the same catalog runs.
After a loss of PostgreSQL, `srdp-setup` makes a new, empty catalog that knows none of the old files.
The job then stops with `ForeignFileError` and keeps the files that are older than the new catalog.
Dagster keeps the state of its schedules in the database `dagster`.
Without that state, `lake_maintenance_schedule` is on after the redeploy.

After a loss of PostgreSQL, keep `lake_maintenance_schedule` stopped until the dump is back:

1. If the database `dagster` still exists, stop the schedule before the redeploy.
2. If the database `dagster` is also lost, load the dump before you start Dagster.
   [Restore in an empty environment](#restore-in-an-empty-environment) gives this order.
3. If Dagster already runs on the new catalog, stop the schedule immediately.
4. Start the schedule after the dump is back.

The volume stays after `helm uninstall`.
The recipe `just prod-uninstall` deletes the volume with the dumps.

The OVHcloud demo stack does not version the DuckLake bucket.
A versioned bucket keeps old object versions, and `tofu destroy` only deletes an empty bucket.

### What was tested

The recovery test of [#383](https://github.com/ceferonl/polder/issues/383) ran on 2026-12-24 and 2026-12-25.
A second run for [#422](https://github.com/ceferonl/polder/issues/422) followed on 2026-12-25, with a backup of the nightly Job.
Both runs destroyed a cluster and its data bucket, and restored the platform in an empty environment.
Both used OVHcloud Managed Kubernetes Service in GRA11, with Kubernetes v1.36.6 and PostgreSQL 18.6 in the cluster.
The backup was in OVHcloud Object Storage in region DE, and the Secrets were on the host of the operator.

| Item | First run (#383) | Second run (#422) |
|:---|:---|:---|
| Version, with the platform layer and the HR layer | Chart `0.1.0-rc.7` | Chart `0.1.0-rc.10` |
| Install | Fresh install, before the loss and at the restore | Fresh install, before the loss and at the restore |
| Backup made by | The recipe, by hand | The CronJob `srdp-offsite-backup` |
| Synthetic data | 25 tables with 2189 rows, 38 data files, a dump of 4.9 MB | 25 tables with 2189 rows, 10 data files, a dump of 2.1 MB |
| Restore | 15 min 36 s | 14 min 31 s |
| Until the platform was usable | 18 min 12 s | 17 min 48 s |
| Tables equal to the backup | All 25 | All 25 |
| Login, new run and OEAPI | Worked | Worked |

The second run used the current recipes, and it made the [film of the test](#film-the-test).

The restore time starts at `just restore-test-restore`.
It does not include the time to find the loss, to decide, or to clean up the old cluster.
The [research note](research/2026-12-25-hersteltest-platform.md) gives all times, the data loss and the Secrets.

The test does not cover these cases:

- Managed PostgreSQL, such as path C.
- The integration layer of path D.
- Recovery to a point in time.
- Kubernetes of another provider.
- A restore from an expired backup or from an old version of an object.

### Nightly backup outside the cluster

The CronJob `srdp-offsite-backup` makes a dump of PostgreSQL and then copies the data files of DuckLake.
It writes both to one folder in a separate S3 bucket.
Dagster can continue to run during the backup.

The Job holds the file lock of DuckLake during the dump and the copy.
The [DuckLake maintenance](#ducklake-maintenance) takes the same lock before it deletes files.
No file that the dump names can therefore disappear before its copy is complete.
A cleanup by hand in a SQL client does not take the lock, so do not run one during the backup.

The CronJob is off by default.
It needs `lake.format: ducklake`, `ducklakeStorage.backend: s3` and the PostgreSQL of the chart (`zitadel-db.enabled: true`).
The chart refuses the setting without these three values.
It also refuses the data bucket and the bucket of the Iceberg warehouse as backup bucket.
The Compose stack has no backup.

#### Rights for the backup bucket

The recipe `just prod-backup-bucket` uses the account in `~/.config/platform/ovhcloud.secrets`.
An account with all actions on the project, as in [section 1](#1-prepare-the-ovhcloud-account), has enough rights.
An account with separate actions needs these rights:

- `user/create` and the other actions for project users.
- The actions for the S3 keys and the S3 policy of a user.
- The actions to create, read and change a bucket.
- `storage/object/bucket/lifecycle/get` and `storage/object/bucket/lifecycle/edit`.

In the project `platform-demo`, the path B account does not have `user/create` or the two lifecycle actions.
[ADR 0023](adr/0023-dev-integration-cluster-in-demo-project.md) lists its rights.
Use another account that has these rights.

The recipe also needs the state bucket of sections 2 and 3.
The state bucket of `platform-demo` was removed in [#356](https://github.com/ceferonl/polder/issues/356).
Without a new state bucket, the recipe does not work in that project.

#### Turn on the nightly backup

1. Create the backup bucket.

   ```bash
   just prod-backup-bucket
   ```

   The recipe applies the plan without a question.
   The bucket is in region `DE`, outside the region of the cluster.
   To use another region, set `TF_VAR_backup_region` in `~/.config/platform/ovhcloud.secrets` before the first run.
   Only the backup bucket uses this variable, so the region of the data bucket stays the same.
   Its OpenTofu state is separate, so `just prod-destroy` keeps the bucket.
   The bucket is in the same OVHcloud project, so it does not protect against the loss of that project.
2. Create the Secret `srdp-backup-s3-writer` from the outputs `writer_access_key_id` and `writer_secret_access_key`.

   ```bash
   cd deploy/opentofu/ovhcloud/backup
   source ../secrets.sh
   export KUBECONFIG="$PWD/../kubeconfig.yaml"
   kubectl -n srdp create secret generic srdp-backup-s3-writer --dry-run=client -o yaml \
     --from-file=key-id=<(tofu output -raw writer_access_key_id) \
     --from-file=secret=<(tofu output -raw writer_secret_access_key) | kubectl apply -f -
   tofu output bucket
   tofu output s3_host
   tofu output s3_region
   cd -
   ```

3. Add this block to `values-prod.yaml`, with the last three outputs of step 2.

   ```yaml
   offsiteBackup:
     enabled: true
     s3:
       bucket: "<bucket>"
       endpoint: "<s3_host>"
       region: "<s3_region>"
   ```

4. Use a platform release that contains [#422](https://github.com/ceferonl/polder/issues/422) for the chart, for `setup.image.tag` and for `hub.image.tag`.
   The Job runs in the image `srdp-platform-setup`.
   The releases up to `0.1.0-rc.9` do not have the backup module.
   The releases up to `0.1.0-rc.10` have no `platform-hub`.
5. Deploy with `just prod-full-platform <version>`, or with `just prod-full` without the platform layer.
6. Make sure that DuckLake has data files, because the Job fails on an empty data bucket.
7. Start the first backup by hand.

   ```bash
   kubectl create job srdp-offsite-backup-manual --from=cronjob/srdp-offsite-backup -n srdp
   kubectl get job srdp-offsite-backup-manual -n srdp
   ```

8. Look at the logs, as [See if a backup failed](#see-if-a-backup-failed) shows.
   The last line of a good backup has the text `is complete`.
9. Delete the Job, so that you can use its name again.

   ```bash
   kubectl delete job srdp-offsite-backup-manual -n srdp
   ```

10. [Save the Secrets](#save-the-secrets), because the backup does not hold them.

The work volume holds the dump first, and then one data file at a time.
The Job removes the dump from the volume before it copies the first data file.
Keep `offsiteBackup.workSize` higher than the size of the largest of these files.
The default of 10Gi is enough, because a file larger than 5 GiB makes the backup fail.

#### What a backup folder holds

The name of a folder is the start time in UTC and a random part, such as `20261225T010003Z-1a2b3c4d`.
With `offsiteBackup.s3.prefix`, the folders are below that prefix.

| Object in the folder | Content |
|:---|:---|
| `dump/pg_dumpall-<time>.pgdump` | The dump with all roles and databases |
| `dump/pg_dumpall-<time>.pgdump.sha256` | The checksum of the dump |
| `lake/` | The data files of DuckLake, without the prefix of the data bucket |
| `manifest.json` | The start and end time, the data path, the name and checksum of the dump, and the number and total size of the data files |

The Job compares the size of each object in the bucket with the size that it sent.
Then it writes `manifest.json` as the last object.
A folder without `manifest.json` is not a backup, so do not restore from it.
Such a folder stays after a failed run, until the retention period of the bucket removes it.

#### See if a backup failed

A failed backup gives a failed Job.
The Job does not try again, so the next backup is in the next night.

1. Find the Job.

   ```bash
   kubectl get jobs -n srdp
   ```

2. Read the logs of both containers.

   ```bash
   kubectl logs job/<name> -n srdp -c backup
   kubectl logs job/<name> -n srdp -c dump
   ```

3. If there are no logs, read the events and the conditions of the Job.
   Kubernetes stops a Job after 2 hours (`offsiteBackup.activeDeadlineSeconds`) and then removes its pod.

   ```bash
   kubectl describe job <name> -n srdp
   ```

4. Find the message in [Troubleshooting](07-troubleshooting.md#the-nightly-backup-fails-with-lakelockederror).

A missed night gives no failed Job.
Kubernetes skips a backup that cannot start within 1 hour of its scheduled time.
Check the time of the last good backup too:

```bash
kubectl get cronjob srdp-offsite-backup -n srdp -o jsonpath='{.status.lastSuccessfulTime}'
```

The platform sends no alert for a failed or missed backup.
Check this time at least once a week.
The bucket deletes old backups also when no new backup comes, as [Retention period](#retention-period) describes.

#### The keys of the backup bucket

The Secret `srdp-backup-s3-writer` has the key of a user that only writes backups.
Its policy lets it write objects and list the bucket.
It cannot read or delete an object, and it cannot delete an old version.

The key can overwrite an object.
The bucket has versioning, so the overwritten object stays in the bucket as an old version.

A restore needs the key of the owner of the bucket.
This key is in the outputs `access_key_id` and `secret_access_key`.
Do not put it in the cluster, because it can delete backups and their versions.

This command lists all versions of the objects in one folder.
It needs the [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html).

```bash
cd deploy/opentofu/ovhcloud/backup
source ../secrets.sh
bucket="$(tofu output -raw bucket)"
endpoint="https://$(tofu output -raw s3_host)"
region="$(tofu output -raw s3_region)"
key_id="$(tofu output -raw access_key_id)"
secret="$(tofu output -raw secret_access_key)"
AWS_ACCESS_KEY_ID="$key_id" AWS_SECRET_ACCESS_KEY="$secret" AWS_DEFAULT_REGION="$region" \
  aws s3api list-object-versions --bucket "$bucket" --prefix "<folder>/" --endpoint-url "$endpoint" \
  --query 'Versions[].[Key,VersionId,IsLatest,LastModified]' --output table
unset key_id secret
cd -
```

In a correct folder, each object has one version.
The Job never writes to the same folder twice, because it does not try again and each run makes a new folder.
A second version therefore has one of these two causes:

- The S3 client sent one upload again after a network error.
- Someone else used a key of the bucket to overwrite the object.

Do not trust the current versions in the folder when an object has two or more versions.
The checksums do not show an overwrite, because the key can also overwrite `manifest.json` and the `.sha256` file.
Use the oldest version of each object in the folder, also of `manifest.json`.
Read it with `aws s3api get-object` and the option `--version-id`, with the key of the owner.
Do this soon, because the bucket deletes an old version after `retention_days`.

#### Retention period

The bucket and the volume each have their own retention period.

| Place | Setting | Default |
|:---|:---|:---|
| Backup bucket | `retention_days` in `deploy/opentofu/ovhcloud/backup` | 14 days |
| Volume in the cluster | `zitadel-db.backup.cronjob.retentionDays` in the values file | 14 days |

To change the period of the bucket, add `export TF_VAR_retention_days="<days>"` to `~/.config/platform/ovhcloud.secrets`.
Then run `just prod-backup-bucket` again.

A backup in the bucket expires after `retention_days`.
It then becomes an old version, and its data stays in the bucket.
The bucket deletes an old version `retention_days` after it became old.
The data of a backup is therefore gone after about two times `retention_days`.
OVHcloud does this cleanup asynchronously, so the data can stay longer.
Count on this longer period for personal data and for the costs.

**Warning:** The bucket deletes by age only, and it also deletes the last good backup.

- After `retention_days` without a good Job, the bucket has no current backup.
- After about two times `retention_days` without a good Job, the data of all backups is gone.
- The period also continues after the loss of the cluster and during the rebuild.
- An expired folder disappears from a normal listing of the bucket.
- The platform sends no alert for this.

Check `lastSuccessfulTime` at least once a week, as [See if a backup failed](#see-if-a-backup-failed) shows.

You can read an expired backup as an old version until the bucket deletes that version.
This command lists each `manifest.json` in the bucket, also of expired backups.
It uses the key of the owner and needs no folder name.

```bash
cd deploy/opentofu/ovhcloud/backup
source ../secrets.sh
bucket="$(tofu output -raw bucket)"
endpoint="https://$(tofu output -raw s3_host)"
region="$(tofu output -raw s3_region)"
key_id="$(tofu output -raw access_key_id)"
secret="$(tofu output -raw secret_access_key)"
AWS_ACCESS_KEY_ID="$key_id" AWS_SECRET_ACCESS_KEY="$secret" AWS_DEFAULT_REGION="$region" \
  aws s3api list-object-versions --bucket "$bucket" --endpoint-url "$endpoint" \
  --query "Versions[?ends_with(Key, 'manifest.json')].[Key,VersionId,IsLatest,LastModified]" --output table
unset key_id secret
cd -
```

The third column shows `True` for a current version and `False` for an old version.
A folder with only `False` is expired.
To read its objects, use the versions of that folder, as [The keys of the backup bucket](#the-keys-of-the-backup-bucket) shows.

The volume in the cluster works in another way.
Its Job deletes old dumps only after a good new dump, so the old dumps stay when each dump fails.
The volume also stays after `helm uninstall`.
After a loss of PostgreSQL, a new and empty platform on the same volume also makes good dumps.
Its Job then deletes your old dumps when they are `retentionDays` old.
Copy the old dumps to a place outside the cluster before a new platform runs on that volume.

#### What the backup does not hold

- The Secrets of the cluster, also not `login-client`, `iam-admin-pat` and `iam-admin` of Zitadel.
  [Save the Secrets](#save-the-secrets) yourself.
- A managed PostgreSQL, such as path C.
  Use the backup of the provider for its databases.
- The files of the Iceberg warehouse.
  With `lake.format: iceberg`, the chart refuses the backup.
  With `lake.format: ducklake` and `lakekeeper.enabled: true`, the backup runs and leaves the warehouse out.
- The data files with `ducklakeStorage.backend: local`.
- A dump or a data file larger than 5 GiB.
  Such a file makes the whole backup fail.

#### What was tested for the nightly backup

A run on 2026-12-25 tested the Job and the bucket on OVHcloud, with chart `0.1.0-rc.10` as a fresh install.
[What was tested](#what-was-tested) gives the versions.

- The CronJob started the Job itself, on a test schedule of every 15 minutes.
  The Job took 12 s for a dump of 2.1 MB and 10 data files of 0.1 MB.
- The backup had the same data files as the data bucket, by name and size.
- OVHcloud refused a read and a delete with the key of the writer, also for an old version.
- After the writer replaced an object, the owner still read the old version.
- OVHcloud gave back the two retention rules, with 14 days for backups and 14 days for old versions.

Nobody has seen the bucket delete an old backup, because that takes at least 14 days.
Nobody has tested the recipe `just prod-backup-bucket` itself, because the test uses the same module from its own root.

These tests ran without a cluster and without OVHcloud:

- Unit tests of the backup module and of the rendered chart.
- A test of the S3 code against a Garage container.
- A run of the rendered dump script against a temporary PostgreSQL 18 container.
- `tofu test` of the bucket with a mocked provider.
- The local rehearsal of the recovery test, which does not run the backup module.

### Save the Secrets

Save the Secrets outside the cluster, with mode 600.
Do not put them in the backup bucket.
Save them again after each change of a Secret.

Save these Secrets and files:

- Every Secret in `deploy/secrets.toml` without a `scope`, except `srdp-ducklake-s3-writer`, `srdp-ducklake-s3-reader` and `srdp-backup-s3-writer`.
  These three hold S3 keys, which come from the OpenTofu outputs.
- The key `replication-password` of `srdp-postgres`.
- The Secrets `login-client`, `iam-admin-pat` and `iam-admin`, which Zitadel makes at the first install.
- The file `zitadel-service-accounts-kind.secrets` with the service accounts of the OEAPI.

The setup Job of Zitadel does not make its three Secrets again on a restored database.
Without `login-client`, the login page does not start.
Without `iam-admin-pat`, `just prod-demo-accounts` fails, and the API does not start.
Keep the `masterkey` of `srdp-zitadel`, because Zitadel needs it to decrypt the secrets in its database.
The need for the `masterkey` follows from the design, and no test left it out.
Nobody has tested a restore with Lakekeeper and OpenFGA.

### Restore in an empty environment

On the test cluster, `just restore-test-lose` did step 1 and `just restore-test-restore` did steps 2 to 18.
The recipe `just restore-test-check` did steps 19 and 20.
Nobody has done them by hand on another cluster.
The second run restored from a folder of the nightly Job.

First protect the backups, because the bucket also deletes them during the recovery.
Do one of these two actions before all other work:

- Raise `TF_VAR_retention_days` in `~/.config/platform/ovhcloud.secrets`, and run `just prod-backup-bucket`.
  Make the period longer than the age of the backup and the time for the recovery together.
  A backup that already expired stays an old version after this change.
- Copy the backup folder to a place outside this bucket, with the key of the owner.

If the old volume with dumps still exists, copy its dumps to a place outside the cluster too.
[Retention period](#retention-period) gives the reasons.
Nobody has tested these actions at OVHcloud.

Then choose the backup folder with the key of the owner of the backup bucket.
Take the newest folder with a `manifest.json` from before the loss.
The command in [Retention period](#retention-period) lists these folders, also the expired ones.
List the versions of its objects, as [The keys of the backup bucket](#the-keys-of-the-backup-bucket) shows.
If an object has two or more versions, use the oldest version of each object in the steps below.
[What a backup folder holds](#what-a-backup-folder-holds) describes its objects.

1. Remove the load balancer, the volumes, the gateway and the private network of the old cluster.
   The quota of a region can allow only one gateway and one load balancer.
   [Clean up](#8-clean-up) describes what MKS leaves behind.
2. Build the cluster and an empty data bucket with OpenTofu.
3. Create the namespace `srdp`.
4. Apply the saved Secrets.
   Take the S3 keys of DuckLake from the new OpenTofu outputs.
   Take `srdp-backup-s3-writer` from the outputs of the backup bucket, as [Turn on the nightly backup](#turn-on-the-nightly-backup) shows.
5. Copy the data files from the folder `lake/` of the backup into the new data bucket.
   Put them below the prefix in `ducklakeStorage.s3.prefix`.
6. Apply the custom resource definitions of Traefik.
7. Wait until these definitions are `Established`.
8. Install only Traefik and PostgreSQL.
   Set the other components to `enabled: false`.
   Also set `offsiteBackup.enabled: false`, and keep this value until step 20.
   A nightly backup keeps the database `ducklake` open during step 14, and it can save a platform that is only partly restored.
9. Point the DNS records of the old domain at the new load balancer.
   Keep the old domain, because the restored Zitadel knows only that domain.
10. Write down the suspend value of the CronJob `db-postgresql-primary-pgdumpall`.
    Without replication, the name is `db-postgresql-pgdumpall`.
11. Suspend this CronJob, because a dump keeps the databases open.
12. Wait until no Job of the CronJob runs.
13. Make sure that no other pod uses the databases.
14. Compare the checksum of the dump with its `.sha256` file.
    This check finds a damaged copy, and only the list of versions shows an overwritten dump.
    Then load the dump with `psql` as the user `postgres`.
    Accept only the errors `current user cannot be dropped` and `role "postgres" already exists`.
15. Set the CronJob back to its old suspend value.
    Without this step, the new cluster can stay without nightly dumps.
16. Set `data_path` in the DuckLake catalog to the new data bucket, before an app starts.

    ```sql
    UPDATE public.ducklake_metadata SET value = '<new path>' WHERE key = 'data_path' AND value = '<old path>';
    ```

    The key `data_path` in `manifest.json` gives the old path.
    Make sure that `psql` reports `UPDATE 1`.
17. Install the rest of the platform with the same chart version.
    Keep `offsiteBackup.enabled: false`.
    The Job `srdp-setup` sets the password of each database role to the value in its Secret.
18. Run `just prod-demo-accounts <folder>` with the folder of the saved service accounts.
    This creates the ConfigMap `srdp-oeapi` again.
19. Compare the content of the tables with the backup.
    A row count of DuckLake can come from the catalog, so read all columns.
20. Start the schedules and sensors.
    Then set `offsiteBackup.enabled: true` again, and deploy once more.
    Without this, the new cluster has no nightly backup outside the cluster.

Do not skip step 16.
The platform code sets `OVERRIDE_DATA_PATH`, so it also runs while the catalog names the old bucket.
A DuckLake client without that option stops with `does not match existing data path in the catalog`.
The catalog would also name a bucket that is gone.

With the HR layer, compare `hr` and `ods` with the backup before step 17.
The Job `hr-source-seed` fills an empty HR source again, and that hides a failed restore.

### Runbook: recovery test

Run `just restore-test-down` on the same day as `just restore-test-up`.
The cluster costs money until then, and no recipe stops it for you.

Do this test each year.
The recipes work only in the project `platform-demo`, on a cluster that they build themselves.
Start at most two new tests per week.
Each new test has a new run ID and asks Let's Encrypt for about eight certificates.
Let's Encrypt gives 50 certificates per week for `cefero.nl`, for all environments together.

#### Before you start

1. Make sure that these programs are on the host: `tofu`, `kubectl`, `helm`, `dig`, `just`, `uv`, `jq` and `curl`.
   For the video only, also make sure that `ffmpeg`, `ffprobe` and `git` are on the host.
2. Make sure that the files in the table below are in `~/.config/platform/` with mode 600.
3. Make sure that GRA11 is empty in `platform-demo`, also its quota.
   The test needs the only gateway and the only load balancer of that region.
4. Make sure that the zone `stage.platform.cefero.nl` holds only its own `NS` and `SOA` records.
5. Make sure that the state bucket in `ovhcloud-backend.hcl` exists, because the test cluster keeps its state there.

The project `platform-demo` has no permanent state bucket since #356.
Make a temporary one with [Make a state bucket for the test](#make-a-state-bucket-for-the-test).

| File | Keys |
|:---|:---|
| `ovhcloud.secrets` | `TF_VAR_service_name`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` |
| `ovhcloud-dev.secrets` | `TF_VAR_service_name`, `OVH_PLAN_CLIENT_ID`, `OVH_PLAN_CLIENT_SECRET` |
| `ovhcloud-admin.secrets` | `OVH_CLIENT_ID`, `OVH_CLIENT_SECRET` |
| `ovhcloud-padc-dns.secrets` | `DNS_STAGE_CLIENT_ID`, `DNS_STAGE_CLIENT_SECRET` |
| `ovhcloud-backend.hcl` | The backend of the state bucket, as [section 3](#3-configure-the-backend) describes |

The recipe `just restore-test-up` checks the programs, the keys, the region and the zone.
It stops when one of them is not correct.
It does not check `ffmpeg`, `ffprobe` or `git`.
The recipe `just restore-test-film` checks these three programs.

#### Make a state bucket for the test

The path B account may not create a user in `platform-demo`, so it cannot make the state bucket.
The temporary client of the test has this right.
These steps create that client first, and `just restore-test-up` then uses the same client.

1. Create the client with the admin account.

   ```bash
   cfg="$HOME/.config/platform"
   umask 077
   (
     set -euo pipefail
     set -a; . "$cfg/ovhcloud-admin.secrets"; set +a
     export TF_VAR_service_name="$(. "$cfg/ovhcloud.secrets"; echo "$TF_VAR_service_name")"
     cd deploy/opentofu/ovhcloud/restore-test/access
     tofu init -reconfigure -input=false -backend-config="path=$cfg/ovhcloud-restore-test-access.tfstate"
     tofu apply
     printf 'RESTORE_TEST_CLIENT_ID=%q\nRESTORE_TEST_CLIENT_SECRET=%q\n' \
       "$(tofu output -raw client_id)" "$(tofu output -raw client_secret)" > "$cfg/ovhcloud-restore-test.secrets"
   )
   ```

2. Make a temporary `deploy/opentofu/ovhcloud/secrets.sh` that uses this client.
   Git ignores the file, and it holds no values.
   If the file is a symlink, delete the symlink first.

   ```bash
   cat > deploy/opentofu/ovhcloud/secrets.sh <<'EOF'
   . "$HOME/.config/platform/ovhcloud.secrets"
   . "$HOME/.config/platform/ovhcloud-restore-test.secrets"
   export TF_VAR_service_name OVH_ENDPOINT=ovh-eu
   export OVH_CLIENT_ID="$RESTORE_TEST_CLIENT_ID" OVH_CLIENT_SECRET="$RESTORE_TEST_CLIENT_SECRET"
   EOF
   ```

3. Run `just prod-bootstrap`.
   If it stops with `InvalidAccessKeyId` or `SignatureDoesNotMatch`, wait two minutes and run it again.
   A new S3 key does not work immediately.
4. Put the two `AWS_*` lines in `ovhcloud.secrets`, as [section 2](#2-create-the-state-bucket) describes.
   The script there replaces lines, so add empty lines for the two keys first if they are absent.
5. Make `ovhcloud-backend.hcl`, as [section 3](#3-configure-the-backend) describes.
6. Delete `deploy/opentofu/ovhcloud/secrets.sh`.

#### Run the test

Run the recipes in this order.
Each recipe checks that the run is in the correct phase.
The two film steps are optional, so `just restore-test-lose` does not wait for the film.
Only one recipe can run at a time.

| Step | Command | What it does | Time in the second run |
|:---|:---|:---|:---|
| 1 | `just restore-test-up <version>` | Creates the temporary client, the backup bucket, the cluster and the DNS records. Installs the chart, runs the HR chain and checks the platform | 1183 s |
| 2 | `just restore-test-backup` | Proves that the key of the nightly backup cannot read or delete. Records the state of all tables, waits for the next nightly Job, compares its backup with the data bucket and saves the Secrets | 371 s, with a wait of 5 min for the Job |
| 3 | `just restore-test-film before` | [Films](#film-the-test) the platform before the loss. [Look at this part](#film-the-test) before step 4 | 66 s |
| 4 | `just restore-test-lose` | Changes data after the backup. Then it destroys the cluster and the data bucket | 366 s |
| 5 | `just restore-test-restore` | Builds an empty cluster and restores the backup | 872 s |
| 6 | `just restore-test-check` | Compares all tables with the backup, runs the HR chain, checks the OEAPI and the login, and writes the report | 200 s |
| 7 | `just restore-test-film after` | [Films](#film-the-test) the restored platform and makes the video | 116 s |
| 8 | `just restore-test-down` | Removes everything and checks that nothing is left | 260 s |

On the test cluster, the CronJob `srdp-offsite-backup` starts every 15 minutes.
The recipe `just restore-test-backup` stops the schedules and sensors of Dagster and starts no Job itself.
It waits at most 30 minutes for a Job that starts after it recorded the tables.
It stops when that Job fails, or when a data file in the backup differs in name or size from the data bucket.

The recipe `just restore-test-lose` also removes the old load balancer, volumes, gateway and private network.
The restore needs this, because GRA11 has room for only one gateway and one load balancer.

For `<version>`, use a chart version that holds the same Python modules as your checkout.
The recipes start these modules in the published images.
The recipe refuses the versions `0.1.0-rc.1` to `0.1.0-rc.7`, because #467 moved modules after these releases.
It also stops before it creates anything when the registry does not have the version.
Use a release that contains #422, because older charts do not have the CronJob `srdp-offsite-backup`.
With an older chart, `just restore-test-up` stops with `has no offsiteBackup` before it creates anything.
If there is no such release, [make a release](#make-a-release) first.

The recipes print long output, and a recipe can take 35 minutes.
To run a recipe outside your terminal session, use these commands on a host with systemd:

```bash
just _restore-test-bg restore-test-up <version>
just _restore-test-wait restore-test-up
```

The second command exits with 75 while the recipe still runs.
Then run the second command again.

The report is `~/.config/platform/restore-test-logs/<run ID>/report.md`.
The report and the logs stay after `just restore-test-down`.
The saved Secrets in `~/.config/platform/restore-test/` do not stay.

To see what fails without the Secrets of Zitadel, run `just restore-test-restore omit-zitadel-secrets` after step 4.
This took 1560 s in the first run.
Then run steps 4 and 5 again.
In that run, the second `just restore-test-lose` took 213 s, because it only destroys.

#### Remove the state bucket of the test

The recipe `just restore-test-down` keeps the state bucket, because the bucket existed before the test.
It removes the client that made the bucket.
Do these steps after `just restore-test-down` when you made the bucket only for this test.

1. Do steps 1 and 2 of [Make a state bucket for the test](#make-a-state-bucket-for-the-test) again.
2. Make sure that the object `platform/restore-test.tfstate` has an empty list `resources`.
   Make sure that the bucket has no other object.
   If one of these is not true, stop, because the bucket still holds the state of a cluster.
3. Delete all versions and delete markers in the bucket with the state key.
4. In `deploy/opentofu/ovhcloud/bootstrap`, run `source ../secrets.sh`.
5. Run `tofu plan -destroy -out=state.plan`.
   Make sure that the plan destroys only the user, the key, the policy, the bucket and the suffix.
6. Run `tofu apply state.plan`, and then delete `state.plan`.
7. In `deploy/opentofu/ovhcloud/restore-test/access`, run `tofu destroy` with the admin account and the variables of step 1.
8. Delete these files in `~/.config/platform/`: `ovhcloud-bootstrap.tfstate`, `ovhcloud-backend.hcl`, `ovhcloud-restore-test.secrets` and `ovhcloud-restore-test-access.tfstate`.
   Delete their `.backup` files too.
9. Delete the two `AWS_*` lines in `ovhcloud.secrets`, and delete `deploy/opentofu/ovhcloud/secrets.sh`.

#### Film the test

The video shows the platform before the loss and after the restore.
You film it in two parts.

| Command | What it films | When it can run |
|:---|:---|:---|
| `just restore-test-film before` | The title, the login page, the last successful run of the HR chain, the answers of the API and the rows of each layer | After step 2 and before step 4 |
| `just restore-test-film after` | The loss, the restore steps, the comparison with the backup, the login page, a new run, the API and the closing page | After step 6 |

The recipe stores the part `before` in `~/.config/platform/restore-test/film/before/`.
It stops when a file is not a video or is shorter than its subtitles.

Look at the part `before` before you run `just restore-test-lose`:

1. Open the five `.webm` files in `~/.config/platform/restore-test/film/before/`.
2. Make sure that each file shows its scene from the table above.
3. If a file is wrong, run `just restore-test-film before` again.
4. Then look at the new files.

The part `after` joins both parts into one video.
The video is `~/.local/share/platform/opname/<time>/hersteltest-platform.webm`, with its subtitles in `hersteltest-platform.srt`.
The recipe logs the path of the video.

You cannot film the part `before` after `just restore-test-lose` starts.
The video is then not possible for this test.
You can run `just restore-test-film before` again before that moment.
A failed second call keeps the earlier part.

If `just restore-test-film after` fails, it keeps the part `before`, and you can run the command again.

Film both parts before `just restore-test-down`.
That recipe removes the state directory with the part `before`.
The finished video is outside this directory and stays.

[The page about the videos](demo/videos.md#de-video-van-de-hersteltest) lists what each scene checks.

#### When a recipe fails

| Recipe | What to do |
|:---|:---|
| `restore-test-up` | Run it again with the same version. It continues where it stopped. If the message names `restore-test-down`, run that recipe first |
| `restore-test-backup` | Run it again. It records the tables again and waits for a new Job. If a Job failed, first [read its logs](#see-if-a-backup-failed) |
| `restore-test-lose` | Run it again |
| `restore-test-restore` | Run `just restore-test-lose` first. Then run the restore again |
| `restore-test-check` | Run it again. It does not repeat a comparison that succeeded |
| `restore-test-film` | Run the same part again while its phase allows it. A failed call keeps an earlier part `before` |
| `restore-test-down` | Run it again. It works from every phase. If the message holds `the project differs from before.json`, do the steps below first |

If you press Ctrl-C while OpenTofu runs, wait until the recipe ends.
OpenTofu then saves its state, and a second Ctrl-C can prevent this.
If you stop the test, run `just restore-test-down`.
A test from before #356 has its state under another key.
Do not run `just restore-test-down` for such a test from a newer checkout.
That run removes the backup and leaves the cluster.
Run `just restore-test-down` from the checkout that started the test.
If this recipe fails, something can be left that costs money.
The temporary client and `~/.config/platform/restore-test/` then stay, so that you can run the recipe again.

A message can ask you to delete a cluster or a load balancer by hand.
Find that resource in the OVHcloud Control Panel.
Delete it only when it belongs to this test.
Then run `just restore-test-down` again.

The recipe `just restore-test-down` can stop with `the project differs from before.json`.
The file `~/.config/platform/restore-test/before.json` holds the clusters, networks, users and buckets from before the test.
The recipe compares the whole project with this file, so any other change during the test also gives this message.
Examples are a change for dev and a first run of `just prod-backup-bucket`.
The same change then stops each later run of the recipe.

1. Read each item in the message.
   If an item is an error of an API call, such as `GET /v1/...: status 500`, run `just restore-test-down` again.
2. Find each other item in the OVHcloud Control Panel, and find out if it belongs to this test.
   The message gives only the ID of a user.
   The API call `GET /v1/cloud/project/<project ID>/user` gives the description of each ID.
   The users of this test have the description `platform restore test`, `platform restore test writer`, `platform DuckLake writer (Dagster)` or `platform DuckLake reader (apps)`.
   The buckets of this test are `platform-restore-test-<suffix>` and `platform-lakehouse-<suffix>`.
   Another environment can use the same names, so also compare the creation date with the start of the test.
   Compare the full name, because the resources of dev have almost the same names.
   Never delete these resources, because they are not of this test:

    - The state user `platform OpenTofu state` and the state bucket `platform-tfstate-<suffix>`.
      Before the rename of #356, their names were `srdp-hhs OpenTofu state` and `srdp-hhs-tfstate-<suffix>`.
    - The users `platform backup` and `platform backup writer` and the bucket `platform-backup-<suffix>`.
      This bucket holds the [nightly backups](#nightly-backup-outside-the-cluster) of the platform.
    - The integration cluster of dev, its network and its gateway.
      Their name is `platform-dev-integration`, or `srdp-hhs-dev-integration` before the rename of #356.

3. If the item belongs to this test, delete it by hand.
4. If the item does not belong to this test, change `before.json` as the table below shows.
   This also applies to the users and the bucket of the nightly backups.
5. Run `jq . ~/.config/platform/restore-test/before.json`, and correct the file if this gives an error.
6. Run `just restore-test-down` again.

| Item in the message | Change in `before.json` |
|:---|:---|
| `cluster added: <ID> (<text>)` | Add `"<ID>": "<text>"` to `clusters` |
| `network added: <ID> (<name> vlan <number>)` | Add `{"id": "<ID>", "name": "<name>", "vlan": <number>}` to `networks`. For `vlan None`, write `null` as the number |
| `user added: <ID>` | Add `"<ID>"` to `user_ids`, with the quotes |
| `bucket added: <name>` | Add `"<name>"` to `buckets` |
| `<kind> removed: <ID>` | Delete the entry with this ID or name |
| `<kind> changed: <ID> (<old> -> <new>)` | Replace the old values of this entry with the new ones |

### DuckLake maintenance

The job `lake_maintenance_job` cleans up DuckLake.
The schedule `lake_maintenance_schedule` starts it each day at 04:30 (Europe/Amsterdam).
The schedule is on by default.
It skips a day while a run of the job is still active.
Only the code location `hr` has this job, so a deploy without `hr` has no maintenance.
With `LAKE_FORMAT=iceberg`, the schedule skips every day, because the platform has no maintenance for Iceberg tables.
[Limits of Iceberg](04-architecture.md#limits-of-iceberg) describes what that means.

The job does four steps in this order:

1. It merges small data files.
2. It expires snapshots that are older than the retention time.
3. It deletes files that DuckLake scheduled for deletion more than 2 days ago.
4. It deletes orphaned files that changed more than 2 days ago.

Step 2 keeps the newest snapshot.
It also keeps the last 145 versions of `platinum.fte_per_ou`.
Step 4 deletes nothing when an orphaned file is older than the catalog, and the job then fails.

#### One data path for one catalog

One data path belongs to one catalog.
Step 4 deletes each old `.parquet` file below the data path that the catalog does not know.
With the `s3` backend, the data path is the bucket and the prefix.
The chart has an empty prefix by default, so the data path is then the whole bucket.

- Do not put other Parquet files or backups below the data path.
- Do not put the data path of another catalog below it.
- If two catalogs share a bucket, give each catalog its own prefix.
- Do not put one of these prefixes below another one.
- Give the warehouse of Iceberg its own bucket, or a prefix outside the data path.

`srdp-setup` and the chart enforce this last rule, also when the deploy uses only one of the two formats.
They refuse one bucket with equal prefixes, or with one prefix below the other.
An empty prefix is the whole bucket.
They compare the names of the buckets and not the endpoints.

A restored copy of the catalog can point at a live bucket.
The newer files in that bucket are orphaned files for this older catalog.
`ForeignFileError` does not occur then, because these files are newer than the catalog.
Stop `lake_maintenance_schedule` in every such copy before its first run.

#### What was tested for the job

The test suite tests the job with local data files.
Nobody has tested the job with DuckLake on S3.
Nobody has tested a tick of a deployed Dagster daemon.

#### Retention time

The retention time is 7 days by default, and at least 1 day.
In Compose, set `LAKE_MAINTENANCE_RETENTION_DAYS` in `.env`.
In Kubernetes, set `ducklakeMaintenance.retentionDays` in your values file.

The report looks back at most 144 versions of its table.
With a run every 10 minutes, these versions cover 24 hours.
The 7 days give margin for a failure during a weekend.
The 145 kept versions cover a longer stop of the chain.

#### Removed personal data

The job deletes only files that no kept version uses, such as files of replaced or dropped tables.
While the chain runs and each daily run succeeds, such a file is gone after at most about 11 days.
These days are 7 days of retention, 2 days of step 3 and up to 2 days for the daily runs.
A failed run makes this period longer.
A longer retention time makes this period longer.
While the chain stands still, the kept versions can hold a file longer.
A backup keeps its own copy.

The job does not erase these rows:

- Rows that a `DELETE` removed from a table.
- Rows in bronze, because bronze only grows.

These rows stay in their Parquet file while DuckLake uses that file.
An erasure request remains a separate operation, as [ADR-0004](adr/0004-data-organization-and-ingestion.md) describes.
After the `DELETE`, also run `ducklake_rewrite_data_files` with `delete_threshold => 0`.
The job does not do this rewrite.
The next daily runs of the job then expire the old snapshots and delete the old file, within the periods above.
A one-time check showed that the rewrite removes the deleted rows.
That check used a small table and a local catalog file, not PostgreSQL.

#### Backup while Dagster runs

The [nightly backup outside the cluster](#nightly-backup-outside-the-cluster) takes the file lock of DuckLake itself.
It needs no other steps while Dagster runs.
The backup starts at 01:00 UTC, and the maintenance starts at 04:30 (Europe/Amsterdam).
If the two overlap, the second one waits at most 30 minutes for the lock.

Use the steps below only when you cannot use the nightly backup, such as with the `local` backend.
They hold the same lock.
This backup holds only the `ducklake` database and the data files.
It holds no other database, no roles and no Secrets.
It does not replace the nightly backup outside the cluster.
[Restore in an empty environment](#restore-in-an-empty-environment) needs the dump of all databases.
The job takes this lock before it deletes files.
A manual cleanup in a SQL client does not take the lock.

The CronJob of 02:00 UTC does not take the lock, and its dump holds no data files.
[What the chart backs up](#what-the-chart-backs-up) gives the limit of such a dump.

The test suite tested the lock with `psql` against a PostgreSQL container.
Nobody has tested it on a cluster.

1. Use `psql` 16 or newer, because the script uses `SHELL_ERROR`.
2. Write a script `lake-backup.sh` that runs `pg_dump` of the database `ducklake`.
3. Let the same script then copy the data files.
   With the `s3` backend, the files are in the data bucket.
   With the `local` backend, they are in the volume `ducklake-data`.
   Copy them to a place outside the cluster or the host, and outside the data path of DuckLake.
4. Make the script stop with a non-zero exit code when a step fails.
5. Make `lake-backup.sh` executable.
6. Save the lines below as `lake-backup.sql`.

   ```sql
   SELECT pg_advisory_lock(450422);
   \! ./lake-backup.sh </dev/null
   \if :SHELL_ERROR
   DO $$ BEGIN RAISE EXCEPTION 'backup failed'; END $$;
   \endif
   SELECT 1;
   ```

7. Connect directly to PostgreSQL, not through a pooler in transaction mode.
8. Connect to the catalog database, because the lock applies to one database.
9. Run `psql` from the directory that holds both files.

   ```bash
   psql -v ON_ERROR_STOP=1 -h <host> -U <user> -d ducklake < lake-backup.sql
   ```

10. Check that the exit code is 0.

The lock stays until the `psql` session ends.
The text `</dev/null` stops your script from reading the rest of the SQL script.
The line `SELECT 1;` makes `psql` fail when its session ended during the copy, because the lock is then gone.

#### When the job fails

| Error | What to do |
|:---|:---|
| `LakeLockedError` | A backup still holds the lock. Wait until the backup is complete. Then start the job again |
| `KnownFileError` | Do not bypass this error. Compare `DUCKLAKE_DATA_PATH`, or for `s3` the bucket and prefix in `DUCKLAKE_S3_*`, with the `data_path` row in `ducklake_metadata`. See [duckdb/ducklake#1105](https://github.com/duckdb/ducklake/issues/1105) |
| `ForeignFileError` | The data files are older than the catalog, so they can belong to another catalog. Restore the dump of the catalog. Only when the old lake may go, remove the old files yourself, or give the new catalog an empty data path. If the message says that the catalog has no creation time, the job cannot compare the ages and deletes no orphaned file |

The job waits 30 minutes for the lock before it raises `LakeLockedError`.
The variable `LAKE_MAINTENANCE_LOCK_TIMEOUT_SECONDS` sets this time, with a default of 1800.
Compose and the chart do not pass this variable to Dagster.

## 8) Clean up

Empty the DuckLake bucket first, because `tofu destroy` cannot delete a bucket that holds objects.
Empty it in the OVHcloud Control Panel under Object Storage, or with an S3 client and the writer key.
Then run the recipe:

```bash
just prod-destroy
```

This runs `prod-uninstall` first.
That recipe deletes the Traefik LoadBalancer service so OVHcloud releases the load balancer, uninstalls the Helm release, and then removes leftover jobs and PVCs.
Then `tofu destroy` removes the cluster, the node pool, the DuckLake bucket and its users.
The state bucket stays, so the same recipes can build the cluster again.
The backup bucket of `just prod-backup-bucket` also stays, and OVHcloud charges for its data.
No recipe removes that bucket.

Check the OVHcloud Control Panel after the recipe.
Public Cloud must show no instances, volumes, load balancers or gateways, because each of them costs money.
`just prod-destroy` continues when `prod-uninstall` fails, so a volume can stay behind.
In the live run, MKS left the gateway and the private network of the load balancer behind.
Both have the name `k8s-cluster-<cluster ID>`.
Delete the gateway first, and then the private network.

`tofu destroy` can stop with `timeout while waiting kube ... to be DELETED` when the OVHcloud API returns an error 500.
The cluster can still have the status `DELETING`.
Wait until the OVHcloud Control Panel no longer shows the cluster.
Then finish the destroy:

```bash
(cd deploy/opentofu/ovhcloud && source ./secrets.sh && tofu destroy -auto-approve -input=false)
```

Check that `just prod-state-list` shows nothing.

If you prefer manual commands:

```bash
export KUBECONFIG=deploy/opentofu/ovhcloud/kubeconfig.yaml
kubectl delete svc srdp-traefik -n srdp --ignore-not-found
sleep 90
helm uninstall srdp -n srdp
kubectl delete jobs --all -n srdp
kubectl delete pvc --all -n srdp
[ -z "$(kubectl get pv -o name)" ] || kubectl wait --for=delete pv --all --timeout=300s
cd deploy/opentofu/ovhcloud && source ./secrets.sh
tofu init -input=false -backend-config=backend.hcl && tofu destroy -auto-approve
```

### Remove the state bucket

Keep the state bucket when you want to build the cluster again.
Remove it only when `just prod-state-list` shows nothing.
You cannot undo this procedure.

1. Open a shell for this procedure in the repository root.
   Load the keys and the bootstrap state.

   ```bash
   umask 077
   cd deploy/opentofu/ovhcloud/bootstrap
   source ../secrets.sh
   tofu init -reconfigure -input=false -backend-config="path=$HOME/.config/platform/ovhcloud-bootstrap.tfstate"
   ```

2. Compare the bucket of the bootstrap state with the bucket of the backend file.
   The command must print `same bucket`.
   Stop when it prints nothing.

   ```bash
   export STATE_BUCKET="$(tofu output -raw state_bucket)" STATE_ENDPOINT="$(tofu output -raw s3_endpoint)" STATE_REGION="$(tofu output -raw s3_region)"
   grep -qxF "bucket = \"$STATE_BUCKET\"" ~/.config/platform/ovhcloud-backend.hcl && echo "same bucket"
   ```

3. Delete every object version and every delete marker.
   The bucket has versioning, so a normal delete leaves the old versions.
   The script uses the `AWS_*` keys of the state user from `secrets.sh`.

   ```bash
   uv run --no-project --with 'boto3==1.44.21' python - <<'EOF'
   import os

   import boto3
   from botocore.config import Config

   bucket = os.environ["STATE_BUCKET"]
   config = Config(request_checksum_calculation="when_required", response_checksum_validation="when_required")
   s3 = boto3.client("s3", endpoint_url=os.environ["STATE_ENDPOINT"], region_name=os.environ["STATE_REGION"], config=config)


   def versions():
       pages = s3.get_paginator("list_object_versions").paginate(Bucket=bucket)
       return [
           {"Key": item["Key"], "VersionId": item["VersionId"]}
           for page in pages
           for kind in ("Versions", "DeleteMarkers")
           for item in page.get(kind, [])
       ]


   found = versions()
   for start in range(0, len(found), 500):
       s3.delete_objects(Bucket=bucket, Delete={"Objects": found[start : start + 500], "Quiet": True})
   print("found", len(found), "left", len(versions()))
   EOF
   ```

   The last line must end with `left 0`.
4. Plan the destroy.
   The plan must show five resources to destroy, and nothing else.

   ```bash
   tofu plan -destroy -input=false -out="$HOME/.config/platform/state-bucket-destroy.plan"
   ```

5. Apply that plan.

   ```bash
   tofu apply -input=false "$HOME/.config/platform/state-bucket-destroy.plan"
   ```

6. Delete the local files that hold keys or point to the removed bucket.

   ```bash
   rm -f ~/.config/platform/state-bucket-destroy.plan ~/.config/platform/ovhcloud-backend.hcl
   rm -f ~/.config/platform/ovhcloud-bootstrap.tfstate ~/.config/platform/ovhcloud-bootstrap.tfstate.backup
   rm -f .terraform/terraform.tfstate ../.terraform/terraform.tfstate
   ```

7. Close this shell, because it still holds the keys.
