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

Dev, stage and prod use only the keys per service.
Offline tests cover the recipes in this runbook.
One live drill ran on dev on 2026-12-25, with chart `0.1.0-rc.11` and the service `streamlit`.

- `just padc-s3-key-replace dev streamlit` took 66 seconds.
- Streamlit then read `platinum` with its new key.
- [Do not only revoke the credential](#do-not-only-revoke-the-credential) gives the measured times of the old key.

No live run replaced the key of another service, and no live run exists on stage or prod.
[Pad C: one S3 key per service](06-deployment.md#pad-c-one-s3-key-per-service) describes the design.

## Before you start

- Run all commands from the root of the repository.
- Join the [operator mesh](11-operator-mesh.md#join-the-mesh), or use the [break-glass address](11-operator-mesh.md#break-glass).
- Run `just padc-use-kubeconfig <env>` if `~/.config/platform/kubeconfig-padc-<env>.yaml` does not exist.
- Make sure that `jq` is installed.
- Make sure that `~/.config/platform/` holds the files that `just padc-secrets <env>` needs.
  These are `ovhcloud-<env>.secrets`, `ovhcloud-padc-dns.secrets`, `entra.secrets`, `entra-user.secrets` and `dhi.secrets`.
  `just padc-access <env>` writes the first file, and `just padc-hub-apply` writes the DNS file.
  [Pad C: accounts per environment](06-deployment.md#pad-c-accounts-per-environment) describes the other files.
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
4. If nothing matches, do these steps for the other environments.
   A key that you replaced earlier does not match either.
5. Read in this table which layers were open.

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

1. Look for a key file of an earlier run.
   Run `jq -r '."key-id"' ~/.config/platform/s3-old-key-<env>-<service>.json`.
   If the file does not exist, go to step 3.
2. Compare the output with the leaked `key-id`.
   If they are the same, leave the file in place.
   If they differ, the file belongs to an earlier leak, so move it to another name.
   Later, follow [Measure the key of an earlier leak](#measure-the-key-of-an-earlier-leak) for that file.
3. Run `just padc-s3-key-replace <env> <service>`.
4. If the recipe warns that the key file exists, follow [The key file exists](#the-key-file-exists).
5. Wait until the recipe prints a command with `just padc-s3-key-check`.
6. For `hr` or `cbs-example`, start the failed Dagster runs again.
7. Go to [Measure the refusal](#measure-the-refusal).
8. If you moved a key file in step 2, follow [Measure the key of an earlier leak](#measure-the-key-of-an-earlier-leak) for that file.

The recipe does these steps.

1. It runs `just padc-secrets <env>`, so a missing file or login stops it before it changes the S3 user.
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
The recipe never overwrites it, and it prints a warning.
Compare the `key-id` in the file with the leaked `key-id`, as step 1 of [Replace the user](#replace-the-user) shows.

If they are the same, let the recipe continue.
If they differ, the recipe did not save the newly leaked key.
Do these steps if the apply did not start yet.

1. Stop the recipe with Ctrl-C.
2. Move the file to another name.
3. Run the recipe again.
4. After the measurement of the newly leaked key, follow [Measure the key of an earlier leak](#measure-the-key-of-an-earlier-leak).

Do these steps if the apply already started.

1. Let the recipe finish.
2. Do not yet run the `just padc-s3-key-check` command that the recipe prints.
   **Caution:** that command tests the key of the earlier leak.
   S3 can refuse that key while the newly leaked key still works.
3. Make an empty file with mode 600.
   Run `install -m 600 /dev/null ~/.config/platform/s3-old-key-<env>-<service>-new.json`.
4. Open this file in an editor.
5. Write the leaked key as `{"key-id": "<key-id>", "secret": "<secret>"}`.
   Copy the secret exactly, because a wrong secret also gives a refusal.
6. Follow [Measure the refusal](#measure-the-refusal) for the new file.
   Use the path `~/.config/platform/s3-old-key-<env>-<service>-new.json` in every command, also in the `rm` command.
7. Follow [Measure the key of an earlier leak](#measure-the-key-of-an-earlier-leak).

If you do not have the leaked secret, you cannot measure the refusal.
Check then in the OVHcloud console that no user has the leaked `key-id`.
Then do step 7.

### Measure the key of an earlier leak

Nothing shows that the refusal of this key was measured.
The key can still work, and the file can hold the only copy of it.

1. Run `just padc-s3-key-check <env> <file>` with the absolute path of that file.
2. Wait for the message `S3 refuses the old key`.
3. If the recipe fails, follow steps 4 and 5 of [Measure the refusal](#measure-the-refusal) with this file.
4. Delete this file only after the refusal.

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

1. Make sure that the file holds the leaked `key-id`.
   Run `jq -r '."key-id"' ~/.config/platform/s3-old-key-<env>-<service>.json`.
   If the `key-id` differs, follow [The key file exists](#the-key-file-exists).
2. Run `just padc-s3-key-check <env> ~/.config/platform/s3-old-key-<env>-<service>.json`.
   Use an absolute path, because a relative path starts at the root of the repository.
3. Wait for the message `S3 refuses the old key`.
   The recipe takes 5 to 35 minutes.
4. If the recipe fails, read the last answer in its message.
   With `denied`, S3 still knows the key, so run the recipe again later.
   Also look in the OVHcloud console for a user with the leaked `key-id`.
   If that user exists, the leaked key stays valid, so delete that user in the console.
   **Caution:** the new user of the service can have the same description.
   Compare the `key-id`, and do not delete the new user.
5. After a failure, run the recipe again.
6. Delete the key file after the refusal.
   Run `rm ~/.config/platform/s3-old-key-<env>-<service>.json`.

Do not skip step 6.
With this file in place, the recipe does not save the key of a next leak.

Only HTTP 403 with the code `SignatureDoesNotMatch` or `InvalidAccessKeyId` counts as a refusal.
S3 gives both codes for the key of a deleted user.
The recipe shows both answers as `refused key`.
It shows HTTP 403 with the code `AccessDenied` as `denied`.
After a replacement, S3 can answer `denied` for minutes.
The recipe does not count `denied`.
It shows every other failure as `error`, and logs the HTTP status and the S3 code.
An `error` starts the 300 seconds again.
The recipe needs refusals for 300 seconds without a break.
In [a live run](07-troubleshooting.md#new-s3-keys-fail-with-signaturedoesnotmatch), valid keys also gave `SignatureDoesNotMatch` for about two minutes.
A wrong secret in the file gives the same code.
Do not edit the file that the recipe wrote.

To check the rights of all new keys, run `just padc-s3-key-check <env>` without a file.
This check takes 5 to 20 minutes.
It writes test objects in `<prefix>/<layer>/_s3_key_check/` and removes them at the end.
The removal can add up to 10 minutes.

## Do not only revoke the credential

Always replace the user.
The two shortcuts below leave the lake open.

- **Revoke the credential.**
  In spike #164, a revoked credential still read after about 1540 seconds.
- **Make the policy stricter.**
  In spike #369, S3 gave changing answers for minutes after a change of the policy.

In spike #164, S3 refused the keys of a deleted user within 34 seconds and within 177 seconds.
These times come from one measurement per key, so they are no guarantee.

The drill on dev on 2026-12-25 took longer.
All times count from the start of the check, which started after the replace recipe ended.
The check sends one list request with the old key every 30 seconds.

- The answers changed between `allowed` and `denied` until 121 seconds.
- Every request from 151 until 963 seconds was `denied`.
- S3 first answered `refused key` at 993 seconds.
- At 1113 seconds, S3 gave one other HTTP 403 answer, so the 300 seconds started again.
- From 1143 seconds on, S3 refused the key for 300 seconds without a break, and the check passed.
  The command took 24 minutes and 17 seconds.

This is one measurement of one key.
Assume that the leaked key could read until your own measurement shows a refusal.

The measurements of spike #164 are in [the S3 access on OVHcloud](reference/ovhcloud-s3-toegang.md).
The measurements of spike #369 are in [the read key per table](reference/lake-op-objectopslag.md#leessleutel-per-tabel).

## What an S3 key does not open

An S3 key opens files, and small tables have no files.
DuckLake keeps the rows of a small table in its catalog, which is a PostgreSQL database.
In a local test with DuckDB 2.0.0, a table of 10 rows had no file.
A table of 11 rows had one.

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
