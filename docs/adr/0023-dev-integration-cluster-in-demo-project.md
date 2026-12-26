---
status: accepted
date: 2026-12-23
decision-makers: the maintainer
---

# Integration cluster of dev in the demo project

## Context and Problem Statement

[ADR 0022](./0022-integratiecluster-per-omgeving.md) gives each environment one integration cluster in its own Public Cloud project (D8-1).
Dev cannot follow that decision today.
OVHcloud limits each project to 1 gateway and 1 load balancer per region, and the data cluster of dev uses both.
The integration cluster needs a gateway of its own (D8-10), and the second Traefik of path C needs a second load balancer.
A support ticket asks for a higher quota, and [#264](https://github.com/ceferonl/polder/issues/264) tracks the answer.
The date of that answer is unknown.

The project `platform-demo` is empty and has its own quota.
The [network trial](../research/2026-12-23-netwerkproef-vrack.md) of #265 attached it to the vRack of dev.
From demo, a VM reached the managed Postgres and the nodes of dev, through a gateway of demo with its own outgoing IP.
The nodes of dev kept their addresses and stayed `Ready` during the trial.

Where does the integration cluster of dev run until OVHcloud raises the quota?

## Decision Drivers

- Path D must be able to continue on dev without a date from OVHcloud.
- The integration layer and the data platform keep separate nodes, upgrades and outgoing IP addresses, as ADR 0022 requires.
- The change must be easy to undo, because ADR 0022 stays the target.
- Stage and prod must not inherit a workaround.

## Considered Options

1. The integration cluster of dev in the project `platform-demo`, on the vRack of dev.
2. The integration layer in a namespace on the data cluster of dev.
3. Wait for the answer of OVHcloud, and keep D8-1 for every environment.

## Decision Outcome

Chosen option: "the integration cluster of dev in the project `platform-demo`", because only this option keeps a separate cluster and can start now.
ADR 0022 already rejected the namespace, since data and integration would then share nodes and upgrades.
Waiting stops path D for an unknown time.

### Decisions

- The integration cluster of dev runs in `platform-demo`, and that project stays in the vRack of dev.
  Dev and demo together form one environment.
- This exception to D8-1 applies to dev only.
  Stage and prod keep one project per environment.
- The exception ends with [#277](https://github.com/ceferonl/polder/issues/277).
  That issue moves the cluster to the project of dev, returns demo to its own vRack and supersedes this ADR.
- D8-10 stays in force.
  The integration cluster uses a gateway in demo, so its outgoing IP differs from the outgoing IP of the data cluster.
- The single load balancer of demo goes to the second Traefik of dev ([#236](https://github.com/ceferonl/polder/issues/236)).
  [#444](https://github.com/ceferonl/polder/issues/444) designed the public entry of the API gateway, which goes through the public Traefik of dev and uses no load balancer of demo ([design](../reference/integratielaag-op-dev.md#publieke-ingang-van-de-gateway)).
- The integration cluster gets an address range that dev does not hand out.
  The [subnet trial](../research/2026-12-23-subnetproef.md) ([#274](https://github.com/ceferonl/polder/issues/274)) chose one shared `/20` subnet, `subnet_cidr`, with separate pools.
  Dev gets a smaller pool that ends below `integration_range`, the top `/22` of the subnet.
  Demo gets its gateway, `integration_gateway_ip`, and its pool, `integration_pool`, from that range.
  Dev still hands out the whole `/20`, so its smaller pool must be live before the integration cluster uses an address.
  [#275](https://github.com/ceferonl/polder/issues/275) builds this layout, and [#246](https://github.com/ceferonl/polder/issues/246) applies it in that order.

### Access to demo

An account with rights in demo can place a VM or a port on the network of dev.
Rights in demo therefore count as rights on the network of dev.

On 2026-12-23 these identities had rights in `platform-demo`.
The text and the table use the current names, and the project and the identities of dev had older names on that date.
The last row is a later, temporary identity with its own dates.

| Identity | Rights | Follow-up |
|:---|:---|:---|
| The account owner | All | None |
| `platform-dev-plan` | The permission group `globalReadOnly` on the demo project only, plus the action `kube/kubeconfig/create` | None |
| `platform-dev-apply` | 26 explicit actions in demo for the vRack network, the subnet, the gateway, the Kubernetes cluster, the node pool and the IP restrictions, without a wildcard and without a vRack action | None |
| `platform-dev-apply`, with the policy `platform-dev-apply-ops-lb` | 16 more explicit actions in demo for load balancers, listeners, pools and members: create, get, edit and delete of each. The switch `TF_VAR_ops_lb_access` is off by default | The temporary operator route of dev ([#236](https://github.com/ceferonl/polder/issues/236)). [#278](https://github.com/ceferonl/polder/issues/278) removes the policy |
| The OAuth2 client of OpenTofu, from path B | 13 actions: bucket get, create, edit and delete, user get, openrc get and delete, S3 credential create, get, delete and secret display, and user policy create and get | The policy no longer allows `user/create` or a role change. A fresh `just prod-bootstrap` without a project, or `just iceberg-spike-bucket`, fails on `user/create`, so a path B cluster root no longer works in demo |
| The first OAuth2 client of the recovery test (removed) | 44 explicit actions in demo for the cluster, the user, the bucket and the cleanup, without a wildcard and without a vRack action. They included `user/create`, which the client of path B lost before. That was an accepted risk for the short life of the client | Temporary, for the recovery test ([#383](https://github.com/ceferonl/polder/issues/383)). Created and removed on 2026-12-24 for the network probe. Created again on 2026-12-24 and removed on 2026-12-25 (UTC) for the measured run. The client no longer exists. The run of 2026-12-25 for #422 used the client `platform-restore-test` with 46 actions, including `storage/object/bucket/lifecycle/get` and `storage/object/bucket/lifecycle/edit` for the retention period of the bucket ([#422](https://github.com/ceferonl/polder/issues/422)). That client also made and removed a temporary state bucket. It was created and removed on 2026-12-25 (UTC), and it no longer exists |

The apply key of dev also runs on the Atlantis server of nonprod.
That server therefore holds the cluster actions in demo as well.
With `TF_VAR_ops_lb_access` on, it also holds the 16 load balancer actions.

The project has two project users, "platform OpenTofu state" and the user of the Iceberg spike.
Both have the role `objectstore_operator`, and the maintainer decided to keep them.
A policy of the Managed Kafka spike ([#165](https://github.com/ceferonl/polder/issues/165)) with all actions existed for a few hours on 2026-12-23, and #165 removed it on the same day.
A temporary client of `just kafka-spike-access`, with all actions in demo, existed for about one hour on 2026-12-25 for the installation in video 4 ([#447](https://github.com/ceferonl/polder/issues/447)), and that run removed it on the same day.
A second client of the same recipe existed for about one hour on 2026-12-25 for the managed Kafka in video 5 ([#447](https://github.com/ceferonl/polder/issues/447)), and that run removed it on the same day.
A third client of the same recipe existed for less than one hour on 2026-12-25 for the Strimzi cluster in video 6 ([#539](https://github.com/ceferonl/polder/issues/539)), and that run removed it on the same day.

No other identity has rights in demo.
A new identity needs a change to this table and to `pad-c/access`.
A temporary identity with its own root and its own cleanup is an exception.
It needs only a row in this table, with the dates of its creation and removal.
The client of the recovery test used this exception, with the root `restore-test/access` and the recipe `just restore-test-down`.

### Consequences

- Good, because path D can continue on dev with the quota that exists now.
- Good, because the integration cluster keeps its own nodes, upgrades and outgoing IP.
- Good, because demo has no other workload, so the way back is a removal and a fresh installation.
- Bad, because the project boundary no longer separates dev from demo.
  A leaked key of demo reaches the network of dev.
- Bad, because a teardown of dev removes the network and the Postgres under the integration cluster.
  `just padd-down dev` must run first.
- Bad, because the integration cluster of dev differs from the design for stage and prod, so dev does not prove the network layout of those environments.
- Bad, because a cluster of path B no longer fits in `platform-demo` at the same time.
  The integration cluster takes the only gateway of the project and up to 4 of its 6 cores.

### Confirmation

- The network trial is live evidence for Postgres, a load balancer, a gateway and DHCP on the shared network.
- No Managed Kubernetes cluster has run in demo on this network yet.
  [#246](https://github.com/ceferonl/polder/issues/246) proves that.
- A separate subnet for demo does not reach the Traefik of dev, also not with an extra gateway port in demo ([subnet trial](../research/2026-12-23-subnetproef.md)).
  The smaller pool of dev is an in-place update in `tofu plan`, and no apply has confirmed it yet.

## More Information

This ADR amends D8-1 of [ADR 0022](./0022-integratiecluster-per-omgeving.md) and C2 of [ADR 0021](./0021-ovhcloud-production-deployment.md), for dev only.
The original design is in the [integration cluster spec](../specs/2026-12-22-issue-104-integratiecluster-design.md) and in section 3.1 of the [path C spec](../specs/2026-12-22-pad-c-ovhcloud-productie-design.md).
