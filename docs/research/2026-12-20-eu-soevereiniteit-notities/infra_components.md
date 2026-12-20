# Sovereignty profile of SRDP infrastructure, security and delivery components (as of 20 December 2026)

Scope note for the report writer.
This file covers the infra, security and delivery layer of SRDP.
The data layer (Dagster, DuckLake, DuckDB, FastAPI, Marquez) is out of scope here.
Facts marked "[repo]" come from the SRDP-HHs demo repository itself and were checked in this session.
Facts marked "[prior knowledge, not re-fetched]" come from the researcher's training knowledge (cutoff mid-2026) and were not re-verified in this session.
Treat those as plausible but unverified, and verify them before publication.
The citation format is "(Source: link)" because the repository's Markdown hook blocks em dashes.

How SRDP actually pulls these components [repo]:

- `deploy/kubernetes/srdp-chart/Chart.yaml` pulls subcharts from `traefik.github.io/charts`, `charts.zitadel.com`, `charts.bitnami.com/bitnami` (PostgreSQL 18.1.11 as `zitadel-db`), `oauth2-proxy.github.io/manifests` and `dagster-io.github.io/helm`.
- Three of those chart repositories are GitHub Pages, so chart delivery depends on GitHub (Microsoft).
- Images come from Docker Hub (`postgres:18-alpine`, `traefik:v3.6.2`, `dxflrs/garage:v2.4.1`, `bitnami/postgresql`, `bitnami/postgres-exporter`, `bitnami/os-shell`, `alpine/k8s`, `curlimages/curl`, `marquezproject/*`), from `ghcr.io` (`zitadel/zitadel-login`, `srdp-hub/dagster-webserver`, `quarto-dev/quarto`), from `quay.io` (`oauth2-proxy/oauth2-proxy:v7.13.0`) and from `dhi.io` (all Python and nginx runtime bases).
- The Bitnami images in `values.yaml` are pinned by digest, with the comment "Bitnami publishes only `latest`, so these are pinned by digest... Renovate does not track them, so bump by hand".
- `srdp.toml` has an optional `[setup.garage]` step, described as "the bundled S3 server for testing DuckLake on S3".
- So every image is pinned by digest, but the registries themselves are all operated by US companies (Docker Inc., Microsoft/GitHub, IBM/Red Hat).

## Q1. What do eusovereigntyscore.eu and european-alternatives.eu say, and can their scores be retrieved?

### Takeaway
eusovereigntyscore.eu scores vendors on five dimensions, but its product pages and methodology page refused automated fetches (HTTP 403), so no component scores could be retrieved in this session.
european-alternatives.eu lists Codeberg and Forgejo, and it treats self-hosted open source as eligible even when it is not European.

