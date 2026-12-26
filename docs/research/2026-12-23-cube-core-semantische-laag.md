# Spike: Cube Core als semantische laag op de HR-tabellen (#155)

Gemeten op 2026-12-23 op een Fedora-host met rootless Podman via `DOCKER_HOST`, met een verse installatie van de spike-stack.
De laatste volledige run begon met `just spike-cube-down` en draaide daarna `just spike-cube-test -k "not memory"` en `just spike-cube-test -k memory`.
Alle getallen in deze notitie komen uit die run, tenzij een zin iets anders zegt.
De uitkomsten zijn verwerkt in [Een semantische laag op het lake](../reference/semantische-laag.md).
Verwijzingen naar `spec §` gaan over het ontwerp van de spike, dat niet meer in de repo staat.
De code staat in `spikes/cube-core/`, de test in `tests/spikes/test_cube_core.py`.

## Samenvatting en advies

Het advies is Cube op de ODS.

Cube Core 1.8.46 leest de DuckLake-catalogus van de demo niet.
De DuckDB in Cube is versie 1.5.6, en die weigert een catalogus met versie 1.1, het formaat dat DuckDB 2.0.0 in de demo maakt.
Op een catalogus met versie 1.0 werkt Cube wel, en op de PostgreSQL-ODS ook.
Beide routes geven voor alle 21 organisatieonderdelen en voor het totaal exact de cijfers van platinum, zonder één afwijking.

