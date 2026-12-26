---
status: accepted
date: 2026-12-23
decision-makers: Corneel den Hartogh
---

# Integration cluster per environment

## Context and Problem Statement

Path D adds an integration layer to the platform.
The layer holds Camel, the API gateway and later the Kafka clients.
[ADR 0021](./0021-ovhcloud-production-deployment.md) gives each environment of path C its own Public Cloud project, vRack and data cluster.
A fault or an upgrade in the integration layer must not touch the data platform, and the other way round.
The integration layer needs the Gold ODS and a database of its own, and it must not reach the Dagster UI, the Dagster webserver or the DuckLake catalog.

The design is in the [integration cluster spec](../specs/2026-12-22-issue-104-integratiecluster-design.md).
This ADR records its decisions D8-1, D8-2, D8-3, D8-10 and D8-14, and a few decisions that follow from them.
The decision numbers match the table in section 1 of the spec.

## Decision Drivers

- The boundary of each environment stays as [ADR 0006](./0006-deployment-and-project-isolation-model.md) requires, so one project holds both clusters of an environment.
- The integration layer has no path to the Dagster UI or to the DuckLake catalog, and a rule in the cluster and a rule in the database enforce this.
- AGENTS.md forbids an IP address or a hostname in git, so the network rules read their addresses from Secret Manager.
- Stage and prod go away between verifications, so a second cluster must stay cheap and easy to remove.

## Considered Options

1. One integration cluster per environment, in the project of that environment.
2. One shared integration cluster for all environments.
3. The integration layer on the data cluster, in its own namespace.

## Decision Outcome

Chosen option: "one integration cluster per environment", because only this option keeps the project boundary of path C and gives the integration layer its own failure domain.
A shared cluster would cross the boundary between the projects, which have no link.
A namespace on the data cluster shares the control plane, the upgrades and the nodes with the data platform.

### Decisions

- D8-1. Each environment has one integration cluster in its own Public Cloud project.
  [ADR 0023](./0023-dev-integration-cluster-in-demo-project.md) makes a temporary exception for dev, which uses the project `srdp-hhs-demo`.
  A separate OpenTofu root `pad-d/envs/<env>` builds it, with its own state key `pad-d/<env>.tfstate`.
  The root reuses the modules `cluster` and `flux` of path C and adds a subnet and a gateway.
  The cluster runs the same Kubernetes version as the data cluster of the environment.
- D8-2. Camel reports a delivery with a CloudEvent on the Kafka topic `srdp.uc3.delivered`.
  It does not call the Dagster webserver, because that server also serves the Dagster UI.
  A sensor in Dagster turns the event into a materialization.
  The integration cluster then needs no network path to Dagster.
- D8-3. The Gold ODS and the DuckLake catalog stay on the shared managed Postgres, and the database role is the boundary.
  `srdp-setup` lets only the own roles of a database connect to it.
  The integration layer gets the reader role of the database `ods`, which cannot connect to the database `ducklake`.
  A second Postgres instance would cost more and would change path C and the ODS work of #96.
- D8-14. Camel keeps its watermark, its deliveries and its idempotency in its own database `uc3`, with its own role `uc3`.
  The boundary is the same as for `ods`, because the role `uc3` connects to `uc3` and not to `ducklake`.
  `srdp-setup` creates the database from `setup.databases` in the leaf of path C.
- D8-10. The integration subnet has its own `ovh_cloud_gateway` and so its own outgoing IP.
  With a shared gateway both clusters would share a public IP, and that IP is in the API restriction of the data cluster.
  The IP of the integration cluster stays out of that restriction, so the integration cluster cannot reach the data cluster API.

### What follows from these decisions

- The integration layer has its own OKMS domain `ovh_okms.integration` and its own External Secrets reader `eso_integration`, which has read access only on that domain.
  The APPLY and PLAN policies of `pad-c/access` cover both domains.
  The token of the integration cluster cannot read a secret of the data platform, such as the Postgres admin or the S3 writer.
  The token of the other stack is unset in `_ovhcloud-tofu`, so each stack sees only its own token.
- An egress allowlist with NetworkPolicies is the boundary on the integration cluster.
  Every namespace of the leaf gets default-deny egress, except `flux-system` and `external-secrets`.
  The namespace `integration` gets an allowlist for the public internet and for the Postgres port of path C to the subnet of path C.
  The addresses come from Secret Manager through an ExternalSecret and Flux `postBuild.substituteFrom` on the Kustomization `network` only.
  The Kustomization `apps` has no `postBuild`, so a `${...}` in a later HelmRelease stays as it is.
