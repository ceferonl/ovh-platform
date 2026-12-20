# Sovereignty profile of the SRDP data and application components (status 20 December 2026)

Scope note.
Each section below is one key question.
Facts carry a date where the date matters.
Items that I know from background knowledge but did not confirm in this session are listed under Gaps and marked "to verify".
No score is guessed anywhere in this file.

## 1. What do eusovereigntyscore.eu and similar rankings measure, and do they list our components?

### Takeaway
eusovereigntyscore.eu scores vendors from 0 to 100 on five dimensions (jurisdiction, data residency, key management, lock-in, source code), but its home page showed none of our components, and its methodology page refused automated access (HTTP 403).
For open-source libraries such as DuckDB or Polars, the facts that drive such a score are mostly the jurisdiction of the steward company, the licence and any cloud dependency, so the fact sheets below are the usable input.

### Cited findings
- eusovereigntyscore.eu says it covers 10,350 products (6,382 European, 1,796 open source) in 114 categories. Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)
- The score is 0 to 100 per vendor or stack, over the dimensions jurisdiction, data residency, key management, lock-in and source code. Weights are only on the methodology page. Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)
- The site labels each fact as vendor-reported, confirmed in a register, or technically measured, and says a person reviews ownership changes each month. Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)
- The home page does not name the operator. It says it is funded by donations, report sales, marked sponsored placements and sponsor banners, and that sponsorship does not change scores. Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)
- None of Dagster, Airflow, Prefect, Kestra, DuckDB, Polars, dlt, FastAPI, Pydantic, marimo, Streamlit, Quarto, Jupyter, Superset, OpenMetadata, DataHub, NATS, Iceberg or Renovate appeared in the visible home page content. Product pages may exist behind its search. Source: [eusovereigntyscore.eu/nl](https://eusovereigntyscore.eu/nl)
- A similar initiative, EU Score (eu-score.tech), began in June 2025, lists more than 2,000 solutions and wants to become a standard comparable to Nutri-Score. Source: [Commanders Act on EU Score](https://www.commandersact.com/the-quantum-lounge/trends/eu-score-adtech-sovereignty/)
- Directories disagree on what counts as European. europeanpurpose.com lists Kestra as a French open-source orchestrator (Apache 2.0, Lille, founded 2019), while euro-stack.com marks Kestra as open source and as not European. Sources: [europeanpurpose.com/tool/kestra](https://europeanpurpose.com/tool/kestra), [euro-stack.com/solutions/kestra](https://euro-stack.com/solutions/kestra)
- IAPP reported that the EU published new digital sovereignty assessment tools. Source: [IAPP](https://iapp.org/news/a/eu-debuts-new-digital-sovereignty-assessment-tools)

### Inferences
- Rankings of this kind score vendors and SaaS products. A self-hosted MIT library has no data residency question of its own, so its score mainly reflects the jurisdiction of the steward company. Several of our stewards changed jurisdiction in 2025 and 2026 through acquisitions (DuckLabs to AWS, Dagster Labs to Prefect, Astral to OpenAI, marimo to CoreWeave). Any score taken from a ranking dated before those deals is out of date.
- The "is it European" verdict differs per directory (Kestra example). A report should state which source it used.

### Gaps
- The methodology page (/nl/about) returned HTTP 403, so the weights and the treatment of open-source products are unknown.
- I could not query individual product pages on eusovereigntyscore.eu or european-alternatives.eu. A manual check in a browser is needed.
- I did not open the IAPP article or the EU tools it describes (possibly the JRC sovereignty assessment).

## 2. Orchestration: Dagster and its alternatives (Airflow, Prefect, Kestra, Mage)

### Takeaway
Dagster's steward is now a US company twice over. Dagster Labs (US, Sequoia-backed) agreed in July 2026 to be acquired by Prefect (Washington DC, US VC). The Dagster OSS licence and roadmap are said to stay unchanged.
Kestra is the only alternative with an EU-headquartered steward (France) and EU VC funding. Apache Airflow is the only one under a foundation.

### Cited findings
Dagster
- Elementl (now Dagster Labs) raised a $33M Series B in May 2023. Sources: [TechCrunch 2023](https://techcrunch.com/2023/05/24/elementl-raises-33m-series-b-for-its-data-orchestration-platform-based-on-dagster/amp/), [Dagster blog](https://dagster.io/blog/elementl-series-b)
- Total funding figures differ by aggregator ($47M, $48.8M, $53.5M). Sources: [Dealroom](https://dealroom.co/companies/dagster-labs/), [Crunchbase](https://crunchbase.com/organization/dagster), [CB Insights](https://www.cbinsights.com/company/elementl/financials)
- On 13 July 2026 Prefect announced it agreed to acquire Dagster Labs. Sources: [Business Wire](https://www.businesswire.com/news/home/20260713065285/en/), [The New Stack](https://thenewstack.io/prefect-acquires-dagster-orchestrator/), [Nick Schrock letter](https://dagster.io/blog/prefect-is-acquiring-dagster)
- About 40 Dagster staff move to Prefect. Nick Schrock and Pete Hunt become strategic advisers. Sources: [Dagster blog](https://dagster.io/blog/prefect-is-acquiring-dagster), [Dealroom news](https://dealroom.co/news/138567-prefect-buys-dagster-to-consolidate-the-post-airflow-orchestration-marke/)
- Dagster and Dagster+ keep their names, open-source licences and roadmaps, according to coverage of the deal. Source: [TechIntelPro](https://techintelpro.com/news/AI/Agentic-AI/prefect-acquires-dagster-uniting-the-two-leading-modern-orchestrators)
- The customer FAQ says there are "no plans to merge Dagster into Prefect", that "no changes are planned to how or where your data is stored or processed", and that the deal was expected "to close in the coming weeks". The FAQ does not name the licence or any EU hosting region. Source: [Dagster customer FAQ](https://dagster.io/dagster-customer-faq)
- Prefect says it has been profitable for the past year. Source: [Business Wire](https://www.businesswire.com/news/home/20260713065285/en/)
- Dagster OSS collects usage statistics from frontend and backend. The frontend loads a script from `https://dagster.io/oss-telemetry.js`. The docs describe an opt-out with `telemetry: enabled: false` in `$DAGSTER_HOME/dagster.yaml`, which implies the default is on. Source: [Dagster telemetry docs](https://dagster.io/docs/about/telemetry)

Prefect
- Prefect Technologies is headquartered in Washington, D.C. Investors named across sources include Bessemer Venture Partners, Tiger Global and Positive Sum. Total raised is given as $43.5M to $46M. Sources: [CB Insights](https://www.cbinsights.com/company/prefect-technologies), [Dealroom](https://dealroom.co/companies/prefect/), [Craft](https://craft.co/prefect)
- Prefect server sends an anonymous heartbeat every 10 minutes. It is turned off with `PREFECT_SERVER_ANALYTICS_ENABLED=false`. Source: [Prefect telemetry docs](https://docs.prefect.io/v3/concepts/telemetry)

Kestra
- Kestra raised a $25M (about EUR 21M) Series A on 31 March 2026, led by RTP Global with Alven, ISAI and Axeleo. Total funding is about $36M after a $3M pre-seed (2023) and an $8M seed (September 2024). Sources: [tech.eu](https://tech.eu/2026/03/31/kestra-raises-25m-series-a-to-build-the-enterprise-orchestration-standard/), [TNW](https://thenextweb.com/news/orchestration-platform-kestra-raises-25m), [TechCrunch 2024](https://techcrunch.com/2024/09/23/kestra-raises-another-8-million-for-its-open-source-orchestration-platform)
- Founders are CEO Emmanuel Darras and CTO Ludovic Dehon. The funds go to Kestra 2.0 and go-to-market work in North America and Europe. Sources: [TNW](https://thenextweb.com/news/orchestration-platform-kestra-raises-25m), [CityBiz](https://www.citybiz.co/article/825983/kestra-raises-25-million-series-a/)
- Kestra is described as Paris-based by one source and Lille-based by another. Sources: [bebeez.eu](https://bebeez.eu/2026/03/31/paris-based-kestra-lands-e21-million-series-a-for-orchestration-platform-expansion/), [europeanpurpose.com](https://europeanpurpose.com/tool/kestra)
- Kestra is open-core with an enterprise edition. It is licensed Apache 2.0. Sources: [TechCrunch 2024](https://techcrunch.com/2024/09/23/kestra-raises-another-8-million-for-its-open-source-orchestration-platform), [europeanpurpose.com](https://europeanpurpose.com/tool/kestra)
- Kestra markets itself as able to run air-gapped on Kubernetes. This is vendor material. Source: [Kestra resources page](https://kestra.io/resources/data/european-data-orchestration-platform)

### Inferences
- For Dagster the sovereignty-relevant change is the steward's ownership. The code, licence and self-hosted operation did not change through the deal according to the FAQ. A self-hosted Dagster OSS deployment has no runtime dependency on Dagster+ beyond the default-on telemetry.
- Dagster and Prefect now sit under one US company, so choosing Prefect as an "alternative" adds no jurisdictional diversity.

### Gaps
- Whether the Prefect and Dagster Labs deal has closed by December 2026. The FAQ only said "coming weeks".
- Dagster OSS licence (Apache 2.0 from background knowledge, to verify in the GitHub LICENSE file).
- Whether Dagster+ offers an EU region (not stated in the FAQ).
- Apache Airflow (Apache Software Foundation, Apache 2.0) and Mage (Mage Technologies, San Francisco, Apache 2.0) were not researched in this session. Both facts come from background knowledge and need verification.
- Prefect OSS licence (Apache 2.0 from background knowledge, to verify).
- Kestra telemetry defaults were not checked.

## 3. DuckDB, DuckLake and MotherDuck

### Takeaway
DuckDB, DuckLake and Quack stay MIT-licensed IP of the non-profit DuckDB Foundation, but the commercial core team (DuckLabs, Amsterdam, about 30 people) became an AWS subsidiary in September 2026.
The team stays in Amsterdam, so the maintainers are in the EU while their employer is a US hyperscaler.

### Cited findings
- DuckDB started in 2018 at CWI in Amsterdam (Mark Raasveldt, Hannes Mühleisen). DuckDB Labs was announced as a CWI spin-off on 14 July 2021. The DuckDB Foundation was incorporated later in 2021 and "holds most of DuckDB's intellectual property" under the MIT licence. Source: [duckdb.org/history](https://duckdb.org/history)
- In June 2024 DuckDB said DuckDB Labs had no outside investment and was fully owned by the team. Source: [Announcing DuckDB 1.0.0](https://duckdb.org/2024/06/03/announcing-duckdb-100.html)
- On 27 May 2026 DuckDB Labs was renamed DuckLabs. Source: [duckdb.org/history](https://duckdb.org/history)
- On 26 August 2026 Amazon signed a definitive agreement for DuckLabs to join AWS as a subsidiary, expected in early September. More than 30 staff join AWS and remain in Amsterdam. The founders keep leading the project's technical direction. Terms were not disclosed. Sources: [DuckDB blog](https://duckdb.org/2026/08/26/ducklabs-to-join-aws), [About Amazon](https://aboutamazon.com/news/company-news/aws-ducklabs), [The Register](https://www.theregister.com/databases/2026-08-26/aws-buys-ducklabs-the-people-behind-the-popular-in-process-olap-database/5292590), [GeekWire](https://geekwire.com/2026/amazon-acquires-ducklabs-adding-the-team-behind-duckdb-amid-broader-shakeup-in-cloud-data/)
- The DuckDB announcement says DuckDB, DuckLake, Quack and all other extensions remain MIT "under the stewardship of the non-profit DuckDB Foundation", with no change to roadmap, licensing or governance model. The Foundation will create a Technical Advisory Board. It makes no statement on neutrality toward other clouds. Source: [DuckDB blog](https://duckdb.org/2026/08/26/ducklabs-to-join-aws)
- DuckDB 2.0.0 LTS was released on 21 October 2026. On 1 December 2026 DuckLabs announced "DuckDB Scales", a distributed version available in Amazon Athena, with an open-source release planned for the first half of 2027. Source: [duckdb.org/history](https://duckdb.org/history)
- DuckLake 1.0 was released on 13 April 2026. Its reference implementation is the `ducklake` DuckDB extension. Sources: [ducklake.select](https://ducklake.select/2026/04/13/ducklake-10/), [duckdb.org](https://duckdb.org/2026/04/13/ducklake-10)
- MotherDuck (the managed cloud service) has had a long-term partnership with DuckDB Labs since November 2022. It contracts DuckLabs for engineering work and supports the Foundation. Source: [duckdb.org/history](https://duckdb.org/history)
- MotherDuck offers managed DuckLake 1.0 in preview. Source: [MotherDuck blog](https://motherduck.com/blog/announcing-ducklake-1-0-on-motherduck)
- DuckDB autoloads core extensions by default and can install them as soon as a query uses them. Community extensions are signed and distributed from a central repository. Custom repositories can host extensions signed with their own keys. The docs publish download statistics at `extensions.duckdb.org` and `community-extensions.duckdb.org`. Source: [DuckDB 2.0 extensions overview](https://duckdb.org/docs/2.0/extensions/overview.html)

### Inferences
- Self-hosted DuckDB and DuckLake do not depend on MotherDuck or AWS services. The only phone-home path is the extension download on first use, which goes to extensions.duckdb.org unless a custom repository is set or extensions are bundled in the image.
- The Foundation keeps the IP, so a relicensing would need the Foundation. The main remaining risks are roadmap influence from AWS (DuckDB Scales launched first on Athena) and the hosting of the extension repository.

### Gaps
- The DuckDB Foundation's legal form and country are not stated in the pages I read (background knowledge says a Dutch stichting in Amsterdam, to verify).
- I did not find a source that MotherDuck holds equity in DuckLabs. MotherDuck's own funding (a16z and others, US, Seattle) is background knowledge and needs verification.
- The operator and CDN of extensions.duckdb.org (background knowledge says a CloudFront-backed S3 bucket, to verify), and whether this changed after the AWS deal.
- The exact settings to switch off autoinstall (`autoinstall_known_extensions`, `autoload_known_extensions`) were not on the 2.0 overview page. Check the configuration reference.

## 4. Polars

### Takeaway
Polars is MIT-licensed and its company is Amsterdam-based, but its Series A (September 2025) was led by Accel, with Bain Capital Ventures (US) also investing. The company sells Polars Cloud as a managed platform on top of the open-source engine.

### Cited findings
- Polars raised an EUR 18M (about $21M) Series A led by Accel, announced 29 September 2025, with Bain Capital Ventures and angels. Sources: [TechCrunch](https://techcrunch.com/2025/09/29/the-startup-behind-open-source-tool-polars-raises-21m-from-accel/), [Polars blog](https://pola.rs/posts/series_a/), [Silicon Canals](https://siliconcanals.com/amsterdams-polars-raises-18m/)
- Founders are Ritchie Vink and Chiel Peters. The company is described as Amsterdam-based. Sources: [TechCrunch](https://techcrunch.com/2025/09/29/the-startup-behind-open-source-tool-polars-raises-21m-from-accel/), [Entrepreneur Loop](https://entrepreneurloop.com/polars-raises-21m-series-a-accel-data-platform/)
- The funds go to a fully streaming engine, a distributed engine for cloud and on-premises, and Polars Cloud. Polars reports growth from 250k to over 23M monthly users since its seed. Source: [Polars blog](https://pola.rs/posts/series_a/)
- Polars Cloud is a managed platform on the open-source engine with distributed processing and autoscaling. Source: [Silicon Canals](https://siliconcanals.com/polars-cloud-data-scaling-gap-tech/)
- The founding year differs by source (2020 or 2023). Sources: [Accel](https://accel.com/news/polars-transforming-data-processing-on-modern-hardware), [CB Insights](https://www.cbinsights.com/company/polars)

### Inferences
- Single-node use of the open-source library has no dependency on Polars Cloud. The distributed engine is the area to watch for open-core drift.

### Gaps
- Polars licence (MIT from background knowledge, to verify), legal entity name (Polars B.V. or Polars Inc.), and whether Accel's lead came from its London/European fund.
- Telemetry: background knowledge says the Polars library has none. Not verified.
- Where Polars Cloud runs (background knowledge says AWS). Not verified.

## 5. dlt (dltHub)

### Takeaway
dltHub is a Berlin and New York company. Its 2025 seed of $8M was led by Bessemer Venture Partners (US). The dlt library sends anonymous telemetry by default, which can be switched off or redirected to your own endpoint.

### Cited findings
- dltHub is described as Berlin and New York-based. It raised $8M in seed funding led by Bessemer Venture Partners in early November 2025 to build a cloud-hosted platform that extends the open-source library. Sources: [invest-in.berlin](https://invest-in.berlin/n/python-data-tool-dlthub-lands-8m-seed-funding/), [Pulse](https://www.pulse.bot/ai/deals/dlthub-secures-8m-seed-round-led-by-bessemer-venture-partners-6a662372-4d36-4885-b03f-c4322d4315b5/), [Seedtable](https://seedtable.com/companies/dlthub/funding-rounds/seed-2025-11)
- Earlier rounds were a $4.7M seed (December 2023) and a $1.5M pre-seed (July 2023). CB Insights gives $14.2M over 5 rounds. Sources: [Bouncewatch](https://www.bouncewatch.com/explore/startup/dlthub), [CB Insights](https://www.cbinsights.com/company/dlthub/financials)
- dlt collects anonymous usage information. Opt-out is `--disable-telemetry` on any dlt command (project and machine-wide) or `dlthub_telemetry=false` under `[runtime]` in `.dlt/config.toml`. Events can be redirected with `dlthub_telemetry_endpoint`. A random ID is stored in `~/.dlt/.anonymous_id`. Source: [dlt telemetry docs](https://dlthub.com/docs/reference/telemetry)

### Inferences
- The docs describe opt-out only, so telemetry is on by default.

### Gaps
- dlt licence (Apache 2.0 from background knowledge, to verify) and the legal entity (dltHub GmbH, to verify).
- The telemetry backend (the docs mention a Segment write key, Segment is a US service owned by Twilio, to verify).

## 6. FastAPI and Pydantic

### Takeaway
Both libraries are MIT-licensed and both have Sequoia-led companies behind them that sell a US-hosted cloud product (FastAPI Cloud, Pydantic Logfire). Self-hosted use of the libraries does not depend on those products.

### Cited findings
- Sequoia led the seed round of FastAPI Labs, the company of Sebastián Ramírez, and lists the partnership as 2024. Ramírez was the first recipient of Sequoia's Open Source Fellowship in 2023. Sources: [Sequoia](https://sequoiacap.com/article/partnering-with-fastapi-labs-simplified-app-deployment), [Sequoia founder page](https://sequoiacap.com/founder/sebastian-ramirez), [Sequoia fellowship](https://sequoiacap.com/article/sequoia-open-source-fellowship)
- FastAPI Labs builds FastAPI Cloud, a one-command deployment platform for FastAPI apps. Source: [Sequoia](https://sequoiacap.com/article/partnering-with-fastapi-labs-simplified-app-deployment)
- Pydantic Services Inc. raised a $4.7M seed led by Sequoia (February 2023, with Partech and Irregular Expressions) and a $12.5M Series A led by Sequoia (October 2024), when Logfire left beta. Sources: [UKTN](https://www.uktech.news/cloud/pydantic-sequoia-20230217), [TechCrunch 2024](https://techcrunch.com/2024/10/01/sequoia-backs-pydantic-to-expand-beyond-its-open-source-data-validation-framework), [Pydantic announcement](https://pydantic.dev/articles/logfire-announcement.md)
- Pydantic is incorporated in the United States with a UK subsidiary in London, and Samuel Colvin is based in the UK. Source: [TechCrunch 2023](https://techcrunch.com/?p=2484364)

### Gaps
- The FastAPI Labs seed amount ($4.2M) and FastAPI Cloud beta and GA dates (June and November 2026) come from one unverified profile.
- Where Ramírez and the FastAPI Labs team are based (background knowledge says Berlin, to verify), and the FastAPI Labs legal entity and HQ.
- Neither library has telemetry according to background knowledge. Not verified.
- Logfire data region options (background knowledge says US and EU regions, to verify).

## 7. Notebooks, apps and reporting: marimo, Streamlit, Quarto and alternatives (Jupyter, Evidence, Superset)

### Takeaway
marimo (acquired by CoreWeave, US, October 2025) and Streamlit (acquired by Snowflake, US, 2022) are now owned by US public companies, and Streamlit sends usage statistics by default.
Quarto is MIT and owned by Posit, a US public benefit corporation. Jupyter is the most neutral option because it is governed by its own community under LF Charities.

### Cited findings
marimo
- CoreWeave signed a definitive agreement to acquire Marimo Inc. on 30 October 2025, to fold it into its Weights & Biases platform. CoreWeave committed that the notebook stays free and permissively licensed. Marimo had raised about $5M according to PitchBook. Sources: [CoreWeave](https://coreweave.com/news/coreweave-acquires-marimo-to-unify-the-generative-ai-developer-workflow), [TechCrunch](https://techcrunch.com/2025/10/31/ai-mania-tanks-coreweaves-core-scientific-acquisition-it-buys-python-notebook-marimo/?sidebar=a), [Simon Willison](https://simonwillison.net/2025/Oct/31/coreweave-acquires-marimo)
- marimo's web properties (marimo.io, molab) use analytics tools such as PostHog and honour Global Privacy Control. Source: [marimo do-not-sell page](https://marimo.io/pages/legal/do-not-sell)

Streamlit
- Snowflake agreed in March 2022 to buy Streamlit, Inc. for about $800M and closed on 31 March 2022 (fair value $650.8M). The open-source project was to continue. Sources: [Snowflake 10-Q](https://www.sec.gov/Archives/edgar/data/1640147/000164014722000044/snow-20220430.htm), [TechCrunch](https://techcrunch.com/2022/03/02/snowflake-acquires-streamlit-for-800m-to-help-customers-build-data-based-apps)
- The config option `[browser] gatherUsageStats` ("Whether to send usage statistics to Streamlit") defaults to `true`. Source: [Streamlit config.toml reference](https://docs.streamlit.io/develop/api-reference/configuration/config.toml)

Quarto
- The Quarto CLI is MIT from version 1.4 and GPL v2 in version 1.3 and earlier. Source: [quarto.org/license](https://quarto.org/license)
- Posit is a Delaware public benefit corporation and Certified B Corporation, and its charter commits to keeping tools like Quarto freely available. Source: [Posit PBC Report 2026](https://posit.co/sites/default/files/file/2026-07/Posit-PBCReport2026.pdf)

Jupyter
- Project Jupyter joined LF Charities in October 2024. The Jupyter Foundation, a directed fund of the Linux Foundation, was formed on 19 November 2024 to fund the project. Project governance, name and trademarks stay with Jupyter's own governance. Sources: [Linux Foundation](https://linuxfoundation.org/press/lf-charities-welcomes-project-jupyter-expanding-role-in-data-science-and-furthering-community-innovation), [Linux Foundation Jupyter Foundation](https://www.linuxfoundation.org/press/linux-foundation-announces-formation-of-the-jupyter-foundation), [jupyter.org governance](https://jupyter.org/governance/jupyter-foundation/)

Evidence
- Evidence ships an MIT package `@evidence-dev/telemetry` for anonymous usage telemetry of Evidence projects. Source: [npm](https://npmjs.com/package/%40evidence-dev%2Ftelemetry)

### Inferences
- LF Charities and the Linux Foundation are US non-profits, so even Jupyter has a US legal home. Its governance is community-based and not controlled by one vendor.

### Gaps
- marimo's own editor telemetry setting was not found. Its licence (Apache 2.0 from background knowledge) needs verification.
- Streamlit licence (Apache 2.0, background knowledge) and what gatherUsageStats sends.
- Posit HQ (Boston, background knowledge) was not confirmed. Quarto telemetry was not checked.
- Evidence company details and opt-out setting, Apache Superset (ASF, Apache 2.0) and Preset (US commercial host) were not researched.

## 8. Lineage and metadata: Marquez, OpenLineage, OpenMetadata, DataHub

### Takeaway
Marquez and OpenLineage are graduated LF AI & Data projects, so they have foundation governance and no single owner. OpenMetadata (Collate, Menlo Park) and DataHub (formerly Acryl Data, Bessemer-led) are both steered by US VC-backed companies.

### Cited findings
- Marquez describes itself as an LF AI & Data graduated project and is the reference implementation of the OpenLineage API. OpenLineage is also an LF AI & Data graduate project. Sources: [Marquez README](https://raw.githubusercontent.com/MarquezProject/marquez/main/README.md), [OpenLineage docs](https://openlineage.io/docs/)
- OpenLineage's TSC includes people affiliated with Airflow, Iceberg, Parquet, dbt, Egeria, Marquez, Microsoft, Snowflake and Superconductive. Source: [OpenLineage GitHub](https://github.com/OpenLineage/OpenLineage)
- Collate (OpenMetadata) raised a $10M Series A led by Venrock on 15 July 2025, with Unusual Ventures and Karman Ventures. Its press release is datelined Menlo Park, CA. CEO is Suresh Srinivas. Sources: [Collate press release](https://www.getcollate.io/blog/pr-collate-raises-10m-series-a-to-solve-the-data-intelligence-challenges-for-enterprise-customers), [BigDataWire](https://www.bigdatawire.com/2025/07/21/collate-focuses-on-metadata-readiness-with-10m-series-a-funding)
- Acryl Data launched in 2021 with $9M led by 8VC, with LinkedIn and Insight. It raised $21M in June 2023 and a $35M Series B led by Bessemer in May 2025, for $65M in total, and renamed itself DataHub. Sources: [TechCrunch 2021](https://techcrunch.com/2021/06/23/acryl-data-commercializing-linkedins-metadata-tool-datahub-emerges-from-stealth-with-9m-from-8vc-linkedin-and-insight), [TechCrunch 2023](https://techcrunch.com/2023/06/22/acryl-data-raises-21m-to-grow-its-enterprise-data-catalog-platform/), [Built In](https://builtin.com/articles/datahub-raises-35m-series-b-20250522)

### Gaps
- Marquez maintainer activity in 2026 was not found. Background knowledge says Astronomer (US) employed many maintainers after acquiring Datakin in 2022, to verify.
- OpenMetadata and DataHub licences (both Apache 2.0, background knowledge) and their telemetry defaults.
- I found no EU-headquartered open-source metadata catalogue. Commercial EU candidates from background knowledge, all to verify, are Zeenea (France, acquired by Actian in 2024) and Dataedo (Poland).

## 9. NATS (Synadia, CNCF)

### Takeaway
In April 2025 Synadia tried to take NATS out of the CNCF and relicense the server under the Business Source License. On 1 May 2025 it agreed to assign the NATS trademarks to the Linux Foundation, and NATS stays an Apache 2.0 CNCF project.

### Cited findings
- Synadia moved to withdraw NATS from the CNCF and relicense it under BSL. CNCF filed petitions to cancel Synadia's trademark registrations. Sources: [CNCF blog 24 April 2025](https://www.cncf.io/blog/2025/04/24/protecting-nats-and-the-integrity-of-open-source-cncfs-commitment-to-the-community), [The Register](https://www.theregister.com/2025/04/28/cncf_synadia_nats_dispute/)
- On 1 May 2025 Synadia agreed to assign its two NATS trademark registrations to the Linux Foundation. The trademark, domain and GitHub repositories stay under foundation control. CNCF reimbursed Synadia $10,000 for trademark legal costs. Sources: [CNCF announcement](https://www.cncf.io/announcements/2025/05/01/cncf-and-synadia-align-on-securing-the-future-of-the-nats-io-project/), [The Register](https://theregister.com/2025/05/02/cncf_synadia_nats), [The New Stack](https://thenewstack.io/cncf-and-synadia-reach-an-agreement-on-nats/)

### Inferences
- The relicensing risk is reduced but not gone, because Synadia still employs most core maintainers. It could build future features outside the CNCF repository.

### Gaps
- Synadia's HQ and investors, the share of maintainers employed by Synadia, and any NATS telemetry were not researched.

## 10. Zensical (squidfunk)

### Takeaway
Zensical is MIT-licensed and funded by a closed-source product (Zensical Studio), with venture capital explicitly rejected. Its predecessor Material for MkDocs entered maintenance mode in November 2025, with fixes promised until November 2026.

### Cited findings
- All Zensical open-source projects, including the ZRX engine and Mono, are MIT-licensed. Zensical Studio is closed source under a commercial EULA. Source: [zensical.org licence](https://zensical.org/about/license/)
- The team considered venture capital and set it aside to keep independence. Revenue from Zensical Studio is meant to fund full-time development. Source: [zensical.org sustainability](https://zensical.org/studio/about/sustainability/)
- Martin Donath is founder and created Material for MkDocs in 2016. Source: [zensical.org team](https://zensical.org/about/team/)
- Material for MkDocs entered maintenance mode on 5 November 2025. 9.7.0 was the last feature release, and critical fixes were promised for at least 12 months. Sources: [Zensical announcement](https://squidfunk.github.io/mkdocs-material/blog/2025/11/05/zensical/), [GitHub issue 8523](https://github.com/squidfunk/mkdocs-material/issues/8523)

### Gaps
- The legal entity and country of Zensical. Background knowledge says Germany, to verify in the zensical.org imprint.

## 11. Build tooling: uv, ruff and ty (Astral) and Renovate (Mend)

### Takeaway
OpenAI announced on 19 March 2026 that it would acquire Astral, so uv, ruff and ty are becoming tools of a US AI company. The tools stay permissively licensed for now.
Renovate is AGPL-3.0 and maintained by Mend.io.

### Cited findings
- OpenAI announced on 19 March 2026 that it will acquire Astral. The team joins the Codex team. Closing depends on regulatory approval. OpenAI says it will keep supporting the open-source tools. Sources: [OpenAI](https://openai.com/index/openai-to-acquire-astral), [Simon Willison](https://simonwillison.net/2026/Mar/19/openai-acquiring-astral), [The Register](https://www.theregister.com/2026/03/19/openai_aims_for_the_stars/)
- uv, ruff and ty use permissive licences (MIT and Apache 2.0). uv had more than 126 million monthly PyPI downloads. Sources: [The New Stack](https://thenewstack.io/openai-astral-acquisition/), [Simon Willison](https://simonwillison.net/2026/Mar/19/openai-acquiring-astral)
- Renovate is licensed AGPL-3.0-only and is maintained by Mend.io. Mend says the open-source project stays free. Sources: [Renovate GitHub](https://github.com/renovatebot/renovate/), [Mend blog](https://www.mend.io/blog/renovate-is-now-part-of-mend/)

### Inferences
- Build tooling runs in CI and on developer machines, so it does not touch production data. Its sovereignty weight lies in supply chain and in the ability to fork. The permissive licences keep a fork possible.

### Gaps
- Whether the OpenAI and Astral deal closed by December 2026.
- Mend.io HQ (background knowledge says Israel and US, to verify).
- Whether the Renovate GitHub App (hosted by Mend) or a self-hosted Renovate is used. That choice decides if a US SaaS sees the repositories.

## 12. Apache Iceberg as comparison table format

### Takeaway
Iceberg is an Apache Software Foundation project, but its original creators' company Tabular was bought by Databricks (US) in June 2024 for more than $1B.

### Cited findings
- Databricks completed its acquisition of Tabular on 7 June 2024. Tabular founder Ryan Blue was Iceberg PMC chair and co-founder Daniel Weeks was a PMC member. Sources: [Databricks press release](https://www.databricks.com/company/newsroom/press-releases/databricks-agrees-acquire-tabular-company-founded-original-creators), [TechCrunch](https://techcrunch.com/2024/06/04/databricks-acquires-tabular-to-build-a-common-data-lakehouse-standard)
- The price was not stated. TechTarget reports it was above $1B. Source: [TechTarget](https://www.techtarget.com/data-technologies/news/366588032/Databricks-1B-plus-Tabular-acquisition-adds-Iceberg-support)

### Inferences
- Compared with Iceberg (ASF governance, multi-vendor PMC), DuckLake has narrower governance. It rests on one foundation whose core engineers now work for AWS.

### Gaps
- The current Iceberg PMC composition and vendor spread.

## 13. Cross-cutting summary of phone-home defaults

### Takeaway
Four components send usage data by default and need an explicit setting in a sovereign deployment. They are Dagster, Streamlit, dlt and Prefect (if chosen). DuckDB fetches extensions from a remote repository on first use.

### Cited findings
- Dagster: on by default, disable with `telemetry.enabled: false` in `dagster.yaml`. Source: [Dagster telemetry](https://dagster.io/docs/about/telemetry)
- Streamlit: `gatherUsageStats = true` by default. Source: [Streamlit config](https://docs.streamlit.io/develop/api-reference/configuration/config.toml)
- dlt: on by default, disable with `dlthub_telemetry=false` or redirect it. Source: [dlt telemetry](https://dlthub.com/docs/reference/telemetry)
- Prefect server: anonymous heartbeat every 10 minutes, disable with `PREFECT_SERVER_ANALYTICS_ENABLED=false`. Source: [Prefect telemetry](https://docs.prefect.io/v3/concepts/telemetry)
- DuckDB: core extensions autoload on use, from a central repository, and custom signed repositories are supported. Source: [DuckDB extensions](https://duckdb.org/docs/2.0/extensions/overview.html)

### Gaps
- marimo editor, Evidence, Quarto, OpenMetadata, DataHub, Kestra, Zensical and NATS telemetry defaults were not verified.