Wij raden de route via een catalogus met versie 1.0 af.
De demo moet dan een nieuwe catalogus maken, omdat een catalogus met versie 1.1 niet terug kan.
Daarna moet de catalogusversie van het hele platform vast blijven op wat de driver van Cube kan lezen (spec §5.4).
Cube bepaalt zelf wanneer zijn driver een nieuwere DuckDB krijgt.
Het verzoek om dat te doen staat sinds juni 2025 open ([issue 9703](https://github.com/cube-js/cube/issues/9703)), en de LTS-lijn 1.6 gebruikt een nog oudere DuckDB.
Elke upgrade van DuckDB in het platform wacht dan op Cube, of maakt de semantische laag onleesbaar.

De route via de ODS heeft die koppeling niet.
De ODS draait al in de demo, met de rol `ods_reader`, dus Cube vraagt geen nieuwe opslag (spec §13, punt 4).
Cube leest de ODS met zijn Postgres-driver, haalt bij de start geen DuckDB-extensies op en gebruikt minder geheugen dan op DuckLake.

De ODS heeft een duidelijke beperking.
Hij bevat alleen de actuele goudrijen, en geen platinum en geen historie.
Een meting op een eerdere peildatum, een tijdreeks of een vorige stand van het rapport kan Cube op de ODS dus niet geven.
De definities in Cube herhalen ook de logica van platinum op goud.
Alleen een vergelijking zoals die in deze spike houdt beide definities gelijk.

Voor een platform in productie gelden nog drie voorwaarden.
Het platform heeft een eigen Cube-image op `dhi.io` nodig (vraag 4).
Power BI is niet getest, en de DAX API voor Power BI zit alleen in het Enterprise-plan (vraag 2 en 3).
Cube scoort 10 / 80 / 75 op Europese soevereiniteit ([keuzes](../reference/keuzes-nu-en-later.md#later-volledig-europees)), en de maintainer weegt dat los van deze technische uitkomst.
Vraagt HHs metingen over historie, dan past Cube op de ODS niet, en zijn views in DuckDB op platinum het alternatief dat de keuzelijst al noemt.

## Versies

| Onderdeel | Versie | Bron |
|---|---|---|
| DuckDB in deze repo | 2.0.0 | code, `docs/reference/srdp.md`, tabel "DuckDB-versie per omgeving" |
| Cube Core, nieuwste release | 1.8.46 van 2026-12-21 | docs, [releases van Cube](https://github.com/cube-js/cube/releases) |
| Cube-image | `cubejs/cube:v1.8.46@sha256:aced721a…cd3e`, op `node:24.22.3-trixie-slim` | gemeten, Docker Hub en [Dockerfile](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-docker/latest.Dockerfile) |
| DuckDB in de driver van Cube 1.8.46 | `@duckdb/node-api` 1.5.6-r.2 | docs, [package.json van de driver](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-duckdb-driver/package.json), en gemeten in de image |
| DuckDB in Cube, gemeten | `v1.5.6` | probe, `SELECT version()` |
| DuckLake-extensie in Cube, gemeten | `ac7595b0` | probe, `duckdb_extensions()` |
| DuckLake-specificatie bij DuckDB 2.0.0 | 1.1 | docs, [compatibiliteitsmatrix van DuckLake](https://ducklake.select/release_calendar) |
| DuckLake-specificatie bij DuckDB 1.5.2 | 1.0 | docs, [dezelfde matrix](https://ducklake.select/release_calendar) |
| Catalogus van route A1, gemeten | 1.1 | `test_catalog_has_version[lake11-1.1]` |
| Catalogus van route A2, gemeten | 1.0, geschreven door DuckDB 2.0.0 met `DUCKLAKE_VERSION '1.0'` | `test_catalog_has_version[lake10-1.0]` |
| Postgres | `dhi.io/postgres:18-alpine@sha256:8bffc47f…ac75` | code, `spikes/cube-core/compose.yml` |

## Vraag 1: leest Cube rechtstreeks uit DuckLake?

Nee, voor de catalogus van de demo niet.

| Route | Bron | Uitkomst | `ATTACH` | Cijfers |
|---|---|---|---|---|
| A1 | DuckLake, catalogus met versie 1.1 | faalt | geweigerd | niet te meten |
| A2 | DuckLake, catalogus met versie 1.0 | omweg | gelukt, 212 contractrijen | 21 van 21 gelijk, totaal gelijk |
| B | PostgreSQL-ODS met `ods_reader` | werkt | niet van toepassing | 21 van 21 gelijk, totaal gelijk |

A2 heet een omweg, omdat de demo er een nieuwe catalogus met een oudere versie voor nodig heeft.

`probe.js` draait in de Cube-container met dezelfde `@duckdb/node-api` als de driver.
Het gaf per route deze regel.

```text
a1: {"duckdb_version": "v1.5.6", "ducklake_version": "ac7595b0", "attach_ok": false, "error": "Invalid Input Error: DuckLake catalog version mismatch: catalog version is 1.1, but the extension requires version 1.0. To automatically migrate, set AUTOMATIC_MIGRATION to TRUE when attaching.", "contract_rows": null}
a2: {"duckdb_version": "v1.5.6", "ducklake_version": "ac7595b0", "attach_ok": true, "error": null, "contract_rows": 212}
```

De 212 rijen zijn heel `gold.hr_contract`, met de historie erbij.
De spike gebruikt nooit `AUTOMATIC_MIGRATION`, omdat een migratie de catalogus van de schrijver wijzigt.
De test `test_probe_reports_versions[a1]` eist de weigering met deze melding.
Een nieuwe Cube met een nieuwere DuckDB maakt die test rood, en dat is het signaal om dit advies te herzien.

Cube zelf verbergt de fout.
De driver voert de `initSql` uit in een `try`, logt `DuckDB - error on init sql (skipping)` met de melding, en start daarna gewoon door.
`/readyz` bleef gezond terwijl de catalogus niet gekoppeld was.
Een health check vangt een mislukte `ATTACH` dus niet, en pas de eerste query faalt.
Dit gedrag is gemeten tijdens de bouw van de spike, op dezelfde dag en dezelfde host.

### Het risico van het versieverschil

Het verschil tussen DuckDB in Cube en DuckDB in het platform is geen eenmalig probleem.
In de 27 releases van v1.8.20 tot en met v1.8.46, van 2026-11-06 tot 2026-12-21, ging de driver van `@duckdb/node-api` 1.5.5-r.5 naar 1.5.6-r.2 (gemeten in de `package.json` per tag).
Cube volgt dus de lijn 1.5 en nam DuckDB 2.0 nog niet over, terwijl `@duckdb/node-api` 2.0.1-r.2 op [npm](https://registry.npmjs.org/@duckdb/node-api) staat.
De LTS-lijn 1.6 gebruikt in v1.6.79 nog het oudere pakket `duckdb` `^1.4.1`.
Een route over DuckLake krijgt daarom altijd de voorwaarde dat de catalogusversie vaststaat op wat de driver van Cube leest.
Een eigen driver met een nieuwere DuckDB vraagt een eigen build van Cube, en die combinatie ondersteunt Cube niet (spec §13, punt 1).

### Extensies bij de start

Op route A installeert de `initSql` de extensies `ducklake` en `postgres` bij elke start opnieuw in `/root/.duckdb/extensions/`.
Dat kostte tijdens de bouw van de spike ongeveer 5 seconden per start, en vraagt uitgaand internet naar de repository van DuckDB.
SRDP-images installeren extensies tijdens de build (code, `src/srdp/io/extensions.py`).
Een productieopzet op DuckLake heeft dus een eigen image met vooraf geïnstalleerde extensies nodig.
Route B gebruikt de Postgres-driver en heeft geen extensies nodig.

## Vraag 2: kan een BI-tool de definities via SQL afnemen?

Ja, voor een Postgres-client, op route A2 en op route B.

De definities staan één keer in `spikes/cube-core/cube/model/workforce.js`, voor beide routes.
`active_contracts` telt `active_employees` als `count_distinct` op `employee_id` en `total_fte` als `sum` op `fte`.
`org_unit_ancestors` koppelt elk onderdeel aan zichzelf en aan alle hogere onderdelen, met een recursieve query.
De view `workforce` is wat een client bevraagt.
De peildatum is `CUBE_SPIKE_REFERENCE_DATE=2027-01-04`, de `REFERENCE_DATE` van de seed, en platinum gebruikt dezelfde datum.
Een productiedefinitie moet dezelfde UTC-datum gebruiken als platinum, omdat platinum voor de huidige UTC-datum bouwt.

De test stuurt deze query's naar de SQL API.

```sql
SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce GROUP BY 1 ORDER BY 1;
SELECT org_unit_id, COUNT(DISTINCT active_employees), SUM(total_fte) FROM workforce GROUP BY 1 ORDER BY 1;
SELECT MEASURE(active_employees), MEASURE(total_fte) FROM workforce;
SELECT MEASURE(active_employees), MEASURE(total_fte) FROM workforce WHERE org_unit_id IS NOT NULL;
SELECT column_name FROM information_schema.columns WHERE table_name = 'workforce';
```

| Controle | A2 | B |
|---|---|---|
| Onderdelen gelijk aan `platinum.fte_per_ou` | 21 van 21 | 21 van 21 |
| Afwijkingen, ontbrekende of extra onderdelen | 0 | 0 |
| Totaal zonder onderdeel, gelijk aan het bovenste onderdeel | 186 medewerkers, 143,2000 FTE | 186 medewerkers, 143,2000 FTE |
| Totaal over de join, met `org_unit_id IS NOT NULL` | 186 medewerkers, 143,2000 FTE | 186 medewerkers, 143,2000 FTE |
| `COUNT(DISTINCT)` en `SUM` gelijk aan `MEASURE` | ja | ja |
| `psql` gelijk aan `psycopg2` | ja | ja |
| Fout wachtwoord op de SQL API | geweigerd | geweigerd |

`active_employees` komt als geheel getal terug en `total_fte` als `double`, zoals `28.2` voor een onderdeel.
De test zet de `double` om naar een decimaal, rondt af op vier cijfers en eist daarna exacte gelijkheid zonder tolerantie.

De join vermenigvuldigt contractrijen, omdat één contract bij maximaal drie onderdelen hoort.
Cube corrigeert dat zelf.
Voor de som over de join maakte Cube een subquery met `SELECT DISTINCT contract_id`, zodat elk contract één keer telt.
Met `relationship: 'one_to_one'` als mutatie gaf de join-query 429,6000 FTE, drie keer te veel, en werd alleen `test_join_counts_once` rood.
Zonder primaire sleutel op `contract_id` weigerde Cube het model met `primary key for 'active_contracts' is required when join is defined in order to make aggregates work properly`.
De gegenereerde SQL en de twee mutaties zijn gemeten tijdens de bouw van de spike, op dezelfde dag en dezelfde host.

`information_schema.columns` geeft voor `workforce` de kolommen `active_employees`, `total_fte`, `org_unit_id`, `__user` en `__cubeJoinField`.
De laatste twee zijn interne velden van Cube, en een BI-tool toont ze ook.

De lezersrol van beide catalogi en van de ODS kan niet schrijven (`test_reader_cannot_write`), en de `ATTACH` op route A heeft `READ_ONLY`.

Dit bewijst dat een gewone Postgres-client de definities afneemt, en zegt niets over een specifieke BI-tool.
Of Power BI via zijn Postgres-connector met de SQL API werkt, is niet geverifieerd.
De eigen koppeling van Cube voor Power BI, de DAX API, zit alleen in het Enterprise-plan.

## Vraag 3: wat is open source en wat is betaald?

Cube Core is open source onder Apache 2.0, met MIT voor de clientpakketten.
De koppelingen met Power BI en Excel, de synchronisatie met BI-tools en het inloggen met SAML zijn betaald.

De licentieregels zijn op 2026-12-23 gecontroleerd in de bestanden op tag `v1.8.46`.
De pakketten in de image zijn ook gecontroleerd, met het veld `license` uit hun `package.json` in `/cube/node_modules`.
De documentatie en de prijspagina hebben geen versie, dus die regels gelden voor de stand op 2026-12-23.

| Onderdeel | Licentie of plan | Gecontroleerd | Bron |
|---|---|---|---|
| Cube-repo, standaard | Apache 2.0, tenzij een kop of het `LICENSE`-bestand van een pakket iets anders noemt | ja, op `v1.8.46` | [LICENSE](https://github.com/cube-js/cube/blob/v1.8.46/LICENSE) |
| Server (API-instantie) | Apache 2.0 | ja, op `v1.8.46` en in de image | [cubejs-server](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-server/LICENSE) |
| DuckDB-driver | Apache 2.0 | ja, op `v1.8.46` en in de image | [cubejs-duckdb-driver](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-duckdb-driver/LICENSE) |
| `@duckdb/node-api` 1.5.6-r.2 | MIT | ja, in de image | [npm](https://registry.npmjs.org/@duckdb/node-api) |
| Postgres-driver | Apache 2.0 | ja, op `v1.8.46` en in de image | [cubejs-postgres-driver](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-postgres-driver/LICENSE) |
| SQL API (`cubesql`) | Apache 2.0 | ja, op `v1.8.46` | [Cargo.toml](https://github.com/cube-js/cube/blob/v1.8.46/rust/cubesql/cubesql/Cargo.toml) |
| Cube Store | Apache 2.0 | ja, op `v1.8.46` en in de image | [LICENSE van Cube Store](https://github.com/cube-js/cube/blob/v1.8.46/rust/cubestore/cubestore/LICENSE) |
| Playground en clientbibliotheek | MIT | ja, op `v1.8.46` | [Playground](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-playground/LICENSE), [client-core](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-client-core/LICENSE) |
| DuckLake-extensie | MIT | ja, op `main`, niet op commit `ac7595b0` | [LICENSE van DuckLake](https://github.com/duckdb/ducklake/blob/main/LICENSE) |
| Het commerciële product | Bevat alles van Cube Core en voegt onder meer beheerde infrastructuur en een modeleeromgeving toe | ja, docs | [Distributie](https://docs.cube.dev/admin/account-billing/distribution) |
| DAX API voor Power BI | Alleen in het Enterprise-plan, en vraagt ook de deployment tier Performance M | ja, docs | [DAX API](https://docs.cube.dev/reference/core-data-apis/dax-api) |
| MDX API voor Excel | Alleen in het Enterprise-plan, met Performance M, en in preview | ja, docs | [MDX API](https://docs.cube.dev/reference/core-data-apis/mdx-api) |
| Semantic Layer Sync | Superset en Preset in elk plan, Tableau in Enterprise | ja, docs; dat het een functie van het commerciële product is, staat er niet letterlijk | [Semantic Layer Sync](https://docs.cube.dev/docs/integrations/semantic-layer-sync) |
| Inloggen met SAML en auditlogs in de cloud | Alleen in het Enterprise-plan | ja, prijspagina | [Prijzen](https://cube.dev/pricing) |

De prijspagina vergelijkt alleen de betaalde plannen en noemt Cube Core niet.
De licenties van alle afhankelijkheden in de image zijn niet opnieuw gecontroleerd.

## Vraag 4: hoeveel geheugen en beheer kost het?

### Geheugen

De test leest `memory.current` en `memory.peak` uit de cgroup van de Cube-container, en noteert `docker stats --no-stream`.
`memory.peak` was leesbaar onder rootless Podman.
"Rust" is 60 seconden nadat Cube gezond is, zonder query.
"Na belasting" komt na 100 query's na elkaar en daarna 10 tegelijk, met wisselende filters.

| Route | Moment | `memory.current` | `memory.peak` | `docker stats` |
|---|---|---:|---:|---:|
| A2 | rust | 224,2 MiB | 328,7 MiB | 149,4 MiB |
| A2 | na eerste query | 377,6 MiB | 378,6 MiB | 299,9 MiB |
| A2 | na belasting | 550,8 MiB | 551,3 MiB | 427,8 MiB |
| B | rust | 122,9 MiB | 143,2 MiB | 122,6 MiB |
| B | na eerste query | 203,2 MiB | 204,3 MiB | 202,2 MiB |
| B | na belasting | 359,2 MiB | 361,5 MiB | 341,4 MiB |

`memory.current` telt de paginacache mee en `docker stats` niet, dus `docker stats` is lager.
De piek van A2 in rust komt uit de start van de container, met de `ATTACH` van DuckDB en de start van Cube.
De geheugentest start Cube zonder `probe.js`, dus de probe veroorzaakt die piek niet.
De meting geldt voor 212 contractrijen en zegt niets over grote tabellen.

De richtlijn van Cube voor productie met Docker is veel groter ([productie met Docker](https://docs.cube.dev/cube-core/deployment)).
Die vraagt minstens twee API-instanties met elk 3 GB en 2 cores, een refresh worker met 6 GB, een Cube Store-router met 6 GB en 4 cores, en minstens twee Cube Store-workers met elk 8 GB en 4 cores.
Dat zijn minstens zes containers en 34 GB geheugen.
De spike draait één API-instantie zonder pre-aggregaties, met de cache in het geheugen.
Hoeveel van de productieopzet nodig is zonder pre-aggregaties, heeft de spike niet gemeten.

### Beheer

- **Containers.**
  De spike heeft er twee, Postgres en Cube.
  De productieopzet van Cube heeft er minstens zes.
- **Image.**
  De image is 351,8 MB gecomprimeerd voor amd64 volgens Docker Hub, en 1099 MiB uitgepakt op de host (gemeten).
  De image bevat drivers voor 25 soorten bronnen.
- **Secrets.**
  Cube eist `CUBEJS_API_SECRET` buiten de ontwikkelmodus.
  De SQL API vraagt een gebruiker en een wachtwoord.
  De bron vraagt het wachtwoord van de lezersrol.
- **Instellingen.**
  `CUBEJS_DEV_MODE=false` houdt de login aan, `CUBEJS_CACHE_AND_QUEUE_DRIVER=memory` vervangt Cube Store bij één instantie, `CUBEJS_TELEMETRY=false` zet de telemetrie uit en `CUBEJS_PG_SQL_PORT` zet de SQL API aan.
  Route B leest `CUBEJS_DB_HOST`, `CUBEJS_DB_PORT`, `CUBEJS_DB_NAME`, `CUBEJS_DB_USER` en `CUBEJS_DB_PASS`.
  Route A heeft `driverFactory` met `initSql` in `cube.js` nodig, omdat de driver geen omgevingsvariabele voor `initSql` heeft.
- **Releases.**
  Cube bracht 27 releases van de lijn 1.8 uit in ruim zes weken, van v1.8.20 op 2026-11-06 tot v1.8.46 op 2026-12-21 (gemeten via de releases op GitHub).
  De LTS-lijn is 1.6, met steun tot 10 juli 2027 ([distributie](https://docs.cube.dev/admin/account-billing/distribution)).
- **Versiekoppeling.**
  Route A koppelt de catalogusversie van het platform aan de DuckDB van Cube (vraag 1).
  Route B hangt alleen aan het Postgres-protocol en het schema van de ODS.
- **Beveiliging van de container.**
  Cube startte met `cap_drop: [ALL]` en `no-new-privileges`.
  Tijdens de bouw waren alle capability-sets in de container 0.
  De image zet geen eigen gebruiker, dus Cube draait als uid 0 in de container.
  De container is niet `read_only`, omdat DuckDB op route A de extensies naar de thuismap schrijft.
- **Eigen image.**
  `AGENTS.md` eist een basis van `dhi.io` voor elke runtime-image die het platform bouwt.
  De spike draaide de ongewijzigde image van Cube op `node:24.22.3-trixie-slim` (spec §9.6).
  Neemt het platform Cube over, dan is een eigen image op `dhi.io` nodig, met een eigen gebruiker en voor route A met vooraf geïnstalleerde extensies.
  Die image is niet gebouwd.

## Niet geverifieerd

De spec noemde zes aannames die de spike moest toetsen.

| Aanname uit spec §14 | Uitkomst van de spike |
|---|---|
| `initSql` via `driverFactory` koppelt in Cube 1.8.46 een DuckLake-catalogus | Ja, voor een catalogus met versie 1.0 (route A2). Een fout in `initSql` stopt Cube niet |
| De DuckLake-extensie voor DuckDB 1.5.6 weigert een catalogus met versie 1.1 met de fout uit de broncode | Ja, met `catalog version is 1.1, but the extension requires version 1.0` |
| DuckDB 1.5.6 leest een catalogus met versie 1.0 die DuckDB 2.0.0 heeft geschreven | Ja, 212 contractrijen en 21 van 21 onderdelen gelijk |
| Cube accepteert de recursieve query in een cube en corrigeert de vermenigvuldigde rijen | Ja, met een subquery op `SELECT DISTINCT contract_id`. De mutatie `one_to_one` gaf drie keer te veel FTE |
| `memory.peak` is leesbaar in de Cube-container onder rootless Podman | Ja |
| `cap_drop: [ALL]` laat de image van Cube starten | Ja, Cube was gezond zonder enige capability |

Het pad met een fout wachtwoord is alleen in de probe-uitvoer gecontroleerd en in de logs van Cube alleen voor route A1.
Daar herhaalt de mislukte `ATTACH` het wachtwoord niet.

Deze punten blijven open.

- Of Power BI of een andere BI-tool met de SQL API werkt.
- Hoe Cube zich houdt bij grote tabellen, bij meer dan één API-instantie en met pre-aggregaties.
- Of de gepubliceerde DuckLake-extensie `ac7595b0` precies de broncode van `v1.5-variegata` bevat. Het gedrag klopt met die broncode.
- Hoeveel extra belasting een BI-tool via Cube op de ODS legt, naast de OEAPI.
- De licenties van alle afhankelijkheden in de image.
- Een eigen Cube-image op `dhi.io`.

## Herhalen

Log in op `dhi.io` voor de Postgres-image, zoals `docs/reference/srdp.md` beschrijft.
Draai `just spike-cube-test` in de hoofdmap van de repo.
Het recept maakt `~/.config/srdp-hhs/cube-spike.secrets` met mode 600 als het bestand ontbreekt.
De test start het Compose-project `srdp-cube-spike`, draait alle routes en metingen, en verwijdert de containers en volumes.
Draai `just spike-cube-down` na een afgebroken run.
Dat recept verwijdert ook het secret-bestand.

De laatste run gaf `36 passed, 2 deselected in 43.38s` voor `-k "not memory"` en `2 passed, 36 deselected in 173.80s` voor `-k memory`.
Zonder `SRDP_SPIKE_CUBE=1` gaf `uv run pytest tests/spikes tests/deploy/test_pinning.py` `19 passed, 39 skipped`.
