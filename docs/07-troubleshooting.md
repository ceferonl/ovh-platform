---
title: Troubleshooting
icon: lucide/life-buoy
---

# Troubleshooting

### Ingress returns 404 or invalid cert

- Make sure the TLS secret `custom-ingress-cert` exists in the `srdp` namespace (`kubectl get secret custom-ingress-cert -n srdp`).
- For production, Traefik uses Let's Encrypt via the ACME TLS challenge; verify the `certResolver` and ACME email are set in `values-prod.yaml`.
- Regenerate with `mkcert` if the hostnames or IP changed (local dev).
- On a cluster other than kind, confirm that DNS (or your hosts file) points the hostnames to the Traefik IP. `*.srdp.localhost` needs no entries.

### `kind create cluster` fails with "port is already allocated"

- `deploy/kubernetes/kind-config.yaml` maps host ports 80 and 443, which `deploy/docker/docker-compose.yml` also publishes.
- Stop the Compose stack (`just docker-down`) and create the cluster again.
- If the error stays, check what holds the port with `lsof -i :443`.

### Pods stuck in `Pending`

- Check storage and DB connectivity: `kubectl describe pod <name> -n srdp`.
- PostgreSQL runs in-cluster; verify the service is up and its PVC is bound:
  - Local (standalone): service `db-postgresql`, PVC `data-db-postgresql-0`
  - Production (replication): service `db-postgresql-primary`, PVC `data-db-postgresql-primary-0`

### A pod restarts with `OOMKilled`

- Cause: A container used more memory than its limit.
- Find the container with `kubectl -n srdp describe pod <name>`.
- Fix: Raise `<component>.resources.limits.memory` in your values file, for example `api.resources.limits.memory`.
  Then deploy again.
