---
status: accepted
date: 2026-12-22
decision-makers: Corneel den Hartogh
---

# OVHcloud production deployment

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
A third-party comparison by Qovery from 22 October 2026 lists Hosted Private Cloud (VMware) as qualified until 29 December 2026.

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

The legal dimension is the same for all six services, because each service comes from OVH SAS (S5).
OVHcloud is headquartered in Roubaix, is listed on Euronext Paris and is majority-owned by its founding family (S5, S6).
That carries level 4 for Establishment and for Control and ownership.
No source shows a Dutch branch, which level 5 of Establishment needs.
The free float of 23.50% can hold non-EU investors, so level 5 of Control and ownership is not shown.

Applicable law has only the levels 1 and 5 in the instrument, and the instrument treats the legal dimension as a hard precondition.
OVH US LLC states that it complies with lawful requests under the CLOUD Act, which can include data stored outside the United States (S7).
In 2025 an Ontario court refused to revoke a production order to the Canadian subsidiary of OVHcloud for data on servers in France, the United Kingdom and Australia (S8).
OVHcloud challenges that order, and the proceedings were still open at the last report.
The group is therefore not shown to be isolated from non-EU law, and the criterion scores 1.

Legal access protection scores 1 because no public source makes notification or resistance a contractual duty.
OVHcloud does resist non-EU requests in practice, as the Canadian case and its reference to GDPR article 48 show (S8, S9).
A data processing agreement with such a duty would raise this criterion.

Open source scores the service itself.
MKS runs CNCF-certified Kubernetes, and Databases run the official PostgreSQL engine, while the API of OVHcloud that manages both is proprietary.
Object Storage offers an S3-compatible API without exit fees, and its page names no upstream software.

### SEAL level

The platform reaches SEAL-1.
The overall SEAL is the lowest level of the eight objectives of the EC Cloud Sovereignty Framework (S2).
For the data objective, SEAL-2 asks for full control of the data, including encryption control, and for available logs (S2).
The public sources show customer keys only for Object Storage and Secret Manager, and they do not show where logs live, so the data objective is not shown at SEAL-2 and the shown level is SEAL-1.
SEAL-2 is the upper bound once a contract or product documentation shows customer key control and EU logs for MKS, Databases, Network and Instances.

The legal objective also stops at SEAL-2 at best.
OVHcloud runs its US and Canadian business in separate entities (S7, S8), which matches the separate entities of SEAL-2, while the Canadian case shows that the complete insulation of SEAL-3 is not in place.
The failed DICTU hard precondition (Applicable law at 1) means that DICTU does not count OVHcloud as a sovereign provider, whatever the other criteria score.
In SEAL terms, EU law applies to OVH SAS with a material dependency on non-EU courts, which is the SEAL-2 description and no higher (S2).

In the EC tender of April 2026, Post Telecom with OVHcloud reached SEAL-3, and so did STACKIT (S3).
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

- Establishment for all six services: S6 places the headquarters in Roubaix, and no source on a Dutch branch or the company register was checked.
- Control and ownership for all six services: S5 gives the Klaba family 74.54% of the voting rights, and no source states the nationality of the family or the holders of the free float.
- Applicable law for all six services: the outcome of the Canadian proceedings in S8 is not known.
- Data residency for MKS, Databases, Object Storage, Network, Secrets and Registry and Instances: the sources show EU regions for the primary data, and no source states where backups, metadata and logs live.
- Technical access protection for MKS, Databases, Network and Instances: no source states encryption at rest or who holds the keys.
- Technical access protection for Secrets and Registry: S16 shows BYOK and an HSM option for the KMS, and S17 states nothing on encryption of the registry.
- Legal access protection for all six services: no contract with a duty to notify or to resist was found, and the OVHcloud page on personal data protection returned HTTP 403.
- Interoperability and portability for Network: S15 names the OpenStack Octavia API for the load balancer, and S14 names no open standard for the vRack.
- Interoperability and portability for Instances: S18 names the OVHcloud API, Terraform and an SDK, and it does not name the OpenStack API.
- Open source for Object Storage: S13 names no upstream software.
- Open source for Network: S15 names the OpenStack Octavia API for the load balancer, and S14 names no software for the vRack.
- Open source for Instances: S18 does not name OpenStack or KVM.
- Software transparency for MKS and Databases: Kubernetes and PostgreSQL are public, and no source shows the code of the OVHcloud builds and integrations.
- Software transparency for Object Storage, Network and Instances: the pages name no upstream software, so no source code is known.
- Operational reversibility for MKS and Databases: S11 shows a CNCF-certified cluster with Terraform support and S12 shows the official PostgreSQL engine, and neither page states export terms or documentation for a transfer to a third party.
- Operational reversibility for Network: S14 shows no third-party equivalent of the vRack.
- Operational reversibility for Instances: S18 promises data migration and names no export format for images.
- EU infrastructure and control plane for all six services: S9 and S10 show EU datacentres operated by OVHcloud, and no source states where the control plane runs.
- European personnel with privileged access for all six services: S9 says that partners intervene only from EU countries under its terms, and no source covers the nationality or residence of OVHcloud staff.
- Supply chain resilience for all six services: S9 shows own datacentres and own server design, and no complete documented strategy was found.
- Screening for all six services: no source covers screening, and the ISO 27001 certificates of Databases, the KMS and the registry were not checked for a screening control.
- EU capacity for all six services: S9 shows that OVHcloud builds and operates its platform itself, and no source covers its development teams or capacity in the Netherlands.
- Every Network cell rests on the vRack and Load Balancer pages, because no page for the Gateway was read.
- The facts from S9 and S10 come from a model summary of long pages, and their exact wording was not checked.
- The SEAL level rests on the DICTU criteria, and the security and environmental objectives of the EC framework were not assessed, and either of them could still lower the level.
