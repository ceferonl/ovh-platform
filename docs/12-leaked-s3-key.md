---
title: Leaked S3 Key
icon: lucide/key-round
---

# Leaked S3 key runbook

This runbook is for operators of the OVHcloud path C deployment.
It shows what to do when an S3 key of the lake leaks.
Each service has its own S3 user, so a leaked key opens only the layers of that service.
OVHcloud gives no temporary keys, so a leaked key stays valid until you replace its user.

## Status

Offline tests cover the recipes in this runbook.
No live run exists yet.

Dev still uses the shared keys `srdp-ducklake-s3-writer` and `srdp-ducklake-s3-reader`.
It starts to use the keys per service with the bucket switch of [#388](https://github.com/ceferonl/polder/issues/388).
Stage and prod get only the keys per service.
[Pad C: one S3 key per service](06-deployment.md#pad-c-one-s3-key-per-service) describes the design.

## Before you start

- Run all commands from the root of the repository.
- Join the [operator mesh](11-operator-mesh.md#join-the-mesh), or use the [break-glass address](11-operator-mesh.md#break-glass).
- On dev, run `just padc-apply dev` one time before the first use of these recipes.
  It creates the S3 users per service.
- Run `just padc-use-kubeconfig <env>` if `~/.config/platform/kubeconfig-padc-<env>.yaml` does not exist.
- Never put the secret of a key in a chat, an issue, a log or a shell argument.
  The `key-id` is enough to find the service.

## Find the service

1. Show the `key-id` of each service.
   This command does not show a secret.

    ```bash
    just _padc-tofu <env> PLAN output -json lake_service_secrets | jq 'map_values(."key-id")'
    ```

2. Compare the leaked `key-id` with the output.
   The name after `srdp/srdp-ducklake-s3-` is the service.
3. If no service matches, show the `key-id` of the bucket owner.
   Run `just _padc-tofu <env> PLAN output -raw lake_owner_access_key_id`.
   If it matches, go to [Replace the owner key](#replace-the-owner-key).
4. On dev, also show the `key-id` of the two shared keys.
   Run `just _padc-tofu dev PLAN output -raw ducklake_writer_access_key_id`.
   Then run `just _padc-tofu dev PLAN output -raw ducklake_reader_access_key_id`.
   If one matches, go to [Replace a shared key on dev](#replace-a-shared-key-on-dev).
5. If nothing matches, do these steps for the other environments.
   A key that you replaced earlier does not match either.
6. Read in this table which layers were open.

| Service | Right | Layers |
|---|---|---|
| `hr` | Read and write | `main`, `bronze`, `silver`, `gold`, `platinum`, `quarantine` |
| `cbs-example` | Read and write | `main` |
| `api` | Read | `main`, `gold`, `platinum` |
| `duckdb-ui` | Read | `main`, `bronze`, `silver`, `gold`, `platinum`, `quarantine` |
| `streamlit` | Read | `platinum` |
| `marimo` | Read | `main` |

The key of `hr` opens every layer, because `hr` writes the whole chain and runs the [lake maintenance](06-deployment.md#ducklake-maintenance).
A key that can write can also change and delete the files of its layers.

## Replace the user

**Caution:** the service has no valid key from the apply until the restart of its pods.
Active Dagster runs of `hr` or `cbs-example` fail when you replace the user of that service.

1. Look for a key file of an earlier leak.
   Run `ls -l ~/.config/platform/s3-old-key-<env>-<service>.json`.
2. If this file exists and belongs to an earlier leak, move it to another name.
3. Run `just padc-s3-key-replace <env> <service>`.
4. If the recipe warns that the key file exists, follow [The key file exists](#the-key-file-exists).
5. Wait until the recipe prints the command that measures the refusal.
6. For `hr` or `cbs-example`, start the failed Dagster runs again.
7. Go to [Measure the refusal](#measure-the-refusal).

The recipe does these steps.

1. It runs `just padc-secrets <env>`, so a missing file or login stops it while the service still works.
2. It saves the leaked key in `~/.config/platform/s3-old-key-<env>-<service>.json` with mode 600.
3. It makes a plan that replaces only the user, the credential and the policy of the service.
4. It checks the plan and applies it.
   OpenTofu deletes the old user first.
5. It checks that the service has a new key.
6. It runs `just padc-secrets <env>` again and waits until the cluster has the new Secret.
7. It restarts the pods of the service.

The recipe waits 120 seconds for the new Secret.
To wait longer, set the variable `PADC_SYNC_TIMEOUT` to a number of seconds.

### The key file exists

A key file can come from an earlier run of the same leak, or from an earlier leak.
The recipe never overwrites it, and it prints a warning with the date of the file.

If the date belongs to the current leak, let the recipe continue.
If the file belongs to an earlier leak, the recipe does not save the newly leaked key.
Do these steps then.

1. Stop the recipe with Ctrl-C, before the apply starts.
2. Move the file to another name.
3. Run the recipe again.

If the apply already started, let the recipe finish.
The recipe then has no copy of the leaked key.
To measure the refusal, write the leaked key to a JSON file with mode 600 and the fields `key-id` and `secret`.

### The recipe stops

1. Read the error and fix its cause.
2. Run the same recipe again.
   It finishes a replacement that stopped halfway.

After a stop during or after the apply, the service can have no valid key.
Run the recipe again at once in that case.

The check of the plan can stop each run on the same address.
The OVHcloud API sometimes answers 404 for an object that exists.
Do these steps then.

1. Look in the OVHcloud console whether the object exists.
2. If the object exists, wait a few minutes and run the recipe again.
3. If the object is really gone, run the `state rm` command from the error message.
   **Caution:** if the user still exists, this command leaves the leaked key valid.
4. Run the recipe again.

The section "Recover a falsely deleted object" in [Pad C: public load balancer](06-deployment.md#pad-c-public-load-balancer) gives the background.

## Measure the refusal

A replaced user does not close the lake at once.
Measure until S3 refuses the leaked key.

1. Run `just padc-s3-key-check <env> ~/.config/platform/s3-old-key-<env>-<service>.json`.
   Use an absolute path, because a relative path starts at the root of the repository.
2. Wait for the message `S3 refuses the old key`.
   The recipe waits at most 30 minutes.
3. If the recipe fails, look in the OVHcloud console whether the old user is gone.
   Then run the recipe again.
4. Delete the key file after the refusal.
   Run `rm ~/.config/platform/s3-old-key-<env>-<service>.json`.

Do not skip step 4.
With this file in place, the recipe does not save the key of a next leak.

Only HTTP 403 with the code `SignatureDoesNotMatch` counts as a refusal.
The recipe needs three refusals in a row.
A wrong secret in the file gives the same answer.
Use the file that the recipe wrote, and do not edit it.

To check the rights of all new keys, run `just padc-s3-key-check <env>` without a file.
This check takes 5 to 20 minutes.
It writes test objects in `<prefix>/<layer>/_s3_key_check/` and removes them at the end.

## Do not only revoke the credential

Always replace the user.
The two shortcuts below leave the lake open.

- **Revoke the credential.**
  In spike #164, a revoked credential still read after about 1540 seconds.
- **Make the policy stricter.**
  In spike #369, S3 gave changing answers for minutes after a change of the policy.

In spike #164, S3 refused the keys of a deleted user within 34 seconds and within 177 seconds.
These times come from one measurement per key, so they are no guarantee.
Assume that the leaked key could read until your own measurement shows a refusal.

The measurements are in the notes of [spike #164](research/2026-12-23-toegang-opslag-ovhcloud.md) and [spike #369](research/2026-12-24-iceberg-s3-ovhcloud.md).

## What an S3 key does not open

An S3 key opens files, and small tables have no files.
DuckLake keeps the rows of a small table in its catalog, which is a PostgreSQL database.
In a local test with DuckDB 2.0.0, a table of 10 rows had no file, and a table of 11 rows had one.

- A leaked S3 key does not open the rows in the catalog.
- A new S3 user does not protect these rows.
  Every service with a login to the catalog can read them.

The policy lets each S3 key list the file names of all layers.
Assume that the names of all schemas and tables were visible with the leaked key.

## Replace the owner key

A separate user owns the bucket, and its key opens everything.
The key is only in the OpenTofu state and in the outputs of the environment.
If this key leaked, other secrets in that state can have leaked too.

You cannot replace this user alone.
A new owner replaces the bucket, so `just padc-apply <env>` stops on such a plan.
Build the environment again.

**Caution:** this deletes the cluster, the database and the bucket of the environment.
The copy of the bucket holds no DuckLake catalog.

1. Read [Remove an environment](06-deployment.md#remove-an-environment).
2. Run `just padc-down <env>`.
3. Follow [Destroy through Atlantis](06-deployment.md#destroy-through-atlantis).
   The leaked key works until this destroy deletes the user.
4. Run `just padc-up <env>`.

## Replace a shared key on dev

Until the bucket switch, the services on dev use the two shared keys.
Both keys open every layer, and the writer key can also change and delete files.
The writer owns the bucket, and `just padc-s3-key-replace` does not replace either user.
Follow the steps of [Replace the owner key](#replace-the-owner-key).
