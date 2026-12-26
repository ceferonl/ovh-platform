---
status: accepted
date: 2026-12-22
decision-makers: the maintainer
---

# OVHcloud production deployment

## Context and Problem Statement

Path B is one public demo environment on OVHcloud, which [ADR 0020](./0020-ovhcloud-reference-deployment.md) describes.
It holds synthetic data only and it has public nodes and a public Kubernetes API.
Path C is the production landing zone.
The institution needs it as soon as it wants real data or a public URL.
The intent comes from [ADR 0019](./0019-scaleway-reference-deployment.md), and path C builds it on OVHcloud.

The design is in the [path C spec](../specs/2026-12-22-pad-c-ovhcloud-productie-design.md).
This ADR records its decisions C1 to C19, the SecNumCloud status of the services that path C uses, and a DICTU assessment of those services.
The decision numbers match the table in section 2 of the spec.

## Decision Drivers

- Each environment has its own boundary for IAM, network and billing, as [ADR 0006](./0006-deployment-and-project-isolation-model.md) requires.
- Operators manage the platform over a Headscale mesh, and the Kubernetes API accepts only a short list of source addresses.
- Flux installs SRDP from git, so a change to an environment is a change in git.
- Three environments cost three times as much as one, so stage and prod must be able to go away between verifications.
- The sovereignty assessment applies to the services that the platform uses.
  A cluster layer that is not SecNumCloud-qualified must be easy to replace later.

## Considered Options

1. OVHcloud MKS on the plan `standard`, with private nodes.
2. A self-managed Kubernetes distribution on SNC Cloud Platform instances or on Bare Metal Pod.
3. Wait until managed Kubernetes is available on SNC Cloud Platform.

## Decision Outcome

Chosen option: "MKS standard with private nodes", because a qualified cluster layer is possible today only with a self-managed Kubernetes distribution on SNC Cloud Platform instances or on Bare Metal Pod.
That route adds etcd management, upgrades and a sales process, and it breaks the rule that the platform has no self-managed Kubernetes distribution.
SecNumCloud is a French framework, and path C runs synthetic data.
The decision numbers C1 to C19 refer to the table of decisions in the spec.

### Cluster and network

- C1. MKS runs on the plan `standard` with `disable_public_networking = true`.
  The nodes are private nodes in a vRack subnet, and each environment has its own `ovh_cloud_gateway`.
  MKS uses that gateway through `private_network_configuration.use_user_gateway = true`.
  The settings `disable_public_networking` and `use_user_gateway` exist only on `standard`, and path B runs the plan `free`.
- C2. One hub project and one Public Cloud project per environment (dev, stage and prod).
  Each project has its own vRack, state bucket, service account and budget alert.
  One project per environment gives the boundary of ADR 0006 for IAM, network and billing.
  One project with three VLANs would let a dev key change prod.
  [ADR 0023](./0023-dev-integration-cluster-in-demo-project.md) makes a temporary exception for dev, which shares its vRack with the project `platform-demo`.
- The Kubernetes API stays on its public endpoint, because MKS documents no private API endpoint (spec section 3.3).
  `ovh_cloud_project_kube_iprestrictions` limits it to the gateway IP of the environment, the public IP of the Atlantis VM and one break-glass `/32`.
  Atlantis reaches the API from its public IP, and an environment reaches Headscale and Atlantis on their public addresses (spec section 3.1).
  The section "Kubernetes API exposure" gives the verified outcome.
- C9. A second Traefik serves the operator routes.
  A route stays private unless it wants to be public, and the public Traefik does not know the operator routes.
- C12. The zone is the final domain of the platform.
  Until its delegation at the registrar is in place, pad C uses the test domain, which OVHcloud both registers and hosts.
  The hub reads the domain from `padc_zone` in the `Justfile`, so a change of domain is one value there.
  The maintainer delegates the final domain with NS records at the registrar to OVHcloud, and that zone delegates one zone per environment.
  The maintainer orders the zones in the OVHcloud console, and OpenTofu manages the delegation and the DNS keys.
  Prod, stage and dev run next to each other on `prod.<platform-zone>`, `stage.<platform-zone>` and `dev.<platform-zone>`.
  `<platform-zone>` is one label for the institution under the final domain.
  This keeps the final domain itself free for another client or a landing page.
  The DNS-01 challenge for the `ops.` names and a host name for Headscale do not work with nip.io.

