# Integration layer options for a sovereign hogeschool data platform (SRDP, De Haagse Hogeschool)

Research date is 2026-12-20.
Facts marked "(unverified)" come from the researcher's background knowledge up to mid 2026 and were not re-checked against a source in this session.
The report writer should treat them as leads, or move them to a caveat.
Each citation follows its claim after a hyphen, because the repo hooks block em dashes.

## Q1. What is the most sovereign realistic stack for API management, integration flows, eventing and CDC, and how does it connect to SRDP?

### Takeaway
The most sovereign realistic stack reuses what SRDP already runs and adds only foundation-governed or EU-owned parts.
That means Traefik (French vendor, OSS) or Envoy Gateway (CNCF) at the edge, Gravitee CE (France) only if a developer portal and API productisation are needed, Dagster plus dlt for batch integration, Apache Camel (Apache Software Foundation) for message-level integration flows, NATS JetStream (CNCF, trademark now with the Linux Foundation) for eventing, and Debezium (Commonhaus Foundation) for real CDC.
Every one of these is self-hostable on Kubernetes and Compose, and each can validate OIDC tokens from Zitadel, which in turn federates Entra ID.

### Cited Findings

#### API management / gateway
- Kong reportedly stopped publishing prebuilt OSS container images from Gateway 3.10 (released 27 March 2025). Users found no 3.10 OSS image on Docker Hub or Cloudsmith and no OSS release branch, and a Reddit comment attributed to a Kong employee called OSS "dead". This is community evidence; no official Kong statement was found. - [GitHub discussion Kong/kong #14405](https://github.com/Kong/kong/discussions/14405); [Kong forum: Is open source support for Kong ceased](https://discuss.konghq.com/t/is-opensource-support-for-kong-ceased/13529); [Kong forum: KIC Helm charts don't upgrade above 3.9](https://discuss.konghq.com/t/kic-helm-charts-dont-upgrade-gateway-above-version-3-9/13895)
- Kong ships OSS and Enterprise as separate editions, with Enterprise as a superset and several features marked Enterprise-only. - [Kong Gateway 3.7 announcement](https://konghq.com/blog/product-releases/kong-gateway-3-7); [Kong 3.4 Enterprise and Konnect](https://www.konghq.com/blog/product-releases/gateway-3-4-enterprise-and-konnect)
- Gravitee was founded in Lille, France, in 2014, and is an open source API platform. - [Gravitee funding coverage, Silicon Canals / EU-Startups](https://www.eu-startups.com/2021/07/french-open-source-api-management-platform-gravitee-io-scores-e9-3-million-in-fresh-funding/)
- Gravitee funding history: an $11M Series A in 2021 (AlbionVC, Oxx), a $30M Series B in 2022 led by Riverside Acceleration Capital (US) with Kreos, AlbionVC and Oxx, and a $60M Series C in 2025 led by Sixth Street Growth (US). Total funding exceeds $125M. - [VentureBeat 2021](https://venturebeat.com/2021/07/21/open-source-api-management-platform-gravitee-raises-11m/); [SiliconANGLE 2022](https://siliconangle.com/2022/09/08/api-management-software-provider-gravitee-io-raises-30m-funding/); [Dealroom: Gravitee raises $60M](https://app.dealroom.co/news/feed/gravitee-raises-60m-for-api-management); [AlbionVC on the Series C](https://albion.vc/spotlight/perspectives/why-we-invested-in-gravitee-seriesc/)
- WSO2 (API Manager, Micro Integrator, Identity Server) was acquired by EQT, through its Private Capital Asia unit (BPEA Fund VIII), in a deal announced 3 May 2024 and completed in August 2024. TechCrunch reported a value of more than $600M. Founder Sanjiva Weerawarana stayed CEO. - [WSO2 news: EQT completes acquisition](https://wso2.com/about/news/eqt-completes-acquisition-of-wso2/); [EQT press release](https://eqtgroup.com/news/eqt-to-acquire-wso2-a-leading-global-provider-of-digital-transformation-technologies-2024-05-03); [TechCrunch](https://techcrunch.com/2024/05/03/eqt-snaps-up-enterprise-software-company-wso2-for-more-than-600m)

#### Integration flows / iPaaS
- n8n GmbH (Berlin) raised a $180M Series C on 9 October 2025 at a $2.5B valuation. Accel led the round, with Meritech, Redpoint, Evantic, Visionaries Club and NVIDIA's NVentures. Existing investors Sequoia, Felicis, Highland Europe and HV Capital took part, as did Deutsche Telekom's T.Capital. Total funding is $240M. - [n8n blog: Series C](https://blog.n8n.io/series-c/); [tech.eu](https://tech.eu/2025/10/09/hyped-ai-business-automation-startup-n8n-raises-180m-valuing-it-at-2bn/); [Osborne Clarke](https://www.osborneclarke.com/news/osborne-clarke-advises-investors-n8n-gmbhs-unicorn-funding-round-over-usd-180-million); [Sifted](https://sifted.eu/articles/n8n-hits-2-5bn-valuation)
- Red Hat's build of Apache Camel K reached end of life on 30 June 2025. Red Hat points users to the Red Hat build of Apache Camel (Camel Quarkus) with a migration guide. - [Red Hat: Retirement of the Red Hat Camel K product](https://access.redhat.com/articles/7083689); [Red Hat Developers Camel digest Q3 2024](https://developers.redhat.com/index%2ephp/blog/2024/10/16/camel-integration-quarterly-digest-q3-2024)
- The Red Hat Camel integration product team moved to IBM on 1 July 2025. - [Red Hat Developers Camel digest Q2 2025](https://developers.redhat.com/blog/2025/07/23/camel-integration-quarterly-digest-q2-2025)
- Kaoto (the visual Camel route designer) is backward compatible with Red Hat build of Apache Camel 4.0 and 4.4. - [Red Hat Developers Camel digest Q2 2025](https://developers.redhat.com/blog/2025/07/23/camel-integration-quarterly-digest-q2-2025)
- Redpanda acquired Benthos in May 2024 and renamed it Redpanda Connect. - [Redpanda press release](https://redpanda.com/press/redpanda-acquires-benthos); [BusinessWire](https://www.businesswire.com/news/home/20240530590089/en)
- Redpanda says 99%+ of Redpanda Connect connectors stay Apache 2.0. A small set of "enterprise" connectors needs a paid licence, and a separate `redpanda-connect-community` binary cannot run enterprise components at all. - [Redpanda blog: Redpanda Connect](https://redpanda.com/blog/redpanda-connect); [Redpanda Connect licensing docs](https://docs.redpanda.com/redpanda-connect/get-started/licensing)
- The original Benthos code also survives as a community fork under the build-trust GitHub organisation. - [github.com/build-trust/benthos](https://github.com/build-trust/benthos)

#### Eventing
- Synadia (the company behind NATS) tried in April 2025 to take NATS back from the CNCF and to release future versions under the Business Source License (BSL). - [CNCF blog, 24 April 2025](https://cncf.io/blog/2025/04/24/protecting-nats-and-the-integrity-of-open-source); [The New Stack](https://thenewstack.io/synadia-attempts-to-reclaim-nats-back-from-cncf/); [The Register](https://www.theregister.com/2025/04/28/cncf_synadia_nats_dispute/)
- On 1 May 2025 CNCF and Synadia announced an agreement. Synadia assigns its two NATS trademark registrations to the Linux Foundation, and NATS stays in the CNCF with the domain and GitHub repositories under CNCF control. - [CNCF announcement](https://www.cncf.io/announcements/2025/05/01/cncf-and-synadia-align-on-securing-the-future-of-the-nats-io-project/); [The New Stack](https://thenewstack.io/cncf-and-synadia-reach-an-agreement-on-nats/); [The Register](https://theregister.com/2025/05/02/cncf_synadia_nats)

#### CDC
- Debezium moved its governance from Red Hat to the Commonhaus Foundation around December 2024 / early 2025. Red Hat had been the exclusive sponsor since 2015 and remains an active contributor. - [InfoQ, February 2025](https://www.infoq.com/news/2025/02/debezium-joins-commonhaus); [Gunnar Morling: Thoughts on moving Debezium to Commonhaus](https://www.morling.dev/blog/thoughts-on-moving-debezium-to-commonhaus-foundation/)
- Debezium moved its issue tracking from Red Hat Jira to GitHub Issues from December 2025, and requires DCO sign-off on all commits from January 2026. - [Debezium mailing list: moving issue tracking to GitHub](https://groups.google.com/g/debezium/c/I5XHOFmHdN0); [Debezium mailing list: contribution requirements](https://groups.google.com/g/debezium/c/lSLx1EeFx3g)
- Airbyte's connectors and most public repositories are under the Elastic License 2.0 (ELv2), with only the protocol repository under MIT. Airbyte Cloud and Enterprise are proprietary. ELv2 forbids offering the software as a managed service, but allows using Airbyte to bring data into your own analytics platform. - [Airbyte license FAQ](https://docs.airbyte.com/developer-guides/licenses/license-faq); [Airbyte blog: move to ELv2](https://airbyte.com/blog/move-to-elv2)

### Inferences
- A "sovereign realistic stack" for De Haagse Hogeschool can be drawn as follows. Each layer connects to SRDP in a specific way.
  - **Edge / gateway.** Keep Traefik as the ingress (already in SRDP). Add Envoy Gateway or Apache APISIX only if Gateway API policy features are missing. Add Gravitee CE only if there is a real demand for an API developer portal, subscriptions and API keys for third parties. All three validate JWTs from Zitadel's OIDC issuer, and Zitadel brokers Entra ID.
  - **Integration flows.** Use Dagster plus dlt for all scheduled and bulk flows between HR, SIS and finance and the data platform. Use Apache Camel (Camel Quarkus or Camel JBang, designed in Kaoto) for message-level, near-real-time system-to-system flows such as "new employee in HR leads to an account in system X". Camel is Apache governed, so the end of the Red Hat Camel K product does not affect the upstream project. The loss of the Red Hat product is a support issue only.
  - **Eventing.** NATS JetStream is now safe on governance grounds after the May 2025 settlement. It is far lighter to run on Compose than Kafka. Kafka via Strimzi is the alternative when Debezium is run through Kafka Connect.
  - **CDC.** Debezium Server can publish change events straight to NATS JetStream without Kafka (unverified, see Gaps). That combination gives the platform real CDC without adding a Kafka cluster. dlt incremental loading with a cursor column (the current "mutation date" simulation) stays the default for sources that offer no log access, which is typical for SaaS HR and finance.
- n8n is a German GmbH, but its cap table is dominated by US investors (Accel, Sequoia, Redpoint, Meritech, NVIDIA). Its Sustainable Use License is fair-code and not OSI open source. Its sovereignty score is therefore "EU entity, US capital, non-OSI licence". It fits as a citizen-developer automation tool. It does not fit as the institutional integration backbone.
- Gravitee is French by origin, but its last two rounds were led by US investors (Riverside Acceleration Capital, Sixth Street Growth). The CE edition is Apache 2.0 (unverified), so the code remains forkable whatever happens to ownership.
- WSO2 is now owned by EQT, which is a Swedish investment firm. That makes WSO2's ultimate owner EU based, although the engineering centre is in Sri Lanka and the US. WSO2 products are Apache 2.0, but timely security updates come through paid subscription (unverified).
- Kong OSS should be treated as de facto discontinued for new deployments from 3.10, unless Kong states otherwise. This makes Kong a weak candidate for a sovereign stack.
- Redpanda Connect is mostly Apache 2.0, but the vendor (Redpanda Data, US) controls which connectors become "enterprise". Using the community binary or the build-trust Benthos fork avoids the licence trap.
- Airbyte's ELv2 licence allows the internal use case, but it is source-available and not OSI open source. dlt (Apache 2.0, dltHub GmbH in Berlin, unverified) already covers the same ground inside SRDP and fits Python and Dagster natively.

### Gaps
- Whether Debezium Server has a maintained NATS JetStream sink in the current release was not verified this session. It existed in Debezium 2.x as `debezium-server-nats-jetstream` (unverified).
- No official Kong statement on the OSS image policy was found. Only community reports exist.
- The following facts were not verified this session and should be checked before publication (all unverified):
  - Apache APISIX is an ASF top-level project under Apache 2.0. Its main commercial backer API7.ai has its origin in China (Shenzhen/Zhuhai). That matters for the "who maintains it" side of a sovereignty assessment, but the code is ASF governed.
  - Tyk Technologies is headquartered in London (UK, outside the EU, adequacy decision in place). Tyk Gateway is MPL 2.0, and the dashboard and portal are proprietary.
  - KrakenD is a Spanish company (Barcelona). KrakenD CE is Apache 2.0, and its core framework, Lura, is a Linux Foundation project.
  - Envoy Gateway is a CNCF project under the Envoy umbrella (graduated), Apache 2.0, with no single vendor owner.
  - Traefik Labs is headquartered in Lyon, France. Traefik Proxy is MIT. Traefik Hub (API management, portal) is commercial and proprietary.
  - Frends is a Finnish iPaaS vendor (Frends Oy, Helsinki), proprietary, with a hybrid agent model that allows on-premise execution.
  - Alumio is a Dutch iPaaS (Eindhoven), proprietary SaaS, mainly focused on e-commerce.
  - Yenlo is a Dutch WSO2 integration partner and part of the Conclusion group.
  - Apache NiFi and Apache Hop are ASF projects under Apache 2.0. Hop has its origin in the Pentaho Kettle fork led by Belgian contributors (know.bi / Lean With Data).
  - Node-RED is an OpenJS Foundation project under Apache 2.0.
  - Conduit (by Meroxa, US) is Apache 2.0.
  - Apache Pulsar and ActiveMQ Artemis are ASF projects under Apache 2.0.
  - Strimzi is a CNCF incubating project for running Kafka on Kubernetes.
  - Redpanda (the broker) is under BSL 1.1, with a change to Apache 2.0 after four years per release. Redpanda Data is a US company.
  - PeerDB was acquired by ClickHouse Inc. (US) in 2024 and is mainly targeted at Postgres to ClickHouse replication.
  - Fivetran (US) and Azure Data Factory (Microsoft, US) are proprietary SaaS. Both fall under the US CLOUD Act.
- Telemetry defaults were not checked per product. n8n, Airbyte, Kong and Gravitee are known to send anonymous usage telemetry by default with an opt-out (unverified).

## Q2. Which options overlap with what SRDP already has, so that no new component is needed?

### Takeaway
SRDP already covers the gateway role (Traefik plus oauth2-proxy plus Zitadel), batch integration and incremental CDC simulation (Dagster plus dlt), lineage (Marquez / OpenLineage) and the education API facade (FastAPI in OOAPI/OEAPI v6 shape).
The genuinely missing roles are a message broker for events (NATS, already planned as a stretch), log-based CDC for sources that allow it (Debezium), and possibly a lightweight message-level integration engine (Camel) for real-time system-to-system flows.
A full iPaaS or a full API management suite is not needed for the demo scope.

### Cited Findings
- SURFeduhub is a gateway where each institution runs its own OEAPI endpoint as data provider. Applications such as eduXchange and Agora are data consumers. SURFeduhub only passes data on and does not store it, and access is governed by contracts between institution and application. - [SURF and EUNIS slide deck "Scaling Education the NREN Way", TNC26, June 2026](https://indico.geant.org/event/6/contributions/588/attachments/478/1183/20260609%20-%20A%20Federated%20approach%20to%20course%20data.pdf)
- SURF advises that developers who know the OOAPI standard can connect a service to SURFeduhub within about one month of work. - [SURFeduhub wiki (via search snippet; page requires JavaScript)](https://wiki.surfnet.nl/display/SURFeduhub/SURFeduhub)
- n8n, Redpanda Connect and Airbyte each sit on licences with vendor control (Sustainable Use License, Redpanda enterprise gating, ELv2). - [Redpanda Connect licensing](https://docs.redpanda.com/redpanda-connect/get-started/licensing); [Airbyte license FAQ](https://docs.airbyte.com/developer-guides/licenses/license-faq)

### Inferences
- **Traefik as gateway.** Traefik already does routing, TLS, rate limiting and forward-auth to oauth2-proxy in SRDP. A JWT validation middleware or oauth2-proxy in bearer mode covers machine-to-machine OAuth2 client credentials from Zitadel. A separate API gateway adds value only for a developer portal, per-consumer API keys and quotas, or monetisation. A hogeschool needs none of these for internal consumers, and SURFeduhub handles external education consumers.
- **Dagster plus dlt as batch integration.** dlt already provides incremental loading with cursor columns and merge/upsert. That matches the current "mutation date" CDC simulation. Dagster sensors can also react to events, for example a NATS message or a new file. Together they replace the batch half of an iPaaS (scheduled extract, transform, load between HR, SIS, finance and the warehouse). Dagster already emits OpenLineage to Marquez, which no iPaaS in the list does natively.
- **FastAPI as API product.** The OOAPI/OEAPI v6 facade in FastAPI is the institution's "OEAPI endpoint as data provider" in SURFeduhub terms. That means the education-facing API management role is filled by SURFeduhub, and SRDP only needs to expose a conformant endpoint with OAuth2 client credentials.
- **Where SRDP would stop.** Dagster is not designed for low-latency, per-message routing with retries per record and request/reply. That is where Camel or a broker-based consumer service fits. Reverse ETL (writing back into the SIS or HR system) is possible with Dagster but is better handled as event-driven Camel routes or small FastAPI services, for auditability per message.
- **Eventing.** NATS JetStream can also act as the Dagster sensor trigger and as a transport for Debezium events. One broker therefore serves both eventing and CDC, which keeps the Compose and Kubernetes footprint small, in line with the AGENTS.md rule that both targets must stay equal.

### Gaps
- No source was found that compares Traefik's built-in JWT/OIDC middleware capabilities in the OSS edition with Traefik Hub. The exact feature split (for example whether a JWT plugin is OSS) should be checked against Traefik docs (unverified).
- Whether dlt has a native Debezium or NATS source was not checked.

## Q3. What does the Dutch education sector already provide that the integration layer should reuse?

### Takeaway
SURFeduhub (the OOAPI/OEAPI gateway behind eduXchange) is the sector's shared API exchange for education data, and it is now being federated with Finland and Spain into a European eduhub.
Edu-V is a separate agreement framework with a quality mark for the learning-materials domain in primary, secondary and vocational education. It is less relevant for a hogeschool.
OOAPI is also the standard for the MBO testing chain (OKE), where SIS vendors such as CACI (Osiris) and Oracle/DEUG (PeopleSoft) participate.
No source was found showing a SURF or Npuls service that replaces a general-purpose iPaaS.

### Cited Findings
- SURFeduhub is a gateway for sharing educational data based on the OEAPI standard. Each institution has its own OEAPI endpoint and acts as data provider. Applications request data via SURFeduhub based on contract and trust. Data is passed on and not stored. Named consumers are eduXchange and Agora, and the European alliances FOREU4All and EuroTeQ use it for course catalogues and enrolment. - [SURF / EUNIS TNC26 slides, 9 June 2026](https://indico.geant.org/event/6/contributions/588/attachments/478/1183/20260609%20-%20A%20Federated%20approach%20to%20course%20data.pdf)
- SURF is adding an "address service" (a phone book for all OEAPI endpoints) and a "federation service" (propagation of contracts and trust), modelled on eduroam and eduGAIN. A live pilot with Finland, the Netherlands and Spain was "validating the API connections and data flow between hubs" in June 2026. - [SURF / EUNIS TNC26 slides, 9 June 2026](https://indico.geant.org/event/6/contributions/588/attachments/478/1183/20260609%20-%20A%20Federated%20approach%20to%20course%20data.pdf)
- SURF announced an upgraded OOAPI version that adds automation of testing and examination logistics. It was piloted in MBO and other institutions can now use it. - [SURFmarket mailing](https://surfmarket.m8.mailplus.nl/archief/mailing-2622548.html)
- The OKE MBO test-administration specification (v1.0, 18 September 2024) standardises data exchange between student information systems and examination platforms with OOAPI. Named system vendors are CACI (Osiris), Paragin (RemindoToets), DEUG/Oracle (PeopleSoft), Topicus (EduArte), Visma Advitrae (Xedule) and Xebic (OnTrack). - [OKE MBO-toetsafname specs v1.0](https://netwerkexamineringdigitalisering.github.io/NED-OOAPI/doc/documents/OKE%20MBO-toetsafname%20specs%20v1.0_20240918(definitief).pdf)
- In the NED-OOAPI flow the SIS supplies offerings and associations to the exam platform with PUT and PATCH calls, for example to cancel an enrolment. - [NED-OOAPI technical reference](https://netwerkexamineringdigitalisering.github.io/NED-OOAPI/doc/technical-reference.html)
- PeopleSoft Campus Solutions uses the PeopleSoft Integration Broker to exchange messages with Studielink. - [Oracle PeopleSoft Studielink documentation](https://docs.oracle.com/cd/E17221_01/cs9pbr2/eng/psbooks/lsad/htm/lsad24.htm)
- Stichting Edu-V manages an agreement framework (afsprakenstelsel) that serves as a norm framework for a more efficient, safe and reliable digital learning-materials infrastructure in po, vo, (v)so and mbo. Suppliers can earn a quality mark, and 27 new marks were awarded to 22 suppliers (May 2025). Edu-V publishes API specifications such as Consent, DPA, Notifications, Students, Employees and Education API. - [VO-raad: 27 nieuwe Edu-V keurmerken](https://www.vo-raad.nl/nieuws/27-nieuwe-edu-v-keurmerken-uitgereikt); [Dutch IT Channel, 19 May 2025](https://www.dutchitchannel.nl/news/631231/onderwijssector-bundelt-krachten-voor-veiliger-delen-leerlingdata-met-nieuw-keurmerk-edu-v); [Edu-V Confluence](https://edu-v.atlassian.net/wiki/x/WIBGAQ)
- DUO publishes Edukoppeling implementation guidance and a programme of requirements for RIO. A DUO tender names "OnderwijsAPI V2.0 OOAPI koppelingen" as an exchange form. - [DUO: implementatie Edukoppeling](https://duo.nl/zakelijk/images/implementatie-edukoppeling.pdf); [DUO: programma van eisen RIO](https://www.duo.nl/zakelijk/images/programma-van-eisen-rio.pdf); [TenderNed publication](https://www.tenderned.nl/papi/tenderned-rs-tns/v2/publicaties/396670/documenten/13083638/content)
- Tools4ever publishes HelloID connectors for CACI Osiris as a source and as a target, which is the usual identity-provisioning route at Dutch institutions. - [HelloID-Conn-Prov-Source-Caci-Osiris](https://github.com/Tools4everBV/HelloID-Conn-Prov-Source-Caci-Osiris)
- eMagiz is a Dutch low-code iPaaS with roots in the Cape Groep in Enschede. Public cases are PostNL, Eneco, TVM and BAM, and no hogeschool customer was found. - [Dutch IT Channel interview with eMagiz](https://www.dutchitchannel.nl/news/181908/emagiz-we-willen-integratie-eenvoudig-en-toegankelijk-maken); [Computable on Eneco](https://computable.nl/2020/01/31/handelstak-eneco-neemt-met-emagiz-afscheid-van-legacy); [eMagiz docs](https://docs.emagiz.com/bin/view/Main/eMagiz%20Academy/Fundamentals/fundamental-emagiz-introduction/)
- A search for eMagiz at hogescholen found only a Saxion case with a different integration vendor (Enable U). - [search result summary; Saxion case not opened]

### Inferences
- The SRDP FastAPI OOAPI/OEAPI v6 endpoint is exactly the artefact SURFeduhub expects from a data provider. Registering it with SURFeduhub gives eduXchange, alliance catalogues and (from the federation pilot) European consumers access without a commercial API management product.
- For an institution in a European alliance, the eduhub federation means the OEAPI endpoint becomes part of a European exchange. That is a strong argument to keep the API in OEAPI v6 shape and to treat SURFeduhub as the external API management layer.
- Edu-V targets po, vo, so and mbo learning materials. It is relevant to De Haagse Hogeschool only through suppliers that also serve mbo, so it is a low priority for this platform.
- SIS-side integration in the sector already runs on OOAPI for MBO exams (Osiris, PeopleSoft, EduArte). The same vendors are likely to expose OOAPI for hbo use cases over time, which reduces the need for custom iPaaS connectors to the SIS.
- Edukoppeling and Digikoppeling are the government-facing standards (DUO, RIO). They use WUS/SOAP and ebMS (unverified). A message-level integration engine such as Camel handles these protocols. Dagster and dlt do not handle them natively, which is one concrete argument for adding Camel.

### Gaps
- The SURFeduhub wiki and the SURF service page could not be read (the wiki requires JavaScript). Pricing, the exact OEAPI version supported, the auth model (OAuth2 client credentials, unverified) and the current list of connected hogescholen are therefore unconfirmed.
- No source was found on which iPaaS Dutch hogescholen actually run. Background knowledge suggests that Azure Integration Services (Logic Apps, Service Bus, API Management) and SAP or Oracle middleware are common, and that some institutions use WSO2 through Yenlo or Frends (unverified). A TenderNed search on "integratieplatform hogeschool" would settle this.
- No Npuls integration service that replaces a commercial iPaaS was found. Npuls focuses on programmes such as data and AI, not on a shared integration platform (unverified).
- Whether CACI Osiris or Oracle PeopleSoft Campus Solutions offer OOAPI v5/v6 endpoints for hbo (beyond the MBO exam flow) was not verified.

## Q4. Per-role option overview with sovereignty profile and fit (summary table for the report writer)

### Takeaway
Foundation-governed projects (ASF, CNCF, Commonhaus, Linux Foundation, OpenJS) score highest on sovereignty because no single vendor can relicense them.
EU-headquartered vendors with open source cores (Traefik Labs, Gravitee, KrakenD, Frends) score next, with the caveat of US capital in several cases.
US hyperscaler and US iPaaS options (Azure Integration Services, MuleSoft, Boomi, Fivetran) score lowest because of the US CLOUD Act and proprietary lock-in.

### Cited Findings
- NATS trademark is assigned to the Linux Foundation and the project stays in the CNCF. - [CNCF announcement, 1 May 2025](https://www.cncf.io/announcements/2025/05/01/cncf-and-synadia-align-on-securing-the-future-of-the-nats-io-project/)
- Debezium is governed by the Commonhaus Foundation. - [InfoQ](https://www.infoq.com/news/2025/02/debezium-joins-commonhaus)
- Broadcom changed the RabbitMQ community support policy in May 2024. Only the latest minor series of the latest major version gets community patches, and the Broadcom core team has no obligation to answer community issues. - [RabbitMQ blog, 31 May 2024](https://www.rabbitmq.com/blog/2024/05/31/new-community-support-policy)
- From RabbitMQ 4.1.0 (April 2025), further 4.0.x patch releases are only available to paying customers via the Broadcom portal. The versions page lists end of community support for 4.1.x on 31 January 2026 and for 4.2 on 31 July 2026. - [RabbitMQ 4.1.0 release blog](https://www.rabbitmq.com/blog/2025/04/15/rabbitmq-4.1.0-is-released); [RabbitMQ versions page](https://www.rabbitmq.com/docs/versions)
- Broadcom's knowledge base and the RabbitMQ versions page disagree on the 4.0.x end-of-service date (31 March 2026 against 30 September 2026). - [Broadcom KB 400979](https://knowledge.broadcom.com/external/article/400979/rabbitmq-40x-end-of-service-date-and-upg.html); [RabbitMQ versions page](https://www.rabbitmq.com/docs/versions)

### Inferences
Scores are the researcher's judgement on a 1 to 5 scale (5 is most sovereign), based on the cited findings plus the unverified items listed in the Gaps of Q1.

| Role | Option | Entity / HQ | Licence and governance | Sovereignty | Fit with SRDP |
|:---|:---|:---|:---|:---|:---|
| Gateway | Traefik Proxy | Traefik Labs, France | MIT, vendor-led | 4 | Already in SRDP |
| Gateway | Envoy Gateway | CNCF | Apache 2.0, foundation | 5 | Good, Gateway API native |
| Gateway | Apache APISIX | ASF (API7.ai, China, main backer) | Apache 2.0, foundation | 4 | Good, more moving parts (etcd) |
| API mgmt | Gravitee CE | Gravitee, France (US-led later rounds) | Apache 2.0 CE plus EE | 3 to 4 | Only if a portal is needed |
| API mgmt | KrakenD CE | KrakenD, Spain (Lura at LF) | Apache 2.0 | 4 | Stateless, simple |
| API mgmt | Tyk | Tyk, UK | MPL 2.0 gateway, proprietary dashboard | 3 | Medium |
| API mgmt | WSO2 API Manager | WSO2, owner EQT (Sweden) | Apache 2.0, paid updates | 3 | Heavy, Java |
| API mgmt | Kong | Kong Inc., US | OSS images stopped at 3.9 (reported) | 2 | Weak |
| API mgmt | Azure API Management | Microsoft, US | Proprietary SaaS | 1 | Reference only |
| Integration | Dagster plus dlt | Dagster Labs US, dltHub Germany | Apache 2.0 | 4 | Already in SRDP |
| Integration | Apache Camel plus Kaoto | ASF | Apache 2.0, foundation | 5 | Best for message-level flows |
| Integration | Apache NiFi / Apache Hop | ASF | Apache 2.0 | 5 | Overlaps with Dagster |
| Integration | Node-RED | OpenJS Foundation | Apache 2.0 | 5 | Prototyping, not backbone |
| Integration | Redpanda Connect | Redpanda Data, US | Mostly Apache 2.0, enterprise gating | 3 | Good stream glue |
| Integration | n8n | n8n GmbH, Germany (US capital) | Sustainable Use License, fair-code | 2 to 3 | Citizen automation only |
| Integration | Frends | Frends Oy, Finland | Proprietary | 3 | EU commercial option |
| Integration | eMagiz | eMagiz, Netherlands | Proprietary low-code iPaaS | 3 | No education references found |
| Integration | MuleSoft / Boomi / Logic Apps | US vendors | Proprietary | 1 | Reference only |
| Eventing | NATS JetStream | CNCF, trademark at LF | Apache 2.0 | 5 | Planned stretch, lightweight |
| Eventing | Apache Kafka plus Strimzi | ASF / CNCF | Apache 2.0 | 5 | Heavier, best Debezium fit |
| Eventing | RabbitMQ | Broadcom, US | MPL 2.0, narrowing community support | 3 | Viable, governance risk |
| Eventing | Redpanda | Redpanda Data, US | BSL 1.1 | 2 | Not open source |
| Eventing | Apache Pulsar / ActiveMQ Artemis | ASF | Apache 2.0 | 5 | Heavier than needed |
| Eventing | Azure Event Hubs / Service Bus | Microsoft, US | Proprietary | 1 | Reference only |
| CDC | Debezium | Commonhaus Foundation | Apache 2.0 | 5 | Best real CDC |
| CDC | dlt incremental | dltHub, Germany | Apache 2.0 | 4 | Already in SRDP |
| CDC | Airbyte | Airbyte, US | ELv2 | 2 | Overlaps dlt |
| CDC | PeerDB | ClickHouse, US | Licence not verified | 2 | Postgres to ClickHouse focus |
| CDC | Fivetran / Azure Data Factory | US vendors | Proprietary | 1 | Reference only |

- OIDC with Zitadel and Entra: every self-hosted gateway in the table can validate JWTs from any OIDC issuer. Zitadel brokering Entra ID means only one issuer has to be trusted by the integration layer (Zitadel), which keeps the US-hosted Entra dependency at the identity source only.
- OpenLineage: only the Dagster plus dlt path emits OpenLineage today in SRDP. Camel, NATS and Debezium do not emit OpenLineage natively (unverified). Lineage for event flows would need a small emitter or to stay at the dataset level when events land in DuckLake.

### Gaps
- eusovereigntyscore.eu and european-alternatives.eu entries for these products were not checked in this session (the browser and fetch budget went to primary sources). Another researcher may cover them.
- Adoption figures for these products in Dutch public and education sector were not found, apart from the eMagiz enterprise cases and the OOAPI vendor list. No reliable public data exists in the sources reached.
- The licence of PeerDB after the ClickHouse acquisition was not checked.
