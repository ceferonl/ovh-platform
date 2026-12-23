# Ontwerp: spike Cube Core als semantische laag op de HR-tabellen (#155)

Issue: #155.
Basis: `origin/main` op `f888c21`.

"Code" verwijst naar een bestand in deze repo, "docs" naar een link en "gemeten" naar een controle op 2026-12-23.
"Niet geverifieerd" markeert een aanname die de spike zelf moet toetsen.

## 1. Doel

Het dataplatformblok vraagt een semantische laag in het platform zelf, los van de BI-tool.
Cube Core is de kandidaat, en niemand heeft de aansluiting op DuckLake in deze demo getest.
De spike beantwoordt de vier vragen van #155 met metingen en bronnen, en eindigt met een advies in `docs/research/`.

De belangrijkste verwachting staat al vast voordat de bouw begint.
Cube 1.8.46 bevat een oudere DuckDB dan deze repo, en die oudere DuckDB kan de catalogus van de demo waarschijnlijk niet lezen (§3).
De spike moet dat bewijzen, en moet ook laten zien welke route dan wel werkt.

## 2. Scope

Doelen:

- Een losse Compose-stack met Cube Core en één Postgres, op een zelf gemaakte synthetische kopie van de goud- en platinumtabellen.
- De metingen "actieve medewerkers" en "totaal FTE" als definitie in code.
- Een geautomatiseerde vergelijking van de cijfers via Cube met platinum, voor alle 21 organisatieonderdelen en voor het totaal.
- Een meting van het geheugen en een lijst van het beheerwerk.
- Een notitie in `docs/research/` die de vier vragen beantwoordt.

Niet-doelen:

- Geen wijziging aan de demo-stack, de Beelink-stack, `deploy/` of de code in `src/` en `projects/`.
- Geen pre-aggregaties, geen Cube Store en geen refresh worker.
- Geen rij- of kolomrechten, geen koppeling met Zitadel en geen Kubernetes.
- Geen installatie van een BI-tool (open punt 2).
- Geen eigen build van Cube of van de DuckDB-driver (open punt 1).
- Geen vergelijking met een ander product.

## 3. Feiten vooraf

### 3.1 Versies