### Kubernetes API exposure

The Kubernetes API of MKS stays public.
The model `cloud.kube.Cluster` of the OVHcloud API has no field for a private API endpoint, and the cluster returns `nodesUrl = "N/A"` even with `disablePublicNetworking = true`.
So no private API address exists on the subnet, and the IP restriction is the only network control on the API.
A fresh install of dev on 2026-12-23 (#124, Kubernetes 1.35.11) verified this.
With only the gateway IP and the break-glass address in the restriction, both nodes reached `Ready`, so traffic from the nodes to the API leaves through the gateway.
A host outside the restriction gets no TLS connection to the API, and the same host reaches other HTTPS sites.
The operator host inside the restriction gets HTTP 200 on `/version`.

### Management path and infrastructure changes

- C4. A Headscale mesh runs in the hub project, with one mesh router per environment and no public IP on the router.
  OVHcloud has no client VPN, and its Site-to-Site IPsec service is alpha in GRA7 only.
  The router dials out, so an environment has no inbound path for management.
- C5. Atlantis runs on a VM in the hub project, with a plan key and an apply key per environment and a separate VM for prod.
  Each Atlantis server has its own config, status name and command name.
  On the VM, a plan user and an apply user per environment hold the keys in `/etc/padc/<env>/`, so the OVHcloud keys stay split.
  A `plan` still reads the state of its environment, with the admin kubeconfig of the cluster.
  OVHcloud IAM has only SAML federation for people and no OIDC for workloads, so a GitHub-hosted runner would need a long-lived key in a public repository.
- C18. An operator applies the root `hub/` locally.
  Atlantis plans and applies only `envs/*`.
  Atlantis runs in the hub, and a failed apply of its own VM would remove the way to recover.
- C19. The agent works in path C as the GitHub App `platform-deploy-agent`.
  It opens pull requests and gives Atlantis commands with a short-lived app token.
  The private key lives in `~/.config/platform/github-app-platform-deploy-agent.pem` with mode 600 and never leaves the machine of the operator.
  Each Atlantis server has its own GitHub App.
  With the token of the maintainer, every pull request would carry the maintainer as author, and GitHub does not let an author approve their own pull request.
  The review of prod could then never succeed.
- C13. No environment needs a review.
  The maintainer decided on 2026-12-23 (#133) that the agent also plans, applies and merges prod by itself, as a test for a later demo.
  #178 brings back the review of prod.
  The three upstream names in `.github/CODEOWNERS` are removed, because they do not own this copy.

### State and secrets

- C6. Each environment has a managed PostgreSQL from OVHcloud that is reachable only over the vRack.
  [ADR 0013](./0013-platform-state-and-network-needs.md) allows an external Postgres with TLS and one role per app.
- C7. External Secrets Operator reads Secret Manager (OKMS) with the native OVHcloud provider.
  ESO moves from `0.10.4` to at least `2.3.0`, because the native provider exists from 2.3.0.
- C17. `srdp-setup` creates every database and role on the managed Postgres, including those of `hr-source` and of the Gold ODS in #96.
  The leaf lists them in `setup.databases`.
  OpenTofu creates only the instance and the admin user.
  `srdp-setup` already does this for kind and Compose, so there is no second path.

### GitOps and workloads

- C8. SRDP runs as a HelmRelease in `deploy/gitops/srdp/base/`, next to `platform/`, with values per leaf.
  Upstream #38 is closed as not planned and its successor, upstream #86, is an open spike without code.
  Path C does not wait for a multi-cloud layer from upstream.
- C10. The leaf of path B is renamed `clusters/ovhcloud/demo`.
  Path C uses `clusters/ovhcloud/{dev,stage,prod}`.
  Path B is a demo, and its name `prod` clashes with the prod environment of path C.
  The rename follows the merge of PR #118, and a running path B cluster needs a new `just prod-apply` afterwards.
- C15. Path C also runs `hr-source`, the code location `hr` and the OEAPI API (`srdp-oeapi-api`).
  The source `hr-source` becomes a database on the managed Postgres of the environment, with its own role and Secret.
  These parts exist today only in `deploy/docker/docker-compose.hr.yml`.
- C16. This repository publishes the chart as OCI and its own images to `ghcr.io/ceferonl`, under one release tag.
  A leaf pins that tag.
  The repository has no releases, and `.github/workflows/images.yml` pushes to `ghcr.io/srdp-hub`, which this repository cannot reach.
  Path C changes the chart, so the upstream chart is not enough.

### Location and costs

- C3. Path C sits next to path B, in `deploy/opentofu/ovhcloud/pad-c/`, with modules and one root for `hub/` and for each `envs/<env>/`.
- C14. Dev keeps running.
  Stage and prod go away after their fresh-install verification and come back with the same steps.
  After a teardown only the state bucket and Secret Manager remain per environment, and the zone and its delegation stay in the hub.
  The Atlantis VM of prod is then shelved.
  Each project has a budget alert.

### ADR scope

- C11. This is a new ADR for path C.
  [ADR 0020](./0020-ovhcloud-reference-deployment.md) stays valid for path B, and [ADR 0019](./0019-scaleway-reference-deployment.md) is the design source.

### SecNumCloud

SecNumCloud is no requirement while path C runs synthetic data.
The services that path C uses are outside the qualification today, as the section "SecNumCloud status" shows.
The cluster layer is its own OpenTofu module.
When managed Kubernetes on SNC Cloud Platform is qualified, or when the institution decides on real data, a qualified route changes the cluster module and the region.
It also changes every other service in the table that is unqualified today, such as Databases, network and Instances.

### Consequences

- Good, because path B stays as the cheap demo route, and path C comes next to it.
- Good, because each environment has its own IAM, network and billing, and management goes over the mesh, with the Kubernetes API limited to the gateway IP, the Atlantis IP and a break-glass address.
- Good, because Flux installs SRDP from git, and a change to prod needs green checks; #178 brings back the review of the maintainer (decision of 2026-12-23, #133).
- Bad, because three environments cost money.
  Dev keeps running, and stage and prod go away between verifications (C14).
- Bad, because the agent now works as a GitHub App, and the maintainer creates and installs that App by hand (C19).
- Bad, because the chart changes (C16).
  The external Postgres option of the chart is finished, `srdp-setup` gets an admin user, and the chart is published as OCI.
- Bad, because the platform has no egress allowlist yet.
  It is the next step and it is outside path C (spec section 10).
- Bad, because public sources do not show SEAL-2, so the platform is recorded at SEAL-1 below.
  SEAL-1 is a floor and no finding of non-EU control.
  That level is acceptable for synthetic data and not for real data.

### Real data

No environment gets real data before seven conditions are met.
Until then, dev, stage and prod run on synthetic data only.

1. The mesh runs in that environment.
2. The managed database runs in that environment.
3. Every hop validates the JWT, as [ADR 0008](./0008-identity-propagation-and-data-contracts.md) requires.
4. The project-scoped RBAC from [ADR 0005](./0005-authorization-and-data-access.md) exists.
5. No data-plane credential outlives a capability token, as [ADR 0009](./0009-data-plane-credential-materialization.md) requires.
   Today the static reader key in the DuckDB UI breaks this rule.
6. The baseline audit passes.
7. Egress filtering works.

A decision of the institution to use real data reopens the SecNumCloud choice and the DICTU assessment.

### Outcome #125

The Headscale hub and the mesh router were built and tested offline only.
Nothing was applied at OVHcloud yet, so the live run in dev is still open.

- Headscale gets its certificate through TLS-ALPN-01 instead of DNS-01.
  Headscale must be open to everyone on port 443, and TLS-ALPN-01 needs no key.
  A DNS-01 key on the top zone could change the NS delegations.
  A hijacked hub VM could then redirect the public names of every environment.
- The pre-auth key of each router comes from the recipe `just padc-mesh-key <env>`.
  Headscale makes the key itself, and OpenTofu can do that only with a third-party provider.
  The recipe makes the key over SSH on the hub VM, and the hub root writes it to the OKMS of the environment.
  The recipe stops after the plan, so an operator reviews the plan before `just padc-hub-apply`.
  The router joins without `--advertise-tags`, because Headscale 0.29.9 rejects that flag with a pre-auth key.
  The tag comes from the key.
- The proof of the mesh runs from a private userspace `tailscaled` with its own socket (`just padc-mesh-probe <env>`).
  The tailnet of the host stays untouched.
  The probe first checks that the API is closed without the mesh and that the router peer holds its routes.
- The hub loads no public Tailscale DERP map.
  It serves only its embedded DERP region, so the mesh uses no VPN service of a third party.
- The Headscale VM ignores changes to `user_data`, `image_id` and `ssh_key_name`, because its SQLite database holds all nodes.
  It has `prevent_destroy`.
  A `headscale_version` bump does not upgrade an existing VM, and that stays a manual step.

Open until the live run in dev are TLS-ALPN-01 issuance, whether the IAM policies with the `okms:apikms:secret/...` actions cover the secret calls, the image and flavor lookups, route approval, resolution of the extra records on clients, the SOCKS5 behaviour of the probe, and acceptance criteria 2 to 4 of #125.
The [operator mesh runbook](../11-operator-mesh.md) lists them.

## SecNumCloud status

This status holds on 22 December 2026.
It comes from secondary sources and the product pages of OVHcloud.
The qualification list of ANSSI itself returned an empty page when it was read, so it was not checked.

| Service | SecNumCloud | Source |
|---|---|---|
| Managed Kubernetes Service (MKS) | Not qualified. Managed Kubernetes is "coming soon" on SNC Cloud Platform. | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/) |
| Public Cloud Databases (PostgreSQL) | Not qualified. Databases are "coming soon" on SNC Cloud Platform. | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/) |
| Object Storage | Available on SNC Cloud Platform. The Public Cloud variant that path B uses is outside the qualification. | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/) |
| vRack, Gateway and Load Balancer | Network services are "coming soon" on SNC Cloud Platform. | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/) |
| Secret Manager (OKMS) and Managed Private Registry | No SecNumCloud status found. | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/), [OVHcloud KMS](https://www.ovhcloud.com/en/identity-security-operations/key-management-service/), [Managed Private Registry](https://www.ovhcloud.com/en/public-cloud/managed-private-registry/) |
| Instances | Regular Public Cloud instances are outside the qualification. | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/), [Public Cloud compute](https://www.ovhcloud.com/en/public-cloud/compute/) |

Path C uses the Instances for Headscale, the mesh routers and Atlantis.
Path B is the public demo environment that [ADR 0020](./0020-ovhcloud-reference-deployment.md) describes.

OVHcloud has three qualified offers.
Bare Metal Pod is qualified by ANSSI in Gravelines, Roubaix and Strasbourg ([Bare Metal Pod](https://www.ovhcloud.com/en/bare-metal/secnumcloud/)).
OVHcloud states that SNC Cloud Platform is SecNumCloud-qualified and generally available since September 2026 ([OVHcloud Q3 FY26](https://www.ovhcloud.com/en-gb/lp/quarterly-product-update-q3-fy26/)).
A third-party comparison by Qovery from 22 October 2026 lists Hosted Private Cloud (VMware) as qualified until 29 December 2026 (linked in the [spec](../specs/2026-12-22-pad-c-ovhcloud-productie-design.md)).

The sources contradict each other on SNC Cloud Platform.
OVHcloud calls it qualified in its quarterly update.
The body of its own SNC Cloud Platform page says the platform is designed to help customers obtain SecNumCloud qualification.
The Qovery comparison still sees SNC Cloud Platform as "en cours" in the ANSSI catalogue of 5 August 2025.
SNC Cloud Platform is ordered through the sales team of OVHcloud.

## DICTU assessment

This assessment applies the DICTU Toetsingsinstrument Soevereiniteit Clouddiensten v1.0.1 (S1) to the six OVHcloud services that path C uses, as of 22 December 2026.

| Dimension | Criterion | MKS | Databases | Object Storage | Network | Secrets and Registry | Instances |
|---|---|---|---|---|---|---|---|
| Legal | Establishment | 4 (S6) | 4 (S6) | 4 (S6) | 4 (S6) | 4 (S6) | 4 (S6) |
| Legal | Control and ownership | 4 (S5, S6) | 4 (S5, S6) | 4 (S5, S6) | 4 (S5, S6) | 4 (S5, S6) | 4 (S5, S6) |
| Legal | Applicable law | 1 (S7, S8) | 1 (S7, S8) | 1 (S7, S8) | 1 (S7, S8) | 1 (S7, S8) | 1 (S7, S8) |
| Data and AI | Data residency | 2 (S10, S11) | 2 (S10, S12) | 2 (S10, S13) | 2 (S14) | 2 (S10, S16) | 2 (S10, S18) |
| Data and AI | Technical access protection | 1 (S11) | 1 (S12) | 3 (S13) | 1 (S14, S15) | 1 (S16, S17) | 1 (S18) |
| Data and AI | Legal access protection | 1 (S7, S8, S9) | 1 (S7, S8, S9) | 1 (S7, S8, S9) | 1 (S7, S8, S9) | 1 (S7, S8, S9) | 1 (S7, S8, S9) |
| Technology | Interoperability and portability | 3 (S11) | 3 (S12) | 3 (S13) | 2 (S14, S15) | 3 (S16, S17) | 2 (S18) |
| Technology | Open source | 3 (S11) | 3 (S12) | 1 (S13) | 1 (S14, S15) | 2 (S16, S17) | 1 (S18) |
| Technology | Software transparency | 2 (S11) | 2 (S12) | 1 (S13) | 1 (S14, S15) | 2 (S16, S17) | 1 (S18) |
| Technology | Operational reversibility | 2 (S11) | 2 (S12) | 3 (S13) | 2 (S14, S15) | 3 (S16, S17) | 2 (S18) |
| Operational | EU infrastructure and control plane | 2 (S9, S10) | 2 (S9, S10) | 2 (S9, S10) | 2 (S9, S14) | 2 (S9, S10) | 2 (S9, S10) |
| Operational | European personnel with privileged access | 2 (S9) | 2 (S9) | 2 (S9) | 2 (S9) | 2 (S9) | 2 (S9) |
| Operational | Supply chain resilience | 2 (S9) | 2 (S9) | 2 (S9) | 2 (S9) | 2 (S9) | 2 (S9) |
| People | Screening | 1 (S11) | 1 (S12) | 1 (S13) | 1 (S14) | 1 (S16, S17) | 1 (S18) |
| People | EU capacity | 3 (S9) | 3 (S9) | 3 (S9) | 3 (S9) | 3 (S9) | 3 (S9) |

Each cell gives the DICTU level from 1 to 5 and the sources that carry it.
Where a source does not show a higher level, the cell takes the lowest level that the found sources carry.
A cell at level 1 cites the sources that were checked and show nothing higher.
The section "Not verified" lists every cell without a direct source.
A cell that covers several services, such as Network or Secrets and Registry, takes the lowest level of its parts.
A floor level means that nothing higher is shown.
The ADR does not assert the negative facts in the text of that level, such as Legal access at 1, EU infrastructure at 2 or Technical access at 1.

The legal dimension is the same for all six services, because each service comes from OVH SAS (S5).
OVHcloud is headquartered in Roubaix, is listed on Euronext Paris and is majority-owned by its founding family (S5, S6).
That carries level 4 for Establishment and for Control and ownership.
No source shows a Dutch branch, which level 5 of Establishment needs.
The free float of 23.50% can hold non-EU investors, so level 5 of Control and ownership is not shown.

Applicable law has only the levels 1 and 5 in the instrument, and the instrument treats the legal dimension as a hard precondition.
OVH US LLC states that it complies with lawful requests under the CLOUD Act, which can include data stored outside the United States (S7).
In 2025 an Ontario court refused to revoke a production order to the Canadian subsidiary of OVHcloud for data on servers in France, the United Kingdom and Australia (S8).
OVHcloud challenges that order, and the proceedings were still open at the last report.
OVHcloud also says that its US entities have no technical ability to access data that the EU entities host (S9).
The group is therefore not shown to be isolated from non-EU law, and the criterion scores 1, because the instrument has only the levels 1 and 5.

Every level of Legal access protection above 1 needs notification of the customer, and no source shows notification of any kind.
The level-1 text ("complies without resistance") does not match S8 and S9, because OVHcloud does resist non-EU requests in practice, as the Canadian case and its reference to GDPR article 48 show.
The score is a floor under the method above.
A data processing agreement with a duty to notify or to resist would raise this criterion.

Open source scores the service itself.
MKS runs CNCF-certified Kubernetes, and Databases run the official PostgreSQL engine, while the API of OVHcloud that manages both is proprietary.
Object Storage offers an S3-compatible API without exit fees, and its page names no upstream software.

### SEAL level

The platform reaches SEAL-1.
The overall SEAL is the lowest level of the eight objectives of the EC Cloud Sovereignty Framework (S2).
For the data objective, SEAL-2 asks for full control of the data, including encryption control, and for available logs (S2).
The public sources show customer keys only for Object Storage and Secret Manager, and they do not show where logs live, so the data objective is not shown at SEAL-2 and the shown level is SEAL-1.
SEAL-1 records that SEAL-2 is not shown from public sources.
The SEAL-1 description of service, technology or operations under exclusive control of non-EU third parties does not match what S5, S6 and S9 show (S2).
SEAL-2 is the upper bound once a contract or product documentation shows customer key control and EU logs for MKS, Databases, Network and Instances.

The legal objective also stops at SEAL-2 at best.
OVHcloud runs its US and Canadian business in separate entities (S7, S8), which matches the separate entities of SEAL-2, while the Canadian case shows that the complete insulation of SEAL-3 is not in place.
The failed DICTU hard precondition (Applicable law at 1) means that DICTU does not count OVHcloud as a sovereign provider, whatever the other criteria score.
In SEAL terms, EU law applies to OVH SAS with a material dependency on non-EU courts, which is the SEAL-2 description and no higher (S2).

In the EC tender of April 2026, Post Telecom with CleverCloud and OVHcloud reached SEAL-3, and so did STACKIT (S3).
SEAL-2 was the minimum for that tender, and SEAL-3 means that EU actors have meaningful influence and non-EU parties have only marginal control (S2, S3, S4).
The Commission assessed the bidders on their answers and supporting documents, and it did not publish scores per objective (S2, S3).
This assessment uses public sources only, so it cannot see how the Commission weighed the Canadian case or which services that offer covered.

### Sources

- S1: [DICTU Toetsingsinstrument Soevereiniteit Clouddiensten v1.0.1](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf), January 2026.
- S2: [European Commission, Cloud Sovereignty Framework](https://commission.europa.eu/document/download/2ad80a48-166f-4c77-a513-80c53ca2a128_en).
- S3: [European Commission, cloud sovereignty through strategic procurement](https://commission.europa.eu/news-and-media/news/commission-advances-cloud-sovereignty-through-strategic-procurement-2026-04-17_en), 17 April 2026.
- S4: [European Commission, sovereign cloud framework explained](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en), 1 June 2026.
- S5: [OVHcloud, shareholders and governance](https://corporate.ovhcloud.com/en/investor-relations/shareholders-and-governance/).
- S6: [EU Sovereignty Score, OVHcloud](https://eusovereigntyscore.eu/en/vendors/ovhcloud).
- S7: [OVHcloud US, CLOUD Act FAQ](https://us.ovhcloud.com/legal/faqs/cloud-act/).
- S8: [The Register, Canadian court and OVH](https://www.theregister.com/2025/11/27/canada_court_ovh), 27 November 2025.
- S9: [OVHcloud, data sovereignty](https://www.ovhcloud.com/en/about-us/data-sovereignty/).
- S10: [OVHcloud, Public Cloud regions](https://www.ovhcloud.com/en/public-cloud/regions-availability/).
- S11: [OVHcloud, Managed Kubernetes Service](https://www.ovhcloud.com/en/public-cloud/kubernetes/).
- S12: [OVHcloud, Public Cloud Databases for PostgreSQL](https://www.ovhcloud.com/en/public-cloud/postgresql/).
- S13: [OVHcloud, Object Storage](https://www.ovhcloud.com/en/public-cloud/object-storage/).
- S14: [OVHcloud, vRack](https://www.ovhcloud.com/en/network/vrack/).
- S15: [OVHcloud, Load Balancer](https://www.ovhcloud.com/en/public-cloud/load-balancer/).
- S16: [OVHcloud, Key Management Service](https://www.ovhcloud.com/en/identity-security-operations/key-management-service/).
- S17: [OVHcloud, Managed Private Registry](https://www.ovhcloud.com/en/public-cloud/managed-private-registry/).
- S18: [OVHcloud, Public Cloud compute](https://www.ovhcloud.com/en/public-cloud/compute/).

## Not verified

Each line names a DICTU criterion, the services whose cells have no direct source, and what the sources do show.

- For Establishment of all six services, S6 places the headquarters in Roubaix, and no source on a Dutch branch or the company register was checked.
- For Control and ownership of all six services, S5 gives the Klaba family 74.54% of the voting rights, and no source states the nationality of the family or the holders of the free float.
- For Applicable law of all six services, the outcome of the Canadian proceedings in S8 is not known.
- For Data residency of all six services, the sources show EU regions for the primary data, and no source states where backups, metadata and logs live.
- For Technical access protection of MKS, Databases, Network and Instances, no source states encryption at rest or who holds the keys.
- For Technical access protection of Secrets and Registry, S16 shows BYOK and an HSM option for the KMS, and S17 states nothing on encryption of the registry.
- For Legal access protection of all six services, no contract with a duty to notify or to resist was found, and the OVHcloud page on personal data protection returned HTTP 403.
- For Interoperability and portability of Network, S15 names the OpenStack Octavia API for the load balancer, and S14 names no open standard for the vRack.
- For Interoperability and portability of Instances, S18 names the OVHcloud API, Terraform and an SDK, and it does not name the OpenStack API.
- For Open source of Object Storage, S13 names no upstream software.
- For Open source of Network, S15 names the OpenStack Octavia API for the load balancer, and S14 names no software for the vRack.
- For Open source of Instances, S18 does not name OpenStack or KVM.
- For Software transparency of MKS and Databases, Kubernetes and PostgreSQL are public, and no source shows the code of the OVHcloud builds and integrations.
- For Software transparency of Object Storage, Network and Instances, the pages name no upstream software, so no source code is known.
- For Operational reversibility of MKS and Databases, S11 shows a CNCF-certified cluster with Terraform support and S12 shows the official PostgreSQL engine, and neither page states export terms or documentation for a transfer to a third party.
- For Operational reversibility of Object Storage, S13 shows an S3-compatible API with no exit fees and migration guides, and no source states contract terms for a transfer to a third party.
- For Operational reversibility of Secrets and Registry, S16 shows BYOK key import and export, and S17 shows Harbor with OCI images and Helm charts, and no source states contract terms for a transfer to a third party.
- For Operational reversibility of Network, S14 shows no third-party equivalent of the vRack.
- For Operational reversibility of Instances, S18 promises data migration and names no export format for images.
- For EU infrastructure and control plane of all six services, S9 and S10 show EU datacentres operated by OVHcloud, and no source states where the control plane runs.
- For European personnel with privileged access of all six services, S9 says that partners intervene only from EU countries under its terms, and no source covers the nationality or residence of OVHcloud staff.
- For Supply chain resilience of all six services, S9 shows own datacentres and own server design, and no complete documented strategy was found.
- For Screening of all six services, no source covers screening, and the ISO 27001 certificates of Databases, the KMS and the registry were not checked for a screening control.
- For EU capacity of all six services, S9 shows that OVHcloud builds and operates its platform itself, and no source covers its development teams or capacity in the Netherlands.
- Every Network cell rests on the vRack and Load Balancer pages, because no page for the Gateway was read.
- The facts from S9 and S10 come from a model summary of long pages, and their exact wording was not checked.
- The SEAL level follows the data and legal objectives of the EC framework.
- The strategic objective (SOV-1), the security and compliance objective (SOV-7) and the environmental objective (SOV-8) were not assessed.
  Any of them could still lower the level.

The following points from the spec stay open.

- The OKMS endpoint per region and the shape of the `ovh` provider in ESO 2.3.
- Whether the managed Postgres of OVHcloud gives the role `CREATEROLE` to the admin, so that `srdp-setup` can create the roles.
- Whether the private load balancer of MKS works on the subnet with the annotations of the Octavia controller, and which annotation gives a fixed IP.
- Whether Headscale rereads `extra_records_path` without a restart. #125 found that version 0.29.9 does, through fsnotify, in an offline test.
- Whether external-dns with the OVH provider accepts a key per subdomain.
- Whether Cilium in MKS enforces NetworkPolicy without extra settings.

## More Information

This ADR builds on [ADR 0005](./0005-authorization-and-data-access.md) (authorization and data access), [ADR 0006](./0006-deployment-and-project-isolation-model.md) (deployment and project isolation model), [ADR 0008](./0008-identity-propagation-and-data-contracts.md) (identity propagation and data contracts), [ADR 0009](./0009-data-plane-credential-materialization.md) (data-plane credential materialization), [ADR 0013](./0013-platform-state-and-network-needs.md) (platform state and network needs), [ADR 0019](./0019-scaleway-reference-deployment.md) (the intent of the production landing zone) and [ADR 0020](./0020-ovhcloud-reference-deployment.md) (path B).
[ADR 0020](./0020-ovhcloud-reference-deployment.md) stays valid for path B.
The design is in the [path C spec](../specs/2026-12-22-pad-c-ovhcloud-productie-design.md).