- A code location is a list entry, so follow the list rule in [Resource requests and limits](06-deployment.md#resource-requests-and-limits).
- DuckDB takes 80 % of the memory limit of its container, so a heavy query in the DuckDB UI or marimo can need a higher limit.
- A Dagster run pod takes its limit from the `dagster-k8s/config` tag of its job.
  Without that tag, it takes the limit of its code location.
- Marquez has a fixed Java heap in `marquez.javaOpts`.
  Raise it together with `marquez.resources.limits.memory`.
  Keep it at half of the limit or less.
  A full heap stops the process (`ExitOnOutOfMemoryError`), so the pod then restarts without `OOMKilled`.
- The integration layer runs in the namespace `integration`.
  Find the container that restarts with `kubectl -n integration describe pod <name>`.
- The Java heap of the integration layer is in `<component>.javaOpts`, for example `uc3.javaOpts`.
  Raise it together with `<component>.resources.limits.memory`.
  Follow [Resource requests and limits of the integration layer](06-deployment.md#resource-requests-and-limits-of-the-integration-layer).
- A full Java heap in the integration layer can leave the pod `Running`.
  Search the logs of the pod for `OutOfMemoryError`.

### A pod is missing and the events show `exceeded quota`

- Cause: The `ResourceQuota` of the namespace has no room for the pod.
- Check the refusal with `kubectl -n srdp get events` (reason `FailedCreate`).
- Check what the namespace uses with `kubectl -n srdp describe resourcequota`.
- Fix: Raise the quota, or lower the requests or limits in your values file.
- The integration layer runs in the namespace `integration`.
  Use `-n integration` in these commands for its pods.
- An event with `failed quota` and `must specify limits.cpu` means that a container has no resources.
  Add `resources` to that container, for example in a list that your values file repeats.

### LoadBalancer stays in `Pending`

- Traefik needs a LoadBalancer-capable environment. Check the quotas of your OVHcloud Public Cloud project and that the service type is `LoadBalancer` (see `values-prod.yaml`).

### OAuth login loops or 401s

- Ensure `global.domain`, `zitadel.zitadel.configmapConfig.ExternalDomain`, and the `oauth2-proxy.extraArgs` cookie/whitelist domains all match the URL you are using.
- Run `just docker-oidc` or `just local-oidc` again.
  It adds missing redirect URIs and gives OAuth2-Proxy the client of the Zitadel app.

### Browser rejects the self-signed cert

- Run `just docker-tls` or `just local-tls` again, which installs mkcert's local CA into your system trust store, and restart the browser.
- Firefox keeps its own trust store, so it may need `certutil` (NSS tools) installed before `mkcert` can add the CA there.

### ACME errors / rate limits

- Let's Encrypt blocks `nip.io` frequently and requires public reachability on ports 80/443. Open those ports on the load balancer/security group, or temporarily point Traefik to the staging CA until production issuance succeeds.
- After `just prod-traefik-only`, the Traefik log shows `rejectedIdentifier` for `auth.load_balancer_ip.nip.io`.
  This is the placeholder in `values-prod.yaml`, and the error stops when you fill in the domain.

### Zitadel restarts a few times on the first Kubernetes install

- Cause: Helm starts the Zitadel pod before the hooks that create its tables have run, so it exits with `relation "queue.river_queue" does not exist` and Kubernetes restarts it.
- Fix: none needed. It starts once `zitadel-init` and `zitadel-setup` have completed, usually after 1 to 3 restarts. Check the hooks with `kubectl -n srdp get jobs`.
- Compose is not affected, because `depends_on` orders the steps.

### Zitadel login-client missing

- Cause: The setup Job of Zitadel makes `login-client` only on an empty database.
  If the database already holds Zitadel data, the Job does not make the Secret again.
  The pod of the login page then waits with `secret "login-client" not found`.
- Fix after a restore: Apply the saved Secret `login-client`.
  Apply `iam-admin-pat` and `iam-admin` from the same backup too.
  If the install uses the platform layer (`values-platform.yaml`), also run `just prod-demo-accounts <folder>`.
  Use the folder of the saved service accounts.
  This creates the ConfigMap `srdp-oeapi`, and without it the API of that layer does not start.
  An install without this layer does not need this command.
  [Backup and recovery](06-deployment.md#backup-and-recovery) lists all Secrets to save.
- Fix in an environment without data: Use an empty database.
  Then run the chart again.
  Do not do this in an environment with data, because it deletes all users and apps in Zitadel.

### Dagster or Zitadel fails with `password authentication failed`

- Cause: The role's password doesn't match its Secret, for example `dagster` and `srdp-dagster` (key `postgresql-password`), `zitadel` and `srdp-zitadel` (key `db-password`), `ducklake_writer` and `ducklake_reader` with `srdp-ducklake-pg-writer` and `srdp-ducklake-pg-reader` (key `password`), or `ods_writer` and `ods_reader` with `srdp-ods-pg-writer` and `srdp-ods-pg-reader` (key `password`), or the `srdp-setup` Job that creates and re-syncs it didn't run or failed.
- Check the Job's logs with `kubectl -n srdp logs job/srdp-setup`.
  The Job stays until the next install or upgrade, so its logs show the last run, failed or successful.
  A missing `SETUP_PASSWORDS__<ROLE>` fails the Job before it touches Postgres.
- Fix: rerun `helm upgrade` (or `just local-deploy`).
  The Job creates any missing role or database and resets every configured role's password, keeping existing data.
- If the pods don't recover on their own, run `kubectl -n srdp rollout restart deploy/srdp-dagster-webserver deploy/srdp-dagster-webserver-read-only deploy/srdp-dagster-daemon deploy/srdp-dagster-user-deployments-cbs-example`.

### An app fails with `permission denied for table ducklake_metadata`

- Cause: The `ducklake_reader` role has no `SELECT` on the catalog tables, because the `srdp-setup` Job or service did not run or failed.
- Fix: Check the logs of the setup Job (`kubectl -n srdp logs job/srdp-setup`) or service (`docker logs srdp-setup`) and rerun the deploy.
  Setup grants the rights and creates the catalog tables on every run.
- With `setup.manageDatabases: false`, grant the rights yourself, as the deployment page describes.

### A fresh install on Iceberg

Lakekeeper needs service accounts, and only a running Zitadel can make them.
The first start is therefore on DuckLake.
Do these steps for the Compose stack in this order.

1. Start the stack without `LAKE_FORMAT` and without the profile `iceberg`.
   Use `just docker-up`.
2. Run `just docker-lakekeeper` in a second terminal.
   It stores the project ID and the three accounts in `deploy/docker/.env`.
3. Set `LAKE_FORMAT=iceberg` and `SETUP_GARAGE_ENABLED=true` in `deploy/docker/.env`.
4. Add `iceberg` and `s3` to `COMPOSE_PROFILES` in the same file, for example `COMPOSE_PROFILES=iceberg,s3`.
   Do not use the option `--profile` of `docker compose`, because setup does not see it.
5. Start the stack again with `just docker-up`.

On the shared Beelink stack, follow `docs/demo/beelink-runbook.md` instead.
On Kubernetes, the header of `values-iceberg.yaml` gives the order.

### `srdp-setup` stops with `Invalid setup config` on Iceberg

`srdp-setup` checks the settings before it changes anything.
Read the message with `docker logs srdp-setup` or `kubectl -n srdp logs job/srdp-setup`.

| Message | Fix |
|:---|:---|
| `LAKE_FORMAT=iceberg needs Lakekeeper and Garage.` | Set `COMPOSE_PROFILES=iceberg,s3` in Compose, or `lakekeeper.enabled: true` in the chart. |
| `The Compose profile iceberg needs the profile s3.` | Add `s3` to `COMPOSE_PROFILES`. |
| `The Compose profile iceberg needs the Garage step of setup.` | Set `SETUP_GARAGE_ENABLED=true`. |
| `LAKEKEEPER_ENCRYPTION_KEY is empty, and Lakekeeper needs it.` The message can also name `OPENFGA_PRESHARED_KEY`. | On a new install, run `just docker-secrets`. If Lakekeeper ran before, restore the old encryption key from your backup. |
| `LAKEKEEPER_AUTHZ_BACKEND is 'allowall', but [setup.lakekeeper] authorization is true in srdp.toml.` | Remove the variable. Only `authorization = false` in `srdp.toml` can turn off the check of privileges. |
| ``Only `authorization` in [setup.lakekeeper] of srdp.toml decides on this, so remove the variable.`` | Remove `SETUP_LAKEKEEPER__AUTHORIZATION` from the environment. |
| `DuckLake (...) and the Iceberg warehouse (...) overlap, and each can delete files of the other.` | Change the bucket or the prefix of the format that holds no data yet. In Compose, set `ICEBERG_S3_BUCKET` or `ICEBERG_S3_PREFIX` when you do not use Iceberg. |

The chart refuses such an overlap too, and `helm` then shows the message with the names of the values.

The profiles must come from `COMPOSE_PROFILES`.
With `docker compose --profile iceberg`, setup does not see the profile and makes no databases, so OpenFGA cannot start.

When `srdp-setup` stops, a Lakekeeper that already ran keeps running with its old settings.
Stop it with `docker stop srdp-lakekeeper` if those settings are not safe.

In the chart, the Lakekeeper pod checks the encryption key itself.
Its init container `check-encryption-key` fails with `The key encryption-key of the Secret srdp-lakekeeper is empty.`

### `lakekeeper-init` fails, and Dagster and the apps do not start

- Cause: The clients of the lake start only after `lakekeeper-init` succeeded.
- Read the message with `docker logs srdp-lakekeeper-init` or `kubectl -n srdp logs job/srdp-lakekeeper-init`.

| Message | Fix |
|:---|:---|
| `ICEBERG_CLIENT_ID has no account of Zitadel yet.` The message can also name `LAKEKEEPER_WRITER_USER_ID` or `LAKEKEEPER_READER_USER_ID`. | Follow [A fresh install on Iceberg](#a-fresh-install-on-iceberg). On Kubernetes, create the Secrets of the accounts. |
| `Lakekeeper runs with 'allowall', but LAKEKEEPER_AUTHZ_BACKEND is 'openfga'.`, or the other way around | Lakekeeper still runs with old settings. Start the stack again, so that Compose or Helm replaces it. |
| `Lakekeeper is bootstrapped by another identity than the one in ICEBERG_CLIENT_ID` | See [Lakekeeper is bootstrapped by another identity](#lakekeeper-is-bootstrapped-by-another-identity). |
| `Warehouse 'lake' is at another place than the settings say.` | Restore the settings that the message names. Setup does not move a warehouse. |
| `HTTP 400` on `storage-credential` | Lakekeeper cannot write with its S3 key. Check `LAKEKEEPER_S3_KEY_ID` and `LAKEKEEPER_S3_SECRET`, and the rights of that key on the bucket. |
| `Lakekeeper not ready yet`, 30 times | Lakekeeper does not run. Read `docker logs srdp-lakekeeper`. It stops when it cannot reach the login on `auth.<domain>` or OpenFGA at its start. |

### Lakekeeper is bootstrapped by another identity

- Cause 1: Another account did the first setup of this server.
  Restore the client ID and the secret of that account.
- Cause 2: The first start of this server had the check of privileges off (`allowall`).
  Lakekeeper then stored no administrator, so no account can give privileges after you turn the check on.
  The message is the same, although the account is the right one.
- Fix for cause 2: Follow the steps below, only when you can lose the lake.
- To prevent this, do the first start with `authorization = true`.

Do not use these steps on the shared Beelink stack, because only the `beelink-*` recipes may change it.
Follow the section "Terug naar DuckLake" in `docs/demo/beelink-runbook.md` there.

**Warning:** Steps 2 and 4 delete the catalog and the files of all Iceberg tables, and you cannot undo that.
Do these steps for the Compose stack in this order.
They follow from a test on a separate Lakekeeper, and nobody has done them on the full stack.

1. Stop Lakekeeper and OpenFGA.
   The code servers and the apps do not run, because `lakekeeper-init` failed.

   ```bash
   docker stop srdp-lakekeeper srdp-openfga
   ```

2. Drop both databases.

   ```bash
   docker exec srdp-postgres sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres -c "DROP DATABASE IF EXISTS lakekeeper WITH (FORCE)" -c "DROP DATABASE IF EXISTS openfga WITH (FORCE)"'
   ```

3. Start only the code server, which has the S3 key of the writer.

   ```bash
   docker start srdp-dagster-code
   ```

4. Delete the files of the warehouse from the bucket.

   ```bash
   docker exec -i srdp-dagster-code python - <<'PY'
   from srdp.io.iceberg import warehouse_filesystem
   from srdp.io.storage import IcebergS3Settings

   s3 = IcebergS3Settings()
   warehouse_filesystem(s3, None).delete_dir_contents(f"{s3.bucket}/{s3.prefix}", missing_dir_ok=True)
   PY
   ```

5. Check that `[setup.lakekeeper]` in `srdp.toml` has `authorization = true`.
6. Start the stack again with `just docker-up`.
   `srdp-setup` creates the databases, and `lakekeeper-init` makes its account the administrator.
7. Check that `docker logs srdp-lakekeeper-init` ends with `Warehouse 'lake' is ready.`
8. Run `just hr-seed reset` and then `just hr-seed init`, because dlt still has its local state of the old lake.
9. Run the pipelines again.

On Kubernetes, do the same actions on the Deployments and the Postgres server of your install.

### A table exists, but the writer and the reader get `does not exist`

- Cause: The table or its schema was created with `allowall`, and the check of privileges is on again.
  OpenFGA does not know the table, so Lakekeeper hides it from every client.
  A new schema with the same name fails with `Conflict_409`.
- Fix: Turn the check off again, drop the table and the schema, and turn the check on.
  Then run the pipeline again.

### Rotate a key of Iceberg

The writer, the reader and Lakekeeper each have an S3 key.
Setup adds a new key to Garage, and it does not remove the old one.
Do these steps in Compose.

1. Write down the old key ID, for example `LAKEKEEPER_S3_KEY_ID`.
2. Make both the key ID and the secret of that key empty in `deploy/docker/.env`.
3. Start the stack again with `just docker-up`.
   `just docker-secrets` fills in a new key, `srdp-setup` adds it to Garage, and `lakekeeper-init` gives Lakekeeper its key.
4. Check that `srdp-lakekeeper-init` ended with exit code 0.
5. Delete the old key with `docker exec srdp-garage /garage key delete --yes <old key ID>`.

With an external S3 server, make the new key there, change the Secret, and deploy again.

For the secret of a service account, make `LAKEKEEPER_WRITER_CLIENT_SECRET` empty, or the one of the reader or the admin.
Then run `just docker-lakekeeper`.
It makes a new secret, which ends the old one, and it restarts Lakekeeper and its clients.

Do not change `LAKEKEEPER_ENCRYPTION_KEY`.
Lakekeeper then cannot read the S3 key that it stored.
Keep the key in one backup with the databases `lakekeeper` and `openfga`.

### Updated container image not picked up after rebuild

- Cause: The default `imagePullPolicy` is `IfNotPresent`. If you rebuild an image with the same tag, Kubernetes keeps using the cached version.
  Local builds use the `dev` tag with `imagePullPolicy: Never`, so `just kind-load-images` followed by a pod restart picks up a rebuild.
- Fix: Bump the image tag in both the build command and `values-prod.yaml`, then redeploy. Alternatively, set `imagePullPolicy: Always` in your values file, but this is slower for routine deployments.

### Load balancer or bucket blocks `tofu destroy`

- Symptom: `tofu destroy` fails on the cluster or on the DuckLake bucket.
- Cause: MKS creates a load balancer for the Traefik `LoadBalancer` Service, and OpenTofu does not track it. A bucket with objects cannot be deleted.
- `just prod-destroy` deletes the Traefik Service and waits 90 seconds, because OVHcloud needed 66 seconds in the live run.
  It then waits until the cloud volumes are gone, because a volume that outlives the cluster keeps costing money.
- Fix: If the load balancer is still there, delete it in the OVHcloud Control Panel under Public Cloud, Load Balancer.
  Empty the DuckLake bucket in the Control Panel under Object Storage, or with an S3 client and the writer key.
  Then run `just prod-destroy` again.
  The state bucket stays.

### `prod-bootstrap` fails with `BucketDoesNotExist`

- Symptom: `just prod-bootstrap` stops with `Error waiting for bucket to be ready` and a `404`, but the bucket exists.
- Cause: The OVHcloud API can return a `404` for a bucket that it has just created, and the provider does not retry.
- A rerun can then fail with `NameAlreadyInUse`.
- Fix: Do this only while the state bucket is empty.
  Run `tofu destroy` in `deploy/opentofu/ovhcloud/bootstrap`, after the `tofu init` from section 2 of the deployment guide.
  If the bucket is not in the state, delete it in the Control Panel under Object Storage.
  Then run `just prod-bootstrap` again.

### New S3 keys fail with `SignatureDoesNotMatch`

- Symptom: A Dagster run fails with `SignatureDoesNotMatch` on the DuckLake bucket, while the pods are `Ready`.
- In the live run, valid keys failed this way for about two minutes, 26 minutes after OVHcloud created them.
  The errors stopped without a change, and the cause is unknown.
- Fix: Wait some minutes and run the job again.
  If the error stays, compare the Secret with the OpenTofu outputs, as section 5 of the deployment guide creates it.

### Traefik stuck in Init

- The Traefik PVC is ReadWriteOnce; if an old pod still holds it, new pods stay in `Init` with a multi-attach warning. Delete the old Traefik pod (or the PVC if needed) so the new pod can mount `/data`.

### Zitadel project and apps missing after a restart (Docker Compose)

- Cause: you ran `docker compose down -v`, which removes all persistent volumes.
- Fix: use `docker compose down` (without `-v`) to stop the stack. Only use `-v` when you intend to reset all data.