| Onderdeel | Versie | Bron |
|---|---|---|
| DuckDB in deze repo | 2.0.0 | code, `docs/reference/srdp.md`, tabel "DuckDB-versie per omgeving" |
| Cube Core, nieuwste release | 1.8.46 van 2026-12-21 | docs, [releases van Cube](https://github.com/cube-js/cube/releases) |
| DuckDB in de driver van Cube 1.8.46 | `@duckdb/node-api` 1.5.6-r.2 | docs, [package.json van de driver](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-duckdb-driver/package.json) |
| DuckLake-specificatie bij DuckDB 2.0.0 | 1.1 | docs, [compatibiliteitsmatrix van DuckLake](https://ducklake.select/release_calendar) |
| DuckLake-specificatie bij DuckDB 1.5.2 | 1.0 | docs, [dezelfde matrix](https://ducklake.select/release_calendar) |

De matrix noemt DuckDB 1.5.6 niet apart.
De broncode op de 1.5-branch van DuckLake accepteert alleen versie 1.0 als eindversie en weigert elke andere versie zonder migratie (docs, [`ducklake_initializer.cpp` op `v1.5-variegata`](https://github.com/duckdb/ducklake/blob/v1.5-variegata/src/storage/ducklake_initializer.cpp)).
Of de gepubliceerde extensie voor 1.5.6 precies die broncode bevat, is niet geverifieerd.

Een nieuwe catalogus die DuckDB 2.0.0 aanmaakt, krijgt versie 1.1 (gemeten met een lokale testcatalogus).
De `ATTACH` van SRDP geeft geen versie op (code, `_attach_sql` in `src/srdp/io/ducklake.py`), dus de catalogus van de demo heeft naar verwachting versie 1.1.
De draaiende catalogus van de demo is niet bekeken.
Met `DUCKLAKE_VERSION '1.0'` in de `ATTACH` maakt DuckDB 2.0.0 een catalogus met versie 1.0 (gemeten).
Een catalogus met versie 1.1 kan niet terug naar 1.0 (docs, [troubleshooting van DuckLake](https://ducklake.select/docs/stable/duckdb/guides/troubleshooting)).

### 3.2 Cube en DuckLake

- De documentatie van de DuckDB-bron in Cube noemt objectopslag, een lokaal databasebestand en MotherDuck, en noemt DuckLake niet (docs, [DuckDB in Cube](https://docs.cube.dev/admin/connect-to-data/data-sources/duckdb)).
- Een verzoek om DuckLake te ondersteunen staat open sinds juni 2025 (docs, [issue 9703 van Cube](https://github.com/cube-js/cube/issues/9703)). Een gebruiker meldt daar dat DuckLake op een Postgres-catalogus werkt via `cube.js` met `initSql`, op Cube 1.3.26.
- De driver voert `initSql` uit op de eerste verbinding. Een fout in `initSql` stopt de driver niet, en hij logt de fout alleen als er een logger is (docs, [`DuckDBDriver.ts`](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-duckdb-driver/src/DuckDBDriver.ts)). Een mislukte `ATTACH` kan dus pas opvallen als een query de catalogus niet vindt.
- De driver heeft geen omgevingsvariabele voor `initSql`. De instelling loopt via `driverFactory` in `cube.js` (docs, [configuratie van Cube](https://docs.cube.dev/reference/configuration/config)).
- De driver opent voor een stream een tweede verbinding op dezelfde instantie (docs, dezelfde `DuckDBDriver.ts`). Een `USE` geldt per verbinding, dus het datamodel gebruikt altijd de volledige naam `ducklake.gold.<tabel>`.

### 3.3 De SQL API

- De SQL API spreekt het Postgres-protocol en staat uit tot `CUBEJS_PG_SQL_PORT` een poort heeft. `CUBEJS_SQL_USER` en `CUBEJS_SQL_PASSWORD` bepalen de login (docs, [SQL API](https://docs.cube.dev/reference/core-data-apis/sql-api)).
- Een client leest een meting met `MEASURE(...)`, of met de aggregatiefunctie die bij het type hoort, zoals `SUM` en `COUNT(DISTINCT ...)` (docs, [query-formaat](https://docs.cube.dev/reference/core-data-apis/sql-api/query-format)).
- Een meting van het type `sum` komt als `double` terug, en `count_distinct` als geheel getal (docs, [`ext.rs`](https://github.com/cube-js/cube/blob/v1.8.46/rust/cubesql/cubesql/src/transport/ext.rs)).
- De ontwikkelmodus zet de authenticatie uit (docs, [omgevingsvariabelen](https://docs.cube.dev/reference/configuration/environment-variables)). De spike zet `CUBEJS_DEV_MODE=false`.

## 4. Aanpak per vraag

| Vraag uit #155 | Hoe de spike hem beantwoordt | Bewijs in de notitie |
|---|---|---|
| 1. Leest Cube rechtstreeks uit DuckLake? | Route A op twee catalogi, met versie 1.1 en met versie 1.0 (§5) | Per catalogus de uitkomst van de `ATTACH`, de foutmelding en de vergelijking |
| 2. Kan een BI-tool de definities via SQL afnemen, met dezelfde cijfers? | Twee Postgres-clients op de SQL API, en een exacte vergelijking met platinum (§6 en §7) | De query's, het aantal gelijke onderdelen en elke afwijking |
| 3. Wat is open source en wat is betaald? | Bronnenonderzoek op de vastgepinde versie (§11) | Een tabel met een link per licentieclaim |
| 4. Hoeveel geheugen en beheer kost het? | Metingen op de container en een telling van de onderdelen (§8) | Drie geheugenwaarden en een lijst met beheertaken |

De notitie zegt per uitkomst of iets werkt, een omweg vraagt of faalt.

## 5. Routes

### 5.1 Route A: Cube leest DuckLake

Route A gebruikt de DuckDB-driver zoals Cube hem levert.
`cube.js` geeft via `driverFactory` het type `duckdb` en een `initSql` terug.
De `initSql` installeert en laadt `ducklake` en `postgres`, maakt een DuckDB-secret voor de Postgres-catalogus en koppelt de catalogus met `READ_ONLY`.
Het wachtwoord staat in het DuckDB-secret en niet in de `ATTACH`, omdat DuckDB de `ATTACH`-tekst in fouten toont (code, `docs/reference/srdp.md`, "Wachtwoord in de ATTACH-string").

De spike draait route A in twee varianten:

- **A1** leest een catalogus met versie 1.1. Dit is het formaat dat de demo naar verwachting heeft, en A1 geeft dus het antwoord op vraag 1.
- **A2** leest een catalogus met versie 1.0, met dezelfde rijen. A2 laat zien of Cube wel werkt als de versies passen.

De spike gebruikt nooit `AUTOMATIC_MIGRATION`.
Een migratie wijzigt de catalogus en hoort niet bij een lezer.

Vóór elke vergelijking draait `probe.js` in de Cube-container.
Het script gebruikt dezelfde `@duckdb/node-api` als de driver en meldt de DuckDB-versie, de versie van de DuckLake-extensie en het resultaat van de `ATTACH` met de volledige foutmelding.
Zo verdwijnt een fout niet in de stille afhandeling van `initSql`.

### 5.2 Route B: een tussenstap in PostgreSQL

Route B leest de actuele goudrijen uit een Postgres-database met de tabellen van de Gold-ODS uit #96.
Die ODS draait al in de demo, met een schrijversrol `ods_writer` en een lezersrol `ods_reader` (code, `srdp.toml`, `[[setup.databases]]`).
Cube leest met de rol `ods_reader` via de Postgres-driver, die in de Cube-image zit.
Een alleen-lezenrol is volgens Cube genoeg (docs, [Postgres in Cube](https://github.com/cube-js/cube/blob/v1.8.46/docs-mintlify/admin/connect-to-data/data-sources/postgres.mdx)).

De spike vult zijn eigen ODS met de bestaande functie `project` en de tabelbeschrijving `ODS_TABLES` (code, `projects/hhs-hr/src/etl/ods.py` en `gold_ods.py`).
De ODS bevat geen platinum en geen kolom `is_current`, omdat hij alleen actuele rijen houdt (code, `ODS_DROPPED_COLUMNS` in `gold_ods.py`).
Beide metingen zijn uit goud te berekenen, dus dat is geen blokkade.

### 5.3 Voorwaarde voor route B

De bouwer begint met A1.
Slaagt A1 op alle punten hieronder, dan vervalt route B, en de notitie zegt dat Cube rechtstreeks leest.

- `probe.js` koppelt de catalogus met de lezersrol en `READ_ONLY`.
- De vergelijking uit §6.3 is volledig gelijk.
- Er is geen aanpassing van Cube of van zijn driver nodig.

Faalt A1 op één punt, dan zijn A2 en route B verplicht.
A2 bepaalt dan of alleen het versieverschil de oorzaak is.
Route B bepaalt of de tussenstap uit vraag 1 werkt.

### 5.4 Het risico van het versieverschil

Het verschil tussen DuckDB in Cube en DuckDB in het platform is geen eenmalig probleem.
Cube bepaalt zelf wanneer de driver een nieuwe DuckDB krijgt.
Een upgrade van DuckDB in het platform kan de catalogus dus onleesbaar maken voor Cube.
Een advies voor route A krijgt daarom altijd een voorwaarde.
De catalogusversie moet dan vaststaan op een versie die de driver van Cube kan lezen.

Voor de demo betekent A2 een nieuwe catalogus met versie 1.0, omdat een bestaande 1.1-catalogus niet terug kan.
De spike voert dat niet uit en beschrijft alleen het gevolg.

## 6. Metingen en vergelijking

### 6.1 Definities

De bron van beide definities is de code van platinum (code, `build_fte_per_ou` in `projects/hhs-hr/src/etl/platinum.py` en `is_active` in `rules.py`).

- Een contract telt mee als de rij actueel is, `start_date` op of vóór de peildatum ligt, `end_date` leeg is of op of na de peildatum ligt, en `fte` groter is dan nul.
- **Actieve medewerkers** is het aantal verschillende `employee_id`'s over die contracten.
- **Totaal FTE** is de som van `fte` over die contracten.
- Een onderdeel telt de contracten van zichzelf en van alle onderdelen eronder.

De peildatum is een parameter `CUBE_SPIKE_REFERENCE_DATE`.
De spike zet hem op `REFERENCE_DATE` van de seed, 2027-01-04 (code, `projects/hhs-hr/src/seed/generate.py`), en bouwt platinum met dezelfde datum.
De uitkomst hangt dan niet af van de dag waarop de spike draait.
Het platform bouwt platinum voor de huidige UTC-datum (code, `platinum_fte_per_ou`).
De notitie vermeldt dat een productiedefinitie dezelfde UTC-datum moet gebruiken als platinum.

### 6.2 Datamodel

Het datamodel staat in `spikes/cube-core/cube/model/` en bestaat uit twee cubes en één view.

- `active_contracts` heeft één rij per actief contract van een actueel onderdeel, met `contract_id` als primaire sleutel. De metingen zijn `active_employees` (`count_distinct` op `employee_id`) en `total_fte` (`sum` op `fte`).
- `org_unit_ancestors` heeft één rij per paar van een onderdeel en zichzelf of een hoger onderdeel, uit een recursieve query op de organisatietabel.
- `workforce` is de view die een client bevraagt, met `org_unit_id`, `active_employees` en `total_fte`.

`active_contracts` heeft een join `one_to_many` naar `org_unit_ancestors`.
Eén contract komt daardoor bij maximaal drie onderdelen terecht.
Een som zonder correctie zou dan te hoog zijn.
Cube zegt zo'n vermenigvuldiging te herkennen aan de relatie en de primaire sleutel, en telt elke sleutel dan één keer per groep (docs, [joins](https://docs.cube.dev/reference/data-modeling/joins)).
De spike toetst dat met de query zonder onderdeel, die het totaal van de hele organisatie moet geven.

De metingen staan één keer in code, voor alle routes.
Alleen de namen van de brontabellen en het filter op `is_current` verschillen per route.
Een hulpbestand geeft die keuze door uit een omgevingsvariabele, zoals Cube voor `process.env` beschrijft (docs, [uitvoeromgeving van het datamodel](https://docs.cube.dev/docs/data-modeling/dynamic/schema-execution-environment)).

De logica is vooraf nagerekend met DuckDB 2.0.0, zonder Cube.
Dezelfde recursieve query gaf op de seed voor alle 21 onderdelen exact de cijfers van `build_fte_per_ou` (gemeten).
De hele organisatie heeft op de peildatum 186 actieve medewerkers, 192 actieve contracten en 143,2 FTE (gemeten).
De seed onderscheidt dus een telling van medewerkers van een telling van contracten.

### 6.3 Exacte vergelijking

De test haalt platinum op met DuckDB 2.0.0 uit de catalogus van versie 1.1.
Hij haalt de cijfers van Cube op via de SQL API, en vergelijkt ze per route:

1. Per onderdeel zijn `active_employees` en `total_fte` gelijk, voor alle 21 rijen van `platinum.fte_per_ou`.
2. De query zonder onderdeel geeft de cijfers van het onderdeel zonder ouder in platinum.
3. Een onderdeel dat bij Cube ontbreekt, is alleen goed als platinum er nul medewerkers en nul FTE voor heeft.
4. Een onderdeel dat alleen bij Cube voorkomt, is fout.

`active_employees` moet als geheel getal gelijk zijn.
Platinum heeft `total_fte` als decimaal met vier cijfers achter de komma, en de SQL API geeft een `double`.
De test zet de waarde van Cube om naar een decimaal, rondt af op vier cijfers en eist daarna gelijkheid, zonder tolerantie.

## 7. Afname via SQL

De SQL API is het koppelvlak voor een BI-tool.
De spike gebruikt twee gewone Postgres-clients:

- `psycopg2` vanaf de host, voor de vergelijking uit §6.3;
- `psql` uit de Postgres-container, als tweede client met een andere implementatie.

De query is voor beide gelijk:

```sql
SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte)
FROM workforce
GROUP BY 1
ORDER BY 1;
```

Een BI-tool schrijft zelf SQL en kent `MEASURE` niet altijd.
De spike draait daarom dezelfde vraag ook met `COUNT(DISTINCT active_employees)` en `SUM(total_fte)`, en eist dezelfde cijfers.
De spike vraagt ook `information_schema.columns` op, omdat een BI-tool daarmee de velden vindt.

De notitie zegt expliciet dat dit een Postgres-client bewijst en geen specifieke BI-tool.
Power BI is een bijzonder geval, omdat de DAX API van Cube alleen in het Enterprise-plan zit (§11).
Of Power BI via zijn Postgres-connector met de SQL API werkt, is niet geverifieerd.

## 8. Geheugen en beheer

De test leest `memory.current` en `memory.peak` uit de cgroup van de Cube-container, en noteert ook `docker stats --no-stream`.
De meting draait op elke route die de juiste cijfers geeft.
Is `memory.peak` niet leesbaar in de container, dan geldt de hoogste waarde van `docker stats` tijdens de belasting.

| Moment | Belasting |
|---|---|
| Rust | 60 seconden nadat Cube gezond is, zonder query |
| Na eerste query | direct na de eerste vergelijking |
| Na belasting | piek sinds de start van de container, na 100 query's na elkaar en daarna 10 tegelijk |

De query's in de belasting krijgen wisselende filters, zodat de cache van Cube niet elk antwoord geeft.
De meting geldt voor ruim tweehonderd contractrijen en zegt niets over grote tabellen.
De notitie zet de meting daarom naast de richtlijn van Cube voor productie.
Die richtlijn is minstens twee API-instanties met elk 3 GB, een refresh worker met 6 GB, een Cube Store-router met 6 GB en minstens twee Cube Store-workers met elk 8 GB (docs, [productie met Docker](https://docs.cube.dev/cube-core/deployment)).

Voor het beheer telt de notitie:

- het aantal containers in de spike en in de productieopzet van Cube;
- de grootte van de image, die gecomprimeerd ongeveer 352 MB is (gemeten, [Docker Hub](https://hub.docker.com/r/cubejs/cube/tags));
- de secrets en de instellingen die Cube nodig heeft;
- het releaseritme en de LTS-lijn, die nu 1.6 is met steun tot 10 juli 2027 (docs, [distributie](https://docs.cube.dev/admin/account-billing/distribution));
- de koppeling tussen de DuckDB-versie van Cube en die van het platform (§5.4).

## 9. Opbouw

```text
spikes/cube-core/
  compose.yml            # project srdp-cube-spike: postgres, cube
  cube/
    cube.js              # driverFactory per route
    probe.js             # versions and ATTACH result, with the full error
    source.js            # table names per route, from the environment
    model/workforce.js   # two cubes and the view
tests/spikes/test_cube_core.py
docs/research/<datum>-cube-core-semantische-laag.md
```

De map en de test volgen het patroon van de Camel-spike (code, `spikes/camel-kafka/` en `tests/spikes/test_camel_kafka.py`).

### 9.1 Data

De spike leest de demo-stack en zijn catalogus nooit, ook niet alleen-lezen.
De test maakt een eigen kopie met synthetische data.

1. `generate()` levert de fictieve bronrijen met een vaste seed.
2. De bestaande functies voor zilver, goud en platinum bouwen de tabellen in het geheugen, zoals de fixtures in `tests/projects/hhs_hr/conftest.py` dat doen.
3. De test schrijft `gold.hr_contract`, `gold.hr_organisation` en `platinum.fte_per_ou` naar een catalogus met versie 1.1.
4. Zijn A2 en route B nodig volgens §5.3, dan schrijft de test dezelfde frames ook naar een catalogus met versie 1.0 en naar de ODS.

Dagster, dlt en de bron-Postgres zijn hiervoor niet nodig.
De databestanden staan in een tijdelijke map van pytest.
Cube krijgt die map als mount met `:ro,z`, en de `ATTACH` gebruikt `DATA_PATH` met `OVERRIDE_DATA_PATH TRUE`, omdat het pad in de container anders is.

### 9.2 Alleen lezen

Drie lagen houden Cube alleen-lezend:

- De Postgres-rol van Cube heeft alleen `SELECT`. De test maakt de rollen met `bootstrap_databases` en `setup_catalogs` uit `srdp.setup`, zoals `tests/setup/test_ods_postgres.py`. Elke database krijgt eigen rollen, omdat `SetupSettings` gedeelde rollen weigert.
- De `ATTACH` heeft `READ_ONLY`.
- De mount van de databestanden is alleen-lezen.

De catalogus met versie 1.0 krijgt een target met `ducklake_catalog=False`, omdat `setup_catalogs` anders een catalogus met versie 1.1 maakt.
De test maakt die catalogus daarna als schrijversrol aan met `DUCKLAKE_VERSION '1.0'`.

### 9.3 Compose

| Service | Image | Rol |
|---|---|---|
| `postgres` | `dhi.io/postgres:18-alpine`, met dezelfde digest als de Camel-spike | de catalogi, de ODS en de client `psql` |
| `cube` | `cubejs/cube:v1.8.46@sha256:aced721af8f64e0fd29184511a9fb1343d1a32bf8ecdd392cc048f205475cd3e` | API-instantie met de SQL API |

De digest van Cube komt van Docker Hub (gemeten).
Het Compose-project heet `srdp-cube-spike` en heeft een eigen netwerk en eigen volumes.
Beide containers krijgen `no-new-privileges`, en `cube` krijgt ook `cap_drop: [ALL]`.

Belangrijke instellingen van `cube`:

- `CUBEJS_DEV_MODE=false`, zodat de login aan staat;
- `CUBEJS_CACHE_AND_QUEUE_DRIVER=memory`, omdat Cube buiten de ontwikkelmodus anders Cube Store verwacht, en `memory` past bij één instantie (docs, [omgevingsvariabelen](https://docs.cube.dev/reference/configuration/environment-variables));
- `CUBEJS_TELEMETRY=false`, omdat Cube anders anonieme gebruiksgegevens verstuurt (docs, dezelfde pagina).

Een test start voor elke route de service `cube` opnieuw met andere omgevingsvariabelen, zoals de Camel-spike dat doet voor zijn varianten.

### 9.4 Poorten en netwerk

Compose publiceert alleen de SQL API en Postgres, en alleen op `127.0.0.1`.
De host kiest een vrije poort (`127.0.0.1::15432` en `127.0.0.1::5432`), zodat de spike nooit botst met de demo-stack.
De test vraagt de poort op met `docker compose port`.
De HTTP-poort van Cube, 4000, wordt niet gepubliceerd.

Cube haalt de extensies `ducklake` en `postgres` bij de start op uit de repository van DuckDB, dus het netwerk heeft uitgaand internet nodig.
Voor een platform is dat niet goed genoeg, omdat SRDP-images extensies tijdens de build installeren (code, `src/srdp/io/extensions.py`).
De notitie noemt dit als omweg voor productie.

### 9.5 Secrets

Een hulprecept maakt `~/.config/srdp-hhs/cube-spike.secrets` met mode 600 als het bestand ontbreekt, zoals `_spike-camel-secret` in de `Justfile`.
Alle waarden zijn willekeurig en ontstaan bij de eerste run.

| Sleutel | Gebruik |
|---|---|
| `CUBE_SPIKE_PG_USER`, `CUBE_SPIKE_PG_PASSWORD` | beheerder van de spike-Postgres |
| `CUBE_SPIKE_PG_WRITER_PASSWORD` | schrijversrollen, alleen voor de test |
| `CUBE_SPIKE_PG_READER_PASSWORD` | lezersrollen, voor Cube |
| `CUBE_SPIKE_SQL_USER`, `CUBE_SPIKE_SQL_PASSWORD` | login op de SQL API |
| `CUBE_SPIKE_API_SECRET` | `CUBEJS_API_SECRET`, dat Cube buiten de ontwikkelmodus eist |

De Compose-file eist elke variabele met `${...:?}`.
Geen waarde komt in de repo, in de notitie of in een log die de notitie citeert.

### 9.6 Image-regel

`AGENTS.md` eist een geharde basis van `dhi.io` voor elke runtime-image die wij bouwen.
De spike bouwt geen image.
Hij draait de ongewijzigde image van de leverancier, vastgepind op digest, zoals de Iceberg-spike dat met Lakekeeper doet (code, `docs/research/2026-12-22-iceberg-duckdb-ovhcloud/compose.yml`).
De image van Cube heeft `node:24.22.3-trixie-slim` als basis en zet geen eigen gebruiker (docs, [Dockerfile van Cube](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-docker/latest.Dockerfile)).

Voor een spike op loopback met synthetische data is dat aanvaardbaar.
Het meet ook het product dat Cube zelf levert en ondersteunt.
Neemt het platform Cube later over, dan geldt de regel wel, en dan is een eigen image op `dhi.io` met vooraf geïnstalleerde extensies nodig.
De notitie noemt dat werk bij vraag 4.

## 10. Recepten, opruimen en tests

| Recept | Doet |
|---|---|
| `spike-cube-test` | Maakt zo nodig het secret-bestand, start de stack, draait alle routes en metingen, en ruimt de containers en volumes op |
| `spike-cube-down` | Verwijdert achtergebleven containers, volumes en het secret-bestand, voor een run die is afgebroken |

Eén commando herhaalt de hele spike: `just spike-cube-test`.
Voorwaarde is een login op `dhi.io` voor de Postgres-image, zoals `docs/reference/srdp.md` beschrijft.
De fixture ruimt ook op als een test faalt.
De recepten heten niet `hhs-*` of `beelink-*`, omdat ze de gedeelde stack niet raken.

`tests/spikes/test_cube_core.py` slaat de containertests over zonder `SRDP_SPIKE_CUBE=1` en zonder Docker, zodat de commit-gate en CI ze niet draaien.

| Test | Bewijst |
|---|---|
| Vergelijking meldt een afwijkend getal, een ontbrekend en een extra onderdeel | De vergelijker uit §6.3 kan rood worden. Deze test draait offline en dus ook in de commit-gate |
| `probe.js` per catalogus | De versies en de uitkomst van de `ATTACH` |
| Cijfers per onderdeel en in totaal, per werkende route | Gelijk aan platinum |
| Aggregatiefuncties in plaats van `MEASURE` | Dezelfde cijfers |
| `psql` geeft dezelfde rijen als `psycopg2` | Een tweede client werkt |
| Fout wachtwoord op de SQL API | De login staat aan |
| Schrijven met de lezersrol | De rol kan niet schrijven |
| Geheugenmeting | Drie waarden in de uitvoer van de test |

Een test legt het gemeten gedrag vast, ook als dat een fout is.
Weigert A1 de catalogus, dan eist de test die weigering met de foutmelding.
Een nieuwe Cube-versie met een nieuwere DuckDB maakt die test rood, en dat is het signaal om het advies te herzien.
Minstens één route moet alle cijfers gelijk geven, omdat het tweede acceptatiecriterium dat eist.
Lukt dat met geen enkele route, dan meldt de notitie dat, en beslist de maintainer over het criterium.

`tests/deploy/test_pinning.py` controleert `spikes/*/compose.yml` al op digests, dus die test verandert niet.

## 11. Licenties

De notitie neemt deze tabel over en controleert elke regel opnieuw op de gebruikte versie.

| Onderdeel | Licentie of plan | Bron |
|---|---|---|
| Cube-repo, standaard | Apache 2.0, tenzij een pakket iets anders noemt | [LICENSE](https://github.com/cube-js/cube/blob/v1.8.46/LICENSE) |
| Server (API-instantie) | Apache 2.0 | [cubejs-server](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-server/LICENSE) |
| DuckDB-driver | Apache 2.0 | [cubejs-duckdb-driver](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-duckdb-driver/LICENSE) |
| Postgres-driver | Apache 2.0 | [cubejs-postgres-driver](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-postgres-driver/LICENSE) |
| SQL API (`cubesql`) | Apache 2.0 | [Cargo.toml](https://github.com/cube-js/cube/blob/v1.8.46/rust/cubesql/cubesql/Cargo.toml) |
| Cube Store | Apache 2.0 | [LICENSE van Cube Store](https://github.com/cube-js/cube/blob/v1.8.46/rust/cubestore/cubestore/LICENSE) |
| Playground en clientbibliotheek | MIT | [Playground](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-playground/LICENSE), [client-core](https://github.com/cube-js/cube/blob/v1.8.46/packages/cubejs-client-core/LICENSE) |
| DuckLake-extensie | MIT | [LICENSE van DuckLake](https://github.com/duckdb/ducklake/blob/main/LICENSE) |
| Het commerciële product | Bouwt op Cube Core en voegt onder meer beheerde infrastructuur en een modeleeromgeving toe | [Distributie](https://docs.cube.dev/admin/account-billing/distribution) |
| DAX API voor Power BI | Alleen in het Enterprise-plan | [DAX API](https://docs.cube.dev/reference/core-data-apis/dax-api) |
| MDX API voor Excel | Alleen in het Enterprise-plan, in preview | [MDX API](https://docs.cube.dev/reference/core-data-apis/mdx-api) |
| Semantic Layer Sync | Functie van het commerciële product. Superset en Preset in elk plan, Tableau in Enterprise | [Semantic Layer Sync](https://docs.cube.dev/docs/integrations/semantic-layer-sync) |
| Inloggen met SAML en auditlogs in de cloud | Alleen in het Enterprise-plan | [Prijzen](https://cube.dev/pricing) |

De licenties van alle afhankelijkheden in de image zijn niet geverifieerd.
De prijspagina bevat geen vergelijking tussen Cube Core en het betaalde product (gemeten).
De notitie bouwt die vergelijking daarom op uit de documentatie per functie.

## 12. Oplevering en acceptatiecriteria

| Criterium uit #155 | Hoe de spike eraan voldoet |
|---|---|
| Een notitie noemt de versies, wat werkt, wat een omweg vraagt en wat faalt, met een advies | De notitie heeft een tabel met versies, een tabel per route met "werkt", "omweg" of "faalt", en een advies |
| De twee metingen staan als definitie in code, en een query via Cube geeft dezelfde cijfers als platinum | `model/workforce.js` heeft de definities, en `just spike-cube-test` bewijst de gelijkheid uit §6.3 |
| De notitie beantwoordt de vier vragen, met een bron per licentieclaim | De notitie heeft één kop per vraag en neemt de tabel uit §11 over |
| De spike is met een vastgelegd commando te herhalen en raakt de demo-stack niet | `just spike-cube-test` met een eigen Compose-project, eigen data en vrije poorten op loopback |

De bouw-PR werkt ook deze bestanden bij:

- `DEMO-CHANGES.md` krijgt rijen voor de spike-map, de recepten, de test en de notitie.
- De rij "Semantische laag" in `docs/reference/keuzes-nu-en-later.md` krijgt de uitkomst als bewijs.

Het advies kiest een van drie uitkomsten: Cube op DuckLake, Cube op de ODS, of geen Cube.
Bij de laatste uitkomst noemt de notitie views in DuckDB of PostgreSQL als alternatief, omdat `keuzes-nu-en-later.md` die al noemt.

## 13. Open punten voor de maintainer

1. **Moet de spike ook een Cube met een nieuwere DuckDB testen?**
   Versie 2.0.1-r.2 van `@duckdb/node-api` bestaat op [npm](https://registry.npmjs.org/@duckdb/node-api), en Cube gebruikt hem nog niet.
   Aanbeveling: nee.
   Een vervangen driver vraagt een eigen image, en Cube ondersteunt die combinatie niet.
   De notitie noemt de optie en verwijst naar het open issue bij Cube.
2. **Moet de spike een echte BI-tool aansluiten?**
   Aanbeveling: nee, twee Postgres-clients en de aggregatiefuncties beantwoorden vraag 2 voor een spike.
   Weet HHs al welke BI-tool het gebruikt, dan is een vervolgissue met precies die tool nuttiger dan een willekeurige keuze nu.
3. **Mag de spike de ongewijzigde image van Cube gebruiken, zonder basis van `dhi.io`?**
   Aanbeveling: ja, alleen voor deze spike en om de redenen in §9.6.
4. **Is route B een aanvaardbaar antwoord als A1 faalt?**
   Aanbeveling: ja.
   De ODS bestaat al in de demo, dus route B vraagt geen nieuwe opslag.
   De beperking is dat de ODS alleen actuele goudrijen heeft, en dus geen platinum en geen historie.

## 14. Niet geverifieerd

- Of `initSql` via `driverFactory` in Cube 1.8.46 een DuckLake-catalogus koppelt. De enige ervaring is een melding van een gebruiker op 1.3.26.
- Of de DuckLake-extensie voor DuckDB 1.5.6 een catalogus met versie 1.1 precies met de fout uit de broncode weigert.
- Of DuckDB 1.5.6 een catalogus met versie 1.0 leest die DuckDB 2.0.0 heeft geschreven.
- Of Cube de recursieve query in een cube accepteert en de correctie voor vermenigvuldigde rijen hier juist toepast.
- Of `memory.peak` leesbaar is in de Cube-container onder rootless Podman.
- Of `cap_drop: [ALL]` de image van Cube laat starten.
