# EU Sovereignty Score (eusovereigntyscore.eu): site, method and scores for the SRDP stack

How the data was collected (20 December 2026).
The HTML pages of eusovereigntyscore.eu sit behind a Cloudflare bot challenge and return HTTP 403 to scripts.
The site publishes a machine-readable layer that robots.txt allows (`Content-Signal: ai-input=yes`).
That layer is `/llms.txt`, `/llms-full.txt` and `/api/markdown/{lang}/...`.
All scores below come directly from `/api/markdown/en/categories/{slug}` (all 114 categories, 10,350 entries) and `/api/markdown/en/vendors/{slug}` for 59 vendor pages.
Scores are copied exactly as shown.
The `/about`, `/stats` and `/changelog` pages return 404 in the markdown API, so the methodology comes from llms.txt, which the site calls its full methodology summary.
Inline sources use parentheses because the repository hook blocks the em dash.

## Who operates the site, since when, and why?

### Takeaway
EU Sovereignty Score is a free, commercial-independent catalogue and self-assessment tool of Accans B.V. in Breda (NL), made by Ric van Westhreenen.
It started early 2026 as the "Digitale Soevereiniteit Heatmap" and has run under its current name and domain since October 2026.
It has no tie with the EU and says it is no compliance certificate.

### Cited Findings
- The site describes itself as a "free tool that assesses the digital sovereignty of an organisation's software stack against EU criteria", covering GDPR, data residency, US CLOUD Act exposure, open-source availability and vendor lock-in. It is maintained by Accans (https://accans.com). ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- The citation line the site asks for is "EU Sovereignty Score, operated by Accans B.V.". The named editor is Ric van Westhreenen. A Wikidata item exists (Q141758866). ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- Accans is based in Breda. Ric van Westhreenen is named as maker of the tool, programme manager in IAM and cybersecurity, and supervisory board member at TYPO3 GmbH. ([Emerce, submitted press release, 13 Oct 2026](https://www.emerce.nl/?p=7130889))
- The tool started in early 2026 as "Digitale Soevereiniteit Heatmap" and has carried the name EU Sovereignty Score on its own domain since October 2026. ([Emerce, 13 Oct 2026](https://www.emerce.nl/?p=7130889)); ([Dutch IT Channel, 12 Oct 2026](https://www.dutchitchannel.nl/news/762455/eu-sovereignty-score-licht-6.800-softwareleveranciers-door-op-autonomie))
- Quote from the press text: "EU Sovereignty Score heeft niets met de Europese Unie te maken en is geen compliance-attest voor NIS2, DORA of de AVG." ([Emerce](https://www.emerce.nl/?p=7130889))
- Dutch IT Channel says the tool is meant "als instrument voor risico-analyse en strategische besluitvorming binnen bestuurskamers". ([Dutch IT Channel](https://www.dutchitchannel.nl/news/762455/eu-sovereignty-score-licht-6.800-softwareleveranciers-door-op-autonomie))
- Funding, as stated on the Dutch home page: "Gefinancierd door donaties, rapportverkoop, gemarkeerde gesponsorde plekken en een klein aantal zelf verkochte sponsorbanners zonder tracking. Sponsoring beïnvloedt nooit een score of een positie in een lijst." The page also says that a score, list order or listing cannot be bought, and that there are no paid quality badges and no affiliate links. ([home page NL, markdown](https://eusovereigntyscore.eu/api/markdown/nl))
- The assessment is free. A report costs €39. The calculation runs in the browser and needs no account. ([Emerce](https://www.emerce.nl/?p=7130889))
- The report gives one score from 0 to 100 for the whole stack, a heatmap per category, and risks plus a three-phase migration path with European alternatives per vendor. ([home page EN, markdown](https://eusovereigntyscore.eu/api/markdown/en))
- The home page frames the regulatory motive with NIS2, DORA, CLOUD Act and FISA 702, GDPR and the Data Act, the Cyber Resilience Act and the AI Act. ([home page NL](https://eusovereigntyscore.eu/api/markdown/nl))
- The site is available in Dutch, English, German and French. Other features are an EU-alternatives map, an alternatives dashboard, k-anonymous community trends (threshold 25) and quarterly analyses. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- The first quarterly reports appeared on 1 November 2026. The NL/BE edition says one in six Dutch and Belgian software vendors has a foreign owner. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))

### Inferences
- The operator is a small Dutch private company with a paid-report model plus sponsored placements. That differs from a public-sector or academic index, so independence rests on its own published rules and not on external governance.
- The press coverage found is a submitted press release (Emerce) and a short editorial item that repeats it (Dutch IT Channel). No independent journalistic evaluation was found.

### Gaps
- No exact launch date of the early-2026 "Heatmap" version was found.
- No revenue, team size or funding amounts were found. The Wikidata item and the KvK registration were not checked.

## What is the scoring method exactly?

### Takeaway
Each catalogue record gets five sub-scores (0 to 100) that are averaged with equal weight.
Jurisdiction depends only on the headquarters and controlling owners, so open-source software stewarded by a US foundation (Apache, CNCF, Linux Foundation) gets 10 on jurisdiction even when you self-host it.
The scoring uses public sources with evidence labels and dated checks, with monthly human review of ownership changes.
There is no external peer review.

### Cited Findings
- The five dimensions use a 0 to 100 scale, where 0 is high exposure and 100 is sovereign. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
  - **JES (Jurisdiction).** The strictest of the headquarters and its controlling owners decides. EU scores 100, other non-EU 50, US 10. An EU subsidiary of a US group scores 10. A European vendor listed on a US exchange scores 85. A service delivered by a US group company with data access scores 70. A non-EU, non-US vendor with such a US nexus scores 40 (ADR-009).
  - **DRS (Data residency).** EU/EEA-only hosting scores 100, EU plus Switzerland 90, Switzerland only 80, partly outside Europe 50 and nothing in Europe 0. A region fixed at sign-up with isolated regions is scored on the European regions only, minus 25 when auxiliary services such as push or CDN run outside Europe.
  - **CKS (Cryptographic key sovereignty).** Open-source and self-hosted deployments score highest. Self-hosted software that runs on only one non-European cloud scores 50 (ADR-007).
  - **PLS (Freedom from lock-in).** Open source starts at 80 and closed source at 40. Open standards such as OIDC or SCIM add 10, a documented public API adds 5, full open-format export adds 10 (partial 5) and vendor-maintained IaC adds 5. Closed source is capped at 70 and open source at 100. Open core starts at 70 (cap 95), or 60 (cap 90) when roles, SSO or audit logs are paid (ADR-008).
  - **SRS (Source and runtime sovereignty).** This covers auditable or forkable source and EU runtime. A European vendor-hosted service gains 10 with a documented European hosting chain (hosting, CDN, backup). Single-non-EU-cloud self-hosted software is capped at 65 (closed 45). Open core with paid organisational features loses 10.
- The total is an equally weighted average of the five dimensions. The maturity bands are 75 to 100 "Sovereign", 50 to 74 "Mostly aligned", 25 to 49 "In transition" and below 25 "High exposure". ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- Press texts state the five dimensions weigh 20% each and "sluiten aan op een deel van het Cloud Sovereignty Framework van de Europese Commissie". ([Emerce](https://www.emerce.nl/?p=7130889)); ([Dutch IT Channel](https://www.dutchitchannel.nl/news/762455/eu-sovereignty-score-licht-6.800-softwareleveranciers-door-op-autonomie))
- Since ADR-016 three facts are shown but not scored. They come from the ZO!-model 1.0 by Claudia van Kruistum (6 Dec 2026, CC BY 4.0). The first is open-source governance (foundation, vendor, community or public body). The second is "self-hostable". The third is Open Cloud Mesh support. Modularity and the organisational layer of the ZO!-model are not taken over. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- Every fact carries one of four evidence labels. These are "Vendor-stated", "Confirmed in registry" (for example CSA STAR), "Technically measured" (DNS/ASN/geoIP) and "Not yet checked". Multi-hop ownership chains are shown with a label per hop. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- The home page says every record carries a review date and a human reviews ownership changes monthly. 10,118 of 10,350 records link to public sources. Each vendor page has a correction link, and changes go to a public changelog. ([home page EN](https://eusovereigntyscore.eu/api/markdown/en))
- Assessment scores are computed on demand from user input and individual results are not stored. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- Records are classified as `product` or `service` (consultancy, MSSP, training). Recommendations never replace a product with a service. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- Vendor pages show "Last checked" dates. In the sample these range from 2 July 2026 (PostgreSQL, MinIO, OVHcloud, Scaleway, K3s, Kestra) to 23 October 2026 (Microsoft Entra). Category pages show checks up to 19 December 2026. ([PostgreSQL page](https://eusovereigntyscore.eu/api/markdown/en/vendors/postgresql-selfhost)); ([Microsoft Entra page](https://eusovereigntyscore.eu/api/markdown/en/vendors/microsoft-entra)); ([Cloud PaaS category](https://eusovereigntyscore.eu/api/markdown/en/categories/cloud-paas))

### Inferences
- The method covers jurisdiction and ownership, the CLOUD Act via the US jurisdiction score, hosting location, open source and licence (PLS and SRS), and lock-in. Supply chain is covered only partly, through the ownership chain and the hosting chain bonus (CDN, backup). It does not cover software supply-chain security such as SBOMs, signed images or dependency provenance.
- Because JES is binary per steward country, a US-foundation project such as Kubernetes, Airflow, Superset or OpenLineage has a practical ceiling of about 73 (10/100/100/80/75), even fully self-hosted in the EU. A comparable project with an EU steward scores 96 to 100. The score therefore measures who controls the project more than the deployment risk of a self-hosted install.
- The ADRs (007, 008, 009, 016) suggest an internal decision log. No public ADR repository was found in the markdown layer.

### Gaps
- The full `/about#methodology` and `/listing-criteria` pages could not be read directly (Cloudflare 403, and 404 in the markdown API). Details beyond llms.txt, such as the controlled list of open standards, are not verified.
- No external peer review, academic validation or advisory board was found.
- The evidence labels per fact are not included in the markdown vendor pages, so the share of "vendor-stated" against "measured" facts per record is unknown.

## Which categories exist, and which products score what?

### Takeaway
The catalogue holds 10,350 products in 114 categories, of which 6,382 are European and 1,796 open source.
All categories relevant to a data platform exist, and in each one self-hostable EU open source dominates the 95 to 100 range.
The French and German clouds (OVHcloud, Scaleway, Hetzner) score 75, the US hyperscaler services about 27 to 32, and Docker Hub 17.

### Cited Findings
- Totals are 10,350 products, 6,382 European, 1,796 open source and 114 categories. ([home page EN](https://eusovereigntyscore.eu/api/markdown/en))
- In October 2026 the database held 6,877 vendors from 74 countries. The median US service scored 27 and the best European alternative 94. For 84% of US services (2,138 of 2,537) a European alternative scored above 80. ([Dutch IT Channel](https://www.dutchitchannel.nl/news/762455/eu-sovereignty-score-licht-6.800-softwareleveranciers-door-op-autonomie)); ([llms.txt, analysis listing](https://eusovereigntyscore.eu/llms.txt))
- The Q3 2026 report counts 10,034 vendors. For 97% of US services a European alternative above 80 exists in the same category. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))

Relevant categories, with counts and the "last checked" date of each category page (from the [llms.txt](https://eusovereigntyscore.eu/llms.txt) counts and each category page):

| Category (slug) | Total | European | Open source | Checked |
|:---|---:|---:|---:|:---|
| Cloud IaaS (`cloud-iaas`) | 177 | 135 | 2 | 15 Dec 2026 |
| Cloud PaaS (`cloud-paas`) | 86 | 47 | 17 | 19 Dec 2026 |
| Storage & Backup (`storage-backup`) | 101 | 51 | 21 | 7 Dec 2026 |
| Identity (`identity`) | 177 | 124 | 39 | 18 Dec 2026 |
| Database & Data Management (`database`) | 99 | 36 | 55 | 14 Dec 2026 |
| Data Platform & Warehouse (`data-platform`) | 93 | 32 | 50 | 14 Dec 2026 |
| Data Integration & ETL (`data-integration`) | 90 | 43 | 17 | 18 Dec 2026 |
| Data Governance & MDM (`data-governance`) | 105 | 43 | 32 | 7 Dec 2026 |
| BPM & Workflow (`bpm-workflow`) | 93 | 49 | 39 | 29 Oct 2026 |
| Business Intelligence (`business-intelligence`) | 82 | 38 | 20 | 30 Nov 2026 |
| Low-code / No-code (`low-code`) | 108 | 57 | 26 | 14 Dec 2026 |
| DevOps (`devops`) | 104 | 44 | 42 | 18 Dec 2026 |
| Virtualisation & Containers (`virtualization`) | 100 | 37 | 59 | 14 Dec 2026 |
| CDN, DNS & Domains (`cdn-dns`) | 51 | 23 | 19 | 30 Nov 2026 |
| API Management (`api-management`) | 78 | 29 | 31 | 14 Dec 2026 |
| Observability (`observability`) | 105 | 43 | 30 | 7 Dec 2026 |
| Collaboration (`collaboration`) | 108 | 72 | 42 | n/a |

Top European entries per relevant category, as listed on each category page with total score and HQ country:

| Category | Top European entries (score) |
|:---|:---|
| [Identity](https://eusovereigntyscore.eu/api/markdown/en/categories/identity) | Evolveum midPoint SK (100), LemonLDAP::NG FR (99), NethServer IT (99), Nubus DE (99), privacyIDEA DE (99), Univention DE (99), Canaille FR (98), SimpleSAMLphp NO (98), FusionDirectory BE (96), Zitadel CH (86) |
| [Storage & Backup](https://eusovereigntyscore.eu/api/markdown/en/categories/storage-backup) | Nextcloud DE (100), Bareos DE (96), BorgBackup DE (96), LINBIT AT (96), Proxmox AT (96), Restic DE (96), Leil EE (94), Bacula Systems CH (93), OVHcloud storage FR (75), Scaleway storage FR (75), Hetzner storage DE (74) |
| [Data Platform & Warehouse](https://eusovereigntyscore.eu/api/markdown/en/categories/data-platform) | DuckDB NL (100), MonetDB NL (100), Garage FR (99), Stackable Data Platform DE (98), CrateDB LI (96), Onyxia FR (96), Polars NL (94) |
| [Database](https://eusovereigntyscore.eu/api/markdown/en/categories/database) | DuckDB NL (100), MariaDB self-host (100), OrientDB DE (100), PostgreSQL self-host (100), Warp 10 FR (98), CYBERTEC PGEE AT (80), STACKIT DBs DE (71), Clever Cloud DBaaS FR (69), UpCloud FI (63), Aiven FI (60) |
| [Data Integration & ETL](https://eusovereigntyscore.eu/api/markdown/en/categories/data-integration) | Frank!Framework NL (99), MentDB FR (96), Waarp FR (96), dlt (dltHub) DE (92), Logstash NL (89), CloverDX CZ (83), TimeXtender DK (81) |
| [BPM & Workflow](https://eusovereigntyscore.eu/api/markdown/en/categories/bpm-workflow) | Flowable CH (97), Imixs-Workflow DE (96), Luigi SE (96), Shuffle NO (96), Kestra FR (94) |
| [Data Governance & MDM](https://eusovereigntyscore.eu/api/markdown/en/categories/data-governance) | datannur CH (98), Amnesia GR (97), ARX DE (97), Data Contract CLI DE (96), udata FR (96), EntryScape SE (94), metaphactory DE (83) |
| [Business Intelligence](https://eusovereigntyscore.eu/api/markdown/en/categories/business-intelligence) | LabPlot DE (96), Orange Data Mining SI (96), PxWeb SE (96), ReportServer DE (93), Knowage IT (92), Livebook PL (90) |
| [DevOps](https://eusovereigntyscore.eu/api/markdown/en/categories/devops) | Forgejo DE (99), Eclipse Che BE (98), Woodpecker CI DE (97), Werf DE (96), SourceHut NL (95), Codeberg DE (90), OVHcloud Managed Private Registry FR (74), Scaleway Container Registry FR (73) |
| [Virtualisation & Containers](https://eusovereigntyscore.eu/api/markdown/en/categories/virtualization) | Gardener DE (99), Proxmox VE AT (99), OpenNebula ES (98), Yaook DE (98), metal-stack DE (97), Capsule IT (96), Harvester LU (96), K3s LU (96) |
| [Cloud IaaS](https://eusovereigntyscore.eu/api/markdown/en/categories/cloud-iaas) | Sovereign Cloud Stack DE (96), OSISM DE (80), Aruba Cloud IT (75), Hetzner DE (75), OVHcloud FR (75), Scaleway FR (75), STACKIT DE (71) |
| [Cloud PaaS](https://eusovereigntyscore.eu/api/markdown/en/categories/cloud-paas) | QuickStack CH (100), Coolify HU (97), Kyma DE (96), YunoHost EU (96), Nhost SE (92), Cloudron DE (83) |
| [CDN, DNS & Domains](https://eusovereigntyscore.eu/api/markdown/en/categories/cdn-dns) | Caddy AT (96), PowerDNS NL (96), Knot DNS CZ (96), deSEC DE (94), Traefik Proxy FR (88) |
| [Observability](https://eusovereigntyscore.eu/api/markdown/en/categories/observability) | Prometheus EU-distributed (99), rsyslog DE (98), Uptime Kuma self-host EU (96), Uptrace DE (90) |
| [API Management](https://eusovereigntyscore.eu/api/markdown/en/categories/api-management) | Otoroshi FR (100), GovWay IT (99), Skipper DE (98), X-Road EE (96), KrakenD ES (92), Curity SE (83), Traefik Hub FR (82) |

Notable non-European reference entries, from the category pages and vendor pages with total scores:
- Amazon RDS, Aurora and DynamoDB score 32. Azure SQL and Cosmos DB score 32. Google Cloud SQL scores 30. MongoDB scores 27. EDB Postgres scores 17. ([Database category](https://eusovereigntyscore.eu/api/markdown/en/categories/database))
- MotherDuck scores 32 (10/75/20/40/15). ([vendor page](https://eusovereigntyscore.eu/api/markdown/en/vendors/motherduck))
- CloudNativePG scores 71, Apache Kafka 73, RabbitMQ 73, Trino 73, Apache Iceberg 71 and dbt Core 73, while dbt platform scores 27. Airbyte scores 27, Prefect 71 and Mage AI 69. ([vendor pages and catalogue extract](https://eusovereigntyscore.eu/api/markdown/en/categories/data-integration))
- Metabase scores 55, Redash 73, Lightdash (UK) 73, Evidence (Canada) 79, Plotly Dash (Canada) 73, JupyterLab 71 and Jupyter Notebook 71. ([Business Intelligence category](https://eusovereigntyscore.eu/api/markdown/en/categories/business-intelligence))
- GitLab scores 55, Gitea (DE) 86, Harbor 71, JFrog Artifactory 67, Sonatype Nexus 55, HCP Terraform 32 and Argo CD 71. Flux CD (UK) scores 81. ([DevOps category](https://eusovereigntyscore.eu/api/markdown/en/categories/devops))
- Authentik scores 63, Authelia (AU) 79, Kanidm (AU) 81, Ory 65 and Clever Cloud Keycloak (FR) 67. ([Identity category](https://eusovereigntyscore.eu/api/markdown/en/categories/identity))
- Ceph scores 73 and Cloudflare R2 32. Hetzner IaaS scores 75 and STACKIT 71. ([Storage & Backup category](https://eusovereigntyscore.eu/api/markdown/en/categories/storage-backup))
- Red Hat OpenShift scores 57, Azure Kubernetes Service 32, Google Kubernetes Engine 27, Podman 71, SUSE Rancher (LU) 96 and Rancher Desktop (LU) 96. ([Virtualisation category](https://eusovereigntyscore.eu/api/markdown/en/categories/virtualization))
- Nginx scores 67, HAProxy 67, Let's Encrypt 49 and Cloudflare 27. ([CDN, DNS & Domains category](https://eusovereigntyscore.eu/api/markdown/en/categories/cdn-dns))
- HashiCorp Vault scores 55 and OpenBao 71. ([catalogue extract, category pages](https://eusovereigntyscore.eu/llms.txt))

### Inferences
- In almost every infra and data category the 95 to 100 band is filled by self-hosted open source with an EU steward. Managed EU clouds cluster at 71 to 75 because they are closed source (CKS 60, PLS 55 to 60, SRS 55). A self-hosted open-source stack on an EU cloud is therefore exactly the profile the model rewards.
- The "European alternative" lists are category-based and score-sorted. They do not check functional equivalence, which the press text also concedes.

### Gaps
- Collaboration was downloaded but not analysed in detail because no SRDP component sits there.
- Sub-scores were collected only for the 59 vendor pages fetched. Category pages show the total only.

## Which SRDP components appear, and with which score?

### Takeaway
Of the 28 components asked about, 22 appear as a catalogue record.
Six have no record at all: oauth2-proxy, Marimo, FastAPI, Quarto, Helm and NATS.
DuckLake, GitHub Container Registry and Docker Hardened Images also have no record of their own.
The EU-stewarded parts score high: PostgreSQL 100, DuckDB 100, Garage 99, dlt 92, Traefik 88 and Zitadel 86.
The US-foundation open-source parts sit at 71 to 73: Dagster, Streamlit, Kubernetes, Marquez, OpenLineage, OpenMetadata, OpenTofu, Keycloak, Airflow and Superset.
The US platforms score lowest: GitHub 27, Microsoft Entra 27, MinIO 27, and Docker Hub and Docker Desktop at 17.

### Cited Findings
Sub-scores are in the order JES / DRS / CKS / PLS / SRS, copied from each vendor page `/api/markdown/en/vendors/{slug}`.

| SRDP component | Record (slug) | Category | HQ (per site) | Total | JES/DRS/CKS/PLS/SRS | Open source (per site) | Hosting (per site) | Last checked |
|:---|:---|:---|:---|---:|:---|:---|:---|:---|
| PostgreSQL | [PostgreSQL (self-host)](https://eusovereigntyscore.eu/api/markdown/en/vendors/postgresql-selfhost) | Database | EU (distributed) | 100 | 100/100/100/100/100 | Yes | EU | 2 Jul 2026 |
| Traefik | [Traefik Proxy](https://eusovereigntyscore.eu/api/markdown/en/vendors/traefik) | CDN, DNS & Domains | France | 88 | 100/100/90/60/90 | Yes (MIT) | EU | 4 Oct 2026 |
| Traefik (commercial) | [Traefik Hub](https://eusovereigntyscore.eu/api/markdown/en/vendors/traefik-hub) | API Management | France | 82 | 100/100/80/50/80 | No | EU | 10 Oct 2026 |
| Zitadel | [Zitadel](https://eusovereigntyscore.eu/api/markdown/en/vendors/zitadel) | Identity | Switzerland | 86 | 100/50/90/100/90 | Yes | CH, EU, US, OTHER | 9 Oct 2026 |
| oauth2-proxy | no record | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| Dagster | [Dagster](https://eusovereigntyscore.eu/api/markdown/en/vendors/dagster) | Data Integration & ETL | United States | 73 | 10/100/100/80/75 | Yes | US, EU | 9 Oct 2026 |
| Marimo | no record | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| Streamlit | [Streamlit](https://eusovereigntyscore.eu/api/markdown/en/vendors/streamlit) | Low-code / No-code | United States | 71 | 10/100/100/80/65 | Yes | US | 11 Oct 2026 |
| FastAPI | no record | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| DuckDB | [DuckDB](https://eusovereigntyscore.eu/api/markdown/en/vendors/duckdb) and [DuckDB (data platform)](https://eusovereigntyscore.eu/api/markdown/en/vendors/duckdb-data-platform) | Database, and Data Platform | Netherlands | 100 (both) | 100/100/100/100/100 | Yes | EU | 2 Oct 2026 and 20 Sep 2026 |
| DuckLake | no own record; named in the DuckDB text | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| Garage (Deuxfleurs) | [Garage](https://eusovereigntyscore.eu/api/markdown/en/vendors/garage) | Data Platform & Warehouse | France | 99 | 100/100/100/95/100 | Yes (AGPLv3) | EU | 10 Oct 2026 |
| MinIO | [MinIO](https://eusovereigntyscore.eu/api/markdown/en/vendors/minio) | Storage & Backup | United States | 27 | 10/50/20/40/15 | No | EU, US | 2 Jul 2026 |
| Marquez | [Marquez](https://eusovereigntyscore.eu/api/markdown/en/vendors/marquez) | Data Governance & MDM | United States | 73 | 10/100/100/80/75 | Yes | EU | 4 Oct 2026 |
| OpenLineage | [OpenLineage](https://eusovereigntyscore.eu/api/markdown/en/vendors/openlineage) | Data Governance & MDM | United States | 71 | 10/100/100/80/65 | Yes | US | 11 Oct 2026 |
| Quarto | no record | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| Kubernetes | [Kubernetes](https://eusovereigntyscore.eu/api/markdown/en/vendors/kubernetes) | Virtualisation & Containers | United States | 73 | 10/100/100/80/75 | Yes | EU | 21 Sep 2026 |
| Helm | no record | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| Docker (Hub) | [Docker Hub](https://eusovereigntyscore.eu/api/markdown/en/vendors/docker-hub) | DevOps | United States | 17 | 10/0/20/40/15 | No | US | 10 Oct 2026 |
| Docker (Desktop) | [Docker Desktop](https://eusovereigntyscore.eu/api/markdown/en/vendors/docker-desktop) | Virtualisation & Containers | United States | 17 | 10/0/20/40/15 | No | US | 2 Oct 2026 |
| Docker Hardened Images | no record | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| GitHub | [GitHub](https://eusovereigntyscore.eu/api/markdown/en/vendors/github) | DevOps | United States | 27 | 10/50/20/40/15 | No | US, EU, OTHER | 8 Oct 2026 |
| GitHub Container Registry | no own record (GitHub Copilot 27 and GitHub Projects 27 exist) | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| dlt (dltHub) | [dlt (dltHub)](https://eusovereigntyscore.eu/api/markdown/en/vendors/dlthub) | Data Integration & ETL | Germany | 92 | 100/100/100/70/90 | Yes | EU, US | 9 Oct 2026 |
| Microsoft Entra ID | [Microsoft Entra](https://eusovereigntyscore.eu/api/markdown/en/vendors/microsoft-entra) | Identity | United States | 27 | 10/50/20/40/15 | No | US, EU, OTHER | 23 Oct 2026 |
| NATS | no record | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| OpenMetadata | [OpenMetadata](https://eusovereigntyscore.eu/api/markdown/en/vendors/openmetadata) | Data Governance & MDM | United States | 71 | 10/100/90/80/75 | Yes | EU | 4 Oct 2026 |
| OVHcloud | [OVHcloud](https://eusovereigntyscore.eu/api/markdown/en/vendors/ovhcloud) (IaaS); [storage](https://eusovereigntyscore.eu/api/markdown/en/vendors/ovhcloud-storage); [Managed Private Registry](https://eusovereigntyscore.eu/api/markdown/en/vendors/ovhcloud-managed-private-registry) | Cloud IaaS, Storage, DevOps | France | 75, 75, 74 | 100/100/60/60/55; 100/100/60/60/55; 100/100/60/55/55 | No | EU | 2 Jul, 2 Jul, 10 Oct 2026 |
| Scaleway | [Scaleway](https://eusovereigntyscore.eu/api/markdown/en/vendors/scaleway) (IaaS); [storage](https://eusovereigntyscore.eu/api/markdown/en/vendors/scaleway-storage); [Container Registry](https://eusovereigntyscore.eu/api/markdown/en/vendors/scaleway-container-registry) | Cloud IaaS, Storage, DevOps | France | 75, 75, 73 | 100/100/60/60/55; 100/100/60/60/55; 100/100/60/50/55 | No | EU | 2 Jul, 2 Jul, 10 Oct 2026 |
| OpenTofu | [OpenTofu](https://eusovereigntyscore.eu/api/markdown/en/vendors/opentofu) | DevOps | United States | 71 | 10/100/100/80/65 | Yes | US | 10 Oct 2026 |
| Keycloak | [Keycloak](https://eusovereigntyscore.eu/api/markdown/en/vendors/keycloak) | Identity | United States | 73 | 10/100/100/80/75 | Yes | EU, US | 9 Oct 2026 |
| Apache Airflow | [Apache Airflow](https://eusovereigntyscore.eu/api/markdown/en/vendors/apache-airflow) | BPM & Workflow | United States | 71 | 10/100/100/80/65 | Yes | self-host, multi-cloud | 4 Oct 2026 |
| Superset | [Apache Superset](https://eusovereigntyscore.eu/api/markdown/en/vendors/apache-superset) | Business Intelligence | United States | 73 | 10/100/100/80/75 | Yes | EU | 4 Oct 2026 |
| Grafana | [Grafana Labs](https://eusovereigntyscore.eu/api/markdown/en/vendors/grafana) | Observability | United States | 55 | 10/50/90/60/65 | Yes | EU, US | 2 Oct 2026 |

Facts from the vendor-page texts that matter for SRDP:
- **DuckDB.** The page says DuckDB, DuckLake and Quack are MIT-licensed and that the IP and trademarks sit with the DuckDB Foundation (Amsterdam, Dutch law). The development team DuckLabs "joined Amazon Web Services at the end of August 2026", and the projects stay open source under the Foundation. ([DuckDB page](https://eusovereigntyscore.eu/api/markdown/en/vendors/duckdb)) This is confirmed by the project itself. ([duckdb.org, 26 Aug 2026](https://duckdb.org/2026/08/26/ducklabs-to-join-aws)); ([The Register](https://www.theregister.com/databases/2026-08-26/aws-buys-ducklabs-the-people-behind-the-popular-in-process-olap-database/5292590))
- **Dagster.** The page says that "In July 2026 Prefect announced it would acquire Dagster Labs" and that the open-source project and Dagster+ continue. Dagster+ EU hosts control plane and metadata in eu-north-1, but "the provider remains a US company". ([Dagster page](https://eusovereigntyscore.eu/api/markdown/en/vendors/dagster)) The acquisition was announced 13 July 2026. One November 2026 source found no closing announcement. ([Dagster blog](https://dagster.io/blog/prefect-is-acquiring-dagster)); ([Business Wire](https://www.businesswire.com/news/home/20260713065285/en/)); ([Orchestra guide](https://www.getorchestra.io/guides/dagster-acquisition))
- **MinIO.** The page says the community-edition repository is archived and read-only and "no longer maintained". MinIO Inc. points users to its commercial AIStor product. The site advises organisations that still run it to restrict network access and plan a migration. ([MinIO page](https://eusovereigntyscore.eu/api/markdown/en/vendors/minio))
- **Garage.** It is built by Deuxfleurs, a French association, under AGPLv3, and is described as relevant for object storage "without a US cloud provider in the chain". ([Garage page](https://eusovereigntyscore.eu/api/markdown/en/vendors/garage))
- **Zitadel.** It is developed by CAOS Ltd., St. Gallen (CH), under Swiss law, and the website also lists a San Francisco address. It is AGPL-3.0 licensed. ZITADEL Cloud runs on Google Cloud Platform with a customer-chosen region (US, EU, CH or AU). ([Zitadel page](https://eusovereigntyscore.eu/api/markdown/en/vendors/zitadel))
- **Traefik Proxy.** It is MIT-licensed, comes from Traefik Labs (formerly Containous, France), and names Balderton, Elaia and 360 Capital as investors. ([Traefik page](https://eusovereigntyscore.eu/api/markdown/en/vendors/traefik))
- **Streamlit.** It is owned by Snowflake Inc. (US). Self-hosting keeps control, and Community Cloud or Snowflake "brings US jurisdiction and the CLOUD Act into play". ([Streamlit page](https://eusovereigntyscore.eu/api/markdown/en/vendors/streamlit))
- **dlt.** dltHub is based in Berlin. On the paid dltHub platform the control plane is in the US and logs pass through the US even for EU workspaces. The library itself keeps data in your own infrastructure. ([dlt page](https://eusovereigntyscore.eu/api/markdown/en/vendors/dlthub))
- **GitHub.** The page calls it a Microsoft subsidiary, a "CLOUD Act signal", with data stored in the US by default. ([GitHub page](https://eusovereigntyscore.eu/api/markdown/en/vendors/github))
- **Kubernetes.** It is hosted by the CNCF (Linux Foundation), which holds the trademark, and the page says it can run on any infrastructure in the EU. ([Kubernetes page](https://eusovereigntyscore.eu/api/markdown/en/vendors/kubernetes))
- **Scaleway.** It is a subsidiary of the iliad Group (Paris) with regions in Paris, Amsterdam, Warsaw and Milan, and its services are proprietary. ([Scaleway page](https://eusovereigntyscore.eu/api/markdown/en/vendors/scaleway))
- **OVHcloud.** It is listed on Euronext Paris with the founding family as majority shareholder, and holds SecNumCloud for parts of its offer. ([OVHcloud page](https://eusovereigntyscore.eu/api/markdown/en/vendors/ovhcloud))

Scores for direct European alternatives to the SRDP components, from the vendor pages:

| SRDP component | EU alternative on the site | Total | JES/DRS/CKS/PLS/SRS |
|:---|:---|---:|:---|
| Dagster or Airflow | [Kestra](https://eusovereigntyscore.eu/api/markdown/en/vendors/kestra) (FR) | 94 | 100/100/100/80/90 |
| Kubernetes | [K3s](https://eusovereigntyscore.eu/api/markdown/en/vendors/k3s) (SUSE, LU) | 96 | 100/100/100/80/100 |
| GitHub | [Forgejo](https://eusovereigntyscore.eu/api/markdown/en/vendors/forgejo) (DE) | 99 | 100/100/100/95/100 |
| GitHub | [Codeberg](https://eusovereigntyscore.eu/api/markdown/en/vendors/codeberg) (DE) | 90 | 85/90/90/95/90 |
| Traefik | [Caddy](https://eusovereigntyscore.eu/api/markdown/en/vendors/caddy) (AT) | 96 | 100/100/100/80/100 |
| Grafana (observability) | [Prometheus](https://eusovereigntyscore.eu/api/markdown/en/vendors/prometheus) (EU distributed) | 99 | 100/100/100/95/100 |
| Polars (SRDP data code) | [Polars](https://eusovereigntyscore.eu/api/markdown/en/vendors/polars) (NL) | 94 | 100/100/100/70/100 |

### Inferences
- Swiss Zitadel gets JES 100, although the methodology text says "other non-EU 50". The site's definition of European includes EU/EEA plus Switzerland ([llms.txt](https://eusovereigntyscore.eu/llms.txt)), so Switzerland is apparently treated as EU for jurisdiction. Zitadel's DRS of 50 reflects ZITADEL Cloud (GCP, non-EU regions). A self-hosted Zitadel as in SRDP would not have that exposure, but the site has no separate self-host record.
- DuckDB keeps JES 100 after the AWS takeover of DuckLabs because the scored steward is the Dutch DuckDB Foundation. Under the site's own rule that "an EU subsidiary of a US group scores 10", a record for DuckLabs as a company would score lower. This is a judgement call the site makes explicitly in its text.
- The treatment of foundation-stewarded projects is inconsistent. Prometheus (CNCF) and PostgreSQL are recorded as "European Union (distributed)" with JES 100. Kubernetes (also CNCF), OpenLineage, Marquez (LF AI & Data) and the Apache projects are recorded as "United States" with JES 10. That gap alone explains 18 points of total score (90 JES points / 5).
- MinIO is marked "Open-source: No" although its code is AGPLv3. The site appears to treat an archived, unmaintained community edition as no viable open-source option. SRDP choosing Garage over MinIO matches the site's verdict (99 against 27).
- The absent components (oauth2-proxy, Marimo, FastAPI, Quarto, Helm, NATS, DuckLake, GHCR, Docker Hardened Images) are mostly developer libraries and tools without a vendor relationship. The catalogue seems built around products a buyer procures, so libraries fall outside it. Under the published rules, a self-hosted US-foundation or US-company open-source library would land near 71 to 73, and an EU-stewarded one near 94 to 100. These are projections and not site data.
- The SRDP stack spread is about 100 for storage and database, about 86 to 99 for edge, identity and object storage, about 71 to 73 for orchestration, apps, Kubernetes and lineage, and 17 to 27 for GitHub, Docker Hub and Entra. The last group is the dev and identity supply chain, not the runtime.

### Gaps
- A slug search for oauth2-proxy, marimo, fastapi, quarto, helm, nats, synadia, ducklake, ghcr, github-container-registry, docker-hardened-images and seaweedfs returned 404. A name search across all 10,350 entries found no matches for these. An alias record under an unexpected name cannot be fully excluded.
- Grafana appears only as "Grafana Labs" (55), which mixes the OSS and Cloud offers. There is no separate self-hosted Grafana OSS record.
- Docker Hardened Images (dhi.io) is not in the catalogue. Its jurisdiction would be Docker Inc. (US), but no score exists.

## Known limitations, criticism and disclaimers

### Takeaway
The site itself says it is no compliance certificate and that a European alternative in the same category is not always a functional replacement.
No independent criticism of eusovereigntyscore.eu was found.
The main limits visible from the data are the binary steward-country rule, the scoring of vendor-hosted records against self-hosted use, gaps for libraries, and reliance on vendor-stated facts.

### Cited Findings
- The site says it has no relation to the EU and is no compliance attestation for NIS2, DORA or GDPR. ([Emerce](https://www.emerce.nl/?p=7130889))
- The researchers note that "niet elke Europese leverancier in een categorie automatisch een volledige functionele vervanger is". ([Dutch IT Channel](https://www.dutchitchannel.nl/news/762455/eu-sovereignty-score-licht-6.800-softwareleveranciers-door-op-autonomie))
- The Q3 2026 report names "an evidence gap that will decide the next round of scores". ([llms.txt, analysis summary](https://eusovereigntyscore.eu/llms.txt))
- The "Vendor-stated" evidence label means the fact was "not independently cross-checked". "Not yet checked" is a separate label. ([llms.txt](https://eusovereigntyscore.eu/llms.txt))
- 232 of 10,350 records do not link to public sources. ([home page EN](https://eusovereigntyscore.eu/api/markdown/en))
- Similar names exist for unrelated projects. ECFR's "European Sovereignty Index" scores member states. "EU Score" (eu-score.tech) is a community rating of European tech launched June 2025. ([ECFR](https://ecfr.eu/special/sovereignty-index/)); ([Commanders Act on EU Score](https://www.commandersact.com/the-quantum-lounge/trends/eu-score-adtech-sovereignty/))
- A search result shows that the cloud trade body CISPE has been critical of sovereignty scores in general. The article was not read, and it is unclear whether it concerns this site. ([ITdaily](https://itdaily.com/news/cloud/cispe-critical-of-sovereignity-scores))

### Inferences
- The site serves well as a quick, cited first screening of vendor jurisdiction and lock-in for a stack. Its total scores for self-hosted open source mostly reflect the country of the steward. For a self-hosted SRDP, DRS and CKS are under our own control anyway.
- One model applies to SaaS and self-hosted software alike, and several records (Zitadel, Grafana Labs, Dagster) mix the cloud and OSS offers. The scores of those records undervalue the self-hosted use SRDP makes of them.
- The site is commercial (a €39 report and sponsored placements) and run by one small company with one named editor. Sources are linked but there is no external review. Cite it as an indication and not as an authority.

### Gaps
- No independent review, academic critique or vendor dispute of eusovereigntyscore.eu was found.
- The changelog and correction volume could not be read (Cloudflare 403), so data-quality churn cannot be judged.
- The CISPE criticism article was not read.

Working data, outside the repository: a full extract of all 10,350 catalogue entries (name, slug, score, HQ) is at `/private/tmp/claude-501/s/238272262788/scratchpad/eus/catalogue_name_slug_score_hq.txt`.
The raw category and vendor markdown files are in `/private/tmp/claude-501/s/238272262788/scratchpad/eus/all/` and `/private/tmp/claude-501/s/238272262788/scratchpad/eus/vendors/`.
