# Wat wij leren van datavloot en andere open source dataplatforms (#446)

Deze notitie verkent datavloot, en kijkt daarna breder naar open source platforms voor een lakehouse en voor integratie.
Twee vragen staan centraal: wat kunnen wij ervan leren, en welke keuzes maken wij bewust anders?

De peildatum is 24 december 2026.
Wij lazen code, documentatie, issues en een presentatie, en voerden niets uit.
Een uitspraak over hoe een ander platform werkt, komt dus van de maker.
Een bestandsnaam zonder link wijst naar deze repo, gelezen op commit `52ed1133`.
Links naar de toolkit van datavloot wijzen naar commit `f84b3c5`.
Sterren en releases komen uit de API van GitHub of GitLab.
Oordelen, adviezen en schattingen van de omvang zijn van ons.

## Kern

- **Geen van de platforms vervangt polder.** Datavloot is een buur op dezelfde basis, want het wil zijn grotere variant op SRDP laten draaien. OpenLakeForge lijkt als geheel het meest op ons, en is bèta.
- **De dringendste les is een fout in DuckLake.** Valt het antwoord van Postgres op een `COMMIT` weg, dan kan DuckLake bestanden wissen die de catalogus nog nodig heeft. Geen release bevat de oplossing (#449).
- **Wij missen gepland onderhoud op het lake.** Datavloot, Limnos, Quack on Demand en OpenLakeForge hebben het wel. Dit is een gat, want wij hebben er nooit tegen gekozen (#450).
- **Onze zwakste keuzes zijn de API als enige handhaver en Camel zonder console.** De eerste is nog niet gebouwd. De tweede geeft een beheerder alleen een opdrachtregel als een bericht mislukt.
- **De meeste andere verschillen houden stand.** Dat geldt voor DuckLake, de Postgres-catalogus, de medallion-lagen, Dagster en een integratielaag naast het lakehouse.

## Datavloot

### Het initiatief

Datavloot is een Nederlands bedrijf dat een open source dataplatform bouwt en geld verdient met implementatie, training en ondersteuning ([datavloot.nl](https://datavloot.nl)).
Het is partner van de coöperatie achter SRDP ([SRDP Hub](https://srdphub.com/partners)).
Datavloot opende bij SRDP onder meer issues over een installeerbaar pakket ([srdp#53](https://github.com/srdp-hub/srdp/issues/53), gesloten), een app achter de login ([srdp#54](https://github.com/srdp-hub/srdp/issues/54), open) en gedeelde tokencontrole ([srdp#55](https://github.com/srdp-hub/srdp/issues/55), open).
[ADR-0011](../adr/0011-project-onboarding-and-extension.md) noemt twee van hun ervaringen als aanleiding voor een contract tussen platform en project.

De productlijn bestaat uit schepen die met een team meegroeien.

| Schip | Voor wie | Vorm | Stand |
|:---|:---|:---|:---|
| Optimist | één persoon | laptop, catalogus in SQLite | beschikbaar |
| Falcon (Valk) | klein team | Docker Compose op één VM, catalogus in SQLite | eerste versie in de code, op de site nog gepland |
| Catamaran | groter team | klantproject op SRDP, met Postgres en S3 | gepland voor Q2 2027 |
| Yacht (Jacht) | grote organisatie | Kubernetes, met Quack en S3 | gepland voor Q4 2027 |

De bronnen zijn de [README](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/README.md#L707-L720), de [roadmap](https://datavloot.nl/over#roadmap) en de uitleg van een maintainer in [issue #54](https://github.com/datavloot/datavloot-toolkit/issues/54).
Die uitleg zegt ook dat hun `docs/architecture.md`, die de Valk op SRDP zet, op dat punt verouderd is.
De koppeling met SRDP staat op [een eigen branch](https://github.com/datavloot/datavloot-toolkit/tree/feature/evka_catamaran_vessel) en is volgens de overdracht daar niet tegen een draaiende SRDP getest.

Het project is jong en actief.
De eerste commit is van 8 april 2026, en `main` telt 361 commits van ongeveer drie mensen.
Versie 1.0.0 verscheen op 23 december 2026 ([PyPI](https://pypi.org/project/datavloot/)).
De repo heeft 454 testfuncties en 33 open issues.
Een back-up ([#17](https://github.com/datavloot/datavloot-toolkit/issues/17)) en een melding bij een mislukte run ([#61](https://github.com/datavloot/datavloot-toolkit/issues/61)) staan nog open.
Hoeveel organisaties het gebruiken, is niet bekend.

### Alle zeven repositories

De demo's en de slides hebben geen licentie.
Wij nemen er wel ideeën uit over, en kopiëren geen code of tekst.

| Repository | Gelezen commit | Licentie | Wat het is | Wat het ons oplevert |
|:---|:---|:---|:---|:---|
| [datavloot-toolkit](https://github.com/datavloot/datavloot-toolkit/tree/f84b3c54079ee4819a338177fe2e23fa5124b6f2) | `f84b3c5` | Apache-2.0 | Platform, CLI en eigen interface (Crows Nest) | Onderhoud op het lake, een projectsjabloon en updates per versietag |
| [dbt-datavloot-optimist](https://github.com/datavloot/dbt-datavloot-optimist/tree/d251514eccd6d8357048f43a322caa33188ad446) | `d251514` | Apache-2.0 | Tien dbt-macro's voor een Kimball-model uit YAML | Een modelleergids die met de code meereist. Het pakket zelf mist SCD2 |
| [hubcap](https://github.com/datavloot/hubcap/tree/38c8a943c69cc9b8147f259ab9f7f8355def7125) | `38c8a94` | geen | Fork om het dbt-pakket bij dbt Hub aan te melden | Niets. De enige eigen wijziging is één regel in `hub.json` ([vergelijking](https://github.com/dbt-labs/hubcap/compare/main...datavloot:hubcap:main)) |
| [slides](https://github.com/datavloot/slides/tree/634945bc89600629ae943743444bcb87522a602b) | `634945b` | geen | Eén presentatie voor een dbt-meetup | De visie, zie hieronder |
| [green-energy-demo](https://github.com/datavloot/green-energy-demo/tree/c3def077cf2804e7a9a2e153bfc719674ff07bfd) | `c3def07` | geen | Stroomprijs en weer uit twee open API's | Een [ontwerpdocument](https://github.com/datavloot/green-energy-demo/blob/c3def077cf2804e7a9a2e153bfc719674ff07bfd/docs/design.md) dat met de vraag begint, en daarna korrel en bronnen vastlegt |
| [github-demo](https://github.com/datavloot/github-demo/tree/85bb2399e0860236cc3a84299f86480c112a4aec) | `85bb239` | geen | Eigen historie op GitHub | Voorbeelddata door dezelfde code als echte data, en een wekelijkse run |
| [spotify-demo](https://github.com/datavloot/spotify-demo/tree/36b01d0de79967d0e430c2732a31d76383aa84b5) | `36b01d0` | geen | Eigen luistergedrag | Een koppelstap die inlogt, opslaat en meteen test |

### Wat de presentatie betoogt

De presentatie heet "A data platform that fits in a git repo" ([slides](https://datavloot.github.io/slides/2026-09-dbt-meetup-amsterdam/)).
Zij begint met een probleem.
Veel mensen werken op een beheerd platform zoals Databricks, Snowflake, Fabric of BigQuery, en de zaal moet zelf bedenken wie binnen een maand kan verhuizen.
Het antwoord is een stapel van bestaande open source tools die in één repository past, met één overzichtsscherm en dimensioneel modelleren als configuratie.
Een voorbeeld met scheepsposities laat zien dat inname en modellen één graaf in Dagster vormen, omdat de bron in dbt dezelfde sleutel heeft als het geladen asset.

De belofte is dat je met "a config change" van laptop naar enterprise groeit.
De code maakt dat nog niet waar.
Het commando om van schip te wisselen is een open issue ([#55](https://github.com/datavloot/datavloot-toolkit/issues/55)), en de README noemt de stap van SQLite naar Postgres zelf een datamigratie.
Die migratie ([#65](https://github.com/datavloot/datavloot-toolkit/issues/65)) en de inname op SRDP ([#38](https://github.com/datavloot/datavloot-toolkit/issues/38)) staan open.
Voor ons ondersteunt dit de keuze om dezelfde catalogus op laptop en server te gebruiken.

### Wat de demo's laten zien

- **Voorbeelddata loopt door de echte code.** Een nagemaakte API geeft antwoorden in de vorm van GitHub ([sample.py](https://github.com/datavloot/github-demo/blob/85bb2399e0860236cc3a84299f86480c112a4aec/github_platform/sample.py)). Een kolom `origin` houdt voorbeeldrijen en echte rijen uit elkaar ([stage_github.sql](https://github.com/datavloot/github-demo/blob/85bb2399e0860236cc3a84299f86480c112a4aec/macros/stage_github.sql)).
- **Een project is een eigen repository met een versietag en een lockbestand.** `datavloot update` haalt een andere tag op en vervangt alleen de bestanden die uit een tag kwamen ([README](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/README.md#L393-L406)).
- **Vreemde code krijgt een waarschuwing.** Komt een demo van een ander, dan legt de CLI uit dat een demo een programma is, en vraagt om bevestiging ([cli.py](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/datavloot_platform/cli.py#L341-L359)).
- **De hele keten draait elke week in CI.** De reden staat erbij: API's en pakketten veranderen ook zonder commit ([ci.yml](https://github.com/datavloot/github-demo/blob/85bb2399e0860236cc3a84299f86480c112a4aec/.github/workflows/ci.yml)).

## Datavloot naast polder

| Onderwerp | Datavloot | Polder |
|:---|:---|:---|
| Doelgroep en start | Eén data engineer op een laptop, met `uv` als enige vereiste ([README](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/README.md#L33)) | Een instelling. De start vraagt Git, Docker Compose, just, uv en mkcert ([vereisten](../01-prerequisites.md)) |
| Catalogus | DuckLake met SQLite ([storage.py](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/datavloot_platform/storage.py#L3-L36)) | DuckLake met Postgres, en aparte rollen voor schrijven en lezen (`src/srdp/io/ducklake.py`) |
| Gelijktijdig schrijven | Eén plek in de pool `lake` van Dagster ([dagster.yaml](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/datavloot_platform/templates/scaffold/dagster.yaml#L6-L13)) | Drie runs tegelijk zonder pool (`config/dagster/dagster.yaml`). De keten slaat een tik over zolang er een run loopt (`projects/hr/src/etl/orchestration.py`) |
| Onderhoud op het lake | Dagelijks, met zes losse stappen en een marge per stap ([maintenance.py](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/datavloot_platform/maintenance.py#L8-L47)) | Geen taak. De functies zijn wel getest ([spike #368](2026-12-24-ducklake-s3-ovhcloud.md#advies)) |
| Lagen | Source en business, met in de demo een apart schema `raw` ([README](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/README.md#L231-L244)) | Bronze, Silver, Gold en Platinum, met quarantaine ([HR-model](../reference/hr-model.md)) |
| Transformatie | dbt met macro's ([optimist](https://github.com/datavloot/dbt-datavloot-optimist/blob/d251514eccd6d8357048f43a322caa33188ad446/docs/business-layer.md)) | Polars-assets, en dbt alleen in `projects/cbs-example/dbt` |
| Historie | Geen SCD2 gevonden in het [dbt-pakket](https://github.com/datavloot/dbt-datavloot-optimist/tree/d251514eccd6d8357048f43a322caa33188ad446/macros) | SCD2 in Gold (`projects/hr/src/etl/gold.py`) |
| Inname | dlt via `@dlt_assets` ([ingestion.md](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/docs/ingestion.md#L61-L100)). CDC of gebeurtenissen zijn niet gevonden | dlt als bibliotheek, alleen toevoegen (`projects/hr/src/etl/ingest.py`), plus Debezium (`projects/hr/src/etl/cdc.py`) en Camel ([ontsluitingslaag](../reference/ontsluitingslaag.md)) |
| Kwaliteit | dbt-tests en Elementary, met een score per tabel ([quality.py](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/datavloot_platform/crowsnest/routes/quality.py#L27-L113)) | Asset checks, quarantaine (`projects/hr/src/etl/quarantine.py`) en ODCS-contracten (`projects/hr/contracts/`) |
| Interface | Eén eigen scherm met zeven panelen ([README](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/README.md#L501-L563)) | Een statische hub naar bestaande interfaces (`services/hub/index.html`) |
| AI en agents | MCP-server met drie tools die alleen lezen ([README](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/README.md#L612-L660)), en een instructie per project | Regels voor ontwikkelagents (`AGENTS.md`), en geen MCP-server op de data |
| Login en rechten | OIDC op de Falcon, naar het patroon van SRDP ([auth-oidc.yml](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/deploy/compose/traefik/auth-oidc.yml#L1-L3)). Rechten per rol en dataset volgen met de Catamaran ([site](https://datavloot.nl/platform)) | Zitadel met oauth2-proxy, en een rol op de OEAPI (`projects/hr/src/api/auth.py`). Rollen per project zijn niet gebouwd ([architectuur](../04-architecture.md)) |
| Uitrol | Compose op één VM, met een module voor Thalassa Cloud ([deploy](https://github.com/datavloot/datavloot-toolkit/tree/f84b3c54079ee4819a338177fe2e23fa5124b6f2/deploy)) | Compose en Kubernetes, met Helm, Flux en OpenTofu ([ADR-0018](../adr/0018-deployment-target-support.md), [ADR-0021](../adr/0021-ovhcloud-production-deployment.md)) |
| Lineage en API | Geen OpenLineage en geen data-API gevonden. Een Postgres-kopie voor BI is een wens ([#68](https://github.com/datavloot/datavloot-toolkit/issues/68)) | OpenLineage met Marquez ([ADR-0003](../adr/0003-data-catalog-lineage-and-observability.md)), en de OEAPI op een Postgres-ODS (`projects/hr/src/etl/gold_ods.py`) |
| Release | Met de hand ([releasing.md](https://github.com/datavloot/datavloot-toolkit/blob/f84b3c54079ee4819a338177fe2e23fa5124b6f2/docs/releasing.md#L53-L164)) | Images met handtekening, SBOM en herkomst (`.github/workflows/images.yml`) |

Datavloot is sterker in de eerste kennismaking: installeren, een project maken en een versie bijwerken.
Polder is sterker in historie, integratie, lineage en toeleveringsketen.
Beide komen uit op een Postgres-kopie voor afnemers, en dat steunt onze ODS.

## Andere lakehouse-platforms

| Platform | Licentie | Sterren | Laatste release | Opvallend | Verschil met ons |
|:---|:---|:---|:---|:---|:---|
| [OpenLakeForge](https://github.com/OpenLakeForge/openlakeforge) | Apache-2.0 | 74 | v0.8.0, 17 december 2026, bèta | Een CLI maakt bronnen, domeinen en producten. Elke ADR zegt wat gebouwd is en welke code hem afdwingt ([voorbeeld](https://github.com/OpenLakeForge/openlakeforge/blob/main/docs/adr/0019-data-plane-authorization-deferral.md)) | Iceberg met Polaris en Trino, zonder Compose en zonder streaming |
| [Quack on Demand](https://github.com/starlake-ai/qod) | Apache-2.0 | 172 | v0.19.0, 23 december 2026 | Rechten per tabel, rij en kolom boven DuckLake, gepland onderhoud en branches van data | Een laag voor SQL-toegang, zonder orkestratie en inname |
| [Limnos](https://github.com/naaico-tech/limnos) | Apache-2.0 | 8 | v0.2.0, 21 december 2026 | DuckLake met Postgres, rechten per tabel, onderhoud en back-up ([operations](https://github.com/naaico-tech/limnos/blob/master/docs/operations.md)) | SQL-clients zijn de hoofdingang. De repo is drie weken oud |
| [Onyxia](https://github.com/InseeFrLab/onyxia) | MIT | 918 | v12.2.0, 11 december 2026 | INSEE in Frankrijk geeft gebruikers zelf notebooks en tools uit een catalogus | Een werkplek voor datawetenschap, zonder vaste keten |
| [OKDP](https://github.com/OKDP/okdp-sandbox) | Apache-2.0 | 13 | v1.1.0, 5 oktober 2026 | De Franse belastingdienst begon het. Datadiensten starten per project | Spark, Trino en Airflow op Kubernetes |
| [stardelt](https://github.com/stardelt/stardelt) | Apache-2.0 | 19 | v0.0.5, 3 december 2026, alpha | Een [licentiebeleid](https://stardelt.io/docs/architecture/licenses) met een lijst van uitzonderingen | Iceberg met Lakekeeper, Trino en Airflow |
| [Egret](https://github.com/egret-data/platform) | Apache-2.0 | 29 | geen | Een query met parameters wordt een API met versies en limieten | De makers noemen Compose en Helm geen opzet voor productie |

De jonge projecten hangen bijna allemaal aan één ontwikkelaar.
Bij OpenLakeForge staan 1340 commits op één naam, en heeft de volgende bijdrager er 49 ([bijdragers](https://api.github.com/repos/OpenLakeForge/openlakeforge/contributors)).
Onyxia is de uitzondering, met een overheidsinstelling erachter en een historie sinds 2020.
Stackable kreeg eerder een eigen onderzoek, met het advies om het niet als basis te nemen ([spike #176](2026-12-24-stackable-platform.md)).

Drie patronen vallen op.
Iceberg is de standaard bij OpenLakeForge, stardelt en Egret, en DuckLake bij Quack on Demand en Limnos.
Rechten zitten bij alle vijf in de catalogus, de engine of een gateway ervoor.
OpenLakeForge, Quack on Demand en Limnos leveren gepland onderhoud als deel van het platform.

Afgevallen zijn [IOMETE](https://iomete.com/pricing) (gesloten), [Dremio](https://github.com/dremio/dremio-oss) (open repo zonder commit sinds september 2025), [Hopsworks](https://github.com/logicalclocks/hopsworks) (laatste open release uit maart 2024), lakeFS (nu onder de [Business Source License](https://github.com/treeverse/lakeFS/blob/master/LICENSE)) en [Ilum](https://ilum.cloud/) (geen publieke broncode gevonden).
Datateal gebruikt ook DuckLake, maar heeft [geen release](https://github.com/tommi1hirvonen/datateal) en geen commit sinds augustus 2026.

## Integratieplatforms

| Platform | Licentie | Sterren | Laatste release | Opvallend | Verschil met ons |
|:---|:---|:---|:---|:---|:---|
| [Frank!Framework](https://github.com/frankframework/frankframework), Nederland | Apache-2.0 | 169 | v10.4.0, 22 december 2026 | Een console toont mislukte berichten met reden en tijd, en stuurt ze opnieuw ([documentatie](https://github.com/frankframework/docs/blob/HEAD/docs/manual/operations/message-management.md)) | Eén runtime met XML en een database, naast onze losse Camel-processen |
| [Apache Camel](https://github.com/apache/camel) met [Kaoto](https://github.com/KaotoIO/kaoto) | Apache-2.0 | 6456 en 139 | 4.24.0, en Kaoto 2.15.0 van 18 december 2026 | Kaoto tekent routes in YAML. De eigen terminal-UI van Camel is [alleen voor ontwikkeling](https://github.com/apache/camel/blob/main/docs/user-manual/modules/ROOT/pages/camel-jbang-tui.adoc) | Dit is onze engine, zonder ontwerper of console |
| [Apache NiFi](https://github.com/apache/nifi) | Apache-2.0 | 6380 | 2.13.0, 26 november 2026 | Herkomst per bericht, met opnieuw afspelen als apart recht ([gids](https://github.com/apache/nifi/blob/main/nifi-docs/src/main/asciidoc/user-guide.adoc)) | Het canvas is de bron, en overlapt met Kafka en Dagster |
| [Kestra](https://github.com/kestra-io/kestra), Frankrijk | Apache-2.0 voor de kern | 30594 | 2.1.2, 22 december 2026 | Drie editors op dezelfde YAML | Login, rollen, audit en unittests zijn [betaald](https://kestra.io/docs/oss-vs-paid) |
| [WSO2 Integrator](https://github.com/wso2/product-integrator) | Apache-2.0, met een abonnement voor updates | 58 | 5.1.0, 14 oktober 2026 | Een [beheerscherm](https://github.com/wso2/integration-control-plane) los van de runtime | Eén pakket voor alle soorten koppelingen |
| [Redpanda Connect](https://github.com/redpanda-data/connect) en de fork [Bento](https://github.com/warpstreamlabs/bento) | Deels Apache-2.0, en MIT voor Bento | 8832 en 2246 | 4.124.0 van 18 december, en 1.23.0 van 16 november 2026 | Een testbestand naast elke flow | CDC en Iceberg zijn bij Redpanda [enterprise](https://github.com/redpanda-data/connect/blob/main/internal/plugins/info.csv) |
| [SURFeduhub](https://github.com/SURFnet/eduhub-gateway) | GPL-3.0 | 2 | tag v1.26 | Dunne gateway voor OEAPI, met een publieke [validator](https://github.com/SURFnet/eduhub-validator) | Verbindt instellingen, en bewaart geen data |
| [OpenFSC](https://gitlab.com/rinis-oss/fsc/open-fsc), Nederland | EUPL-1.2 | 7 op GitLab | 2.10.1, 16 december 2026 | Getekende contracten tussen organisaties | Werkt tussen organisaties, en kent geen flows |

Open core raakt precies wat een instelling nodig heeft: login, rollen, audit en CDC.
Dat steunt onze voorkeur voor projecten van een stichting.
Geen enkel product in deze selectie combineert een gemodelleerd lakehouse, betrouwbare berichten en een gateway.
De koppeling daartussen is daarom ons eigen werk, en ook ons eigen risico.

Twee standaarden tellen mee.
Het [NL GOV-profiel voor CloudEvents](https://gitdocumentatie.logius.nl/publicatie/notificatieservices/cloudevents-nl/1.1/) eist een `type` in omgekeerde domeinnotatie, en raadt voor `source` een URN met `nld` aan.
De nieuwe [Edukoppeling](https://www.edustandaard.nl/standaard_afspraken/edukoppeling-transactiestandaard/edukoppeling-november-2026/) is tot en met 31 december 2026 in consultatie, kiest OAuth client credentials en CloudEvents, en noemt FSC voor dit moment een te grote stap.
Wij toetsten onze koppelingen niet aan de tekst van die profielen van Edukoppeling.

Afgevallen zijn [n8n](https://github.com/n8n-io/n8n/blob/master/LICENSE.md) en [Airbyte](https://github.com/airbytehq/airbyte/blob/master/LICENSE) (geen open source licentie), [Mule CE](https://github.com/mulesoft/mule) (gearchiveerd), [Open Integration Hub](https://github.com/openintegrationhub/openintegrationhub) (geen commits in een jaar), [Debezium Platform](https://github.com/debezium/debezium-platform) (volgens de makers niet voor productie) en EventCatalog.
EventCatalog valt sinds versie 5 onder de [Business Source License](https://github.com/event-catalog/eventcatalog/blob/main/LICENSE).

## Wat wij ervan leren

De tabel staat op volgorde van waarde.
S is een klein issue, M is een issue met een ontwerpkeuze, en L is meer dan één issue.

| # | Les | Advies | Reden | Omvang | Plek in polder |
|:---|:---|:---|:---|:---|:---|
| 1 | Bescherm het lake tegen [DuckLake #1985](https://github.com/duckdb/ducklake/issues/1985) | overnemen | Meerdere gebruikers reproduceerden de fout op DuckDB 2.0.0 en 2.0.1 met Postgres. De [oplossing](https://github.com/duckdb/ducklake/pull/2139) staat sinds 24 december 2026 op `main`, en de nieuwste release is 2.0.1 van 20 november. Wij pinnen 2.0.0 en gebruiken Postgres. Bij ons is de fout niet nagespeeld | M | #449, `uv.lock` |
| 2 | Plan onderhoud op het lake | overnemen | Zonder opruiming groeit de bucket door. De bewaartermijn moet passen bij het rapport, zie [onder de tabel](#de-bewaartermijn-van-snapshots) | M | #450, met [spike #368](2026-12-24-ducklake-s3-ovhcloud.md#advies), #422 en [srdp#81](https://github.com/srdp-hub/srdp/issues/81) |
| 3 | Volg het NL GOV-profiel in onze CloudEvents | overnemen | Onze `type` is `srdp.asset.materialized` en onze `source` is `/srdp/hr`. Aanpassen is nu klein, en breekt later elke externe afnemer | S | `projects/hr/src/etl/events.py`, `DeliveryEvent.java`, de filters in de routes van `integration/uc3` en de SOAP-route in `integration/camel` |
| 4 | Zet in elke ADR wat gebouwd is en welke test hem afdwingt | overnemen | ADR-0004 heeft de status "accepted" en noemt drie schrijfwijzen, terwijl de IO-manager alleen vervangt (`src/srdp/io/io_manager.py`). Een lezer ziet dat verschil nu niet | S | `docs/adr/`, `.github/adr-template.md` |
| 5 | Schrijf een korte modelleergids voor een nieuw domein | overnemen | Het [voorbeeld](https://github.com/datavloot/dbt-datavloot-optimist/blob/d251514eccd6d8357048f43a322caa33188ad446/data-instructions.md) vraagt eerst naar proces, bronnen, vragen en korrel, en geldt voor mens en agent. Wij hebben dit alleen voor HR, en `projects/hr` heeft geen README | S | #359, `projects/hr/` |
| 6 | Draai de keten elke week in CI | overnemen | `ci.yml` start alleen bij een pull request of een push. Een verdwenen image (#198) of een storing bij een registry (#331) valt in een stille week dan niet op. Laat de run daarom ook de images ophalen | S | `.github/workflows/ci.yml` |
| 7 | Geef beheerders een lijst met mislukte berichten, met opnieuw afspelen | later, bij de eerste productie | Wij hebben `just uc3-dlt` en `just uc3-replay`, en die vragen toegang tot de host. De replay is al veilig te herhalen ([spike #95](2026-12-22-camel-kafka-spike.md)) | M | #105, `docs/demo/uc3.md` |
| 8 | Dwing rechten per project of tabel af | later, vóór echte gegevens | Alle vijf platforms met SQL-toegang hierboven doen dit, van OpenLakeForge tot Egret. Begin met een kleine versie, want rollen staan ook op de [planning van DuckLake 2.0](https://ducklake.select/roadmap) | L | [ADR-0005](../adr/0005-authorization-and-data-access.md), [ADR-0008](../adr/0008-identity-propagation-and-data-contracts.md), srdp#55 |
| 9 | Meld een mislukte run aan een mens | later | De sensor schrijft alleen naar het log (`projects/hr/src/etl/orchestration.py`), en Alertmanager staat al als later werk genoteerd | S | #378, [keuzes](../reference/keuzes-nu-en-later.md#beheer-en-beveiliging) |
| 10 | Beschrijf onze topics met [AsyncAPI](https://github.com/asyncapi/spec/releases) | later, samen met het schemaregister | De API heeft een OpenAPI-beschrijving en de topics hebben niets. Het vraagt geen nieuwe dienst | S | #105, [spike #166](2026-12-24-schema-registry-apicurio.md) |
| 11 | Maak een commando voor een nieuw project | later, na #359 | Nu kopieert iemand `projects/cbs-example`. Neem een versietag en een lockbestand mee, en vraag bevestiging bij code van een ander, omdat een project met schrijfrechten draait | M | [ADR-0011](../adr/0011-project-onboarding-and-extension.md), srdp#54 |
| 12 | Leg vast welke licenties in de standaardinstallatie mogen | later | lakeFS en EventCatalog wisselden van licentie. Een lijst maakt zo'n wissel zichtbaar | S | [Welk risico telt](../reference/keuzes-nu-en-later.md#welk-risico-telt) |
| 13 | Maak een koppelstap met directe test, en een kolom voor herkomst | later, bij de eerste echte bron | Onze seed loopt al door de echte keten. De kolom is pas nodig als echte en synthetische rijen samenkomen | S | `projects/hr/src/seed`, #430 |
| 14 | Geef elke tabel één schrijver met een pool, en zet het run-id op de snapshot | later | Spike #368 adviseert de pool al. Datavloot moest ook [vastgehouden plekken](https://github.com/datavloot/datavloot-toolkit/issues/126) van afgebroken runs vrijgeven | S | `config/dagster/dagster.yaml`, `src/srdp/io/io_manager.py` |
| 15 | Bied agents een MCP-server die alleen leest | later, na les 8 en #421 | Hij hoort op de API en de contracten te steunen, met de rol van de gebruiker | M | `src/srdp/api/` |
| 16 | Probeer Kaoto als kijkvenster op onze routes, en de validator van SURF op de OEAPI | later | Beide zijn goedkoop. Niet nagegaan is of Kaoto onze Java-beans toont, en of de validator OEAPI v6 kent | S | `integration/uc3`, `tests/projects/hr/api` |
| 17 | Bouw een eigen scherm zoals het Crows Nest | niet doen | Eigen frontend vraagt blijvend onderhoud ([#169](https://github.com/datavloot/datavloot-toolkit/issues/169)). Een datacatalogus vervult de wens van één pagina per tabel | L | #117 |
| 18 | Gebruik het dbt-pakket of een SQLite-catalogus | niet doen | Het pakket mist SCD2. SQLite past niet bij meer diensten naast elkaar | geen | geen |
| 19 | Voeg FSC, EventCatalog 5 of een tweede engine toe | niet doen | FSC speelt pas bij uitwisseling met een overheidsorgaan. De licentie van EventCatalog is beperkt. De milestone sluit een tweede engine uit | geen | [Pad D](https://github.com/ceferonl/polder/milestone/6) |
| 20 | Bewaar echte berichten als testgeval | niet doen | HR-berichten bevatten persoonsgegevens. Frank!Framework zet deze functie in acceptatie en productie zelf [standaard uit](https://github.com/frankframework/frankframework/blob/master/SECURITY.md) | geen | geen |

### De bewaartermijn van snapshots

Het HR-rapport zoekt de vorige afwijkende stand van `platinum.fte_per_ou`, en kijkt ten hoogste 144 versies terug (`projects/hr/src/report/data.py`).
De keten draait hooguit elke tien minuten, dus 144 versies beslaan minstens 24 uur.
Een bewaartermijn van zeven dagen, zoals bij datavloot en Limnos, dekt dat zolang de keten draait.
Staat de keten langer stil dan de termijn, dan verlopen versies die het rapport nog zoekt.
Het rapport telt in versies en DuckLake ruimt op naar leeftijd, dus een termijn in dagen is geen garantie.
Kies daarom eerst tussen een termijn met marge en de historietabel uit [de keuzelijst](../reference/keuzes-nu-en-later.md#opslag-en-data).

Losse stappen verdienen de voorkeur boven `CHECKPOINT`.
Een open melding beschrijft dat `CHECKPOINT` op Azure-paden actieve bestanden wist ([#1105](https://github.com/duckdb/ducklake/issues/1105)).
In spike #368 klopte de bucket op OVHcloud daarna wel met de catalogus.
De taak mag ook geen bestanden wissen tussen de back-up van de catalogus en die van de bucket (#422).

## Wat wij bewust anders doen

| Keuze van polder | Wat anderen doen | Onze reden | Vastgelegd in | Houdt de keuze stand? |
|:---|:---|:---|:---|:---|
| DuckLake als tabelformaat | OpenLakeForge, stardelt en Egret kiezen Iceberg | Eén node, zonder extra dienst naast Postgres | [ADR-0003](../adr/0003-data-catalog-lineage-and-observability.md) | Ja, met #449 als voorwaarde. `LAKE_FORMAT` (#382) houdt een uitweg open |
| Postgres als catalogus, ook op een laptop | Datavloot begint met SQLite | Dezelfde opzet op laptop en server, en aparte rollen | [ADR-0001](../adr/0001-platform-architecture-and-distribution.md) | Ja. Datavloot houdt een migratie over die wij niet hebben |
| Geen Spark of Trino | OpenLakeForge, OKDP, stardelt en Egret draaien Trino | Verdeeld rekenen is niet nodig, en Trino kostte in onze proef 4,5 tot 5,4 GiB | ADR-0003, [spike #226](2026-12-23-trino-iceberg-cube.md) | Ja, op onze schaal |
| Medallion-lagen, met raw waaraan alleen wordt toegevoegd | Datavloot houdt het op twee lagen | Audit en herbouw vanuit raw. De laagnamen komen van de instelling | [ADR-0004](../adr/0004-data-organization-and-ingestion.md), [besluit B6](../specs/2026-12-19-pad-a-srdp-hhs-hr-design.md) | Ja, voor HR-gegevens met historie |
| Polars in plaats van dbt voor HR | Datavloot en OpenLakeForge gebruiken dbt | Zo werkt SRDP, en alleen Polars-assets krijgen lineage per kolom | [Besluit B3](../specs/2026-12-19-pad-a-srdp-hhs-hr-design.md) | Ja. Voor een team dat vooral SQL kent, blijft dbt een tweede route |
| dlt voegt alleen toe, en alleen bij inname | De demo van datavloot laadt met `merge` | Het spoor blijft heel, en data verlaat het platform via de API | [ADR-0012](../adr/0012-dlt-alongside-dagster.md) | Ja. Datavloot moet voor SRDP dezelfde kant op ([#38](https://github.com/datavloot/datavloot-toolkit/issues/38)) |
| De API handhaaft als enige de rechten op data | Anderen handhaven in catalogus, engine of gateway | Eén controleerbare plek, omdat DuckDB en DuckLake geen rechten per rij of kolom hebben | [ADR-0005](../adr/0005-authorization-and-data-access.md), [ADR-0008](../adr/0008-identity-propagation-and-data-contracts.md) | **Zwak.** De handhaving is [niet gebouwd](../04-architecture.md). Quack on Demand laat zien dat een laag boven DuckLake het ook kan, dus de afweging in de ADR verdient een update |
| Dagster is in productie alleen-lezen | Datavloot start runs vanuit zijn scherm | Dagster kent geen rechten per gebruiker | ADR-0005 | Ja |
| Zitadel tussen de instelling en de apps | De Falcon koppelt direct aan de identityprovider van de klant | Eén uitgever van tokens en rollen | [ADR-0002](../adr/0002-api-and-access-strategy.md), [ADR-0014](../adr/0014-ingress-and-login.md) | Ja, omdat ook de API en machines tokens nodig hebben |
| Compose en Kubernetes als gelijkwaardige doelen | De grotere platforms vragen Kubernetes, en datavloot begint met Compose | Een project gedraagt zich op beide gelijk | [ADR-0018](../adr/0018-deployment-target-support.md), nog een voorstel | Ja, tegen dubbel werk per wijziging |
| Integratie naast het lakehouse, met een eigen cluster | NiFi en Kestra voegen rollen samen | Een storing of upgrade raakt de andere kant niet | [ADR-0022](../adr/0022-integratiecluster-per-omgeving.md) | Ja. De prijs is dat geen scherm de hele stroom toont |
| Koppelingen lopen standaard via het lakehouse, met een event zonder rijen | De universiteit van Wageningen vult haar leeslaag [vanuit de servicebus](https://www.academictransfer.com/nl/jobs/349647/integration-specialist) | De afnemer krijgt gecontroleerde data met historie, en het goudevent bevat geen persoonsgegevens | [Beslistabel](../reference/ontsluitingslaag.md#beslistabel), [spec #30](../specs/2026-12-22-issue-30-kafka-eventing-design.md) | Ja, bij minuten vertraging. Het patroon is ongebruikelijk, en wij vonden geen ervaring van anderen |
| Een gateway los van de engine, met Gravitee | WeAreFrank! maakt [dezelfde splitsing](https://github.com/wearefrank/frank-gateway), met APISIX | Van de twee geteste kandidaten heeft alleen Gravitee een open source portaal | [Spec #97](../specs/2026-12-22-issue-97-api-gateway-design.md) | Ja. SSO op de console en audit waren in versie 4.9 [betaald](https://documentation.gravitee.io/apim/4.9/readme/enterprise-edition). Voor onze versie 4.14 is dat niet nagegaan |
| Camel zonder eigen beheerconsole | Frank!Framework, NiFi en WSO2 geven beheerders een scherm | Geen eigen console bouwen, en Hawtio, Grafana en een replay-route gebruiken | [Milestone pad D](https://github.com/ceferonl/polder/milestone/6), [spec #98](../specs/2026-12-22-issue-98-uc3-camel-design.md) | **Zwak voor productie.** Grafana en de replay bestaan, en van Hawtio is niets gevonden in de repo. Een functioneel beheerder kan een bericht niet zelf herstellen |

Een replay voor afgekeurde SOAP-berichten ontbreekt met reden, want zo'n bericht is blijvend fout ([spec #103](../specs/2026-12-22-issue-103-soap-koppeling-design.md)).

### Verschillen zonder vastgelegde reden

Gezocht is in de repo en in de titels van de issues.

- De milestone van pad D kiest Camel als engine, en een afweging tegenover Frank!Framework of NiFi is niet gevonden. Het [onderzoek naar soevereiniteit](2026-12-20-eu-soevereiniteit-srdp-tooling.md) stelde die vergelijking wel voor.
- Er is geen reden vastgelegd om een visuele ontwerper weg te laten. Die tegenstelling is ook kleiner geworden, want Kaoto en Kestra bewaren gewoon YAML.
- Elementary, een MCP-server en een eigen interface voor het lakehouse komen in onze besluiten niet voor.
- Het HR-project laadt met dlt zonder `dagster-dlt`, terwijl ADR-0012 die koppeling als standaard noemt.
- Het ontbrekende onderhoud op het lake hoort niet in deze lijst. ADR-0004 beveelt het aan, dus het is een gat.

## Conclusie

**Vervangen doen wij niet.**
OpenLakeForge is als enige een serieus alternatief als geheel.
Het mist Compose, streaming, een integratielaag en de OEAPI, en het hangt aan één ontwikkelaar.
Kijk opnieuw als versie 1.0 verschijnt.

**Overnemen doen wij ideeën, en geen onderdelen.**
De eerste zes lessen passen in kleine of middelgrote issues, en vragen geen nieuw product.

**Afhankelijk worden van datavloot doen wij ook niet.**
Het project is te jong en te klein, en richt zich op een kleiner team.
De natuurlijke plek om samen te werken is SRDP, waar onze HR-keten een tweede praktijkgeval is voor srdp#54.

Twee kandidaten verdienen een spike als hun moment komt.
Quack on Demand past als SQL-clients of BI-tools direct op DuckLake moeten lezen.
Het [beheerde Lakehouse van OVHcloud](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/lakehouse/lakehouse-getting-started) met Iceberg past bij #382, zodra het uit de alpha is.
Neem daarbij mee dat DuckDB volgens OpenLakeForge op Iceberg geen `CREATE OR REPLACE` kan ([ADR 0001](https://github.com/OpenLakeForge/openlakeforge/blob/main/docs/adr/0001-platform-baseline-and-component-stack.md)).
De [spec van #382](../specs/2026-12-24-issue-382-tabelformaat-per-deploy-design.md) rekent daar al op, met een proef als eerste stap.

### Niet nagegaan

- Geen platform is geïnstalleerd, dus geheugengebruik, snelheid en kwaliteit zijn niet gemeten.
- DuckLake #1985 is op polder niet nagespeeld (#449).
- De groei van bestanden en snapshots in onze eigen keten is niet gemeten.
- Productiegebruik van de jonge platforms is niet onafhankelijk bevestigd.
- Er is geen Nederlandse instelling gevonden die openbaar meldt dat zij Camel, NiFi, Frank!Framework of Kestra voor integratie gebruikt. Dat bewijst niet dat die er niet is.
- De uitspraak dat iets in polder of datavloot ontbreekt, steunt op zoeken op trefwoorden.