### Cited Findings
- eusovereigntyscore.eu says it covers 10,350 products, 6,382 of them European and 1,796 open source, across 114 categories (Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)).
- It scores each vendor on five dimensions: jurisdiction, data residency, key management, lock-in and source code (Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)).
- It says it traces ownership to the ultimate controlling party, gives each record a check date, reviews ownership changes monthly, and labels evidence as supplier-provided, confirmed in a register, or technically measured (Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)).
- The home page does not name the operator; it says it is funded by donations, report sales and labelled sponsorship, and that sponsorship does not affect scores (Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)).
- `eusovereigntyscore.eu/nl/about` and `eusovereigntyscore.eu/nl/open-source` returned HTTP 403 to the fetch tool (Source: direct fetch attempts in this session).
- european-alternatives.eu lists Codeberg as a version control service from Germany, hosted in the EU by IN-Berlin (Source: [european-alternatives.eu/product/codeberg](https://european-alternatives.eu/product/codeberg)).
- european-alternatives.eu lists Forgejo as "Self-hosted & Open Source", which it says need not be European (Source: [european-alternatives.eu/product/forgejo](https://european-alternatives.eu/product/forgejo)).
- Its GitHub-alternatives list only includes companies based in an EU or EFTA member state (Source: [european-alternatives.eu/alternative-to/github](https://european-alternatives.eu/alternative-to/github)).
- A related but separate instrument is the European Commission's Cloud Sovereignty Framework with SEAL levels; in its April 2026 procurement, Post Telecom (with OVHcloud and Clever Cloud), STACKIT and Scaleway reached SEAL-3, Proximus/S3NS reached SEAL-2, and per one analysis no provider reached SEAL-4 (Source: [European Commission, 17 April 2026](https://commission.europa.eu/news-and-media/news/commission-advances-cloud-sovereignty-through-strategic-procurement-2026-04-17_en); [VSHN analysis](https://www.vshn.ch/en/blog/eur-180-million-for-sovereign-cloud-what-the-eus-first-sovereignty-scored-procurement-means-for-swiss-organisations/)).

### Inferences
- The five eusovereigntyscore dimensions map well onto the fields in this file: "jurisdiction" maps to legal entity and HQ, "source code" to license, "lock-in" to relicensing and registry dependency, and "data residency" and "key management" mostly apply to SaaS or hosting.
- For self-hosted open source (Kubernetes, PostgreSQL, Traefik, Garage), data residency and key management are set by the operator, so a vendor-level score likely under-represents the sovereignty of a self-hosted deployment.
- The coordinator could retrieve the actual scores with the Chrome browser tools, because the site blocks plain HTTP fetchers.

### Gaps
- No eusovereigntyscore.eu score could be retrieved for any component, because the site returned 403.
- The site's operator, legal entity and dimension weights are unknown.
- I found no european-alternatives.eu page for Traefik, Zitadel or Garage in search results; this does not prove that they are absent.

## Q2. Kubernetes and Helm (CNCF, Linux Foundation)

### Takeaway
Both are Apache-2.0 projects under the CNCF, which is part of the Linux Foundation, a US non-profit.
The code carries governance and supply-chain risk, but no data-access risk when self-hosted.

### Cited Findings
- The CNCF lists OpenTofu, oauth2-proxy and other projects as hosted projects with maturity levels, and the Kubernetes steering committee governance is published at git.k8s.io/steering (Source: [git.k8s.io/steering](https://git.k8s.io/steering)).
- Background facts [prior knowledge, not re-fetched]: Kubernetes and Helm are both CNCF graduated projects under Apache-2.0; the Linux Foundation is a US 501(c)(6) non-profit in San Francisco; Kubernetes release artifacts are served from `registry.k8s.io`, which is funded by cloud credits from Google, AWS and others; Helm is maintained by contributors from several companies, including Microsoft. Verify with [cncf.io/projects/kubernetes](https://www.cncf.io/projects/kubernetes/) and [cncf.io/projects/helm](https://www.cncf.io/projects/helm/).

### Inferences
- A US foundation cannot revoke an Apache-2.0 license that was already granted, so the residual risk is export-control or sanctions policy at the foundation level and the US-hosted distribution infrastructure.
- Self-hosted Kubernetes on EU infrastructure has no CLOUD Act exposure through the code itself; managed Kubernetes from a US hyperscaler would.

### Gaps
- I did not fetch current CNCF maintainer-company statistics (devstats) for Kubernetes or Helm, so the share of EU-based maintainers is unknown.

## Q3. Docker Engine, Docker Compose, Docker Hub and Docker Hardened Images (dhi.io)

### Takeaway
Docker Inc. is a US venture-backed private company; the engine (Moby) and Compose are Apache-2.0, and DHI became free and Apache-2.0 in December 2025.
SRDP uses `dhi.io` for every runtime base image, which makes a US company's registry and login a hard dependency for builds.

### Cited Findings
- Docker raised a $105M Series C in March 2022 led by Bain Capital Ventures, at a $2.1B valuation (Source: [TechCrunch](https://techcrunch.com/2022/03/31/as-docker-gains-momentum-it-hauls-in-105m-series-c-on-2b-valuation); [Docker press release](https://docker.com/press-release/accelerate-investments-in-developer-productivity-trusted-content-and-ecosystem-partnerships)).
- Docker, Inc. is privately held and has not had an IPO (Source: [revenuememo](https://www.revenuememo.com/p/who-owns-docker)).
- Its HQ is given as Palo Alto by Wikipedia and as San Francisco by Sacra; both are in the US (Source: [Wikipedia](https://en.wikipedia.org/wiki/Docker,_Inc.); [Sacra](https://sacra.com/c/docker/)).
- Docker says the full Docker Hardened Images catalog is free and open source under Apache 2.0, with more than 1,000 images built on Debian and Alpine (dated December 2025) (Source: [Docker press release](https://www.docker.com/press-release/docker-makes-hardened-images-free-open-and-transparent-for-everyone/); [Docker blog](https://www.docker.com/blog/docker-hardened-images-for-every-developer/)).
- The free tier is called DHI Community; DHI Select and DHI Enterprise are the paid tiers with SLAs (Source: [docs.docker.com/dhi](https://docs.docker.com/dhi/)).
- Pulling from `dhi.io` requires a login with Docker Hub credentials, for example `docker login dhi.io` (Source: [itnext](https://itnext.io/docker-hardened-images-are-free-538fbccabaf3); [docs.docker.com/dhi](https://docs.docker.com/dhi/)).
- SRDP builds every runtime image on `dhi.io/python` or `dhi.io/nginx`, pinned by digest [repo].
- Background facts [prior knowledge, not re-fetched]: Docker Engine is built from the Moby project under Apache-2.0; Docker Compose v2 is Apache-2.0; Docker Desktop is proprietary with a paid license for larger companies; Docker Hub applies pull rate limits for anonymous users.

### Inferences
- The DHI images themselves are Apache-2.0, so they can be mirrored to an EU registry (for example a self-hosted Harbor) and rebuilt; the lock-in sits in the login-gated registry and in Docker's build pipeline.
- Docker Inc. as a US company is subject to US law for the registry service; this is supply-chain and availability risk, because SRDP pushes no customer data to Docker Hub.

### Gaps
- I did not verify whether `dhi.io` collects pull telemetry beyond normal registry logs.
- Current Docker Inc. investor list after 2022 and the exact HQ are unverified.

## Q4. Traefik (Traefik Labs)

### Takeaway
Traefik Labs is a French company in Lyon, backed by European VC; Traefik Proxy is MIT-licensed.
By default Traefik contacts `update.traefik.io` with its version and public IP, which an operator must switch off.

### Cited Findings
- Business Wire (November 2025) describes Traefik Labs as founded in 2016 and headquartered in Lyon, France (Source: [Business Wire, 10 Nov 2025](https://www.businesswire.com/news/home/20251110356426/en/)).
- Craft.co lists a San Francisco HQ next to a Lyon location, so sources conflict on the current main seat (Source: [craft.co](https://craft.co/traefik-labs)).
- Funding: a EUR 1M seed in February 2017 (Elaia Partners, 360 Capital Partners, Kima Ventures) and a $10M Series A in January 2020 (Source: [Traefik blog, seed](https://traefik.io/blog/containous-raises-1-million-in-seed-round-funding-to-develop-traefik-f8238f47d2c7); [Traefik blog, Series A](https://traefik.io/blog/containous-raises-10-million-in-series-a-funding)).
- CB Insights puts total funding at $11.05M; Balderton Capital (UK) and Elaia (FR) are named as prominent backers (Source: [CB Insights](https://www.cbinsights.com/company/traefik-labs/financials); [Business Wire](https://www.businesswire.com/news/home/20251110356426/en/)).
- `checkNewVersion` is on by default and sends the running version and the instance's public IP to `update.traefik.io` (Source: [Traefik data collection docs](https://doc.traefik.io/traefik/contributing/data-collection/)).
- `sendAnonymousUsage` is opt-in; when enabled it sends a configuration hash and an anonymized static configuration once a day (Source: [Traefik data collection docs](https://doc.traefik.io/traefik/contributing/data-collection/)).
- A version of the Traefik data collection page says collected IP addresses are also used for marketing purposes (Source: [Traefik data collection docs](https://doc.traefik.io/traefik/contributing/data-collection/)).
- SRDP uses `traefik:v3.6.2` from Docker Hub in Compose and the chart from `traefik.github.io/charts` [repo].
- Background facts [prior knowledge, not re-fetched]: Traefik Proxy is MIT-licensed; Traefik Hub and Traefik Enterprise are proprietary.

### Inferences
- Traefik is one of the most EU-anchored components in the stack by entity and funding.
- Whether SRDP's Compose and chart values set `checkNewVersion=false` should be checked; if not, every deployment phones home to Traefik Labs by default.

### Gaps
- No funding after 2020 was found; I could not confirm whether US investors joined later.
- Current HQ is disputed between Lyon and San Francisco.

## Q5. PostgreSQL, the postgres:alpine official image, and Bitnami (Broadcom)

### Takeaway
PostgreSQL itself is a community project with no single owner and a permissive license.
The Bitnami chart and images that SRDP uses for `zitadel-db` in Kubernetes come from Broadcom, which cut the free catalog in 2025.

### Cited Findings
- Broadcom announced the Bitnami changes on 16 July 2025, with the public catalog changes effective around 29 September 2025; some sources give 28 August (Source: [heise](https://heise.de/-10505540); [Broadcom community blog](https://community.broadcom.com/tanzu/blogs/beltran-rueda-borrego/2025/08/18/how-to-prepare-for-the-bitnami-changes-coming-soon)).
- After the change, free Bitnami images are limited to a hardened subset intended for development, available only on the `latest` tag (Source: [The New Stack](https://thenewstack.io/broadcom-ends-free-bitnami-images-forcing-users-to-find-alternatives/); [Docker blog](https://www.docker.com/blog/broadcoms-new-bitnami-restrictions-migrate-easily-with-docker/)).
- Older versioned images moved to the `bitnamilegacy` organization on Docker Hub and no longer receive updates (Source: [heise](https://heise.de/-10505540)).
- Bitnami Secure Images (BSI) is Broadcom's paid offering for the full catalog (Source: [Broadcom news](https://news.broadcom.com/app-dev/broadcom-introduces-bitnami-secure-images-for-production-ready-containerized-applications)).
- GitLab opened internal issues to check and remediate the impact of the Bitnami chart and image changes, which shows the change hit large users (Source: [GitLab issue 27125](https://gitlab.com/gitlab-com/gl-infra/production-engineering/-/issues/27125)).
- SRDP pins `bitnami/postgresql`, `bitnami/postgres-exporter` and `bitnami/os-shell` by digest because "Bitnami publishes only `latest`", and notes that Renovate does not track them [repo].
- SRDP uses `postgres:18-alpine` (Docker Official Image) in Compose and for setup jobs in the chart [repo].
- Background facts [prior knowledge, not re-fetched]: PostgreSQL is released under the PostgreSQL License (permissive, BSD/MIT-like) by the PostgreSQL Global Development Group, with a Core Team whose members work at several companies in Europe and North America; trademarks are held by the PostgreSQL Community Association of Canada; the `postgres` Docker Official Image is maintained in the `docker-library/postgres` GitHub repository under Docker's Official Images program; Bitnami was acquired by VMware in 2019, and VMware by Broadcom (US) in 2023.

### Inferences
- PostgreSQL itself scores high on license and governance; the risk sits in the packaging layer (Bitnami/Broadcom, Docker Hub).
- The Bitnami dependency is the most acute vendor-change risk in the SRDP Kubernetes path: free images get no version tags, digests must be bumped by hand, and Broadcom has already shown it will withdraw free distribution.
- Replacing the Bitnami subchart with an operator such as CloudNativePG (CNCF) or with the official `postgres` image would remove the Broadcom dependency; this is an inference and was not researched here.

### Gaps
- I did not verify the current location of PostgreSQL Core Team members.
- I did not check whether `charts.bitnami.com` still serves new chart versions in December 2026, or whether those charts moved to an OCI registry on Docker Hub.

## Q6. Zitadel (identity provider) and EU alternatives to Microsoft Entra ID

### Takeaway
Zitadel is built by a Swiss company (CAOS AG, St. Gallen) funded by US and Indian VC, and its core moved from Apache-2.0 to AGPL-3.0 with v3 in 2025.
Self-hosted Zitadel keeps identity data under the operator's control; Zitadel Cloud is SaaS from a Swiss entity.

### Cited Findings
- Zitadel is a branch of CAOS AG, founded in St. Gallen, Switzerland, in 2019 (Source: [Switzerland Global Enterprise](https://www.s-ge.com/en/article/news/20222-startups-zitadel)).
- Seed round of about $2.5M in June 2022 led by Nexus Venture Partners (Source: [Zitadel blog](https://zitadel.com/blog/fundraising-nexus); [Help Net Security](https://www.helpnetsecurity.com/2022/06/12/zitadel-funding/)).
- $9M Series A in November 2024 led by Nexus Venture Partners with Floodgate participating (Source: [PR Newswire](https://prnewswire.com/news-releases/zitadel-raises-9-million-series-a-to-advance-cloud-native-identity-infrastructure-302311461.html)).
- Total raised is reported inconsistently: $15.5M by CB Insights and EUR 11M by funding.tech.eu (Source: [CB Insights](https://www.cbinsights.com/company/zitadel/financials); [funding.tech.eu](https://funding.tech.eu/companies/6EC1DCA2-B4CD-4958-B6BC-119B9A66A334)).
- Starting with v3, the Zitadel core moved from Apache 2.0 to AGPL-3.0; the APIs, proto definitions, SDKs, Helm chart, examples and Terraform provider stayed Apache 2.0 (Source: [Zitadel blog, Apache to AGPL](https://zitadel.com/blog/apache-to-agpl); [Zitadel v3 announcement](https://zitadel.com/blog/zitadel-v3-announcement)).
- Zitadel says organisations that only use it as an identity platform are not affected; a commercial license is available for those who cannot accept AGPL (Source: [Zitadel license FAQ](https://zitadel.com/license-faq)).
- SRDP pulls the Zitadel chart from `charts.zitadel.com` and the login image from `ghcr.io/zitadel/zitadel-login` [repo].
- The CNCF TAG Security published a self-assessment of Keycloak (Source: [CNCF TAG Security](https://tag-security.cncf.io/community/assessments/projects/keycloak/self-assessment/)).
- Background facts [prior knowledge, not re-fetched]: Nexus Venture Partners operates from India and the US, and Floodgate is a US (Silicon Valley) fund; Keycloak is Apache-2.0, a CNCF incubating project since 2023, with Red Hat (IBM) as its main contributor; Microsoft Entra ID is a SaaS service of Microsoft Corporation (US), which makes it subject to the CLOUD Act and to FISA 702 as an electronic communication service provider.
- Microsoft told the French Senate in 2025 that it "cannot guarantee" that data would not be handed to US authorities (Source: [The Register, 25 July 2025](https://theregister.com/2025/07/25/microsoft_admits_it_cannot_guarantee)).

### Inferences
- Switzerland is outside the EU but has an EU adequacy decision, so Zitadel Cloud is closer to EU-sovereign than Entra; its US VC backing is a governance factor, not a legal-access factor.
- The AGPL move is a relicensing event in the past; it raised copyleft strength and did not close the source, but it shows that the company can and does change the license of new versions.
- Using Entra ID as the upstream identity source for Zitadel puts the authentication decision (who can log in) under a US SaaS, even when all data stays in self-hosted SRDP.

### Gaps
- I did not verify where Zitadel's maintainers sit or the bus factor of the repository.
- I did not check Zitadel telemetry defaults.

## Q7. oauth2-proxy

### Takeaway
oauth2-proxy is an MIT-licensed community project that joined the CNCF Sandbox in October 2025.
SRDP pulls its image from quay.io (Red Hat/IBM).

### Cited Findings
- OAuth2 Proxy was accepted to the CNCF on 2 October 2025 at the Sandbox maturity level (Source: [CNCF project page](https://www.cncf.io/projects/oauth2-proxy/)).
- The project README describes it as a CNCF Sandbox project and a reverse proxy that authenticates with Google, Azure, OpenID Connect and other providers (Source: [GitHub oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy)).
- SRDP uses `quay.io/oauth2-proxy/oauth2-proxy:v7.13.0` and the chart from `oauth2-proxy.github.io/manifests` [repo].
- Background facts [prior knowledge, not re-fetched]: oauth2-proxy is MIT-licensed; it began as a bitly project and has been community-maintained since 2020 by a small group of volunteer maintainers, some of them in Europe.

### Inferences
- The bus factor is the main risk; CNCF Sandbox status adds a neutral home and trademark custody, but Sandbox projects get little funding.

### Gaps
- I did not count active maintainers or their locations.

## Q8. Garage, MinIO, Ceph and SeaweedFS (S3-compatible object storage)

### Takeaway
Garage is the most EU-anchored component in the stack: a French association builds it, and EU public grants (NLnet, NGI) fund it.
MinIO's community edition went into maintenance mode in December 2025 and no longer ships binaries or images.

### Cited Findings
- Garage is built by Deuxfleurs, a French association (Source: [garagehq.deuxfleurs.fr](https://garagehq.deuxfleurs.fr/)).
- Garage received a new NLnet grant from the NGI0 Commons Fund starting April 2026, for reliability and performance, with extra funding from the Swiss State Secretariat for Education, Research and Innovation (SERI) (Source: [Garage blog, April 2026](https://garagehq.deuxfleurs.fr/blog/2026-04-performance-reliability/); [NLnet project page](https://nlnet.nl/project/Garage-Performance/)).
- Earlier NLnet funding covered S3 compatibility and the stability of the storage engine (Source: [NLnet Garage](https://nlnet.nl/project/Garage/)).
- An NGI POINTER grant funded three people full-time on Garage from October 2021 to September 2022 (Source: [NGI POINTER](https://ngi.eu/funded_solution/ngi-pointer-project-32/)).
- In 2024 Deuxfleurs wrote an open letter warning that NGI third-party funding was not renewed in the then-current EU programme (Source: [Garage open letter, July 2024](https://garagehq.deuxfleurs.fr/blog/2024-07-european-commission-letter/)).
- Garage's main repository is on the project's own Forgejo instance at `git.deuxfleurs.fr`, with a GitHub mirror (Source: [git.deuxfleurs.fr](https://git.deuxfleurs.fr/kaiyou/garage/src/commit/7c2037ba87ef4735efa2700d79c8a5782e30a55f/doc/book/src/intro.md); [GitHub mirror](https://github.com/deuxfleurs-org/garage)).
- SRDP uses `dxflrs/garage:v2.4.1` from Docker Hub [repo].
- MinIO stopped publishing free community Docker images in October 2025; sources give 15 or 23 October (Source: [Docker blog](https://www.docker.com/blog/minio-end-of-life-how-to-stay-patched-and-audit-ready-with-docker-els/); [It's FOSS](https://itsfoss.com/news/minio-moves-away-from-open-source/)).
- On 3 December 2025 MinIO put the community edition in maintenance mode: no new features or pull requests, and security fixes case by case (Source: [Linuxiac](https://linuxiac.com/minio-ends-active-development/); [InfoQ](https://infoq.com/news/2025/12/minio-s3-api-alternatives/)).
- The MinIO README says the community edition is distributed as source code only, with no pre-compiled binaries (Source: [It's FOSS](https://itsfoss.com/news/minio-moves-away-from-open-source/)).
- MinIO steers users to its paid AIStor product (Source: [Linuxiac](https://linuxiac.com/minio-ends-active-development/)).
- Background facts [prior knowledge, not re-fetched]: Garage is AGPL-3.0 and written in Rust; MinIO Inc. is a US company in Palo Alto backed by US VC (including Intel Capital and General Catalyst), and it relicensed from Apache-2.0 to AGPL-3.0 in 2021 and removed the admin console from the community edition in mid-2025; Ceph is LGPL-2.1/3.0, governed by the Ceph Foundation under the Linux Foundation, with IBM (after taking over Red Hat's storage team) as the largest contributor; SeaweedFS is Apache-2.0 and led by one main developer based in the US.

### Inferences
- Garage depends on public grant cycles and a small team, so bus factor and funding continuity are its main risks, while jurisdiction and governance score high.
- MinIO shows the full relicensing and community-withdrawal pattern that a sovereignty score should penalise, since a US company controlled the project end to end.
- SRDP pulls Garage from Docker Hub although the upstream lives on an EU Forgejo instance; a self-built image or an EU registry would close that gap.

### Gaps
- I did not verify Garage's current maintainer count or contributor locations.
- I did not verify the Ceph contributor breakdown or the SeaweedFS governance in this session.

## Q9. OpenTofu

### Takeaway
OpenTofu is the MPL-2.0 fork of Terraform, hosted by the Linux Foundation and accepted into the CNCF Sandbox in April 2025.
Its steering committee consists of companies that sell Terraform-adjacent services.

### Cited Findings
- OpenTofu was accepted to the CNCF on 23 April 2025 at the Sandbox maturity level (Source: [CNCF project page](https://www.cncf.io/projects/opentofu/); [heise](https://heise.de/-10367910)).
- The project's TSC summary names Igor Savchenko (Scalr Inc.), Roger Simms (Harness Inc.) and Roni Frantchi (env0) as steering committee members; the snapshot date is unclear (Source: [OpenTofu TSC_SUMMARY.md](https://github.com/opentofu/opentofu/blob/main/TSC_SUMMARY.md)).
- At launch, the committee had five seats with founding members from Gruntwork, Harness, Spacelift, Scalr and env0 (Source: [env0 blog](https://www.env0.com/blog/opentf-joins-the-linux-foundation-as-opentofu)).
- Background facts [prior knowledge, not re-fetched]: OpenTofu forked in 2023 after HashiCorp moved Terraform to the Business Source License (BSL 1.1); HashiCorp was acquired by IBM in 2025; OpenTofu providers are served by the OpenTofu registry, which mirrors provider releases hosted on GitHub.

### Inferences
- The MPL-2.0 license and LF/CNCF trademark custody make a BSL-style relicensing very unlikely, which is a direct contrast with Terraform.
- Most steering-committee companies are US or Israeli venture-backed vendors; this is a governance factor.
- SRDP's `deploy/opentofu/scaleway/` path depends on the Scaleway provider and on GitHub-hosted provider binaries.

### Gaps
- I did not check where OpenTofu's core maintainers are based.

## Q10. Code hosting, CI and registries: GitHub, GitHub Actions, ghcr.io, quay.io, Docker Hub, and EU alternatives

### Takeaway
GitHub, ghcr.io and GitHub Actions belong to Microsoft (US), quay.io to Red Hat (IBM, US), and Docker Hub to Docker Inc. (US); all are SaaS and subject to US law.
Codeberg (German non-profit) with Forgejo, self-managed GitLab CE, and Harbor are the self-hostable or EU options.

### Cited Findings
- Codeberg is a German version-control service for open-source projects, hosted in the EU by IN-Berlin (Source: [european-alternatives.eu Codeberg](https://european-alternatives.eu/product/codeberg)).
- Forgejo is listed as self-hosted open source on european-alternatives.eu (Source: [european-alternatives.eu Forgejo](https://european-alternatives.eu/product/forgejo)).
- Microsoft said in 2025 that it cannot guarantee that EU customer data would not be disclosed to US authorities (Source: [The Register, 25 July 2025](https://theregister.com/2025/07/25/microsoft_admits_it_cannot_guarantee)).
- SRDP publishes its platform and example images to ghcr.io via `.github/workflows/images.yml`, and three of its subchart repositories are GitHub Pages [repo, AGENTS.md and Chart.yaml].
- Background facts [prior knowledge, not re-fetched]: GitHub has been owned by Microsoft since 2018; quay.io is operated by Red Hat, owned by IBM since 2019; Codeberg e.V. is a registered non-profit association in Berlin; Forgejo is a soft fork of Gitea, hosted by Codeberg e.V., and moved to GPLv3+ in 2024; GitLab Inc. is a US company listed on Nasdaq, and GitLab CE is MIT-licensed while EE is source-available under a proprietary license; Harbor is an Apache-2.0 CNCF graduated registry that VMware started, so its original sponsor is now Broadcom.

### Inferences
- For SRDP, the code-hosting question is mainly supply-chain and availability risk, because the repository holds code and synthetic data only; the risk would change if customer data or secrets passed through GitHub Actions runners.
- A self-hosted Harbor or Forgejo registry mirror in the EU would remove the runtime dependency on ghcr.io, quay.io and Docker Hub during deploys.

### Gaps
- I did not verify Codeberg's CI capacity (Forgejo Actions or Woodpecker) or its container registry limits.
- I did not check whether GitLab.com offers an EU data-residency option in 2026.

## Q11. Hosting: OVHcloud and Scaleway (SecNumCloud and exposure to non-EU law)

### Takeaway
OVHcloud holds three SecNumCloud qualifications as of September 2026; Scaleway is still "undergoing qualification" in December 2026.
OVHcloud's US subsidiary is subject to the CLOUD Act, and a 2025 Canadian case shows that foreign subsidiaries can be a route for data demands.

### Cited Findings
- OVHcloud's SNC Cloud Platform obtained SecNumCloud qualification from ANSSI, its third qualified offer after Bare Metal Pod and VMware on OVHcloud (dated September 2026) (Source: [OVHcloud press release](https://corporate.ovhcloud.com/en/newsroom/news/ovhcloud-obtains-secnumcloud-qualification-snc-cloud-platform/)).
- ANSSI lists Scaleway's infrastructure and platform offer as undergoing qualification, not as qualified (dated December 2026) (Source: [Channel Insider, Dec 2026](https://www.channelinsider.com/infrastructure/news-france-sovereign-cloud-winners-partner-quotes-emea/)).
- Scaleway's own page says it is HDS-certified and undergoing SecNumCloud qualification, aiming first at a fully qualified region in France (Source: [Scaleway SecNumCloud page](https://www.scaleway.com/en/security-and-compliance/secnumcloud/)).
- ANSSI's list of offers under evaluation is separate from its list of granted qualifications (Source: [Channel Insider](https://www.channelinsider.com/infrastructure/news-france-sovereign-cloud-winners-partner-quotes-emea/)).
- On 7 December 2026 France named projects led by OVHcloud, Cloud Temple and Scaleway as winners of EUR 75M combined France 2030 support for secure cloud and AI services (Source: [Channel Insider](https://www.channelinsider.com/infrastructure/news-france-sovereign-cloud-winners-partner-quotes-emea/)).
- Managed Kubernetes (OVHcloud MKS, Scaleway Kapsule) sits outside SecNumCloud according to one vendor blog (Source: [Qovery blog](https://www.qovery.com/blog/numspot-ovhcloud-scaleway-secnumcloud-sovereign-cloud-comparison)).
- Scaleway was selected by the European Commission to deliver a sovereign public cloud and AI platform to EU institutions, and reached SEAL-3 in that procurement (Source: [Scaleway news](https://www.scaleway.com/en/news/scaleway-selected-by-the-european-commission-to-deliver-a-sovereign-public-cloud-and-ai-platform-to-eu-institutions/); [European Commission](https://commission.europa.eu/news-and-media/news/commission-advances-cloud-sovereignty-through-strategic-procurement-2026-04-17_en)).
- OVH US, a separate US entity, says it will honor lawful US requests, which may extend to data stored outside the US (Source: [OVH US CLOUD Act FAQ](https://us.ovhcloud.com/legal/faqs/cloud-act/)).
- In a 2025 Canadian case, the RCMP sought disclosure through OVH's Canadian subsidiary instead of the Canada-France mutual legal assistance treaty (Source: [The Register, 27 Nov 2025](https://www.theregister.com/2025/11/27/canada_court_ovh)).
- Background facts [prior knowledge, not re-fetched]: OVH Groupe SA is listed on Euronext Paris and controlled by the Klaba family, with HQ in Roubaix, France; Scaleway SAS is a subsidiary of the French Iliad group (Xavier Niel), with HQ in Paris; SecNumCloud 3.2 requires immunity from non-EU law, which includes limits on non-EU shareholding.

### Inferences
- For SRDP on Scaleway (the repository has a `deploy/opentofu/scaleway/` path), the jurisdiction is French and EU, but the specific services used (Kapsule, Object Storage) are not SecNumCloud-qualified as of December 2026.
- OVHcloud's US exposure is limited to its US entity in its own account, but the Canadian case shows that a subsidiary structure is not a full legal firewall.

### Gaps
- I found no source on Scaleway's or Iliad's non-EU subsidiaries and their CLOUD Act exposure.
- I did not consult the ANSSI qualification list directly; the status rests on company and press sources.
- The full text of the Canadian court order was not read, because The Register redirected to a paywall gateway.

## Q12. Cross-cutting: self-hosted code versus SaaS exposure

### Takeaway
For SRDP, almost every component runs self-hosted, so CLOUD Act and FISA 702 data-access risk only arises through SaaS in the path: Entra ID (if used upstream), the GitHub, quay.io, Docker Hub and dhi.io registries (no customer data), and the hosting provider.
The dominant sovereignty risk for the code itself is supply chain and governance, as Bitnami and MinIO showed in 2025.

### Cited Findings
- Broadcom's Bitnami cut (2025) and MinIO's withdrawal of images and binaries (2025) are two documented cases in which a single US company withdrew free distribution of widely used open-source components (Source: [heise](https://heise.de/-10505540); [Linuxiac](https://linuxiac.com/minio-ends-active-development/)).
- Zitadel (2025) and MinIO (2021, prior knowledge) relicensed to AGPL, while HashiCorp moved Terraform to BSL (2023, prior knowledge), which led to OpenTofu (Source: [Zitadel blog](https://zitadel.com/blog/apache-to-agpl); [env0 blog](https://www.env0.com/blog/opentf-joins-the-linux-foundation-as-opentofu)).
- Traefik phones home by default through `checkNewVersion` (Source: [Traefik docs](https://doc.traefik.io/traefik/contributing/data-collection/)).
- `dhi.io` requires an authenticated pull with a Docker account (Source: [docs.docker.com/dhi](https://docs.docker.com/dhi/)).

### Inferences
- A practical ranking by supply-chain sovereignty for SRDP, from strongest to weakest, could be: Garage and PostgreSQL code (EU or neutral community), then Traefik (French company), then Kubernetes, Helm, OpenTofu and oauth2-proxy (US foundation, permissive or weak-copyleft license), then Zitadel (Swiss company with US VC and a past relicense), then Docker/DHI and the Bitnami images (US companies controlling distribution).
- The cheapest mitigation across all components is a self-hosted EU registry and chart mirror, because it removes the runtime dependency on Docker Hub, ghcr.io, quay.io, dhi.io and GitHub Pages without changing any component.

### Gaps
- No eusovereigntyscore.eu scores were retrieved, so this ranking is not calibrated to that site.
