# Alternative components per role for SRDP, ranked on EU digital sovereignty

Status date of these notes is 2026-12-20.
Marker `[nv]` means the fact comes from the researcher's prior knowledge plus the named project page, and was not re-verified by a search in this session.
The report writer should treat `[nv]` items as likely correct but check them before publication.
Citations use " - " instead of a dash, because the repo hook blocks em dashes in markdown.

## Per role: what is the most sovereign option that is still realistic for a small team and compatible with the stack?

### Takeaway
For most roles SRDP already uses the most sovereign realistic option (DuckDB/DuckLake, Polars, dlt, PostgreSQL, Garage, Traefik, OpenTofu, Zensical, NATS, Marquez/OpenLineage).
The roles where a clearly more sovereign and still realistic alternative exists are orchestration (Apache Airflow for foundation governance, or Kestra for an EU vendor), code hosting and CI (Forgejo plus Forgejo Actions or Woodpecker, with Harbor as registry), base images (Debian/Alpine official or SUSE BCI instead of Docker Hardened Images), the Postgres chart (CloudNativePG instead of the Bitnami subchart) and apps (Voilà/Jupyter or Apache Superset instead of Streamlit).

### Cited Findings

#### Orchestration (current: Dagster, Dagster Labs, US, Apache 2.0, single vendor)
- Kestra is Apache 2.0, and co-founder Ludovic Dehon said Kestra 2.0 stays Apache 2.0 - [The Next Web, 2026-03-31](https://thenextweb.com/news/orchestration-platform-kestra-raises-25m)
- Kestra Technologies is a Paris-founded company (CEO Emmanuel Darras, CTO Ludovic Dehon). It raised a $25M Series A in March 2026 led by RTP Global with Alven, ISAI and Axeleo, for $36M in total funding - [tech.eu, 2026-03-31](https://tech.eu/2026/03/31/kestra-raises-25m-series-a-to-build-the-enterprise-orchestration-standard/); [The Next Web](https://thenextweb.com/news/orchestration-platform-kestra-raises-25m)
- The Series A money goes partly to go-to-market expansion in North America and Europe. Kestra reports 25x enterprise revenue growth and 2 billion workflow executions in 2025 (company-reported) - [The Next Web](https://thenextweb.com/news/orchestration-platform-kestra-raises-25m)
- Kestra is Java-based with YAML flow definitions, and runs Python as script tasks. It has no asset-centric model equivalent to Dagster software-defined assets. SRDP's Dagster assets plus the DuckLake IO manager would need a rewrite `[nv]` - [kestra.io](https://kestra.io/)
- Apache Airflow is governed by the Apache Software Foundation (vendor-neutral, Apache 2.0). Airflow 3 (released April 2025) added "assets" as a first-class concept `[nv]` - [airflow.apache.org](https://airflow.apache.org/)
- Airflow has an official OpenLineage provider `apache-airflow-providers-openlineage`, which extracts metadata and sends events through a configurable transport - [Airflow docs](https://airflow.apache.org/docs/apache-airflow-providers-openlineage/stable/guides/structure.html)
- Dagster has a community-maintained `dagster-openlineage` package and the older `openlineage-dagster` sensor package. The two have different designs - [Dagster docs](https://docs.dagster.io/integrations/libraries/openlineage); [PyPI openlineage-dagster](https://pypi.org/project/openlineage-dagster)
- No source was found on Kestra OpenLineage support (search returned nothing) - see Gaps.
- Prefect is Apache 2.0, maintained by Prefect Technologies (US). On sovereignty it is no better than Dagster `[nv]` - [prefect.io](https://www.prefect.io/)
- Helm and Compose readiness. Airflow has an official ASF Helm chart, Kestra publishes a Helm chart and Docker Compose file, Dagster has an official Helm chart (already used in SRDP's `Chart.yaml`) `[nv]` - [Airflow Helm chart](https://airflow.apache.org/docs/helm-chart/stable/index.html); [Kestra docs](https://kestra.io/docs/installation); `deploy/kubernetes/srdp-chart/Chart.yaml` line 32 (repo)

#### Query engine and table format (current: DuckDB + DuckLake, catalog in PostgreSQL)
- DuckDB is MIT-licensed and its IP sits in the DuckDB Foundation in Amsterdam, with DuckDB Labs (Amsterdam) as main developer `[nv]` - [duckdb.org/foundation](https://duckdb.org/foundation/)
- Lakekeeper is an Apache Iceberg REST catalog under Apache 2.0, maintained by Vakamo (Germany). The paid Lakekeeper+ edition is under the Vakamo Enterprise License - [GitHub lakekeeper](https://github.com/lakekeeper/lakekeeper); [docs.lakekeeper.io](https://docs.lakekeeper.io/); [Docker Hub lakekeeper-plus](https://hub.docker.com/r/vakamo/lakekeeper-plus)
- Open-source Lakekeeper includes the REST catalog, authentication, table-scoped credentials and fine-grained permissions through OpenFGA - [EDB partner page](https://www.enterprisedb.com/partners/vakamo)
- Apache Polaris graduated to an ASF Top-Level Project on 2026-02-18. Polaris 1.4.0 was released on 2026-04-23 and 1.4.1 (security) on 2026-05-01 - [Polaris blog](https://polaris.apache.org/blog/2026/02/19/apache-polaris-graduates-to-top-level-project/); [ASF board minutes](https://whimsy.apache.org/board/minutes/Polaris.html)
- Polaris originated at Snowflake (US) - [Snowflake blog](https://www.snowflake.com/en/blog/apache-polaris-top-level-project/)
- Dremio, the main sponsor of Project Nessie, carries the banner "Dremio is now part of SAP" on its site (SAP is German) - [dremio.com](https://www.dremio.com/blog/choosing-an-apache-iceberg-catalog-polaris-gravitino-unity-lakekeeper-and-more)
- Apache Gravitino (ASF) and Unity Catalog OSS (LF AI & Data, Databricks-originated) are further Iceberg-capable catalogs `[nv]` - [Dremio catalog comparison](https://www.dremio.com/blog/choosing-an-apache-iceberg-catalog-polaris-gravitino-unity-lakekeeper-and-more)

#### Ingestion (current: dlt, dltHub, Berlin, Apache 2.0)
- dlt is already EU-based and Apache 2.0 `[nv]` - [dlthub.com](https://dlthub.com/)
- Airbyte (US) puts parts of its platform under the Elastic License v2, which is not OSI open source `[nv]` - [Airbyte license docs](https://docs.airbyte.com/developer-guides/licenses/license-faq)
- Meltano/Singer taps (MIT, US maintainers) and Sling (US) are lighter alternatives with no sovereignty gain `[nv]` - [meltano.com](https://meltano.com/)

#### Dataframes and API (current: Polars; FastAPI + Pydantic)
- Polars is MIT and developed by Polars Inc., founded in Amsterdam `[nv]` - [pola.rs](https://pola.rs/)
- FastAPI and Pydantic are MIT, community projects backed by small companies (FastAPI Labs, Pydantic Services). Litestar (MIT, community, no vendor) is the main vendor-free alternative. Switching cost from FastAPI is moderate `[nv]` - [litestar.dev](https://litestar.dev/)

#### Catalog database (current: PostgreSQL via the Bitnami subchart in Kubernetes)
- SRDP's Helm chart pulls the Postgres subchart from `https://charts.bitnami.com/bitnami` and the image `bitnami/postgresql`, pinned by digest because "Bitnami publishes only latest" - repo files `deploy/kubernetes/srdp-chart/Chart.yaml` line 21 and `values.yaml` lines 62-87
- Since 2025-08-28 Broadcom limits the free Bitnami catalog to `:latest` tags of hardened images. Versioned images moved behind the paid Bitnami Secure Images subscription. Older images moved to the `bitnamilegacy` org and receive no updates - [Broadcom community blog](https://community.broadcom.com/blogs/beltran-rueda-borrego/2025/08/18/how-to-prepare-for-the-bitnami-changes-coming-soon); [Docker blog](https://www.docker.com/blog/broadcoms-new-bitnami-restrictions-migrate-easily-with-docker/); [heise](https://heise.de/-10505540)
- A May 2026 Broadcom post announces final removal of all Bitnami content on 2026-06-10. The post covers AWS channels only (AWS Marketplace, Lightsail, Amazon ECR). It does not mention Docker Hub or charts.bitnami.com - [Broadcom community blog, 2026-05-20](https://community.broadcom.com/tanzu/blogs/beltran-rueda-borrego/2026/05/20/important-update-transitioning-bitnami-offerings-o)
- CNCF states that Helm itself is unaffected by the Bitnami deprecations - [CNCF blog](https://www.cncf.io/blog/2025/09/24/cncfs-helm-project-remains-fully-open-source-and-unaffected-by-recent-vendor-deprecations/)
- CloudNativePG is an Apache 2.0 Kubernetes operator for PostgreSQL, a CNCF project originated by EDB. It uses the community `postgres` images `[nv]` - [cloudnative-pg.io](https://cloudnative-pg.io/)
- SRDP already uses `library/postgres` (Docker Official Image) elsewhere in `values.yaml` line 386 (repo).

#### Object storage (current: Garage, Deuxfleurs, France, AGPLv3)
- Garage is S3-compatible distributed object storage designed for self-hosting at small-to-medium scale, released under AGPLv3 - [nlnet.nl Garage](https://nlnet.nl/project/Garage/); [garagehq.deuxfleurs.fr](https://garagehq.deuxfleurs.fr/)
- Garage received an NGI0 Commons Fund grant from April 2026 for performance and reliability, with extra support from Switzerland's SERI. NLnet notes "increased adoption after MinIO changed its offerings" - [NLnet Garage Performance](https://nlnet.nl/project/Garage-Performance/); [Garage blog 2026-04](https://garagehq.deuxfleurs.fr/blog/2026-04-performance-reliability/)
- MinIO put its community edition in maintenance mode on 2025-12-03. It stopped publishing community binaries and Docker images in October 2025, and archived the GitHub repo on 2026-02-12 or 2026-02-13 (sources differ by one day) - [DEV, rosgluk](https://dev.to/rosgluk/minio-ce-in-2026-retired-upstream-source-only-and-what-to-use-1k02); [Linuxiac](https://linuxiac.com/minio-ends-active-development/); [InfoQ](https://www.infoq.com/news/2025/12/minio-s3-api-alternatives); [Blocks & Files 2025-06](https://blocksandfiles.com/2025/06/19/minio-removes-management-features-from-basic-community-edition-object-storage-code/)
- A community fork `pgsty/minio` exists. Another source says no fork had gained traction - [Vonng blog](https://blog.vonng.com/en/db/minio-resurrect/)
- SeaweedFS is Apache 2.0, written in Go, production-proven since 2015. It is reported as the default storage that Kubeflow Pipelines moved to after MinIO - [Elest.io comparison](https://blog.elest.io/rustfs-vs-seaweedfs-vs-garage-which-minio-alternative-should-you-pick/)
- RustFS is Apache 2.0. Linuxiac reports a 1.0 GA release. Sealos (March 2026) still called it beta - [Linuxiac](https://linuxiac.com/rustfs-1-0-s3-compatible-object-storage-reaches-ga/); [Sealos](https://sealos.io/blog/what-is-rustfs/)
- RustFS's maintainer company is based in China `[nv]`, which makes it a weaker sovereignty choice than Garage - [github.com/rustfs/rustfs](https://github.com/rustfs/rustfs)
- SURF Object Store is based on Ceph RGW with S3 access - [Maastricht University DSRI](https://dsri.maastrichtuniversity.nl/docs/surf-services); [Utrecht storage finder](https://storagefinder.uu.nl/solution/SURF%20Object%20Store)
- Ceph (LGPL, Ceph Foundation under the Linux Foundation) with Rook (CNCF graduated) is the heavyweight option. Apache Ozone (ASF) is Hadoop-oriented `[nv]` - [rook.io](https://rook.io/); [ozone.apache.org](https://ozone.apache.org/)

#### Identity provider (current: Zitadel, Switzerland, AGPL since v3)
- Zitadel moved from Apache 2.0 to AGPL 3.0 with v3.0 (2025-03-31). Earlier versions keep their license. A commercial license is available - [Zitadel blog](https://zitadel.com/blog/apache-to-agpl); [Zitadel license FAQ](https://zitadel.com/license-faq)
- Keycloak joined CNCF as an incubating project on 2023-04-10 and is Apache 2.0 - [CNCF blog](https://cncf.io/blog/2023/04/11/keycloak-joins-cncf-as-an-incubating-project); [cncf.io/projects/keycloak](https://cncf.io/projects/keycloak)
- Keycloak's main contributor is Red Hat (IBM, US). Governance is CNCF, so a vendor relicense is harder than with a single-vendor project `[nv]` - [keycloak.org](https://www.keycloak.org/)
- authentik has an MIT core and a separately licensed enterprise part (source: 2026 comparison). Its company Authentik Security Inc. is US-based `[nv]` - [Skycloak comparison](https://skycloak.io/?p=3288)
- Kanidm is MPL-2.0, community-run, with no company behind it. It focuses on OIDC/LDAP/RADIUS and has no upstream SAML federation, which matters for SURFconext `[nv]` - [kanidm.com](https://kanidm.com/)

#### Auth proxy (current: oauth2-proxy, MIT, community)
- oauth2-proxy is MIT and community-maintained `[nv]` - [oauth2-proxy GitHub](https://github.com/oauth2-proxy/oauth2-proxy)
- Authelia is Apache 2.0, community-run with no company, and is OpenID Certified as an OIDC provider `[nv]` - [authelia.com](https://www.authelia.com/)
- Pomerium is Apache 2.0, maintained by Pomerium Inc. (US) `[nv]` - [pomerium.com](https://www.pomerium.com/)

#### Reverse proxy and ingress (current: Traefik, Traefik Labs, France, MIT)
- Traefik is already EU-headquartered and MIT `[nv]` - [traefik.io](https://traefik.io/)
- The community ingress-nginx controller was announced for retirement by Kubernetes SIG Network in November 2025, with best-effort maintenance until March 2026 `[nv]` - [kubernetes.io blog](https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/)
- Envoy Gateway (Apache 2.0, Envoy is CNCF graduated) is the foundation-governed Gateway API option `[nv]` - [gateway.envoyproxy.io](https://gateway.envoyproxy.io/)
- HAProxy is GPLv2 with HAProxy Technologies as main sponsor (founded by French developer Willy Tarreau, HQ in the US) `[nv]` - [haproxy.org](https://www.haproxy.org/)
- Caddy is Apache 2.0, sponsored by ZeroSSL/apilayer `[nv]` - [caddyserver.com](https://caddyserver.com/)

#### Lineage and data catalog (current: Marquez + OpenLineage; planned OpenMetadata)
- Marquez and OpenLineage are LF AI & Data projects, so vendor-neutral `[nv]` - [openlineage.io](https://openlineage.io/); [marquezproject.ai](https://marquezproject.ai/)
- OpenMetadata is Apache 2.0, driven by Collate Inc. (US/India). DataHub is Apache 2.0, driven by Acryl Data/DataHub Inc. (US), and accepts OpenLineage events. Apache Atlas is ASF and Hadoop-centric. Amundsen (LF AI & Data) has low recent activity. Unity Catalog OSS is LF AI & Data, Databricks-originated `[nv]` - [open-metadata.org](https://open-metadata.org/); [datahubproject.io](https://datahubproject.io/); [atlas.apache.org](https://atlas.apache.org/); [unitycatalog.io](https://www.unitycatalog.io/)
- Lakekeeper (Germany) covers part of the catalog role for Iceberg tables with OpenFGA permissions, so it is the only EU-vendor option in this space - [EDB partner page](https://www.enterprisedb.com/partners/vakamo)

#### Eventing (planned: NATS)
- NATS stayed in CNCF under Apache 2.0 after a dispute in which Synadia tried to take it back and move it to BSL. On 2025-05-01 Synadia agreed to assign its two NATS trademark registrations to the Linux Foundation - [CNCF blog 2025-05-01](https://www.cncf.io/blog/2025/05/01/cncf-and-synadia-align-on-securing-the-future-of-the-nats-io-project/); [The Register](https://theregister.com/2025/05/02/cncf_synadia_nats)
- One report notes Synadia did not say whether it would fork NATS under BSL later - [The New Stack](https://thenewstack.io/cncf-and-synadia-reach-an-agreement-on-nats/)
- Apache Kafka is ASF Apache 2.0. Redpanda is under the Business Source License (US vendor). RabbitMQ is MPL 2.0 and owned by Broadcom through VMware `[nv]` - [kafka.apache.org](https://kafka.apache.org/); [Redpanda license](https://github.com/redpanda-data/redpanda/blob/dev/licenses/bsl.md); [rabbitmq.com](https://www.rabbitmq.com/)

#### Notebooks, apps and reports (current: marimo, Streamlit, Quarto, DuckDB UI)
- Streamlit is Apache 2.0, owned by Snowflake (US). marimo is Apache 2.0 from marimo Inc. (US). Quarto and Shiny for Python are MIT from Posit PBC (US) `[nv]` - [streamlit.io](https://streamlit.io/); [marimo.io](https://marimo.io/); [quarto.org](https://quarto.org/); [shiny.posit.co/py](https://shiny.posit.co/py/)
- Voilà (BSD-3) and JupyterLite are maintained with major work from QuantStack (France). Jupyter itself is community-governed under the Jupyter Foundation at the Linux Foundation `[nv]` - [voila.readthedocs.io](https://voila.readthedocs.io/); [quantstack.net](https://quantstack.net/); [jupyter.org/governance](https://jupyter.org/governance/)
- Apache Superset is ASF Apache 2.0 (Preset Inc. US is the main commercial sponsor). Metabase is AGPL (Metabase Inc., US). Evidence is MIT (Evidence Dev Inc.) `[nv]` - [superset.apache.org](https://superset.apache.org/); [metabase.com](https://www.metabase.com/); [evidence.dev](https://evidence.dev/)
- Panel/HoloViz (BSD, NumFOCUS-sponsored) is a further Streamlit-like option `[nv]` - [panel.holoviz.org](https://panel.holoviz.org/)

#### Docs site (current: Zensical)
- Zensical is MIT, built by the Material for MkDocs team around Martin Donath (Germany) `[nv]` - [zensical.org](https://zensical.org/)
- Alternatives are MkDocs (BSD, community), Sphinx (BSD, community) and Hugo (Apache 2.0, community). None is more sovereign than Zensical `[nv]`.

#### Code hosting, CI and registry (current: GitHub, GitHub Actions, ghcr.io)
- Codeberg (run by Codeberg e.V., Berlin) offers a hosted Woodpecker CI at ci.codeberg.org with manual onboarding. Hosted Forgejo Actions is offered only in a limited way because of security issues and a shortage of maintainers. Users can connect their own Forgejo runner - [Codeberg docs CI](https://docs.codeberg.org/ci); [Codeberg docs Actions](https://docs.codeberg.org/ci/actions/)
- Forgejo has built-in Actions CI and package/container registries. Hetzner reports Forgejo 15.0 on 2026-04-16 and offers community Forgejo hosting - [Hetzner blog](https://www.hetzner.com/blog/community-owned-git-hosting-with-forgejo/); [Forgejo Actions announcement](https://forgejo.org/2023-02-27-forgejo-actions/)
- Forgejo is GPLv3+ (since v9) under Codeberg e.V. Gitea is MIT and steered by Gitea Ltd/CommitGo. GitLab CE is MIT from GitLab Inc. (US) `[nv]` - [forgejo.org](https://forgejo.org/); [about.gitea.com](https://about.gitea.com/)
- Harbor is a CNCF graduated container registry under Apache 2.0 `[nv]` - [goharbor.io](https://goharbor.io/)
- Forgejo Actions uses a syntax close to GitHub Actions, so `.github/workflows` files port with moderate effort. Some marketplace actions do not work `[nv]` - [forgejo.org docs](https://forgejo.org/docs/latest/user/actions/)

#### Base images (current: Docker Hardened Images via dhi.io)
- Docker made its Hardened Images catalog free under Apache 2.0 in December 2025. The catalog has more than 1,000 images built on Debian and Alpine. Source is on GitHub. FIPS/STIG variants and DHI Select (from $5k per repo) are paid - [Docker press release](https://www.docker.com/press-release/docker-makes-hardened-images-free-open-and-transparent-for-everyone/); [InfoQ](https://www.infoq.com/news/2025/12/docker-hardened-images); [Help Net Security](https://www.helpnetsecurity.com/2025/12/22/free-open-docker-hardened-images/); [Docker docs](https://docs.docker.com/dhi/)
- Chainguard (US) keeps the most used hardened images free, per its CEO - [TechTarget](https://www.techtarget.com/it-infrastructure/news/366636656/Free-Docker-Hardened-Images-challenge-Chainguard)
- Bitnami Secure Images are a paid Broadcom (US) product - [Broadcom news](https://news.broadcom.com/app-dev/broadcom-introduces-bitnami-secure-images-for-production-ready-containerized-applications)
- SUSE BCI (Base Container Images) are free to redistribute, from SUSE (EU, HQ Luxembourg, engineering in Nuremberg) `[nv]` - [registry.suse.com](https://registry.suse.com/)

#### Infra-as-code (current: OpenTofu)
- OpenTofu is MPL 2.0 under the Linux Foundation, and is already the vendor-neutral choice `[nv]` - [opentofu.org](https://opentofu.org/)

#### Hosting (planned: OVHcloud; also Scaleway)
- OVHcloud reports SecNumCloud qualification for its "SNC Cloud Platform" in September 2026. Per shattered.io it now has three qualified offers (SNC Cloud Platform, Bare Metal Pod, Hosted Private Cloud powered by VMware) - [OVHcloud SecNumCloud](https://www.ovhcloud.com/en-ie/compliance/secnumcloud/); [shattered.io](https://shattered.io/fr/?p=1335)
- One comparison says OVHcloud MKS (managed Kubernetes) and Scaleway Kapsule are outside SecNumCloud. Scaleway "IaaS dédié" is mentioned as newly qualified, which an official source did not confirm - [Qovery](https://www.qovery.com/blog/numspot-ovhcloud-scaleway-secnumcloud-sovereign-cloud-comparison); [donneespersonnelles.fr](https://www.donneespersonnelles.fr/secnumcloud-certification)
- SecNumCloud qualifies named services, so a managed service outside the list is not qualified even if the provider is listed. The authoritative list is ANSSI's catalogue - [Qovery](https://www.qovery.com/blog/numspot-ovhcloud-scaleway-secnumcloud-sovereign-cloud-comparison); [cyber.gouv.fr](https://cyber.gouv.fr/offre-de-service/solutions-certifiees-et-qualifiees/services-de-securite-evalue/solutions-en-cours-de-qualification/prestataires-secnumcloud/)
- STACKIT (Schwarz Group, Germany) holds BSI C5. Sources disagree on type 1 versus type 2. STACKIT Kubernetes Engine is Gardener-based and CNCF-conformant - [Schwarz Digits press](https://schwarz-digits.de/en/presse/archive/2024/sovereign-stackit-cloud-with-bsi-s-c5-isae-3000-soc-2-and-isae-3402-certified); [CIO.de](https://www.cio.de/article/4183508/sovereign-by-design-digitale-souveraenitaet-als-neuer-cloud-standard.html); [Qovery](https://www.qovery.com/blog/kubernetes-platform-stackit-ionos-open-telekom-cloud-comparison)
- IONOS Cloud and Open Telekom Cloud are listed with C5:2020 type 2 in one comparison. IONOS offers a free managed Kubernetes control plane. Open Telekom Cloud CCE runs on the Huawei Cloud CCE stack - [Qovery](https://www.qovery.com/blog/kubernetes-platform-stackit-ionos-open-telekom-cloud-comparison); [Qovery 2026 ranking](https://www.qovery.com/blog/best-eu-sovereign-cloud-options-public-sector-software-vendors)
- Hetzner (Germany), UpCloud (Finland), Exoscale (Switzerland, A1 Telekom Austria Group), Leaseweb and Cyso (Netherlands) are EU-owned. None of them was found with SecNumCloud qualification `[nv]` - [european-alternatives.eu](https://european-alternatives.eu/category/cloud-computing-platforms)

#### Summary table (verdict per role)

| Role | Current | Most sovereign realistic option | Switching cost |
|:---|:---|:---|:---|
| Orchestration | Dagster (US vendor) | Airflow 3 (ASF) or Kestra (FR vendor) | High (asset rewrite) |
| Engine, table format | DuckDB + DuckLake (NL) | Keep. Iceberg + Lakekeeper (DE) as interop path | Medium |
| Ingestion | dlt (DE) | Keep | None |
| Dataframes | Polars (NL) | Keep | None |
| API | FastAPI + Pydantic | Keep, or Litestar (community) | Medium |
| Catalog DB | Postgres via Bitnami chart | Postgres via CloudNativePG or official image | Low to medium |
| Object storage | Garage (FR, AGPL) | Keep. SeaweedFS as scale-out fallback | None |
| IdP | Zitadel (CH, AGPL) | Keep, or Keycloak (CNCF) | Medium |
| Auth proxy | oauth2-proxy | Keep, or Authelia (community) | Low |
| Ingress | Traefik (FR) | Keep | None |
| Lineage | Marquez/OpenLineage (LF) | Keep | None |
| Data catalog | OpenMetadata (US vendor) | OpenMetadata or DataHub, no EU option | n/a |
| Eventing | NATS (CNCF) | Keep | None |
| Apps | Streamlit (Snowflake) | Voilà/Jupyter (QuantStack FR) or Superset (ASF) | Medium |
| Docs | Zensical (DE) | Keep | None |
| Code, CI, registry | GitHub, Actions, ghcr | Forgejo + Actions or Woodpecker, Harbor; or Codeberg | Medium to high |
| Base images | DHI (Docker, US) | Debian/Alpine official or SUSE BCI | Medium |
| IaC | OpenTofu (LF) | Keep | None |
| Hosting | OVHcloud, Scaleway | OVHcloud SNC offers, STACKIT/IONOS (C5), SURF | Medium |

### Inferences
- The table's verdicts combine the cited facts above with the stated sovereignty criteria. They are the researcher's judgement, not a source's.
- Kestra is the only EU-vendor orchestrator with real traction, but its YAML/Java model fits SRDP's Python asset model worse than Airflow 3. Airflow gives stronger governance (ASF) and native OpenLineage, at the cost of more operational weight. For a small team, keeping Dagster (Apache 2.0, forkable) is defensible, because the license already removes most lock-in risk.
- Lakekeeper is the strongest EU option for an Iceberg path, and it can coexist with DuckDB through the Iceberg REST catalog. SAP's ownership of Dremio may make Nessie a European-controlled project in practice, but that needs verification.
- Garage is the best sovereignty fit after MinIO's exit. It is EU nonprofit, NLnet/NGI-funded and AGPL. Its stated focus on small-to-medium scale is a limit only for large deployments.
- Keycloak beats Zitadel on governance (foundation versus single vendor that already relicensed once). Zitadel beats Keycloak on EU jurisdiction. Both run on Compose and Helm. The choice depends on which sovereignty dimension the score weights more.

### Gaps
- Kestra's OpenLineage support could not be confirmed. The search returned nothing.
- RustFS company location (China) is from prior knowledge and was not re-verified.
- Official ANSSI catalogue entries for Scaleway and OVHcloud MKS were not retrieved. Outscale's qualification window listed as ending 2026-11-30 needs a renewal check.
- Whether `charts.bitnami.com` and the `bitnami/postgresql` image on Docker Hub still serve content in December 2026 was not verified. The June 2026 removal post covers AWS channels only.
- Many license and owner facts for well-known projects are marked `[nv]` and should be spot-checked.

## Which current components are the weakest links on sovereignty and which have no good EU alternative?

### Takeaway
The weakest links are the forge and supply chain (GitHub, GitHub Actions, ghcr.io and Docker's dhi.io), the upstream identity (Microsoft Entra ID), the Bitnami Postgres chart (Broadcom) and the US single-vendor components (Dagster, Streamlit, OpenMetadata, marimo, Posit tools).
Roles with no good EU alternative are the data catalog, notebooks and BI, and hardened base images, where the most sovereign options are foundation-governed or community projects rather than EU vendors.

### Cited Findings
- GitHub, Actions and ghcr.io are Microsoft services (US). Forgejo/Codeberg (Codeberg e.V., Berlin) is the EU nonprofit alternative, with hosted CI limits on Codeberg - [Codeberg docs CI](https://docs.codeberg.org/ci); [Codeberg docs Actions](https://docs.codeberg.org/ci/actions/)
- DHI images are free and Apache 2.0, but they are served from Docker's own registry and the paid tiers are with Docker Inc. (US) - [Docker press release](https://www.docker.com/press-release/docker-makes-hardened-images-free-open-and-transparent-for-everyone/); [Docker docs](https://docs.docker.com/dhi/)
- The Bitnami chart is a supply-chain risk. Broadcom moved versioned images behind a paid subscription and froze the legacy archive - [Broadcom community blog](https://community.broadcom.com/blogs/beltran-rueda-borrego/2025/08/18/how-to-prepare-for-the-bitnami-changes-coming-soon); [The New Stack](https://thenewstack.io/broadcom-ends-free-bitnami-images-forcing-users-to-find-alternatives/)
- Relicense history is a concrete risk signal. MinIO went from Apache 2.0 to AGPL (2021) and then to an archived repo (2026). Zitadel went to AGPL (2025). Synadia tried to move NATS to BSL (2025) and was stopped by CNCF - [Elest.io](https://blog.elest.io/rustfs-vs-seaweedfs-vs-garage-which-minio-alternative-should-you-pick/); [Zitadel blog](https://zitadel.com/blog/apache-to-agpl); [CNCF blog](https://www.cncf.io/blog/2025/05/01/cncf-and-synadia-align-on-securing-the-future-of-the-nats-io-project/)
- The Dri.es Software Sovereignty Scale ranks copyleft with distributed copyright (A) above copyleft with a single copyright holder (B), permissive open source (C), European proprietary (D) and foreign proprietary (E) - [dri.es Software Sovereignty Scale](https://dri.es/node/6091)
- The EU Cloud Sovereignty Framework gives open licensing (SOV-6, technology sovereignty) a weight of 15% - [techpolicy.press](https://techpolicy.press/how-the-eus-tech-sovereignty-package-finally-puts-open-source-to-the-test)

### Inferences
- On the Dri.es scale, Garage (AGPL, nonprofit) and Forgejo (GPL, nonprofit) reach tier A or B. Zitadel is B. Most of the stack (Apache/MIT) is C. GitHub and Entra are E.
- For the data catalog role, every serious option (OpenMetadata, DataHub, Unity Catalog OSS) is US-vendor-driven. The best available mitigation is Apache 2.0 code and self-hosting.
- Streamlit has the most realistic EU-leaning replacement (Voilà with QuantStack, or Superset under ASF), but neither is a drop-in replacement for Streamlit apps.
- For base images, no EU vendor offers a hardened catalogue at DHI's breadth. Debian official images (community, SPI) and SUSE BCI are the sovereign fallback, at the cost of more CVE work.

### Gaps
- No source was found that rates these specific components on eusovereigntyscore.eu. Other researchers cover that site.
- No EU vendor of a hardened image catalogue comparable to DHI or Chainguard was found.

## For Dutch higher education: is SURFconext/eduID a better identity source than Entra ID, and what SURF services could replace hosting/storage?

### Takeaway
SURFconext is the sovereign identity source for Dutch higher education, because it is run by the sector's own cooperative and federates every institution plus eduID for guests.
It supports OIDC for relying parties, so Zitadel or Keycloak can use it as an upstream IdP next to or instead of Entra ID.
Many institutions still authenticate staff through Microsoft behind SURFconext, so the upstream dependency moves rather than disappears.
SURF Object Store (Ceph RGW, S3) and SURF Research Cloud are candidate SURF-hosted replacements for storage and compute, but no source confirmed Kubernetes hosting or hogeschool eligibility.

### Cited Findings
- SURFconext supports OpenID Connect for relying parties, with discovery at `https://oidc.surfconext.nl/.well-known/openid-configuration`. OIDC is not supported for eduGAIN interfederation, which needs SAML - [SURF wiki OIDC](https://wiki.surfnet.nl/x/WYGa); [SURF wiki OIDC features](https://wiki.surfnet.nl/display/surfconextdev/OpenID+Connect+features)
- eduID is meant for people without an institution account, used mainly for guest users of SURFconext. Linking it to an institution account raises the assurance level - [SURF wiki eduID identifiers](https://wiki.surfnet.nl/display/surfconextdev/eduID+identifiers)
- Services within the same institution receive the same eduID identifier, available as a claim in the OIDC introspect response. The eduID API needs the eduID resource server connected by SURFconext support. A test playground is at oidc-playground.surfconext.nl - [SURF wiki eduID API](https://wiki.surfnet.nl/display/surfconextdev/eduID+API)
- SURFconext runs on OpenConext open-source software - [KPMG intro OpenConext](https://kpmg.com/nl/nl/inzichten/technologie-en-ai/introductie-openconext.html)
- In May 2026 Universiteiten van Nederland set a joint strategy for digital sovereignty with all 14 universities, the national government and SURF. It works on assessment frameworks and accepts that dependency cannot end quickly - [ioplus.nl](https://ioplus.nl/nl/posts/universiteiten-presenteren-plan-om-zich-los-te-maken-van-big-tech)
- SURF has a framework agreement with Microsoft. Radboud University takes part in a SURF Nextcloud pilot from April to December 2026 - [Radboud news](https://www.ru.nl/over-ons/nieuws/radboud-universiteit-deelt-zorgen-over-big-tech-en-werkt-aan-strategie); [Radboud Nextcloud pilot](https://www.ru.nl/medewerkers/actuele-themas/digitale-soevereiniteit-nextcloud-pilot)
- A university IT employee warned that "if logging in via Microsoft fails for whatever reason in the future, we will have a major problem", while SURFconext is "making headway with a secure login service" - [Erasmus Magazine](https://www.erasmusmagazine.nl/en/?p=197744); [Delta TU Delft](https://delta.tudelft.nl/?p=185026)
- SURF Object Store is a Ceph RGW service with S3 access, used for large research data and by DANS Data Stations and DataverseNL - [Maastricht DSRI](https://dsri.maastrichtuniversity.nl/docs/surf-services); [DANS architecture](https://dans-knaw.github.io/dans-datastation-architecture/object-store)
- SURF Research Cloud is a portal to build virtual research environments - [Maastricht DSRI SURF offerings](https://dsri.maastrichtuniversity.nl/docs/surf-offerings)
- SURF Research Drive is developed with input from research universities and universities of applied sciences - [VU Research Support Handbook](https://rdm.vu.nl/tools/researchdrive/)

### Inferences
- For SRDP, the cleanest sovereign identity chain is SURFconext (OIDC) as upstream IdP in Zitadel or Keycloak, with oauth2-proxy unchanged. This adds eduID for external guests and avoids a direct Entra app registration. Entra can stay behind the institution's own SURFconext IdP connection, which the institution controls.
- SURF Object Store speaks S3, so DuckLake's S3 backend could point at it instead of Garage for production. Garage stays useful for local development and Compose.
- SURF services are a cooperative, Dutch-sector option with no SecNumCloud or C5 label found. Their sovereignty claim rests on ownership by the institutions, not on a certification.

### Gaps
- No source confirmed whether the HHs (or hogescholen in general) can use SURF Object Store or Research Cloud for a production data platform, or at what price.
- No source found on a SURF-managed Kubernetes service in December 2026.
- No 2026 source found on what share of hogescholen run their SURFconext IdP on Entra ID or ADFS.
- The SURFconext/Entra point in the Erasmus/Delta articles comes from search snippets and the full articles were not read.
