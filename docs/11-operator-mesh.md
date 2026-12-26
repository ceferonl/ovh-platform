---
title: Operator Mesh
icon: lucide/network
---

# Operator mesh runbook

This runbook is for operators of the OVHcloud path C deployment.
It shows how to join the Headscale mesh, how to remove an operator, and how to rotate the router key.
The mesh gives operators access to the private addresses of each environment, on port 443 only.

## Status

The live run in dev on 2026-12-23 was a fresh install of the Headscale VM and the dev router.
It used OpenTofu 1.13.13, Headscale 0.29.9 and Tailscale 1.106.6 on the router.
The run proved these items.

- Headscale gets its certificate through TLS-ALPN-01 at the first start.
- The router joins with the tag `tag:router-dev`, and `autoApprovers` approves its routes.
- `kubectl get nodes -o wide` works through the mesh with break-glass off.
- The mesh refuses port 22 on the router and port 10250 on a node.
- The nftables firewall of the Headscale VM refuses every other port on IPv4.

These items are still open.

- The refusal of other ports on IPv6.
- Name resolution of the extra records on a client with a normal network interface.
- The in-place update of `ovh_okms_secret` with a new router key.

On 2026-12-24 the operator route of Dagster worked through the mesh in dev (#236).
The resolver of a userspace `tailscaled` gave the address of the extra record.

On 2026-12-24 the dev router got a new VM on another hypervisor.
After that, 2 series of 100 calls of `/version` through the mesh gave 0 time-outs (#323).

With the router, dev uses all 3 instances of its quota in `RBX-A`.
The autoscaler cannot add a node, and an upgrade with an extra node does not fit.

The full list is in section 12 of the [path C spec](specs/2026-12-22-pad-c-ovhcloud-productie-design.md).

## Before you start

- `<domain>` is the value of `global.domain` in `deploy/gitops/clusters/ovhcloud/<env>/apps/srdp-values.yaml`.
- `<platform-zone>` is `<domain>` without its first label.
- The hub address is `https://mesh.<platform-zone>`.
- You need SSH access to the hub VM.
  The key is `~/.config/platform/padc-hub-ssh`.
- Run each `headscale` command on the hub VM, for example `ssh -i ~/.config/platform/padc-hub-ssh debian@<hub-ip> sudo headscale users list`.
- Never put a pre-auth key in a shell argument that stays in history.
  Write it to a file with mode 600.
- Most hub plans in this file leave out the DNS policy with `-exclude=ovh_iam_policy.dns`.
  Do not leave it out when a change renames that policy, as [Pad C: build and remove an environment](06-deployment.md#pad-c-build-and-remove-an-environment) describes.

## Check the firewall on a VM

Each VM filters inbound traffic with nftables.
The OVHcloud security groups stay off until #281.

1. Show the rules.
   Run `sudo nft list table inet srdp_firewall` on the VM.
2. Check that the service starts at boot.
   Run `systemctl is-enabled nftables.service`.
   The answer must be `enabled`.

To load a changed ruleset, run `sudo nft -f /etc/nftables.conf`.
Do not run `systemctl reload nftables`, because the unit is not active until the first reboot.
A drop-in at `/etc/systemd/system/nftables.service.d/override.conf` makes `ExecStop` delete only the table `srdp_firewall`.
A restart or a package upgrade of nftables does not delete the tables of `tailscaled`.

## Change the operator IP or the GitHub hook ranges

The cloud-init of an Atlantis VM holds `operator_ssh_cidr` and `github_hook_cidrs`.
A change of either value replaces the Atlantis VM on the next apply.
The new VM accepts SSH only from the new operator IP.
The cloud-init of the Headscale VM does not change after the first boot.
Do these steps in this order.

1. From the old IP, plan and apply the hub without the cloud-init hash of the Atlantis VM.
   Run `just padc-hub-plan -exclude=ovh_iam_policy.dns -exclude=terraform_data.atlantis_cloud_init`, and then `just padc-hub-apply`.
   The exclude also skips the Atlantis VM and its provisioners, because they depend on the hash.
   `terraform_data.headscale_files` loads the new rule on the Headscale VM.
2. From the new IP, run `just padc-hub-plan -exclude=ovh_iam_policy.dns`, and then `just padc-hub-apply`.
   This replaces the Atlantis VM and provisions it.
3. Set `TF_VAR_atlantis_cidr` in `ovhcloud-dev.secrets` again.
   Take the new address from `tofu output -json atlantis_public_ips` in `hub/`.
   The section "Pad C: accounts per environment" in `docs/06-deployment.md` describes the key.
4. Apply the dev allow-list with `-target=module.cluster.ovh_cloud_project_kube_iprestrictions.this`.
   Then run the hub again, so that the VM gets the new `ovhcloud-dev.secrets`.
5. If SSH already times out, use the rescue mode of OVHcloud.
   Reboot the instance in rescue mode in the OVHcloud Control Panel.
   Log in with the rescue credentials.
   Mount the system disk of the instance.
   Run `lsblk` to find the disk.
   Edit `/etc/nftables.conf` on the mounted disk.
   Reboot the instance in normal mode.

## Join the mesh

Each operator gets an own pre-auth key that expires.
The operator who applies the hub makes the key.

1. Create the user.
   Run `headscale users create <name>`.
2. Find the numeric ID of the user.
   Run `headscale users list`, and read the `ID` column.
   Headscale 0.29.9 takes only the numeric ID in `--user`.
3. Create the key.
   Run `headscale preauthkeys create --user <id> --expiration 24h`.
4. Send the key to the operator over a private channel.
   The key is for one person.
5. The operator writes the key to a file with mode 600.
6. The operator runs `tailscale up --login-server=https://mesh.<platform-zone> --auth-key=file:<path>` one time.
7. The operator runs `tailscale set --accept-routes --accept-dns`.
8. The operator deletes the key file.

Do not repeat `tailscale up` with other flags.
It resets each preference that the command does not name.
Use `tailscale set` for later changes.

## Use a separate tailscaled

Use this section when the laptop is already in another tailnet.
Do not change the system `tailscaled`, because that cuts the other tailnet.

1. Start a second daemon in userspace mode.
   Run `tailscaled --tun=userspace-networking --socket=<socket> --statedir=<state-dir> --socks5-server=localhost:<port>`.
2. Run each client command with `--socket=<socket>`.
   For example, run `tailscale --socket=<socket> up --login-server=https://mesh.<platform-zone> --auth-key=file:<path>`.
3. Send traffic through the SOCKS5 port.
   For example, run `kubectl` with the `HTTPS_PROXY` variable set to `socks5h://localhost:<port>`.

The SOCKS5 port of a userspace `tailscaled` does not know the extra records, such as `dagster.ops.<domain>`.
A request by name then fails with `no such host`.
Do these steps for such a host.

1. Run `tailscale --socket=<socket> dns query <host>` and read the address.
2. Run `curl --socks5 localhost:<port> --resolve <host>:443:<address> https://<host>/`.

The recipe `just padc-mesh-probe <env>` does the same for a test.
It uses a private `tailscaled` with `--socket` and never the system daemon.

### Run a command in a temporary mesh session

The script `scripts/padc-mesh-session.sh` runs one command inside a temporary session on the mesh.
`just padc-mesh-probe` and `just demo-record-platform` use it.
The host needs `tailscale`, `tailscaled`, `tofu`, `jq`, `curl`, SSH access to the hub and a free port 1055 on `localhost`.

```bash
SRDP_DOMAIN=<domain> scripts/padc-mesh-session.sh <env> <command> [args...]
```

The session has its own Headscale user `probe`, with a key that expires after 10 minutes.
It has its own userspace `tailscaled`, so the system daemon stays untouched.
The ACL gives `probe` access to the operator hosts only while `TF_VAR_operators` holds it.

The command gets these variables.

| Variable | Value |
|---|---|
| `MESH_PROXY` | The SOCKS5 proxy into the mesh, as `host:port`. |
| `MESH_OPS_ADDRESS` | The address of `dagster.ops.<domain>`. It is empty when the mesh has no such record. It is also empty when the lookup fails, and the script then prints a warning. |
| `MESH_SOCKET` | The socket for `tailscale --socket`. |
| `MESH_HUB_ADDRESS` | The public address of the Headscale VM. Do not log it or show it. |
| `MESH_WORK_DIR` | A private folder that the session removes at the end. |

The command gets no input on stdin, and it runs in its own process group.
At every exit the script removes the node, the user, the key and the folder.
It cannot clean up after `SIGKILL` or a power failure.
The private `tailscaled` can then keep running and hold port 1055, so the next session stops at its port check.
The command of the session can also keep running.
Do these steps.

1. Run `pgrep -af 'padc-mesh-session|padc-atlantis-probe'`.
   A live session or a live `just padc-atlantis-probe` uses the same port.
   If the command prints a process, wait until that process ends.
2. Stop the command of the killed session if it still runs.
   For `just demo-record-platform`, this is `record_platform.py`.
   For `just padc-mesh-probe`, this is `_padc-mesh-probe-checks`.
3. Run `pgrep -af 'socks5-server=localhost:1055'`.
   It shows the leftover `tailscaled`.
4. Write down the path after `--statedir=`.
5. Stop the leftover `tailscaled`.
6. Remove the parent folder of the `--statedir` path.
7. Start a session of the same environment.
   It removes the node and the user with its keys from the hub.

When a cleanup call fails, the script prints the command to run by hand.

## Reach the Dagster webserver

An operator reaches `dagster.ops.<domain>` and `openmetadata.ops.<domain>` over the mesh, through the private Traefik of the environment.
The file `deploy/opentofu/ovhcloud/lakehouse/hub/headscale.tf` defines the DNS records of these hosts.
The records point to the fixed address `ops-lb-ip`.
The host of OpenMetadata works only after the steps in [Pad C: OpenMetadata](06-deployment.md#pad-c-openmetadata).
The public Traefik answers 404 on the Dagster host.
The Dagster route is live in dev since 2026-12-24.
The leaves of stage and prod do not list the folder `apps/ops/` yet.
See [Pad C: private Traefik for operator routes](06-deployment.md#pad-c-private-traefik-for-operator-routes) for the rollout.

1. Join the mesh, as in the section "Join the mesh".
2. Open `https://dagster.ops.<domain>`.
3. Log in with your account of the environment.

![The read-write Dagster of dev through the mesh, with the Reload buttons of the code locations](images/ovhcloud-dagster-ops.png)

To test the route, put `probe` in `TF_VAR_operators` as steps 4 to 6 and 8 to 9 of "Reach the Atlantis UI" describe.
The live proof is in [#236](https://github.com/ceferonl/polder/issues/236#issuecomment-8043956341).

## Reach the Atlantis UI

The Atlantis VM of each server joins the mesh as `atlantis-<server>`, with the tag `tag:atlantis-<server>`.
The ACL lets `group:operators` reach this tag on port 4141 only.
The firewall of the VM opens port 4141 on `tailscale0` only.

1. Join the mesh, as in the section "Join the mesh".
2. Run `tailscale set --accept-dns`.
   The name `atlantis-<server>.nodes.mesh.internal` then resolves.
3. Open `http://atlantis-<server>.nodes.mesh.internal:4141`.
4. To test the access, add `probe` to `TF_VAR_operators` in `~/.config/platform/ovhcloud-hub.secrets`.
5. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns`.
   The plan replaces only `terraform_data.headscale_files`, which holds the policy.
6. Run `just padc-hub-apply`.
7. Run `just padc-atlantis-probe <server>`.
8. Remove `probe` from `TF_VAR_operators`.
9. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns`, check the plan, and run `just padc-hub-apply`.

The probe runs six checks.

- `GET /` and `GET /events` on the public name answer 404.
- `POST /events` without a signature answers HTTP 400 from Atlantis.
- Ports 4141 and 443 of the VM give no connection from outside the mesh.
- `atlantis-<server>:4141` through the mesh answers HTTP 200 with the Atlantis page.
- `atlantis-<server>:22` through the mesh is blocked.

## Remove an operator

1. List the nodes of the operator.
   Run `headscale nodes list`.
2. Delete each node.
   Run `headscale nodes delete --identifier <node-id>`.
3. Delete the user.
   Run `headscale users destroy --identifier <id>`.
   Add `--force` to skip the prompt.
4. Remove the name from `TF_VAR_operators` in `~/.config/platform/ovhcloud-hub.secrets`.
5. Run `just padc-hub-plan`.
6. Check the plan.
7. Run `just padc-hub-apply`.

The Headscale VM stays in place when the policy changes, because its SQLite database holds all nodes.

## Make a new router key

The router of each environment joins with a reusable pre-auth key that has the tag `tag:router-<env>`.
The router joins without `--advertise-tags`, because Headscale 0.29.9 rejects that flag together with a pre-auth key.
The tag comes from the key.
The policy has empty owner lists in `tagOwners`, so no user can tag a node as a router.

1. Add `probe` to `TF_VAR_operators` in `~/.config/platform/ovhcloud-hub.secrets`, if it is not there.
   The ACL then holds `probe@`, the user of `just padc-mesh-probe`.
2. Run `just padc-mesh-key <env>`.
3. The recipe makes the key over SSH.
   It writes the key to `~/.config/platform/ovhcloud-padc-router-<env>.key`, in the line `ROUTER_<ENV>_AUTH_KEY`.
4. The recipe then runs `just padc-hub-plan` and stops.
   It prints "review the plan, then run: just padc-hub-apply".
5. Check the plan.
6. Run `just padc-hub-apply`.
   This writes the key to the OKMS of the environment.
7. Apply `lakehouse/envs/<env>` again.
   The environment reads the new key from its OKMS and passes it to the router.
   Check that the plan shows `ovh_cloud_instance.this will be replaced due to changes in replace_triggered_by`.
8. Delete the old node of the router.
   Run `headscale nodes list`, find the old `router-<env>` node, and run `headscale nodes delete --identifier <node-id>`.

A new key changes the `user_data` of the router.
The provider `ovh/ovh` 2.27.0 updates `user_data` in place, and OVHcloud then keeps the old VM with its old configuration (#326).
The module `mesh-router` therefore replaces the VM through `replace_triggered_by` on `terraform_data.cloud_init`, which holds a hash of the cloud-init.
The new VM runs cloud-init again and joins with the new key as a new node.
The old node stays in Headscale until step 8.
A new API address also replaces the router VM, because the address is part of the routes in its `user_data`.

## Make a new Atlantis mesh key

The Atlantis VM of each server joins with a reusable pre-auth key that has the tag `tag:atlantis-<server>`.
The key is valid for 2160 hours.
A new VM logs in again with the same key while it is valid.

A new key does not replace the Atlantis VM.
The key is not in the `user_data` of the VM and not in the triggers of `terraform_data.atlantis_mesh`.
A hub plan after a new key shows no change for Atlantis.
A VM that is logged in stays logged in.
The new key is used at the next replace of the VM.

1. Run `just padc-atlantis-mesh-key <server>`.
2. Check the plan that the recipe shows.
3. Run `just padc-hub-apply` only for other changes in the plan.

The recipe makes the key over SSH.
It writes the key to `~/.config/platform/ovhcloud-padc-atlantis-<server>.key`, in the line `ATLANTIS_<SERVER>_MESH_AUTH_KEY`.
It then runs `just padc-hub-plan` and stops.
To replace the VM, follow the steps in [docs/06-deployment.md](06-deployment.md).

The recipe needs a running Headscale VM, because it reads `mesh_public_ip` and connects over SSH.
On a running hub, make the key before the hub apply that turns the mesh join on.
On a fresh hub, apply with `TF_VAR_atlantis_enabled=false`, make the key, and then turn Atlantis on.
This order for a fresh hub was not tested live.

## Recover a router that did not join

A router VM that failed to join the mesh has no state to repair.
Replace it with the environment recipes.

1. Run `just padc-plan <env>` and check that the router is in the plan.
2. Replace the router.
   Run `just _padc-tofu <env> APPLY apply -input=false -replace='module.mesh_router[0].ovh_cloud_instance.this'`.
3. Delete the stale node with `headscale nodes delete`, as in the section above.

A create can fail with `No valid host was found`.
OVHcloud then has no capacity for the flavor in the region.
Apply again later.
The apply replaces the instance in `ERROR` state.

A create can also end with `Provider produced inconsistent result after apply`, while the instance is `READY`.
OpenTofu then marks the router as tainted.

1. Check that the router is online with `headscale nodes list`.
2. Run `just _padc-tofu <env> APPLY untaint 'module.mesh_router[0].ovh_cloud_instance.this'`.

The provider does not store `auto_assign_public_ip` in the state.
The router module ignores changes to that value, so the next plan does not show an update for it (#447).
The plan of dev showed `No changes` on 2026-12-24.
A change of the network or the subnet still shows in the plan.
The module sets the value to `false` when it creates a router.

## Connections through the mesh time out

On 2026-12-23 about one in five new connections through the mesh to the dev API timed out after 5 seconds (#323).
The cause was the hypervisor of the router VM at OVHcloud.
The SYN packets of about 20% of the connections from that router to the public API address got no answer.
The same router configuration on two other hypervisors gave 0 time-outs in 200 calls.
The measurements are in issue #323.

These are the symptoms.

- A `kubectl` call through the mesh hangs.
- The log of `tailscaled` on the client shows `socks5: client connection failed: context deadline exceeded`.
- `just padc-mesh-probe <env>` fails at step 2 or at the control dial.

Do these steps.

1. Measure the failure rate through the SOCKS5 port of your `tailscaled`.
   Run `for i in $(seq 1 50); do curl -sk --max-time 10 --socks5-hostname localhost:<port> -o /dev/null https://<api-host>/version || echo fail; done`.
   One failure or more means that the path is not healthy.
2. Read the hypervisor of the router.
   Run `just _padc-tofu <env> APPLY state show 'module.mesh_router[0].ovh_cloud_instance.this'` and find `host_id`.
3. Replace the router VM and change nothing else.
   Run `just _padc-tofu <env> APPLY apply -input=false -target=module.mesh_router -replace='module.mesh_router[0].ovh_cloud_instance.this'`.
4. If the apply shows `Provider produced inconsistent result after apply`, check that the VM is `ACTIVE`.
   Then run `just _padc-tofu <env> APPLY untaint 'module.mesh_router[0].ovh_cloud_instance.this'`.
5. Read `host_id` again.
   OVHcloud can put the new VM on the same hypervisor.
   If `host_id` did not change, do step 3 again.
6. Delete the old node of the router, as in [Make a new router key](#make-a-new-router-key) step 8.
7. Do step 1 again.

The new VM can get a new private IP address.
Nothing else reads that address, because the routes of the router hold only the subnet and the API address.

## Bootstrap order for a new environment

Follow this order.
A hub plan with `routed = true` and no key file fails on purpose.

1. Apply the hub with the environment at `routed = false` in `TF_VAR_environments`.
   With no routed environment, the policy denies all traffic.
2. Run `just padc-mesh-key <env>`.
   Run `just padc-hub-apply` after you check the plan.
3. Apply `lakehouse/envs/<env>` with `TF_VAR_mesh_router=true`.
   Then run `just padc-secrets <env>`, because the hub reads `mesh/routes`.
4. Set `routed = true` for the environment and apply the hub again.

Run `just padc-access <env>` first.
It writes `TF_VAR_okms_id` to `~/.config/platform/ovhcloud-<env>.secrets`.

## Order after path D

`just padc-secrets <env>` writes the address of the integration API to `mesh/routes`, and the hub reads only `mesh/routes`.
After path D, apply the roots in this order.

1. `integration/envs/<env>`.
2. Set `TF_VAR_integration_api=true` and apply `lakehouse/envs/<env>`.
3. Run `just padc-secrets <env>`.
4. `hub/`.

## Break-glass

Break-glass gives one address direct access to the Kubernetes API, without the mesh.
Use it only when the mesh does not work.
Close it after each use in every environment, also in dev.

The steps to open and close break-glass cover the data cluster only.
The integration cluster of path D (`integration/envs/<env>`) reads the same variable, but it needs its own apply.
See [Close break-glass of the integration cluster](#close-break-glass-of-the-integration-cluster).

### Open break-glass

1. Set `TF_VAR_break_glass_cidr=<cidr>` in `~/.config/platform/ovhcloud-<env>.secrets`.
2. Save a plan of the cluster.

   ```bash
   f="$HOME/.config/platform/ovhcloud-padc-<env>-access"
   (umask 077; just _padc-tofu <env> APPLY plan -input=false -target=module.cluster -out="$f.tfplan")
   ```

3. [Apply the saved access plan](#apply-a-saved-access-plan).

A full plan reads the nodes over the API, so step 2 plans the cluster only.
Opening a closed API with these steps was not tested live.

Atlantis keeps the old value until a hub apply.
An Atlantis apply can therefore close the access again while you use it.

### Close break-glass

Do not use `just padc-apply <env>` to close the access.
It applies two plans without a check, and the second plan needs the API that the first one closed.

The mesh probe needs `probe` in `TF_VAR_operators` in `~/.config/platform/ovhcloud-hub.secrets`.
If you stop after step 1, [remove `probe` from the mesh](#remove-probe-from-the-mesh).

1. Add `probe` to `TF_VAR_operators`, if it is not there.
2. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns`.
3. Check that the plan changes only the [expected addresses](#expected-addresses-in-the-hub-plan), or nothing.
   Stop at any other address.
   After such a stop, run `rm ~/.config/platform/ovhcloud-padc-hub.tfplan`.
4. If the plan has a change, run `just padc-hub-apply`.
5. Run `just padc-mesh-probe <env>`.
6. Continue only if the output shows steps 1 to 4 and only one error.
   That error is `API reachable without the mesh: break-glass still open`.
   Stop at every other error.
7. Write down the value of `TF_VAR_break_glass_cidr`.
   Keep it until step 11 passes.
8. Set `TF_VAR_break_glass_cidr=` with an empty value.
   Keep the key, because each environment requires the variable.
9. Save the plan while the access is still open.

   ```bash
   f="$HOME/.config/platform/ovhcloud-padc-<env>-access"
   (umask 077; just _padc-tofu <env> APPLY plan -input=false -out="$f.tfplan")
   ```

10. [Apply the saved access plan](#apply-a-saved-access-plan).
    If you stop after step 8 and before the apply, restore the old value.
11. Run `just padc-mesh-probe <env>` again.
    It must show steps 1 to 4 and no error.
12. If step 11 fails, [open break-glass](#open-break-glass) with the old value.
    This uses the OVHcloud API, which the restriction does not cover.
    This recovery was not tested live.
13. [Remove `probe` from the mesh](#remove-probe-from-the-mesh).

### Close break-glass of the integration cluster

Do these steps after step 11 of [Close break-glass](#close-break-glass), while `probe` is still in the ACL.
`TF_VAR_break_glass_cidr` is then empty.

1. Send a request to `/version` of the integration API over the mesh, with [a separate `tailscaled`](#use-a-separate-tailscaled).
   Continue only if it answers HTTP 200.
2. Save a plan of the cluster only.

   ```bash
   f="$HOME/.config/platform/ovhcloud-padd-<env>-access"
   (umask 077; just _padd-tofu <env> APPLY plan -input=false -target=module.cluster -out="$f.tfplan")
   ```

3. [Apply the saved access plan](#apply-a-saved-access-plan), with `_padd-tofu` instead of `_padc-tofu`.
4. Run the plan of the whole root over the mesh.
   It must give `No changes`.

   ```bash
   SRDP_DOMAIN=<domain> scripts/padc-mesh-session.sh <env> \
     env HTTPS_PROXY=socks5://localhost:1055 just padd-plan <env>
   ```

Do not apply a plan of the whole root to close the access.
That plan also shows an update of `ovh_okms_secret.gateway_entry`, because the root reads the nodes after the change of the cluster.
The apply would then read the nodes over the API that it just closed.

These steps closed the access in dev on 2026-12-25.
Each later `just padd-plan <env>` and `just padd-apply <env>` needs the mesh.
An apply over the mesh was not tested.

### Apply a saved access plan

Use the shell that saved the plan, because it holds `f`.

1. Show the changes of the plan.

   ```bash
   (umask 077; just _padc-tofu <env> APPLY show -json "$f.tfplan" > "$f.json")
   jq -r '.resource_changes[] | select(.change.actions != ["no-op"] and .change.actions != ["read"]) | "\(.change.actions | join(",")) \(.address)"' "$f.json"
   ```

2. Continue only if the output is `update module.cluster.ovh_cloud_project_kube_iprestrictions.this`.
   Stop at any other line.
3. Run `just _padc-tofu <env> APPLY apply -input=false "$f.tfplan"`.
4. Run `rm "$f.tfplan" "$f.json"`, also after a stop.
   Both files hold secrets in readable text.

### Remove probe from the mesh

1. Remove `probe` from `TF_VAR_operators`.
2. Run `just padc-hub-plan -exclude=ovh_iam_policy.dns`.
3. Check that the plan changes only the [expected addresses](#expected-addresses-in-the-hub-plan).
4. If the plan is good, run `just padc-hub-apply`.
5. If you stop, run `rm ~/.config/platform/ovhcloud-padc-hub.tfplan`.
   A later `just padc-hub-apply` then cannot apply the rejected plan.

### Expected addresses in the hub plan

- `terraform_data.headscale_files` changes when you add or remove `probe`.
- `terraform_data.atlantis_env["<server>/<env>"]` changes when `ovhcloud-<env>.secrets` changed after the last hub apply.
  The server is `nonprod` for dev and stage, and `prod` for prod.
  Atlantis keeps a copy of that file, so opening and closing break-glass both cause this change.

See [Pad C: build and remove an environment](06-deployment.md#pad-c-build-and-remove-an-environment).

### Plan with break-glass closed

With break-glass closed, `just padc-plan <env>` and `just padc-apply <env>` need the mesh, because the root reads the nodes.
Run the plan in a [temporary mesh session](#run-a-command-in-a-temporary-mesh-session).
The session needs `probe` in the ACL, so do steps 1 to 4 of [Close break-glass](#close-break-glass) first.
After the plan, [remove `probe` from the mesh](#remove-probe-from-the-mesh).

```bash
SRDP_DOMAIN=<domain> scripts/padc-mesh-session.sh <env> \
  env HTTPS_PROXY=socks5://localhost:1055 just padc-plan <env>
```

On 2026-12-25 this command gave `No changes` in dev.
An apply over the mesh was not tested.

## Version bump of Headscale

The Headscale VM ignores changes to `user_data`, `image_id` and `ssh_key_name`.
A new `headscale_version` does not upgrade an existing VM.
Upgrade the package by hand on the VM, and keep the SQLite database.
