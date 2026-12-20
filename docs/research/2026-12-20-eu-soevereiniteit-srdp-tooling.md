# SRDP-runtime scoort soeverein, keten en login nog niet

Op eusovereigntyscore.eu scoren de dragende datacomponenten van de SRDP-HHs-demo in de hoogste band: **PostgreSQL 100, DuckDB 100, Garage 99, Polars 94, dlt 92, Traefik 88 en Zitadel 86** ([EU Sovereignty Score](https://eusovereigntyscore.eu/llms.txt)).
De laagste scores liggen rond de runtime, in de toeleveringsketen en de identiteitsbron: **GitHub 27, Microsoft Entra 27 en Docker Hub 17**.
Daartussen ligt een middenband van **71 tot 73** voor open source met een Amerikaanse steward (Dagster, Kubernetes, Streamlit, Marquez, OpenLineage, OpenTofu, OpenMetadata).
Die middenband volgt vooral uit één harde regel van de site, die een Amerikaanse stichting altijd 10 van de 100 punten op jurisdictie geeft, ook als je de software zelf in de EU draait.
Negen onderdelen van de stack hebben geen eigen record, onder meer oauth2-proxy, marimo, FastAPI, Quarto, Helm, NATS, DuckLake en Docker Hardened Images.
De site is een bruikbaar screenings- en gespreksinstrument, maar het is een private, commerciële catalogus van Accans B.V. in Breda, zonder externe review en uitdrukkelijk geen compliance-attest.
Richting De Haagse Hogeschool wegen de OCW-Kamerbrief van 2 juli 2026, het DICTU Toetsingsinstrument en het EC Cloud Sovereignty Framework zwaarder, en geen van die drie scoort zelfgehoste componenten.
Voor de demo volstaan twee goedkope ingrepen, namelijk de telemetrievlaggen en een vooraf ingevuld soevereiniteitsprofiel per component.
Entra ID blijft verplicht als identiteitsbron, en Zitadel staat ertussen als broker, zodat apps en API alleen Zitadel zien.
De echte winst voor pad B zit in een Europees registry, de Bitnami-subchart vervangen, een Europese forge en een DICTU- en SEAL-toets van OVHcloud.
Voor de integratielaag dekt SRDP het meeste al af, en SURFeduhub vervult de rol van extern API-management.

Leeswijzer.
Subscores staan steeds in de volgorde JES/DRS/CKS/PLS/SRS, dus jurisdictie, dataresidentie, sleutelsoevereiniteit, vrijheid van lock-in en bron- en runtimesoevereiniteit.
De markering (nv) betekent dat een feit in de onderzoeksnotities als niet geverifieerd staat.
Feiten met "repo" zijn in deze repository nagekeken op 20 december 2026.
Na een review op 20 december 2026 zijn vier punten aangepast.
Entra ID is een harde eis van de hogeschool.
De Bitnami-subchart speelt alleen in Kubernetes en hoort daarom bij pad B.
Forgejo staat op de roadmap van lighthouse.
De DICTU- en SEAL-toets van OVHcloud staat als vervolgwerk in een eigen sectie.

## Eén Bredase catalogus met vijf gelijke gewichten en een harde jurisdictieregel

EU Sovereignty Score is een gratis catalogus en zelfscan van Accans B.V. in Breda, gemaakt door Ric van Westhreenen ([llms.txt](https://eusovereigntyscore.eu/llms.txt); [Emerce](https://www.emerce.nl/?p=7130889)).
Het begon begin 2026 als de "Digitale Soevereiniteit Heatmap" en draait sinds oktober 2026 onder de huidige naam en het huidige domein ([Dutch IT Channel](https://www.dutchitchannel.nl/news/762455/eu-sovereignty-score-licht-6.800-softwareleveranciers-door-op-autonomie)).
De makers zeggen zelf dat de site "niets met de Europese Unie te maken" heeft en "geen compliance-attest voor NIS2, DORA of de AVG" is ([Emerce](https://www.emerce.nl/?p=7130889)).
De site financiert zich met donaties, **een rapport van €39**, gemarkeerde gesponsorde plekken en sponsorbanners, en belooft dat sponsoring nooit een score of positie beïnvloedt ([homepage NL](https://eusovereigntyscore.eu/api/markdown/nl)).
De catalogus bevat **10.350 producten in 114 categorieën**, waarvan 6.382 Europees en 1.796 open source ([homepage EN](https://eusovereigntyscore.eu/api/markdown/en)).

Elk record krijgt vijf subscores van 0 tot 100, en het totaal is het ongewogen gemiddelde ([llms.txt](https://eusovereigntyscore.eu/llms.txt)).
De banden zijn 75 tot 100 "Sovereign", 50 tot 74 "Mostly aligned", 25 tot 49 "In transition" en onder 25 "High exposure".

| Dimensie | Wat telt | Kernregel |
|:---|:---|:---|
| JES, jurisdictie | Hoofdkantoor en controlerende eigenaren, de strengste telt | EU 100, overig niet-EU 50, VS 10; EU-dochter van een VS-groep 10 |
| DRS, dataresidentie | Waar de dienst data host | Alleen EU/EER 100, ook buiten Europa 50, niets in Europa 0 |
| CKS, sleutelsoevereiniteit | Wie de sleutels beheert | Open source en zelfgehost het hoogst; zelfgehost op één niet-Europese cloud 50 |
| PLS, vrijheid van lock-in | Licentie, open standaarden, export | Open source start op 80, closed source op 40; bonus voor OIDC, API en open exportformaten |
| SRS, bron en runtime | Inzage en fork van broncode, EU-runtime | Open core met betaalde organisatiefuncties verliest 10 |

Elk feit krijgt een bewijslabel ("Vendor-stated", "Confirmed in registry", "Technically measured" of "Not yet checked"), en een mens controleert eigendomswijzigingen maandelijks ([llms.txt](https://eusovereigntyscore.eu/llms.txt)).
Van de 10.350 records linken er **10.118 naar publieke bronnen**, dus 232 niet ([homepage EN](https://eusovereigntyscore.eu/api/markdown/en)).
Sinds ADR-016 toont de site ook drie ongescoorde feiten uit het ZO!-model 1.0 van Claudia van Kruistum, namelijk het type open-source-governance, zelfhostbaarheid en ondersteuning van Open Cloud Mesh ([llms.txt](https://eusovereigntyscore.eu/llms.txt)).

### Acht eigenaardigheden die je moet kennen voordat je een score citeert

De eerste en belangrijkste eigenaardigheid is de binaire jurisdictieregel.
Een project met een Amerikaanse stichting als steward (Apache, CNCF, Linux Foundation) krijgt JES 10, ook als je het volledig zelf in een Nederlands datacenter draait.
Daardoor haalt zelfgehoste Amerikaanse open source praktisch hoogstens **73** (10/100/100/80/75), terwijl een vergelijkbaar project met een Europese steward op 94 tot 100 uitkomt ([Kubernetes-record](https://eusovereigntyscore.eu/en/vendors/kubernetes); [Kestra-record](https://eusovereigntyscore.eu/en/vendors/kestra)).
De score meet dus vooral wie het project bestuurt, en minder het risico van jouw installatie.

De tweede is dat de regel inconsistent wordt toegepast op stichtingen.
PostgreSQL en Prometheus (CNCF) staan als "European Union (distributed)" met JES 100, terwijl Kubernetes (ook CNCF), Marquez, OpenLineage en de Apache-projecten als "United States" met JES 10 staan ([PostgreSQL-record](https://eusovereigntyscore.eu/en/vendors/postgresql-selfhost); [Prometheus-record](https://eusovereigntyscore.eu/en/vendors/prometheus)).
Dat ene verschil verklaart 18 punten totaalscore (90 JES-punten gedeeld door 5).

De derde is dat Zwitserland als Europees telt.
Zitadel (St. Gallen) krijgt JES 100, terwijl de methodetekst "overig niet-EU" op 50 zet ([Zitadel-record](https://eusovereigntyscore.eu/en/vendors/zitadel)).
De site definieert Europees als EU/EER plus Zwitserland, wat dit verklaart, maar het staat niet in de jurisdictieregel zelf.

De vierde is dat één record de SaaS-variant en de zelfgehoste variant mengt.
Zitadel krijgt DRS 50 omdat ZITADEL Cloud op Google Cloud draait met regio's in de VS en Australië, en dat speelt bij een zelfgehoste Zitadel in SRDP niet ([Zitadel-record](https://eusovereigntyscore.eu/en/vendors/zitadel)).
Grafana staat alleen als "Grafana Labs" (55), zonder apart record voor zelfgehoste Grafana OSS ([Grafana-record](https://eusovereigntyscore.eu/en/vendors/grafana)).

De vijfde is dat de steward telt, en de werkgever van de ontwikkelaars niet.
DuckDB houdt JES 100 omdat de Nederlandse DuckDB Foundation de IP en merken houdt, hoewel het ontwikkelteam DuckLabs sinds september 2026 een AWS-dochter is ([DuckDB-record](https://eusovereigntyscore.eu/en/vendors/duckdb); [DuckDB-blog](https://duckdb.org/2026/08/26/ducklabs-to-join-aws)).
Een record voor DuckLabs als bedrijf zou volgens de eigen regel ("EU-dochter van een VS-groep 10") veel lager uitkomen.

De zesde is dat bibliotheken en ontwikkelgereedschap vaak ontbreken.
Een zoektocht over alle 10.350 records vond geen oauth2-proxy, marimo, FastAPI, Quarto, Helm, NATS, DuckLake, GitHub Container Registry of Docker Hardened Images ([catalogus](https://eusovereigntyscore.eu/llms.txt)).
De catalogus is gebouwd rond producten die een inkoper aanschaft, dus componenten zonder leveranciersrelatie vallen erbuiten.

De zevende is dat supply-chain-beveiliging (SBOM's, ondertekende images, herkomst van afhankelijkheden) niet gemeten wordt.
De keten telt alleen mee via de eigendomsketen en een bonus voor een Europese hostingketen ([llms.txt](https://eusovereigntyscore.eu/llms.txt)).
Juist daar zit voor SRDP het grootste risico, zoals verderop blijkt.

De achtste is dat de "Europese alternatieven" per categorie op score gesorteerd zijn, zonder toets op functionele gelijkwaardigheid.
De makers erkennen dat "niet elke Europese leverancier in een categorie automatisch een volledige functionele vervanger is" ([Dutch IT Channel](https://www.dutchitchannel.nl/news/762455/eu-sovereignty-score-licht-6.800-softwareleveranciers-door-op-autonomie)).
Wie op de lijst alleen naar de hoogste score kijkt, krijgt dus soms een desktopapplicatie als alternatief voor een webplatform.

Daarbij komt dat de gegevens ongelijk vers zijn.
PostgreSQL, MinIO, OVHcloud en Scaleway zijn voor het laatst gecontroleerd op 2 juli 2026, Microsoft Entra op 23 oktober 2026 ([Entra-record](https://eusovereigntyscore.eu/en/vendors/microsoft-entra)).
Er is geen onafhankelijke review, academische validatie of adviesraad gevonden, en de bewijslabels per feit staan niet in de machineleesbare versie van de pagina's.

## De SRDP-stack valt uiteen in drie scorebanden

De onderstaande tabellen combineren de site-scores met eigendom, licentie, recente wijzigingen en standaardtelemetrie.
De eerste tabel dekt de runtime, de tweede de levering, identiteit en hosting.

### Runtime-componenten

| Component | Score (JES/DRS/CKS/PLS/SRS) | Steward, HQ | Licentie | Eigendom of licentie 2025-2026 | Telemetrie standaard, status repo | Advies |
|:---|:---|:---|:---|:---|:---|:---|
| PostgreSQL | 100 (100/100/100/100/100) | PGDG, community | PostgreSQL License (nv) | Geen wijziging | Geen bekend | Houden |
| DuckDB en DuckLake | 100 (100/100/100/100/100); DuckLake geen eigen record | DuckDB Foundation, Amsterdam | MIT | DuckLabs sinds september 2026 AWS-dochter; IP blijft bij Foundation | Haalt extensies standaard op bij extensions.duckdb.org; repo zet `autoinstall_known_extensions` uit als extensies in de image zitten | Houden; extensies in de image blijven bakken |
| Polars | 94 (100/100/100/70/100) | Polars B.V., Amsterdam | MIT | Series A 2025 geleid door Accel, met Bain Capital Ventures (VS) | Niet geverifieerd (nv: geen) | Houden |
| dlt | 92 (100/100/100/70/90) | dltHub, Berlijn | Apache 2.0 | Seed 2025 geleid door Bessemer (VS) | Standaard aan; geen instelling in repo gevonden | Telemetrie uitzetten |
| Garage | 99 (100/100/100/95/100) | Deuxfleurs (Franse vereniging), NLnet/NGI-subsidie | AGPLv3 | Geen; groeit door het vertrek van MinIO | Niet van toepassing | Houden; image zelf bouwen of uit EU-registry |
| Dagster | 73 (10/100/100/80/75) | Dagster Labs, VS | Apache 2.0 | Prefect kondigde op 13 juli 2026 overname aan; afronding niet bevestigd | Standaard aan; repo zet uit in Compose en Helm | Houden; exitpad documenteren |
| Marquez | 73 (10/100/100/80/75) | LF AI & Data, VS | Apache 2.0 | Geen | Niet geverifieerd | Houden |
| OpenLineage | 71 (10/100/100/80/65) | LF AI & Data, VS | Apache 2.0 | Geen | Niet geverifieerd | Houden |
| FastAPI en Pydantic | Geen record | FastAPI Labs en Pydantic Services Inc. (Sequoia-gefinancierd) | MIT | Geen | Niet geverifieerd (nv: geen) | Houden |
| marimo | Geen record | Marimo Inc., sinds oktober 2025 CoreWeave (VS) | Apache 2.0 (nv) | Overname door CoreWeave | Editor-telemetrie niet gevonden | Houden; telemetrie nagaan |
| Streamlit | 71 (10/100/100/80/65) | Snowflake, VS | Apache 2.0 | Snowflake sinds 2022 | `gatherUsageStats` standaard `true`; repo-Dockerfile zet het niet uit | Vlag uitzetten |
| Quarto | Geen record | Posit PBC, VS | MIT sinds 1.4 | Geen | Niet geverifieerd | Houden |
| Traefik Proxy | 88 (100/100/90/60/90) | Traefik Labs, Lyon (HQ omstreden met San Francisco) | MIT | Geen | `checkNewVersion` standaard aan, stuurt versie en publiek IP; niet gezet in repo | `checkNewVersion=false` in Compose en Helm |
| Zitadel | 86 (100/50/90/100/90) | CAOS/Zitadel, St. Gallen; VC uit India en VS | AGPL-3.0 sinds v3 | Overstap van Apache 2.0 naar AGPL in 2025 | Niet geverifieerd | Houden; SURFconext en eduID als upstream |
| oauth2-proxy | Geen record | Community, CNCF Sandbox sinds oktober 2025 | MIT (nv) | Toegetreden tot CNCF | Niet geverifieerd | Houden; image spiegelen |
| NATS (stretch) | Geen record | CNCF; Synadia levert de meeste maintainers | Apache 2.0 | Synadia probeerde in 2025 een BSL-overstap; merk ging naar de Linux Foundation | Niet geverifieerd | Stretch is verantwoord |
| OpenMetadata (stretch) | 71 (10/100/90/80/75) | Collate, Menlo Park (VS) | Apache 2.0 | Series A 2025 (Venrock) | Niet geverifieerd | Alleen bij echte catalogusbehoefte |

Bronnen voor deze tabel zijn de site-records voor [DuckDB](https://eusovereigntyscore.eu/en/vendors/duckdb), [Polars](https://eusovereigntyscore.eu/en/vendors/polars), [dlt](https://eusovereigntyscore.eu/en/vendors/dlthub), [Garage](https://eusovereigntyscore.eu/en/vendors/garage), [Dagster](https://eusovereigntyscore.eu/en/vendors/dagster), [Marquez](https://eusovereigntyscore.eu/en/vendors/marquez), [OpenLineage](https://eusovereigntyscore.eu/en/vendors/openlineage), [Streamlit](https://eusovereigntyscore.eu/en/vendors/streamlit), [Traefik](https://eusovereigntyscore.eu/en/vendors/traefik), [Zitadel](https://eusovereigntyscore.eu/en/vendors/zitadel) en [OpenMetadata](https://eusovereigntyscore.eu/en/vendors/openmetadata).
De eigendomsfeiten komen uit [DuckDB](https://duckdb.org/2026/08/26/ducklabs-to-join-aws), [Dagster](https://dagster.io/blog/prefect-is-acquiring-dagster), [Polars](https://pola.rs/posts/series_a/), [Berlin Partner over dltHub](https://invest-in.berlin/n/python-data-tool-dlthub-lands-8m-seed-funding/), [CoreWeave](https://coreweave.com/news/coreweave-acquires-marimo-to-unify-the-generative-ai-developer-workflow), [TechCrunch over Streamlit](https://techcrunch.com/2022/03/02/snowflake-acquires-streamlit-for-800m-to-help-customers-build-data-based-apps), [Quarto](https://quarto.org/license), [Zitadel](https://zitadel.com/blog/apache-to-agpl), [CNCF over oauth2-proxy](https://www.cncf.io/projects/oauth2-proxy/), [CNCF over NATS](https://www.cncf.io/announcements/2025/05/01/cncf-and-synadia-align-on-securing-the-future-of-the-nats-io-project/) en [Collate](https://www.getcollate.io/blog/pr-collate-raises-10m-series-a-to-solve-the-data-intelligence-challenges-for-enterprise-customers).
De telemetriefeiten komen uit de documentatie van [Dagster](https://dagster.io/docs/about/telemetry), [Streamlit](https://docs.streamlit.io/develop/api-reference/configuration/config.toml), [dlt](https://dlthub.com/docs/reference/telemetry) en [Traefik](https://doc.traefik.io/traefik/contributing/data-collection/), en de repo-status uit `config/dagster/dagster.yaml`, `deploy/kubernetes/srdp-chart/values.yaml`, `src/srdp/io/ducklake.py`, `config/traefik/traefik.yml` en `projects/cbs-example/streamlit/Dockerfile`.

### Levering, identiteit en hosting

| Component | Score (JES/DRS/CKS/PLS/SRS) | Steward, HQ | Licentie | Eigendom of licentie 2025-2026 | Advies demo | Advies pad B |
|:---|:---|:---|:---|:---|:---|:---|
| Kubernetes | 73 (10/100/100/80/75) | CNCF/Linux Foundation, VS | Apache 2.0 | Geen | Houden | Houden; K3s (96) als distributie overwegen |
| Helm | Geen record | CNCF | Apache 2.0 (nv) | Geen | Houden | Charts spiegelen; drie subchart-repo's staan op GitHub Pages |
| Docker Compose en Engine | Geen eigen record; Docker Desktop 17 | Docker Inc., VS | Apache 2.0 (nv) | Geen | Houden | Docker Desktop niet voorschrijven |
| Docker Hub | 17 (10/0/20/40/15) | Docker Inc., VS | Dienst | Geen | Digests blijven pinnen | Spiegelen naar EU-registry |
| Docker Hardened Images (dhi.io) | Geen record | Docker Inc., VS | Apache 2.0, gratis sinds december 2025 | Gratis gemaakt; pull vraagt een Docker-login | Houden | Spiegelen of herbouwen; SUSE BCI of Debian als terugval |
| Bitnami Postgres-subchart | Geen record | Broadcom, VS | Gratis alleen tag `latest` | Broadcom beperkte de gratis catalogus in 2025 | Vervangen door officiële `postgres`-image | Of CloudNativePG (71) |
| GitHub, Actions, ghcr.io | 27 (10/50/20/40/15); ghcr.io geen eigen record | Microsoft, VS | Dienst | Geen | Houden | Forgejo (99) of Codeberg (90) met Woodpecker (97) |
| OpenTofu | 71 (10/100/100/80/65) | Linux Foundation, CNCF Sandbox | MPL-2.0 | CNCF Sandbox sinds april 2025 | Houden | Houden |
| uv, ruff, ty | Geen record | Astral, overname door OpenAI aangekondigd maart 2026 | MIT en Apache 2.0 | Overname aangekondigd | Houden | Volgen; alleen build, geen productiedata |
| Microsoft Entra ID | 27 (10/50/20/40/15) | Microsoft, VS | SaaS | Geen | Achter Zitadel als vervangbare upstream | SURFconext en eduID als gelijkwaardige upstream |
| OVHcloud (pad B) | 75 (100/100/60/60/55) | OVH Groupe, Roubaix; Euronext, familie Klaba meerderheid | Proprietary | Derde SecNumCloud-kwalificatie in september 2026 | Niet van toepassing | DICTU-toets; MKS valt buiten SecNumCloud |
| Scaleway | 75 (100/100/60/60/55) | iliad, Parijs | Proprietary | SecNumCloud in kwalificatie; SEAL-3 in EC-aanbesteding | Niet van toepassing | Tweede optie naast OVHcloud |

Bronnen zijn de site-records voor [Kubernetes](https://eusovereigntyscore.eu/en/vendors/kubernetes), [Docker Hub](https://eusovereigntyscore.eu/en/vendors/docker-hub), [Docker Desktop](https://eusovereigntyscore.eu/en/vendors/docker-desktop), [GitHub](https://eusovereigntyscore.eu/en/vendors/github), [OpenTofu](https://eusovereigntyscore.eu/en/vendors/opentofu), [Entra](https://eusovereigntyscore.eu/en/vendors/microsoft-entra), [OVHcloud](https://eusovereigntyscore.eu/en/vendors/ovhcloud) en [Scaleway](https://eusovereigntyscore.eu/en/vendors/scaleway).
De overige feiten komen uit [Docker over DHI](https://www.docker.com/press-release/docker-makes-hardened-images-free-open-and-transparent-for-everyone/), [Docker DHI-documentatie](https://docs.docker.com/dhi/), [heise over Bitnami](https://heise.de/-10505540), [OpenAI over Astral](https://openai.com/index/openai-to-acquire-astral), [OVHcloud](https://corporate.ovhcloud.com/en/newsroom/news/ovhcloud-obtains-secnumcloud-qualification-snc-cloud-platform/), [Qovery over MKS en Kapsule](https://www.qovery.com/blog/numspot-ovhcloud-scaleway-secnumcloud-sovereign-cloud-comparison) en de [Europese Commissie](https://commission.europa.eu/news-and-media/news/commission-advances-cloud-sovereignty-through-strategic-procurement-2026-04-17_en).

De drie banden vertellen elk een eigen verhaal.
De bovenste band (86 tot 100) is de kern van het platform, namelijk opslag, query-engine, dataframes, ingestie, ingress en identiteit, en daar heeft SRDP al de meest soevereine realistische keuze.
De keuze voor Garage boven MinIO is het duidelijkste voorbeeld, want de site zet ze op **99 tegen 27** en adviseert MinIO-gebruikers de netwerktoegang te beperken en te migreren ([MinIO-record](https://eusovereigntyscore.eu/en/vendors/minio)).
MinIO zette zijn community-editie op 3 december 2025 in onderhoudsmodus en stuurt gebruikers naar het betaalde AIStor ([Linuxiac](https://linuxiac.com/minio-ends-active-development/)).

De middenband (71 tot 73) bestaat uit stichtingsprojecten en Amerikaanse open-source-leveranciers die je zelf host.
Voor die componenten zijn DRS en CKS al 100, omdat je de data en sleutels zelf beheert, en de lagere score komt bijna volledig uit JES 10.
Inhoudelijk telt hier vooral of één bedrijf de licentie kan veranderen, en dat is bij Dagster, Streamlit en OpenMetadata wel zo en bij Kubernetes, Marquez en OpenLineage niet.

De onderste band (17 tot 27) bestaat uit Amerikaanse diensten, en geen van die diensten verwerkt productiedata van de hogeschool, op Entra na.
GitHub, Docker Hub en dhi.io zien alleen code, synthetische data en images.
Entra ziet geen data, maar beslist wel wie mag inloggen.

## De zwakste schakels liggen rond de runtime, in keten en login

Het grootste soevereiniteitsrisico voor SRDP is de toeleveringsketen, en dat risico is in 2025 tweemaal werkelijkheid geworden.
Broadcom beperkte de gratis Bitnami-catalogus tot hardened images met alleen de tag `latest`, en oudere versies verhuisden naar een bevroren `bitnamilegacy`-archief zonder updates ([heise](https://heise.de/-10505540); [The New Stack](https://thenewstack.io/broadcom-ends-free-bitnami-images-forcing-users-to-find-alternatives/)).
MinIO stopte in oktober 2025 met gratis images en binaries ([Linuxiac](https://linuxiac.com/minio-ends-active-development/)).
SRDP gebruikt in Kubernetes nog `bitnami/postgresql`, `bitnami/postgres-exporter` en `bitnami/os-shell`, op digest gepind met de opmerking dat Renovate ze niet volgt (repo: `deploy/kubernetes/srdp-chart/values.yaml`).
De subchart komt uit SRDP zelf (commit `4fb8d0c`) en is geen wijziging van de demo.
Docker Compose gebruikt de officiële image `postgres:18-alpine`, dus de demo van pad A raakt Bitnami niet.
Elke image komt uit een registry van een Amerikaans bedrijf, namelijk Docker Hub, ghcr.io (Microsoft), quay.io (IBM/Red Hat) of dhi.io (Docker), en drie subchart-repo's draaien op GitHub Pages (repo: `deploy/kubernetes/srdp-chart/Chart.yaml`).
De images van Docker Hardened Images zijn sinds december 2025 gratis en Apache 2.0, maar een pull van dhi.io vraagt een login met een Docker-account ([Docker](https://www.docker.com/press-release/docker-makes-hardened-images-free-open-and-transparent-for-everyone/); [Docker docs](https://docs.docker.com/dhi/)).
De goedkoopste mitigatie voor al deze afhankelijkheden is één Europees registry en chart-mirror, omdat die de deploy loskoppelt van Docker Hub, ghcr.io, quay.io, dhi.io en GitHub Pages zonder één component te vervangen.

SRDP komt bij Docker Hub uit omdat de upstream-projecten daar publiceren.
PostgreSQL, Traefik, Garage en Marquez komen van Docker Hub, Zitadel komt van ghcr.io en oauth2-proxy komt van quay.io (repo: `deploy/docker/docker-compose.yml`).
SRDP publiceert zijn eigen images naar `ghcr.io/srdp-hub` en spiegelt de DHI-basisimages daarheen met `.github/workflows/mirror.yml` (repo).
De instelling `[deploy] registry` in `srdp.toml` geldt alleen voor de images die SRDP zelf bouwt, en de images van derden staan vast in Compose en de chart.
Een registry met proxy-cache, zoals Harbor, werkt daarom het best op het niveau van de container-runtime, zodat Compose en de chart ongewijzigd blijven.
Voor SRDP-upstream ligt een instelbaar registry voor de images van derden voor de hand, en voor de HHs ligt de OVHcloud Managed Private Registry (74) voor de hand, omdat die op Harbor draait en bij pad B past.
De digests blijven gepind, dus de integriteit hangt niet van het registry af.
Een eigen registry verbetert de beschikbaarheid en de controle, en de herkomst van de images verandert er niet door.

De tweede zwakke schakel is de identiteitsbron.
OCW noemt identiteits- en toegangsoplossingen uitdrukkelijk "de eerste prioriteit om digitale autonomie te versterken", omdat ze de toegang tot het hele ecosysteem vormen en vaak in handen van niet-Europese aanbieders zijn ([Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)).
Microsoft verklaarde in 2025 tegenover de Franse Senaat dat het niet kan garanderen dat data niet aan Amerikaanse autoriteiten wordt overgedragen ([The Register](https://theregister.com/2025/07/25/microsoft_admits_it_cannot_guarantee)).
DICTU legt uit dat onder de CLOUD Act de jurisdictie het moederbedrijf volgt en niet de datalocatie ([DICTU](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)).
Dezelfde kwetsbaarheid zit in SURF's eigen soevereine diensten, want UvA-gebruikers van de SURF-Nextcloud loggen nog steeds via Microsoft in ([Folia](https://www.folia.nl/actueel/169923/nieuwe-clouddienst-moet-hoger-onderwijs-bevrijden-uit-greep-van-big-tech)).
SURFconext ondersteunt OIDC voor relying parties, dus Zitadel kan SURFconext als upstream gebruiken naast of in plaats van Entra ([SURF wiki](https://wiki.surfnet.nl/x/WYGa)).
Veel instellingen hangen Entra zelf achter SURFconext ([Microsoft Learn](https://learn.microsoft.com/entra/identity/saas-apps/surfconext-tutorial)), dus de afhankelijkheid verschuift eerder dan dat ze verdwijnt.
eduID als tweede upstream maakt het verhaal pas sluitend, omdat het platform dan blijft werken als de Entra-tenant wegvalt, en alle instellingen in het vervolgonderwijs hebben afgesproken eduID uiterlijk in 2031 te gebruiken ([Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)).
De hogeschool eist dat het platform Entra ID ondersteunt, dus Entra blijft de primaire bron.
De soevereiniteitswinst zit in de broker, want Zitadel staat tussen Entra en de apps, en de apps en de API zien alleen tokens van Zitadel.
Entra blijft daardoor vervangbaar zonder wijziging in de rest van de stack.
SURFconext en eduID zijn een optionele tweede upstream voor later, en ze vervangen Entra niet.

De derde zwakke schakel bestaat uit Amerikaanse single-vendor-componenten met telemetrie die standaard aanstaat.
Dagster, Streamlit en dlt sturen standaard gebruiksgegevens, en Traefik stuurt standaard zijn versie en het publieke IP-adres naar `update.traefik.io` ([Dagster](https://dagster.io/docs/about/telemetry); [Streamlit](https://docs.streamlit.io/develop/api-reference/configuration/config.toml); [dlt](https://dlthub.com/docs/reference/telemetry); [Traefik](https://doc.traefik.io/traefik/contributing/data-collection/)).
SRDP zet Dagster-telemetrie al uit in Compose en Helm, en DuckDB downloadt geen extensies als ze in de image zitten (repo).
Voor Streamlit, dlt en Traefik vond ik in de repo geen uitschakeling, en dat zijn drie regels configuratie.
De eigendomsbewegingen in deze groep zijn opvallend talrijk voor één jaar.
Dagster Labs gaat naar Prefect, DuckLabs naar AWS, marimo naar CoreWeave en Astral naar OpenAI ([Dagster](https://dagster.io/blog/prefect-is-acquiring-dagster); [DuckDB](https://duckdb.org/2026/08/26/ducklabs-to-join-aws); [CoreWeave](https://coreweave.com/news/coreweave-acquires-marimo-to-unify-the-generative-ai-developer-workflow); [OpenAI](https://openai.com/index/openai-to-acquire-astral)).
Elke ranking van vóór die deals is op dat punt verouderd.

## Per rol bestaat bijna altijd een Europees alternatief, behalve voor catalogus en notebooks

Voor de meeste rollen gebruikt SRDP al de meest soevereine optie die voor een klein team realistisch is.
De rollen waar een duidelijk soevereiner en nog haalbaar alternatief bestaat zijn orkestratie, code-hosting en CI, base images, de Postgres-chart en de apps.

| Rol | Huidig (score) | Soevereiner alternatief (score) | Kanttekening | Overstapkosten |
|:---|:---|:---|:---|:---|
| Orkestratie | Dagster (73) | Kestra, Frankrijk (94); Apache Airflow 3 (71, ASF) | Kestra werkt met YAML en Java en kent geen asset-model; Airflow heeft een officiële OpenLineage-provider | Hoog |
| Engine en tabelformaat | DuckDB + DuckLake (100) | Houden; Iceberg met Lakekeeper (Vakamo, Duitsland) als interop-pad | Apache Iceberg scoort 71, Lakekeeper heeft geen record | Middel |
| Ingestie | dlt (92) | Houden | Airbyte scoort 27 en staat onder ELv2 | Geen |
| API | FastAPI (geen record) | Houden; Litestar (nv) als leveranciersvrij alternatief | Geen soevereiniteitswinst die de overstap rechtvaardigt | Middel |
| Catalogusdatabase | Postgres via Bitnami | Officiële `postgres`-image of CloudNativePG (71) | CloudNativePG scoort lager, maar haalt Broadcom eruit | Laag tot middel |
| Objectopslag | Garage (99) | Houden; SeaweedFS (nv) bij grote schaal; SURF Object Store (Ceph, S3) voor productie | Ceph scoort 73 | Geen |
| Identity provider | Zitadel (86) | Houden; Keycloak (73, CNCF) | Keycloak wint op governance, Zitadel op Europese jurisdictie | Middel |
| Auth-proxy | oauth2-proxy (geen record) | Houden; Authelia (79, Australië) | Geen winst | Laag |
| Ingress | Traefik (88) | Houden; Caddy (96) | Caddy dekt de Kubernetes-ingressrol minder goed (nv) | Geen |
| Lineage | Marquez/OpenLineage (71 tot 73) | Houden | Stichtingsgovernance | Geen |
| Datacatalogus | OpenMetadata (71) | DataHub (71); geen Europese optie | Alle serieuze opties zijn Amerikaanse leveranciers | Niet van toepassing |
| Apps en notebooks | Streamlit (71), marimo, Quarto | Voilà/Jupyter (JupyterLab 71), Superset (73), Evidence (79, Canada) | Geen drop-in-vervanger voor Streamlit | Middel |
| Code, CI, registry | GitHub (27) | Forgejo (99), Codeberg (90), GitLab (55), Woodpecker CI (97), Harbor (71), OVHcloud Managed Private Registry (74) | Codeberg biedt Forgejo Actions slechts beperkt; lighthouse ondersteunt nu GitHub en GitLab, en Forgejo staat op de roadmap | Middel tot hoog |
| Base images | DHI (geen record) | Debian-images (Debian 73), SUSE BCI (nv) | Meer CVE-werk; geen Europese leverancier met de breedte van DHI | Middel |
| Kubernetes | Kubernetes (73) | K3s (96, SUSE Luxemburg), Gardener (99) | Distributie, geen vervanging van Kubernetes | Laag |
| Hosting | OVHcloud (75) | Scaleway (75), Hetzner (75), STACKIT (71), SURF | De managed clouds komen niet boven 75 omdat ze closed source zijn | Middel |

Bronnen zijn de site-records voor [Kestra](https://eusovereigntyscore.eu/en/vendors/kestra), [Airflow](https://eusovereigntyscore.eu/en/vendors/apache-airflow), [Iceberg](https://eusovereigntyscore.eu/en/vendors/apache-iceberg), [Airbyte](https://eusovereigntyscore.eu/en/vendors/airbyte), [CloudNativePG](https://eusovereigntyscore.eu/en/vendors/cloudnative-pg), [Ceph](https://eusovereigntyscore.eu/en/vendors/ceph), [Keycloak](https://eusovereigntyscore.eu/en/vendors/keycloak), [Caddy](https://eusovereigntyscore.eu/en/vendors/caddy), [DataHub](https://eusovereigntyscore.eu/en/vendors/datahub), [JupyterLab](https://eusovereigntyscore.eu/en/vendors/jupyterlab), [Superset](https://eusovereigntyscore.eu/en/vendors/apache-superset), [Evidence](https://eusovereigntyscore.eu/en/vendors/evidence-bi), [Forgejo](https://eusovereigntyscore.eu/en/vendors/forgejo), [Codeberg](https://eusovereigntyscore.eu/en/vendors/codeberg), [Harbor](https://eusovereigntyscore.eu/en/vendors/harbor), [K3s](https://eusovereigntyscore.eu/en/vendors/k3s) en [STACKIT](https://eusovereigntyscore.eu/en/vendors/stackit), plus [Lakekeeper](https://github.com/lakekeeper/lakekeeper), [Airflow OpenLineage](https://airflow.apache.org/docs/apache-airflow-providers-openlineage/stable/guides/structure.html) en [Codeberg CI](https://docs.codeberg.org/ci).

Twee keuzes verdienen een expliciete afweging.
Bij orkestratie is Kestra de enige Europese orkestrator met echte tractie, met een Series A van $25 miljoen in maart 2026 geleid door RTP Global ([tech.eu](https://tech.eu/2026/03/31/kestra-raises-25m-series-a-to-build-the-enterprise-orchestration-standard/)).
Het YAML- en Java-model past slecht bij de Python-assets en de DuckLake IO-manager van SRDP, en of Kestra OpenLineage ondersteunt is niet gevonden.
Dagster houden is verdedigbaar, omdat Apache 2.0 forken mogelijk maakt en de klant-FAQ belooft dat er geen plannen zijn om Dagster in Prefect op te laten gaan ([Dagster FAQ](https://dagster.io/dagster-customer-faq)).
Kies Prefect daarom niet als "alternatief", want na de overname zitten beide onder één Amerikaans bedrijf.
Bij identiteit wint Keycloak op governance (CNCF, geen eenzijdige licentiewissel mogelijk) en Zitadel op Europese jurisdictie.
Zitadel heeft al één keer van licentie gewisseld, al werd de licentie daarbij strenger copyleft en dus niet gesloten ([Zitadel](https://zitadel.com/blog/apache-to-agpl)).
Voor een hogeschool die SURFconext als upstream gebruikt, maakt dat verschil weinig uit, dus houd Zitadel.

### De integratielaag heeft het meeste al, en SURFeduhub doet de rest

SRDP dekt de integratierollen grotendeels al af.
Traefik met oauth2-proxy en Zitadel vervult de gateway-rol, Dagster met dlt de batch-integratie en de mutatiedatum-simulatie van CDC, Marquez de lineage en FastAPI de onderwijs-API in OOAPI/OEAPI v6-vorm.
Die FastAPI-endpoint is precies wat SURFeduhub van een dataleverancier verwacht.
SURFeduhub is een gateway waarin elke instelling een eigen OEAPI-endpoint als dataleverancier draait, waarbij applicaties zoals eduXchange data opvragen op basis van contracten en SURFeduhub de data alleen doorgeeft en niet opslaat ([SURF/EUNIS TNC26](https://indico.geant.org/event/6/contributions/588/attachments/478/1183/20260609%20-%20A%20Federated%20approach%20to%20course%20data.pdf)).
SURF koppelt de hub in een pilot met Finland en Spanje aan een Europese federatie, wat de OEAPI-vorm van de API extra waarde geeft.
Voor interne consumenten en het onderwijsdomein is een apart API-managementproduct daarom niet nodig.

Wat werkelijk ontbreekt zijn een broker voor events (NATS, al gepland als stretch), log-gebaseerde CDC voor bronnen die dat toelaten (Debezium) en eventueel een lichte engine voor berichtniveau-integratie tussen systemen.
De tabel geeft de opties met hun site-score.

| Rol | Optie | Score | Steward volgens site | Opmerking |
|:---|:---|---:|:---|:---|
| Gateway | Traefik Proxy | 88 | Frankrijk | Al in SRDP |
| Gateway | Otoroshi | 100 | Frankrijk (MAIF) | Apache 2.0; hoogste score in de categorie |
| Gateway | KrakenD | 92 | Spanje | Stateless en eenvoudig |
| Gateway | GovWay | 99 | Italië | Overheidsgericht |
| Gateway | Envoy Gateway | 71 | VS (CNCF) | Gateway API-native |
| Gateway | Apache APISIX | 73 | VS (ASF) | Hoofdsponsor API7.ai heeft Chinese oorsprong (nv) |
| API-management | Gravitee | 55 | VS (Denver) | Opgericht in Lille, maar de site plaatst het HQ in Denver |
| API-management | WSO2 API Manager | 71 | VS | Eigenaar is het Zweedse EQT |
| API-management | Tyk | 63 | Verenigd Koninkrijk | Dashboard proprietary (nv) |
| API-management | Kong Gateway | 60 | VS | OSS-images na 3.9 gestopt volgens de community |
| API-management | Azure API Management | 27 | VS | Alleen ter referentie |
| Integratie | Frank!Framework | 99 | Nederland (WeAreFrank!, Rotterdam) | Apache 2.0, XML-configuratie |
| Integratie | Apache Camel | 71 | VS (ASF) | Sterk op berichtniveau |
| Integratie | Apache NiFi, Apache Hop | 73 | VS (ASF) | Overlapt met Dagster |
| Integratie | Node-RED | 73 | VS (OpenJS) | Prototyping |
| Integratie | Alumio | 70 | Nederland | Proprietary iPaaS, e-commercefocus |
| Integratie | Frends | 69 | Finland | Proprietary iPaaS |
| Integratie | n8n | 67 | Duitsland | Sustainable Use License, geen OSI-open-source |
| Integratie | MuleSoft, Boomi | 27 | VS | Alleen ter referentie |
| Integratie | Azure Logic Apps, Azure Data Factory | 32 | VS | Alleen ter referentie |
| Uitwisseling | X-Road | 96 | Estland (NIIS) | Data-uitwisselingslaag tussen organisaties |
| Eventing | NATS JetStream | Geen record | CNCF | Licht; merk sinds 2025 bij de Linux Foundation |
| Eventing | Apache Kafka, Strimzi | 73, 71 | VS (ASF, CNCF) | Zwaarder; beste Debezium-match |
| Eventing | RabbitMQ | 73 | VS (Broadcom) | Community-ondersteuning versmald sinds 2024 |
| Eventing | Redpanda | 55 | VS | BSL, geen open source |
| CDC | Debezium | 71 | VS (Commonhaus, Florida) | Echte CDC |
| CDC | dlt incrementeel | 92 | Duitsland | Al in SRDP |
| CDC | Airbyte, Fivetran | 27 | VS | Overlapt met dlt |

Bronnen zijn de catalogusvermeldingen voor [Otoroshi](https://eusovereigntyscore.eu/en/vendors/otoroshi), [KrakenD](https://eusovereigntyscore.eu/en/vendors/krakend), [Gravitee](https://eusovereigntyscore.eu/en/vendors/gravitee), [WSO2](https://eusovereigntyscore.eu/en/vendors/wso2-api), [Frank!Framework](https://eusovereigntyscore.eu/en/vendors/frank-framework), [Apache Camel](https://eusovereigntyscore.eu/en/vendors/apache-camel), [n8n](https://eusovereigntyscore.eu/en/vendors/n8n), [Frends](https://eusovereigntyscore.eu/en/vendors/frends), [Alumio](https://eusovereigntyscore.eu/en/vendors/alumio), [X-Road](https://eusovereigntyscore.eu/en/vendors/x-road), [Envoy Gateway](https://eusovereigntyscore.eu/en/vendors/envoy-gateway), [Kafka](https://eusovereigntyscore.eu/en/vendors/apache-kafka), [RabbitMQ](https://eusovereigntyscore.eu/en/vendors/rabbitmq), [Debezium](https://eusovereigntyscore.eu/en/vendors/debezium) en [Strimzi](https://eusovereigntyscore.eu/en/vendors/strimzi), plus [Kong-discussie](https://github.com/Kong/kong/discussions/14405), [WSO2 over EQT](https://wso2.com/about/news/eqt-completes-acquisition-of-wso2/), [RabbitMQ-beleid](https://www.rabbitmq.com/blog/2024/05/31/new-community-support-policy), [Debezium bij Commonhaus](https://www.infoq.com/news/2025/02/debezium-joins-commonhaus) en [Airbyte-licentie](https://docs.airbyte.com/developer-guides/licenses/license-faq).

Drie conclusies volgen uit deze tabel.
De eerste is dat NATS JetStream plus Debezium de kleinste uitbreiding is die echte events en CDC oplevert zonder Kafka-cluster, wat de Compose- en Kubernetes-voetafdruk gelijk en klein houdt.
Of Debezium Server een onderhouden NATS JetStream-sink heeft in de huidige release is echter niet geverifieerd, dus toets dat eerst.
De tweede is dat Frank!Framework (99) de opvallendste Nederlandse vondst is voor integratie op berichtniveau, met een Rotterdamse sponsor en een Apache 2.0-licentie, en het verdient een vergelijking met Apache Camel zodra er een echte systeem-tot-systeem-stroom nodig is.
Of Frank!Framework de overheidsprotocollen Digikoppeling en Edukoppeling ondersteunt, staat niet in de notities.
Als integratiepartij naast SRDP is WeAreFrank! een serieuze kandidaat, maar nog geen conclusie.
De rolverdeling is logisch, want SRDP doet de analytische data en de OEAPI-ontsluiting, en Frank!Framework zou de berichtstromen tussen operationele systemen doen.
Drie dingen ontbreken nog voor die conclusie.
Er is geen referentie in het onderwijs gevonden, de ondersteuning van Edukoppeling, Digikoppeling en NATS is onbekend, en de Java- en XML-stack vraagt andere kennis dan het Python-team van het dataplatform heeft.
Het integratieplatform valt bovendien buiten pad A, en de hogeschool kan al een iPaaS hebben.
Een gesprek met WeAreFrank! plus een referentiecheck bij een gemeente of overheidsklant is de goedkoopste volgende stap.
De derde is dat Gravitee, vaak als Frans genoemd, op de site op 55 uitkomt omdat de site het HQ in Denver plaatst, na een Series C geleid door het Amerikaanse Sixth Street Growth ([AlbionVC](https://albion.vc/spotlight/perspectives/why-we-invested-in-gravitee-seriesc/)).
KrakenD of Otoroshi zijn de soevereinere keuze als er ooit een developerportal of API-sleutels per afnemer nodig zijn.
n8n is een Duitse GmbH met overwegend Amerikaans kapitaal en een niet-OSI-licentie, dus geschikt voor automatisering door eindgebruikers en ongeschikt als institutionele integratieruggengraat ([n8n](https://blog.n8n.io/series-c/)).

## Officiële kaders scoren de hostinglaag, en geen componenten

Naast eusovereigntyscore.eu bestaan twee soorten instrumenten, namelijk private sites die per product scoren en officiële kaders die criteria en niveaus geven voor clouddiensten.
Geen officieel EU- of Nederlands instrument scoort individuele zelfgehoste open-source-componenten.

| Instrument | Van wie | Wat het oplevert | Dekt zelfgehoste OSS-componenten | Gewicht voor een hogeschool |
|:---|:---|:---|:---|:---|
| EC Cloud Sovereignty Framework | Europese Commissie, oktober 2025 | SEAL-0 tot SEAL-4 plus een gewogen score over acht doelstellingen | Nee; open licenties zijn één factor binnen SOV-6 (15%) | Hoog; het Rijkscloudbeleid verwijst ernaar |
| DICTU Toetsingsinstrument v1.0.1 | DICTU, januari 2026 | Vijf dimensies, vijftien criteria, elk op vijf niveaus | Nee; open source is één criterium | Hoog; Nederlands en bruikbaar in aanbestedingen |
| Herziening rijksbreed cloudbeleid | Rijksoverheid, 3 juli 2026 | Exitplan, risicoanalyse, advies tegen niet-EU-jurisdictie voor primaire processen | Nee | Middel; bindt het Rijk, geldt als sjabloon |
| UU Digital Autonomy Assessment Framework | Universiteit Utrecht | Autonomiescore per applicatie | Per applicatie, dus deels | Hoog; OCW beveelt het aan |
| BSI C3A en C5 | BSI, april 2026 | Gedetailleerde criteria op zes CSF-doelstellingen | Nee | Laag tot middel; Duits referentiekader |
| SecNumCloud | ANSSI | Kwalificatielijst per dienst | Nee | Middel; relevant voor OVHcloud |
| EuroStack "Buy European" | EuroStack, september 2025 | Pass/fail op jurisdictie plus vier dimensies | Nee | Laag; basis voor DICTU |
| Software Sovereignty Scale | Dries Buytaert, februari 2026 | A (copyleft zonder relicentierisico) tot E (buitenlands proprietary) | Ja, op licentie en auteursrecht | Laag formeel, nuttig als lens |
| OpenSSF Scorecard | OpenSSF | 0 tot 10 op 18 beveiligingschecks per repository | Ja, alleen beveiligingspraktijk | Laag formeel, nuttig voor keten |
| sovereigntyindex.eu | Onbekende operator | 226 diensten, letters A tot E en 0 tot 100 | Nee; geen van onze componenten gevonden | Laag |
| european-alternatives.eu | Privé | Catalogus zonder scores | Deels | Laag |
| EU Score (eu-score.tech) | Community, juni 2025 | Rating van ruim 2.000 oplossingen | Onbekend | Laag |

Bronnen zijn de [EC-uitleg](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en), [DICTU](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf), het [Rijkscloudbeleid](https://www.tweedekamer.nl/downloads/document?id=2026D35295), [UU](https://www.uu.nl/en/organisation/digital-autonomy/tools), [heise over C3A](https://heise.de/-11272828), [Qovery over SecNumCloud](https://www.qovery.com/blog/sovereign-cloud-options-french-public-sector-secnumcloud-vs-aws-europe), [EuroStack](https://eurostack.eu/wp-content/uploads/2025/09/buy-european-a-framework-for-strategic-procurement-29-september-25.pdf), [dri.es](https://dri.es/the-software-sovereignty-scale), [OpenSSF Scorecard](https://github.com/ossf/scorecard), [sovereigntyindex.eu](https://sovereigntyindex.eu/), [european-alternatives.eu](https://european-alternatives.eu/) en [Commanders Act over EU Score](https://www.commandersact.com/the-quantum-lounge/trends/eu-score-adtech-sovereignty/).

Wat telt als "Europees" verschilt per catalogus.
europeanpurpose.com noemt Kestra een Franse orkestrator, terwijl euro-stack.com Kestra als niet-Europees markeert ([europeanpurpose.com](https://europeanpurpose.com/tool/kestra); [euro-stack.com](https://euro-stack.com/solutions/kestra)).
Een rapport aan de hogeschool moet daarom altijd vermelden welke bron het gebruikt.
Sovereigntyindex.eu herbouwde zijn scoring op 17 november 2026, dus oudere scores van die site zijn niet vergelijkbaar ([sovereigntyindex.eu](https://sovereigntyindex.eu/)).
Buytaert wijst erop dat het EC-kader open licenties zwak weegt en relicentierisico niet meeneemt ([dri.es](https://dri.es/the-software-sovereignty-scale)).
Op zijn schaal komen Garage (AGPL, vereniging) en Forgejo (GPL, vereniging) op A of B, Zitadel op B, het grootste deel van de Apache- en MIT-stack op C en GitHub en Entra op E.
Die lens vult precies het gat dat eusovereigntyscore.eu laat, namelijk wie de licentie kan veranderen.

### Zo beargumenteer je soevereiniteit richting De Haagse Hogeschool

Begin bij de OCW-Kamerbrief van 2 juli 2026, want die geeft de beleidshaak.
OCW noemt "autonome dataopslag en -uitwisseling van belangrijke onderwijsgegevens" als een van vier gebieden waar het met de sectoren eigen voorzieningen wil, naast identiteit, toegang tot leermiddelen en verantwoorde AI ([Kamerstuk 32 034 nr. 83](https://zoek.officielebekendmakingen.nl/kst-32034-83.pdf)).
Een soeverein institutioneel dataplatform valt daar direct onder.
De brief zegt ook dat OCW en EZK met SURF, SIVON en de sectorverenigingen verkennen of een minimale "soevereiniteitscore" haalbaar is voor aanbieders van essentiële onderwijsprocessen, in lijn met de voorgestelde Cloud and AI Development Act.
Die sectorscore bestaat nog niet, en eusovereigntyscore.eu is die score uitdrukkelijk niet.
Wie de site citeert, moet die twee dus uit elkaar houden.
De brief beveelt instellingen verder aan het UU Digital Autonomy Assessment Framework te gebruiken om te bepalen welke applicaties de meeste urgentie hebben.

Gebruik vervolgens DICTU voor de hostinglaag en de platformdienst als geheel.
DICTU kent vijftien criteria in vijf dimensies (Juridisch, Data & AI, Technologie, Operationeel, Mens), elk op vijf niveaus, en de juridische dimensie is een harde voorwaarde ([DICTU](https://www.dictu.nl/sites/default/files/bestanden/website/DICTU%20Toetsingsinstrument%20Soevereiniteit%20Clouddiensten%20v1.0.1.pdf)).
Een zelfgehoste open-source-stack scoort hoog op de technologiecriteria, omdat open source op niveau 4 ("Volledig opensource") uitkomt en de omkeerbaarheid sterk is door de deploy met één commando en open formaten (Parquet via DuckLake, PostgreSQL).
Op de juridische en operationele criteria erft de stack de scores van de hostingpartij, en daar moet OVHcloud zich bewijzen.
OVHcloud heeft een Amerikaanse dochter die rechtmatige Amerikaanse verzoeken honoreert, en een Canadese zaak uit 2025 laat zien dat een dochterstructuur geen volledige juridische firewall is ([OVH US](https://us.ovhcloud.com/legal/faqs/cloud-act/); [The Register](https://www.theregister.com/2025/11/27/canada_court_ovh)).
Managed Kubernetes van OVHcloud (MKS) valt volgens één vergelijking buiten de SecNumCloud-kwalificatie ([Qovery](https://www.qovery.com/blog/numspot-ovhcloud-scaleway-secnumcloud-sovereign-cloud-comparison)).

Plaats het geheel in het EC Cloud Sovereignty Framework, omdat het Rijkscloudbeleid daar in voetnoot 11 naar verwijst en de Commissie het in april 2026 gebruikte voor een aanbesteding van €180 miljoen ([Rijkscloudbeleid](https://www.tweedekamer.nl/downloads/document?id=2026D35295); [Europese Commissie](https://commission.europa.eu/news-and-media/news/commission-advances-cloud-sovereignty-through-strategic-procurement-2026-04-17_en)).
In die aanbesteding haalden Post Telecom (met OVHcloud en Clever Cloud), STACKIT en Scaleway SEAL-3.
Het Rijkscloudbeleid bindt de hogeschool niet, maar het verplichte, zelf geteste exitplan (geplande exit plus verstoring, met back-up buiten de cloud) is het meest concrete sjabloon dat er is.
Sinds 15 augustus 2026 geldt de Cyberbeveiligingswet, en OCW wijst bekostigde hogeronderwijsinstellingen aan als "belangrijke entiteit" ([Rijksoverheid](https://www.rijksoverheid.nl/actueel/nieuws/2026/08/15/cyberbeveiligingswet-en-wet-weerbaarheid-kritieke-entiteiten-vanaf-vandaag-van-kracht); [Eerste Kamer](https://www.eerstekamer.nl/behandeling/20260624/brief_regering_voortgang_aanpak_2/document3/f=/vmys2rjhi3zj.pdf)).
Daardoor geldt het strengste advies uit het cloudbeleid (geen niet-EU-jurisdictie voor primaire processen) niet direct voor de hogeschool.

Het sterkste verhaal combineert drie lagen.
De hostinglaag toets je met DICTU en plaats je in SEAL-termen.
De componentlaag beschrijf je met licentie en governance (Buytaert-schaal), met eusovereigntyscore.eu als visuele screening en met OpenSSF Scorecard voor beveiliging.
De identiteitslaag laat je in de demo zien met Zitadel als broker voor Entra, zodat de apps en de API alleen Zitadel kennen.
Een tweede upstream via SURFconext of eduID is later een kleine stap.
Die stap raakt de eerste prioriteit uit de OCW-brief.
Hij past ook bij het "digitaal noodpakket" waar de universiteiten aan werken na het verlies van e-mailtoegang bij het Internationaal Strafhof ([Resource online](https://www.resource-online.nl/index.php/2026/05/11/universiteiten-buigen-zich-over-hun-digitale-autonomie/)).

## Wat nu in de demo en wat later in pad B

De demo-acties kosten weinig en raken alleen configuratie en identiteit.
De pad B-acties raken de levering en hosting, en vragen een besluit van de hogeschool.
Volgens AGENTS.md moeten Compose en Kubernetes steeds samen veranderen, dus elke configuratieactie hieronder geldt voor beide.

| Actie | Waarom | Inspanning | Moment |
|:---|:---|:---|:---|
| Streamlit `gatherUsageStats=false` instellen | Standaard aan, nu niet uitgezet in de repo | Eén vlag | Demo |
| dlt-telemetrie uitzetten (`dlthub_telemetry=false`) | Standaard aan | Eén regel | Demo |
| Traefik `checkNewVersion=false` in Compose en Helm | Stuurt standaard versie en publiek IP naar Traefik Labs | Twee regels | Demo |
| Entra via Zitadel als broker aansluiten (staat al in de spec) | Entra is verplicht; apps en API zien alleen Zitadel | Middel | Demo |
| Soevereiniteitsprofiel per component in de docs, met drie lenzen (eusovereigntyscore, DICTU-criteria, Buytaert) | Maakt het gesprek met de hogeschool concreet en eerlijk | Laag | Demo |
| FastAPI-endpoint conform OEAPI v6 houden en SURFeduhub als extern API-management noemen | Geen API-managementproduct nodig | Geen | Demo |
| Bitnami-subchart vervangen door de officiële `postgres`-image of CloudNativePG, bij voorkeur als issue bij SRDP-upstream | Broadcom-afhankelijkheid en handmatige digest-updates verdwijnen; alleen relevant in Kubernetes | Laag tot middel | Pad B |
| EU-registry met proxy-cache en chart-mirror (OVHcloud Managed Private Registry of Harbor) | Koppelt deploy los van Docker Hub, ghcr.io, quay.io, dhi.io en GitHub Pages | Middel | Pad B |
| Forgejo zelf hosten of Codeberg gebruiken, eerst als spiegel van GitHub, zodra lighthouse Forgejo ondersteunt | GitHub scoort 27; Forgejo 99; Forgejo staat op de roadmap van lighthouse | Middel tot hoog | Pad B |
| Zitadel een tweede upstream geven via SURFconext of eduID | OCW-prioriteit identiteit; login blijft werken als de Entra-tenant wegvalt | Middel | Pad B, optioneel |
| DHI-images spiegelen en herbouwen, met SUSE BCI of Debian als terugval | DHI vraagt een Docker-login | Middel | Pad B |
| OVHcloud toetsen met DICTU en SEAL, SecNumCloud-diensten vergelijken met MKS (zie de sectie over vervolgwerk) | De hostinglaag bepaalt de juridische score | Middel | Pad B |
| SURF Object Store (S3) als DuckLake-opslag in productie onderzoeken | Sectoreigen opslag; Garage blijft voor lokaal | Onbekend | Pad B |
| Dagster houden en een exitnotitie naar Kestra of Airflow 3 schrijven | Eigendom wisselt via Prefect | Laag | Pad B |
| NATS plus Debezium toevoegen zodra een bron log-CDC toelaat | Kleinste uitbreiding voor events en CDC | Middel | Pad B |
| Frank!Framework of Apache Camel vergelijken voor stromen op berichtniveau | Nederlands en 99, of ASF en 71 | Middel | Pad B |
| Datacatalogus pas toevoegen bij echte behoefte | Geen Europese optie; Marquez dekt lineage | Geen | Pad B |

De hoogste prioriteit in de demo heeft de identiteitsroute via Zitadel.
Het platform laat dan zien dat de verplichte Entra-koppeling achter een eigen broker zit, en dat raakt wat OCW als eerste prioriteit noemt.
De telemetrievlaggen zijn klein, maar ze voorkomen dat iemand in een review vindt dat een "soeverein" platform standaard naar Amerikaanse en Franse leveranciers belt.

## Vervolgwerk: DICTU- en SEAL-toets van OVHcloud

Deze toets hoort bij pad B en is nog niet uitgevoerd.
Het doel is een score voor de hostinglaag in de twee instrumenten die de overheid erkent, zodat het gesprek met de hogeschool niet alleen op eusovereigntyscore.eu (OVHcloud 75) rust.

1. Bepaal welke OVHcloud-diensten pad B echt gebruikt, bijvoorbeeld MKS, Object Storage, Managed Private Registry en eventueel Managed PostgreSQL.
2. Controleer per dienst in de ANSSI-catalogus of hij onder de SecNumCloud-kwalificatie valt. MKS valt er volgens één bron buiten.
3. Vul per dienst de vijftien criteria van het DICTU Toetsingsinstrument v1.0.1 in, elk op niveau 1 tot 5. Noteer per score de bron.
4. Plaats het geheel in een SEAL-niveau (SEAL-0 tot SEAL-4) van het EC Cloud Sovereignty Framework. Vergelijk met de SEAL-3 die Post Telecom (met OVHcloud), STACKIT en Scaleway in de EC-aanbesteding van april 2026 haalden.
5. Leg de uitkomst naast de score van eusovereigntyscore.eu en noteer de verschillen.
6. Schrijf een exitplan volgens het sjabloon van het Rijkscloudbeleid, met een geplande exit, een verstoring en een back-up buiten de cloud.

De bronteksten van de OCW-brief, het cloudbeleid en het DICTU-instrument zijn in dit onderzoek uitgelezen.
Ze zijn niet bewaard, dus haal ze opnieuw op via de links in dit rapport.

## Wat de notities niet hard maken

Een aantal feiten in dit rapport rust op één bron of is in het onderzoek niet geverifieerd.
De overname van Dagster Labs door Prefect is aangekondigd op 13 juli 2026, maar een bron uit november 2026 vond geen afrondingsbericht, en ook de afronding van OpenAI's overname van Astral is niet bevestigd.
Het hoofdkantoor van Traefik Labs is omstreden, met Lyon volgens Business Wire en San Francisco naast Lyon volgens Craft.co ([Business Wire](https://www.businesswire.com/news/home/20251110356426/en/); [Craft](https://craft.co/traefik-labs)).
Dat Kong na 3.9 geen OSS-images meer publiceert, berust op community-meldingen zonder officiële verklaring van Kong ([GitHub](https://github.com/Kong/kong/discussions/14405)).
Of Debezium Server een onderhouden NATS JetStream-sink heeft, of Kestra OpenLineage ondersteunt en of Traefik's JWT-middleware in de OSS-editie zit, is niet nagegaan.
Of `charts.bitnami.com` en `bitnami/postgresql` in december 2026 nog content serveren, is niet gecontroleerd.
Of De Haagse Hogeschool SURF Object Store of SURF Research Cloud voor een productieplatform mag gebruiken, en tegen welke prijs, is niet gevonden.
Het authenticatiemodel en de ondersteunde OEAPI-versie van SURFeduhub staan alleen op een wiki die niet uit te lezen was.

Sommige bronnen spreken elkaar tegen.
De Commissie noemt 48 criteria in het Cloud Sovereignty Framework, terwijl EuroStack er meer dan 100 telt ([EC](https://commission.europa.eu/news-and-media/news/sovereign-cloud-framework-explained-2026-06-01_en); [EuroStack](https://eurostack.eu/?p=9980)).
De site plaatst Alumio in Groningen, terwijl de integratienotities Eindhoven noemen.
De UU-pagina beschrijft DAAF met drie beoordelingsniveaus, terwijl CIO Platform 22 indicatoren over acht dimensies noemt ([UU](https://www.uu.nl/en/organisation/digital-autonomy/tools); [CIO Platform](https://www.cio-platform.nl/en/weblog/nieuws-extern-detailpagina/2026/08/07/utrecht-university-uses-a-model-to-assess-and-map-it-sovereignty)).
Twee eerdere onzekerheden lost de site zelf op, want hij noemt Polars B.V. in Amsterdam als ontwikkelaar en Kestra als Parijs met inschrijving in La Madeleine bij Lille ([Polars-record](https://eusovereigntyscore.eu/en/vendors/polars); [Kestra-record](https://eusovereigntyscore.eu/en/vendors/kestra)).

Licentie- en eigendomsfeiten die als (nv) zijn gemarkeerd komen uit achtergrondkennis van de onderzoekers, zoals de licenties van PostgreSQL, Helm, Docker Engine en oauth2-proxy, de Chinese vestiging van RustFS en de Chinese oorsprong van API7.ai.
De sitescores zelf zijn op 20 december 2026 letterlijk overgenomen uit de machineleesbare laag van de site, omdat de HTML-pagina's achter een Cloudflare-controle zitten.
De bewijslabels per feit en de changelog waren niet leesbaar, dus de datakwaliteit per record is niet te beoordelen.

## Conclusie

De scores bevestigen de architectuurkeuzes van SRDP waar het telt.
De opslag-, query- en ingestielaag haalt zonder uitzondering 92 tot 100, en de keuze voor Garage boven MinIO blijkt achteraf de verstandigste beslissing in de stack.
De nieuwe inzichten zitten elders.
Soevereiniteit lekt bij dit platform weg via de route waarlangs code, images en logins binnenkomen, en minder via de data.
Een Amerikaanse stichting als steward is een kleiner risico dan één Amerikaans bedrijf dat de licentie bezit, terwijl eusovereigntyscore.eu beide even zwaar bestraft met JES 10.
En het eigendom verschuift snel, met vier overnames rond de stack in één jaar, waardoor een statische ranking binnen maanden veroudert.

Voor het gesprek met De Haagse Hogeschool volgt daaruit een eenvoudige lijn.
Laat de site zien als heatmap, maar onderbouw met DICTU voor de hosting, met een licentie- en governancelens voor de componenten en met een login waarin Zitadel de verplichte Entra-koppeling afschermt.
Daarmee spreekt de demo de taal van de OCW-brief, en staat hij al klaar voor de minimale soevereiniteitsscore die OCW en EZK voor essentiële onderwijsprocessen verkennen.