- In dev, the public Traefik of the data cluster reaches NodePort 30445 on the integration nodes over mutual TLS.
  This is the public entry of the API gateway and the portal ([#444](https://github.com/ceferonl/polder/issues/444), [design](../reference/integratielaag-op-dev.md#publieke-ingang-van-de-gateway)).
  The integration cluster gets no new path to the data cluster.
- The Flux leaf is `integration-<env>` next to `<env>`, with the Kustomizations `infra`, `config`, `network` and `apps`.
- The managed Postgres of each environment lets the integration subnet connect by default (`postgres_allow_integration_subnet = true`).
  The role limits the access to `ods` and `uc3`.
- `just padd-secrets <env>` copies the passwords of `ods_reader` and `uc3` to the integration domain.
  Since #105 it also copies the password of `hr_cdc` (when that role exists), the secrets of Gravitee, the private SFTP keys and the passwords of the SOAP keystores.
  It makes the public SFTP keys and the SOAP keystores itself, with `ssh-keygen` and OpenSSL 3.2 or newer.
  Since #378 it also copies the `dhi.io` login and the password for remote write of the metrics.
  The CA of the managed Postgres goes under the key `ca-crt`, because the OVH provider of External Secrets reads a dot in `property` as a nested path.
- `just padd-netcheck <env>` runs a short-lived pod in the namespace `integration` and prints for each destination the expected and the measured result.
  The pod runs the community image `wbitt/network-multitool`, pinned by digest.
  This is an exception to the rule that every runtime image has a `dhi.io` base, because no `dhi.io` image has `psql`, `curl` and `nc` together.
  The pod lives for the length of one check, runs as user 65534 with a read-only root filesystem, and holds no secret outside its own environment.
- `just padd-down <env>` suspends Flux, deletes the HelmReleases, waits until no LoadBalancer Service is left and then runs `tofu destroy`.
  It skips these steps only when the state has no `module.cluster`.
  Any `kubectl` error stops it without a destroy.
- `just padc-down <env>` reads the state of `pad-d/envs/<env>` before it changes anything, and stops while that state has resources.
  It also stops when it cannot read that state, and it counts a state that does not exist yet as empty.
  The runbook runs `padd-down` before any teardown of path C, and `padd-down` stops on an error.
- The maintainer decided on 2026-12-23 that prod of path D asks only for `mergeable` in Atlantis.
  `CODEOWNERS` gets no owner for the prod paths of path D, which replaces section 4.2 of the spec.
  #178 brings the approval back.

### Consequences

- Good, because a fault or an upgrade on one cluster does not reach the other, and each environment keeps its project boundary.
- Good, because a role is the boundary in the database, so a wrong network rule still cannot open the DuckLake catalog.
- Good, because the integration layer has no path to the Dagster UI, and the tokens of the two stacks cannot read each other's secrets.
- Bad, because each environment pays for a second cluster, a second gateway and a second nodepool.
- Bad, because the data cluster reaches the API of the integration cluster.
  The gateway IP of path C is in the API restriction of the integration cluster for the mesh.
  Only a kubeconfig gives access there, and the restriction stays as a residual risk (spec section 3.2).
- Bad, because the netcheck pod uses an image from outside `dhi.io`.
- Bad, because the public entry of the gateway in dev depends on the data cluster, and a node change on the integration cluster needs `just padd-apply dev`.

### Confirmation

- Offline tests in `tests/deploy/test_pad_d.py` and `tests/deploy/test_gitops.py` check the roots, the Kustomization order, the allowlist and the token boundary.
- `tests/setup/test_okms_integration.py` and `tests/setup/test_padd_netcheck.py` check the copy of the secrets and the netcheck.
- The live check in dev (#246) ran on 2026-12-24.
  It was a fresh install on Kubernetes 1.35.11 in region RBX-A, with one node.
  The Kustomizations `infra`, `config`, `network` and `apps` were Ready, and `padd-netcheck` exited with 0.
  The NodePort check was skipped (#132).
  The live check in stage and prod (#134) is still open.

The [subnet trial](../research/2026-12-23-subnetproef.md) (#274) shows that OVHcloud allows a second subnet with its own gateway on the same VLAN, from a second project in the vRack.
A VM in that subnet did not reach the Traefik of dev, also not with an extra gateway port in the subnet of dev.
The trial did not test the path to the Postgres, because the live Postgres did not allow the second subnet.

The live check in dev (#246) answered two points from the spec.

- Cilium in MKS enforces a plain NetworkPolicy.
  A pod in `default` reached the kubelet port 10250, and the same pod in `integration` did not.
- Flux `postBuild.substituteFrom` reads a Secret that External Secrets made in an earlier Kustomization.
  The Kustomization `network` was Ready.

The following points from the spec stay open.

- Whether two gateways in the same private network also work inside one project, and which route connects their subnets. The trial used two projects.
- Whether a pod behind the gateway NAT reaches the public load balancer of the same project. The run did not measure this.

## More Information

This ADR builds on [ADR 0006](./0006-deployment-and-project-isolation-model.md) (deployment and project isolation model), [ADR 0013](./0013-platform-state-and-network-needs.md) (platform state and network needs) and [ADR 0021](./0021-ovhcloud-production-deployment.md) (path C).
The design is in the [integration cluster spec](../specs/2026-12-22-issue-104-integratiecluster-design.md).
