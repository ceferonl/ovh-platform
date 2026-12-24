# Spike: Trino op Iceberg met Cube als semantische laag (#226)

Gemeten op 2026-12-23 en 2026-12-24 op een Fedora-host met 32 CPU's en 124 GiB geheugen, met rootless Podman via `DOCKER_HOST` en Docker Compose v5.8.1.
Elke run is een verse installatie van de spike-stack, want de test start de stack en verwijdert hem met zijn volumes na afloop.
De spike draait op twee targets.
Op `local` staat de opslag als S3-store `silo` in de stack.
Op `ovh` staat de opslag in de bucket van #94 op OVHcloud, onder de prefix `trino-spike/ovh`.
De getallen in deze notitie komen uit de laatste runs van 2026-12-24, tenzij een zin iets anders zegt.
Op `local` was dat één volledige run van `just spike-trino-test local`, en op `ovh` waren het twee runs met `-k`, zoals [Herhalen](#herhalen) beschrijft.
De code staat in `spikes/trino-cube/`, de test in `tests/spikes/test_trino_cube.py`.
Het datamodel van Cube is dat van [spike #155](2026-12-23-cube-core-semantische-laag.md), met dezelfde SQL.

## Samenvatting

Cube 1.8.46 leest via zijn Trino-driver de HR-tabellen die DuckDB 2.0.0 als Iceberg in Lakekeeper schreef, op beide targets.
Voor alle 21 organisatieonderdelen en voor het totaal geeft Cube exact de cijfers van `platinum.fte_per_ou`.
Een meting op de eerdere peildatum 2026-06-01 werkt op twee manieren, met een historietabel en met Iceberg time travel, en beide geven de verwachte cijfers.
Een upgrade van Trino 479 naar 484 vroeg geen wijziging aan Cube en geen herstart van Cube.
Een upgrade van de tabel `hr_contract` naar Iceberg-formaat 3 vroeg dat ook niet.
Het structurele probleem van #155 valt daarmee weg, want Cube praat via het netwerk met Trino en bevat zelf geen engine die met het platform moet meegaan.

Drie punten vragen een omweg of een instelling.
Trino weigert de recursieve query van het model met zijn standaardinstellingen, en Cube stuurt daarom de sessie-instelling `max_recursion_depth=3` mee (vraag 2).
De cache van Cube gaf na de upgrade nog antwoorden zonder query op de nieuwe Trino, in een proef ongeveer een minuut lang, dus een controle na een upgrade moet een query sturen die niet in de cache staat (vraag 4).
Onder rootless Podman faalden 6 van 10 gelijktijdige query's op de standaardgrens van 2048 processen per container, en met `pids_limit: 8192` faalde er geen (vraag 5).

Trino kost geheugen.
De coordinator en de worker samen gebruikten 1,3 tot 1,4 GiB in rust en 4,5 tot 5,4 GiB na belasting.
Cube op de ODS gebruikte in #155 359,2 MiB na belasting, en de ODS draait al in de demo.
Het advies staat aan het eind van de notitie.

## Versies

| Onderdeel | Versie of image | dhi | Bron |
|---|---|---|---|
| Trino vóór de upgrade | `docker.io/trinodb/trino:479@sha256:6af989b0846d5cc48d8b4aa4e46036cd0d766910b671e076bf756e19ff6fcd58`, `node_version` `479`, OpenJDK 25.0.1 | nee | gemeten, `system.runtime.nodes` |
| Trino na de upgrade, standaard in de stack | `dhi.io/trino:484-compat@sha256:31919c97029e3910368d3dd1f3818de545659ecfb3ffad69c6e946a6d77c4a6e`, `node_version` `484-dirty`, Temurin 25.0.5 | ja | gemeten, `system.runtime.nodes` |
| Trino 484 van dhi zonder `compat` | `dhi.io/trino:484@sha256:b4b1747bc8ba5ee0224e22bcc1e98e540de036072062397dd4383ea594731465`, 520 MB, zonder Iceberg-plugin | ja | gemeten, lijst van plugins in de image |
| Cube | `cubejs/cube:v1.8.46@sha256:aced721af8f64e0fd29184511a9fb1343d1a32bf8ecdd392cc048f205475cd3e`, met de Trino-driver | nee | code, `spikes/trino-cube/compose.yml`, dezelfde image als #155 |
| Catalogus | Lakekeeper `quay.io/lakekeeper/catalog:v0.15.3@sha256:44c71546537d905e6b0a4c4e0b754998e0f8c65b6eab0b7b3c40849082dfb628` | nee | code, dezelfde image als #94 |
| Postgres van Lakekeeper | `dhi.io/postgres:18-alpine@sha256:8bffc47fc01fbad9a7346bb6ec483363bbf1731bf21e2981e4f18630a10bac75` | ja | code |
| S3-store op `local` | `docker.io/pgsty/silo:RELEASE.2026-09-03T13-18-01Z@sha256:885275e0f42acfdf80304c577d2e46c2c3978a276619d60b9eedd7486f104b30` | nee | code |
| Opruimer van de prefix | `ghcr.io/astral-sh/uv:0.9-python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca` met `boto3==1.44.21` | nee | code |
| Schrijver van de tabellen | DuckDB 2.0.0 met de extensie `iceberg`, vanaf de host | niet van toepassing | `uv.lock` |
| Iceberg-formaat | versie 2 zoals DuckDB schrijft, en versie 3 na `ALTER TABLE` in Trino 484 | niet van toepassing | gemeten, `$properties` |

De upgrade wisselt de versie en de leverancier van de image tegelijk.
`dhi.io` toonde op 23 december 2026 vijftien tags voor Trino, allemaal van versie 484, en geen oudere versie.
De oudere versie komt daarom van `trinodb/trino`.
Een verschil na de upgrade kan dus ook uit de build van dhi komen, met `484-dirty` en een andere Java.
In deze spike gaf de upgrade geen enkel verschil in de cijfers.
`trinodb/trino` bracht 479 uit op 2025-12-15 en 484 op 2026-11-30, met vier versies ertussen (Docker Hub, `last_updated` per tag).

## Vraag 1: leest Trino de HR-tabellen als Iceberg via Lakekeeper?

Ja, op beide targets.

| Tabel | Rijen | `local` | `ovh` |
|---|---:|---|---|
| `gold.hr_contract WHERE is_current` | 212 | werkt | werkt |
| `gold.hr_organisation WHERE is_current` | 21 | werkt | werkt |
| `platinum.fte_per_ou` | 21 | werkt | werkt |

DuckDB 2.0.0 maakt de tabellen vanaf de host in Lakekeeper, met `ACCESS_DELEGATION_MODE 'none'` en een eigen S3-sleutel, zoals in #94.
`CREATE TABLE ... AS`, `DELETE FROM` zonder filter en `INSERT ... SELECT` werken op `silo` en op OVHcloud.
Trino leest de bestanden met zijn eigen S3-sleutel, met `iceberg.rest-catalog.vended-credentials-enabled=false`.
Op OVHcloud gebruikt Trino `s3.path-style-access=true`, terwijl Lakekeeper en DuckDB de bucketnaam in de hostnaam zetten, en beide werken.

De test laadt elke goudtabel twee keer, eerst met de stand op 2026-06-01 en daarna met de volledige historie.
DuckDB schrijft de tweede lading als een `DELETE` en een `INSERT`, dus elke goudtabel heeft drie snapshots.
De run op `local` gaf deze snapshots voor `hr_contract`.

```text
2026-12-24 00:16:38.806 UTC  307429865150500343   append
2026-12-24 00:16:49.084 UTC  4428910172175419731  delete
2026-12-24 00:16:49.112 UTC  7498845870705231211  append
```

Tussen de `delete` en de tweede `append` staat een lege snapshot.
Time travel naar een moment in dat venster van 28 ms geeft nul rijen.

Trino laadt de catalogus bij de start, ook als de warehouse in Lakekeeper nog niet bestaat.
Pas de eerste query faalt dan, met `A warehouse 'trino-spike-local' does not exist`.

## Vraag 2: geeft Cube via Trino de cijfers van platinum?

Ja, met een omweg, op beide targets.
De omweg is één sessie-instelling van Trino in `spikes/trino-cube/cube/cube.js`.
Het datamodel heeft dezelfde SQL als in #155.

Met de standaardinstellingen van Trino faalde de query per onderdeel.

```text
Database Execution Error: Number of stages in the query (171) exceeds the allowed maximum (150). If the query contains multiple aggregates with DISTINCT over different columns, please set the 'distinct_aggregations_strategy' session property to 'single_step'. If the query contains WITH clauses that are referenced more than once, please create temporary table(s) for the queries in those clauses.
```

De query voor het totaal werkte wel, want die heeft de join met de hogere onderdelen niet nodig.
De SQL die Cube voor de query per onderdeel maakt, bevat de recursieve cube `org_unit_ancestors` twee keer.
De eerste keer is voor `COUNT(DISTINCT employee_id)`, en de tweede keer is voor de subquery met `SELECT DISTINCT` die elk contract één keer laat tellen in `sum(fte)`.
Trino rolt een `WITH RECURSIVE` uit tot `max_recursion_depth` stappen, met 10 als standaard, en komt zo op 171 stages.

Tijdens de bouw van de spike is de query van Cube gemeten met de CLI van Trino 484 op `local`, met `--session max_recursion_depth=N`.

| `max_recursion_depth` | Uitkomst | Fragmenten in `EXPLAIN (TYPE DISTRIBUTED)` |
|---|---|---:|
| 1 | `Recursion depth limit exceeded (1). Use 'max_recursion_depth' session property to modify the limit.` | 27 |
| 2 | juiste rijen | 35 |
| 3 | juiste rijen | 45 |
| 5 | juiste rijen, met de waarschuwing over het aantal stages | 71 |
| 6 | juiste rijen, met dezelfde waarschuwing | 87 |
| 10, de standaard | de fout over 171 stages hierboven | niet gemeten |

De hiërarchie van de seed heeft twee niveaus onder de wortel.
Cube stuurt daarom `X-Trino-Session: max_recursion_depth=3` mee bij elke query, met één niveau marge.
Een te kleine waarde geeft een duidelijke fout en nooit verkeerde cijfers, want Trino controleert dat de volgende stap leeg is.
Een echte hiërarchie met meer niveaus vraagt een hogere waarde, en elke stap kost 8 tot 16 fragmenten meer.
Andere oplossingen zijn een hogere `query.max-stage-count` in de coordinator, een session property manager op de server, of een model zonder recursie, en de spike heeft die niet getest.

De test stuurt deze query's naar de SQL API van Cube.

```sql
SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce GROUP BY 1 ORDER BY 1;
SELECT MEASURE(active_employees), MEASURE(total_fte) FROM workforce;
```

De tabel komt uit de run op `local`, en de run op `ovh` gaf dezelfde tabel.
Platinum komt uit `iceberg.platinum.fte_per_ou`, gelezen via Trino.

| Onderdeel | Platinum, medewerkers | Platinum, FTE | Cube via Trino, medewerkers | Cube via Trino, FTE |
|---|---:|---:|---:|---:|
| `BDV` | 36 | 28,2000 | 36 | 28,2000 |
| `BDV-FIN` | 12 | 8,9000 | 12 | 8,9000 |
| `BDV-HRM` | 12 | 11,0000 | 12 | 11,0000 |
| `BDV-INF` | 12 | 8,3000 | 12 | 8,3000 |
| `BEC` | 36 | 30,7000 | 36 | 30,7000 |
| `BEC-ACC` | 13 | 9,4000 | 13 | 9,4000 |
| `BEC-BKO` | 13 | 10,9000 | 13 | 10,9000 |
| `BEC-COM` | 13 | 10,4000 | 13 | 10,4000 |
| `DH` | 186 | 143,2000 | 186 | 143,2000 |
| `ONW` | 35 | 26,8000 | 35 | 26,8000 |
| `ONW-LER` | 13 | 10,0000 | 13 | 10,0000 |
| `ONW-PAB` | 12 | 9,3000 | 12 | 9,3000 |
| `ONW-PED` | 12 | 7,5000 | 12 | 7,5000 |
| `TEC` | 40 | 27,5000 | 40 | 27,5000 |
| `TEC-BOU` | 13 | 8,3000 | 13 | 8,3000 |
| `TEC-ICT` | 14 | 9,8000 | 14 | 9,8000 |
| `TEC-WTB` | 13 | 9,4000 | 13 | 9,4000 |
| `ZOR` | 39 | 30,0000 | 39 | 30,0000 |
| `ZOR-FYS` | 13 | 10,2000 | 13 | 10,2000 |
| `ZOR-VED` | 13 | 9,7000 | 13 | 9,7000 |
| `ZOR-VPK` | 14 | 10,1000 | 14 | 10,1000 |

Het totaal zonder onderdeel is 186 medewerkers en 143,2000 FTE, gelijk aan het bovenste onderdeel `DH`.
De test eist exacte gelijkheid op vier decimalen, zoals in #155.
Zonder het filter op `is_current` in het model gaf Cube voor alle 21 onderdelen andere cijfers, met een totaal van 165,4000 FTE in plaats van 143,2000.
Die controle is tijdens de bouw van de spike gedaan.

## Vraag 3: geeft Cube via Trino een meting op een eerdere peildatum?

Ja, op twee manieren en op beide targets.
De historietabel werkt per query.
Time travel werkt met een omweg, want het moment ligt vast in het model.

| Manier | View in Cube | Hoe Cube het moment krijgt | `local` | `ovh` |
|---|---|---|---|---|
| Historietabel | `workforce_history` | per query, met een filter `as_of = '2026-06-01'` via `FILTER_PARAMS` | werkt | werkt |
| Time travel | `workforce_snapshot` | bij de start van Cube, uit `TRINO_SPIKE_SNAPSHOT_AT`, met `FOR TIMESTAMP AS OF` | omweg | omweg |
| Time travel vóór de eerste commit | geen, de test vraagt Trino rechtstreeks | `FOR TIMESTAMP AS OF TIMESTAMP '2026-06-01 00:00:00 UTC'` | faalt | faalt |

De seed heeft geen gesloten versies.
De test voegt synthetische historie toe, met per rij die na 2026-06-01 begint een gesloten oudere versie met de helft van de FTE.
Zo krijgt `hr_contract` 212 actuele en 58 gesloten rijen, en `hr_organisation` 21 actuele en 6 gesloten rijen.
De eerste lading bevat alleen de stand op 2026-06-01.
Time travel naar het moment vóór de tweede lading leest dus de stand op 2026-06-01.

### Historietabel

```sql
SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce_history WHERE as_of = '2026-06-01' GROUP BY 1 ORDER BY 1;
```

De cube `active_contracts_history` leest de datum uit `FILTER_PARAMS.active_contracts_history.as_of`.
Een rij telt mee als `valid_from` op of vóór middernacht UTC van die datum ligt, en `valid_to` leeg is of erna ligt.
De callback van `FILTER_PARAMS` krijgt de waarde zelf niet en ziet alleen de positionele marker `?`.
De Trino-driver zet de waarde later als string-literal in de SQL, met elke `'` verdubbeld.
Het model zet die literal alleen in `CAST(... AS DATE)`.
Met de waarde `2026-06-01' OR 1=1` weigerde Trino de query.

```text
Database Execution Error: Value cannot be cast to date: 2026-06-01' OR 1=1
```

De test `test_history_rejects_bad_date` eist die melding.

### Time travel

```sql
SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce_snapshot GROUP BY 1 ORDER BY 1;
```

De view `workforce_snapshot` leest beide goudtabellen met `FOR TIMESTAMP AS OF TIMESTAMP '<moment>'`.
Het moment komt uit de omgevingsvariabele `TRINO_SPIKE_SNAPSHOT_AT`, en de test start Cube opnieuw met het moment vóór de tweede lading.
Op `local` was dat `2026-12-24 00:16:49.062044+00:00`, 22 ms vóór de `delete` van `hr_contract`.
Op `ovh` was het `2026-12-24 00:28:22.333970+00:00`, 230 ms vóór de `delete`.
Een BI-gebruiker kan dit moment dus niet per query kiezen.

Een moment vóór de eerste commit geeft een fout.
Deze melding komt uit een handmatige query op `local` op 2026-12-23, en de test eist dezelfde tekst in elke run.

```text
Query 20261223_224332_00008_sku6j failed: No version history table gold."hr_contract" at or before 2026-06-01T00:00:00Z
```

De test `test_time_travel_before_first_commit_fails` eist die melding.

### Cijfers op 2026-06-01

De verwachting rekent de Python-code van platinum (`build_fte_per_ou`) op de stand van 2026-06-01, uit dezelfde gesloten versies die de test schreef.
De tabel komt uit de run op `local`, en de run op `ovh` gaf dezelfde tabel.

| Onderdeel | Verwachting, medewerkers | Verwachting, FTE | Historietabel, medewerkers | Historietabel, FTE | Time travel, medewerkers | Time travel, FTE |
|---|---:|---:|---:|---:|---:|---:|
| `BDV` | 38 | 25,1000 | 38 | 25,1000 | 38 | 25,1000 |
| `BDV-FIN` | 13 | 8,4000 | 13 | 8,4000 | 13 | 8,4000 |
| `BDV-HRM` | 12 | 9,2000 | 12 | 9,2000 | 12 | 9,2000 |
| `BDV-INF` | 13 | 7,5000 | 13 | 7,5000 | 13 | 7,5000 |
| `BEC` | 37 | 25,1500 | 37 | 25,1500 | 37 | 25,1500 |
| `BEC-ACC` | 14 | 7,5000 | 14 | 7,5000 | 14 | 7,5000 |
| `BEC-BKO` | 12 | 8,4000 | 12 | 8,4000 | 12 | 8,4000 |
| `BEC-COM` | 14 | 9,2500 | 14 | 9,2500 | 14 | 9,2500 |
| `DH` | 192 | 125,6500 | 192 | 125,6500 | 192 | 125,6500 |
| `ONW` | 38 | 25,9500 | 38 | 25,9500 | 38 | 25,9500 |
| `ONW-LER` | 14 | 9,9500 | 14 | 9,9500 | 14 | 9,9500 |
| `ONW-PAB` | 13 | 8,6000 | 13 | 8,6000 | 13 | 8,6000 |
| `ONW-PED` | 13 | 7,4000 | 13 | 7,4000 | 13 | 7,4000 |
| `TEC` | 40 | 23,2500 | 40 | 23,2500 | 40 | 23,2500 |
| `TEC-BOU` | 13 | 6,7500 | 13 | 6,7500 | 13 | 6,7500 |
| `TEC-ICT` | 14 | 8,1000 | 14 | 8,1000 | 14 | 8,1000 |
| `TEC-WTB` | 13 | 8,4000 | 13 | 8,4000 | 13 | 8,4000 |
| `ZOR` | 39 | 26,2000 | 39 | 26,2000 | 39 | 26,2000 |
| `ZOR-FYS` | 13 | 9,2000 | 13 | 9,2000 | 13 | 9,2000 |
| `ZOR-VED` | 13 | 8,6500 | 13 | 8,6500 | 13 | 8,6500 |
| `ZOR-VPK` | 14 | 8,3500 | 14 | 8,3500 | 14 | 8,3500 |

Ter vergelijking is de actuele stand van `DH` 186 medewerkers en 143,2000 FTE.
Elk onderdeel had op 2026-06-01 actieve contracten, met 12 als laagste aantal.
Het geval van een onderdeel zonder actieve contracten op de eerdere peildatum kwam met deze seed dus niet voor.

### Laadtijd tegen geldigheid

| Punt | Historietabel | Time travel |
|---|---|---|
| Wat het moment betekent | de geldigheid in het bedrijf, uit `valid_from` en `valid_to` | het moment waarop de lading in de tabel kwam |
| Eerdere peildatum vóór de eerste lading | werkt, als de bron de historie levert | faalt, met de melding hierboven |
| Correctie achteraf | een nieuwe versie met de juiste geldigheid geeft de juiste stand | geeft de stand zoals die toen geladen was, inclusief de fout |
| Moment per query | ja, via `FILTER_PARAMS` | nee, het moment ligt vast bij de start van Cube |
| Overschrijven met `DELETE` en `INSERT` | geen effect | een lege snapshot tussen beide commits |
| Retentie | de rijen blijven tot het platform ze wist | de snapshots blijven tot `expire_snapshots` ze wist, met standaard minstens 7 dagen retentie ([Iceberg-connector](https://trino.io/docs/current/connector/iceberg.html#expire-snapshots)), en de spike heeft dat niet getest |
| Wat het vraagt | `valid_from`, `valid_to` en `is_current` in goud, en de goudtabellen hebben die kolommen al | een snapshot per gewenst moment, en een retentie die lang genoeg is |

Voor een peildatum in het bedrijf, zoals "hoeveel FTE op 1 juni", past de historietabel.
Time travel beantwoordt een andere vraag, namelijk wat het rapport op een eerder moment liet zien.
Die vraag staat in de rij "Vorige stand van het rapport" van de keuzelijst.

De view `workforce_history` vraagt een filter op `as_of`.
Zonder dat filter maakte `FILTER_PARAMS` er `(1 = 1)` van, en Trino weigerde de SQL met `mismatched input '='`.
De view mengt dus nooit stilzwijgend alle versies, maar een BI-gebruiker krijgt een onduidelijke melding.
Dat is één keer gezien en heeft geen test.

## Vraag 4: blijft Cube werken na een upgrade?

Ja, voor een upgrade van Trino en voor een upgrade van het Iceberg-formaat, op beide targets.
Cube kreeg geen wijziging en geen herstart, en de test vergelijkt het container-ID van Cube vóór en na de upgrade.

### Upgrade van Trino

De test start Cube met Trino 479, stuurt een query, vervangt de coordinator en de worker door Trino 484 en stuurt dezelfde query opnieuw.
De vervanging is `docker compose up -d --wait --force-recreate --no-deps trino trino-worker` met een andere image.
De test wacht tot beide nodes van Trino `active` zijn.

```text
Trino on docker.io/trinodb/trino:479@sha256:6af989b0...: [['eefb9cffe9df', '479', 'true', 'active'], ['9ae392d49364', '479', 'false', 'active']]
Trino on dhi.io/trino:484-compat@sha256:31919c97...: [['1b987075cfa9', '484-dirty', 'true', 'active'], ['bb3f2b64ac83', '484-dirty', 'false', 'active']]
```

De cache van Cube verbergt een upgrade.
Cube vraagt Trino elke twee minuten om een refresh key met `SELECT FLOOR((to_unixtime(NOW())) / 120) as refresh_key`, en geeft binnen dat venster het antwoord uit zijn cache.
De documentatie noemt twee minuten als standaard voor Trino ([caching](https://docs.cube.dev/docs/pre-aggregations)).
Na de upgrade gaf een gewone query de juiste rijen, terwijl de nieuwe coordinator geen enkele query van Cube had gezien.
In een proef kwam de eerste query van Cube pas tussen 59 en 70 seconden na de upgrade op Trino aan.
De test voegt daarom een filter toe dat elke rij houdt en dat Cube nog nooit zag, en controleert dat het aantal query's van Cube op Trino stijgt.

```sql
SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce WHERE org_unit_id <> 'none-<willekeurige hex>' GROUP BY 1 ORDER BY 1;
```

Zonder dat filter faalden beide upgradetests met `Cube answered from its cache, without a query on Trino`.
De cijfers bleven juist, want de data veranderde niet.
Een controle na een upgrade via Cube moet dus een query sturen die niet in de cache staat.

De eerste query die de nieuwe Trino bereikte, werkte in elke run.
Cube had geen verlopen verbinding in zijn pool, want de Trino-driver gebruikt HTTP zonder vaste sessie.
De readiness probe van Cube was wel rood zolang Trino weg was.

```text
{"level":"error","message":"Internal Server Error on readiness probe","driverType":"internal","error":"FetchError: request to http://trino:8080/v1/info failed, reason: connect ECONNREFUSED <ip>:8080"}
{"level":"error","message":"Internal Server Error on readiness probe","driverType":"internal","error":"FetchError: request to http://trino:8080/v1/info failed, reason: getaddrinfo ENOTFOUND trino"}
```

Losse proeven van de healthcheck van Compose faalden, want die vraagt dezelfde `/readyz`.
De status bleef toch healthy, want met `retries: 60` en een interval van 2 seconden wordt de status pas na 120 seconden rood.
De wissel van Trino duurde 9,1 seconden.
Compose startte Cube daarom niet opnieuw.
Een orchestrator die `/readyz` gebruikt voor verkeer, haalt Cube tijdens de herstart van Trino wel uit dienst.

Dezelfde query van Cube gaf vóór en na de upgrade deze rijen, op `local` en op `ovh`.

| Onderdeel | Trino 479, medewerkers | Trino 479, FTE | Trino 484, medewerkers | Trino 484, FTE |
|---|---:|---:|---:|---:|
| `BDV` | 36 | 28,2000 | 36 | 28,2000 |
| `BDV-FIN` | 12 | 8,9000 | 12 | 8,9000 |
| `BDV-HRM` | 12 | 11,0000 | 12 | 11,0000 |
| `BDV-INF` | 12 | 8,3000 | 12 | 8,3000 |
| `BEC` | 36 | 30,7000 | 36 | 30,7000 |
| `BEC-ACC` | 13 | 9,4000 | 13 | 9,4000 |
| `BEC-BKO` | 13 | 10,9000 | 13 | 10,9000 |
| `BEC-COM` | 13 | 10,4000 | 13 | 10,4000 |
| `DH` | 186 | 143,2000 | 186 | 143,2000 |
| `ONW` | 35 | 26,8000 | 35 | 26,8000 |
| `ONW-LER` | 13 | 10,0000 | 13 | 10,0000 |
| `ONW-PAB` | 12 | 9,3000 | 12 | 9,3000 |
| `ONW-PED` | 12 | 7,5000 | 12 | 7,5000 |
| `TEC` | 40 | 27,5000 | 40 | 27,5000 |
| `TEC-BOU` | 13 | 8,3000 | 13 | 8,3000 |
| `TEC-ICT` | 14 | 9,8000 | 14 | 9,8000 |
| `TEC-WTB` | 13 | 9,4000 | 13 | 9,4000 |
| `ZOR` | 39 | 30,0000 | 39 | 30,0000 |
| `ZOR-FYS` | 13 | 10,2000 | 13 | 10,2000 |
| `ZOR-VED` | 13 | 9,7000 | 13 | 9,7000 |
| `ZOR-VPK` | 14 | 10,1000 | 14 | 10,1000 |

De configuratie van Trino veranderde mee.
Trino 484 noemt `fs.native-s3.enabled` vervangen door `fs.s3.enabled`, en leest de oude naam nog met een waarschuwing.
Trino 479 start niet met de nieuwe naam en meldt dan `Configuration property 'fs.s3.enabled' was not used`.
De spike houdt daarom de oude naam, die op beide versies werkt.
Een upgrade over meer versies vraagt dus een controle van de configuratie, ook als Cube niets merkt.

### Upgrade naar Iceberg-formaat 3

DuckDB schreef `hr_contract` als formaat 2.
Trino 484 voerde `ALTER TABLE iceberg.gold.hr_contract SET PROPERTIES format_version = 3` uit, en `$properties` gaf daarna `format-version` 3.
De test logde `format version of hr_contract: 2 before, 3 after`.
Daarna gaf Cube voor alle 21 onderdelen de cijfers van platinum, op `local` en op `ovh`.

De `ALTER` is alleen een wijziging van de metadata.
Hij schrijft geen databestanden opnieuw en maakt geen nieuwe snapshot, want `current-snapshot-id` bleef gelijk.
In een proef op `local` las Trino 479 de tabel daarna nog, met 212 actuele contracten en `DH` 186 medewerkers en 143,2000 FTE via Cube.
Een terugval van Trino na deze upgrade werkt dus voor lezen.
Schrijven door Trino 479 in een tabel met formaat 3 is niet getest.
De documentatie van Trino 484 noemt formaat 3 experimenteel ([Iceberg-connector](https://trino.io/docs/current/connector/iceberg.html)).

## Vraag 5: wat kost Trino aan geheugen en beheer?

### Geheugen

De test leest `memory.current` en `memory.peak` uit de cgroup van elke container, en noteert `docker stats --no-stream`.
Lakekeeper heeft geen `cat` in zijn image, en daar staat alleen `docker stats`.
De test start de coordinator, de worker en Cube eerst opnieuw.
"Rust" is 60 seconden daarna, zonder query.
"Na belasting" komt na 100 query's na elkaar en daarna 10 tegelijk, elk met een filter dat Cube nog niet zag, zodat elke query Trino bereikt.
De meting geldt voor 212 contractrijen, één worker en `-Xmx2G` per node.

| Moment | Container | `local`, `memory.current` | `local`, `memory.peak` | `ovh`, `memory.current` | `ovh`, `memory.peak` |
|---|---|---:|---:|---:|---:|
| rust | Trino-coordinator | 709,7 MiB | 712,3 MiB | 679,2 MiB | 724,6 MiB |
| rust | Trino-worker | 699,7 MiB | 704,9 MiB | 679,6 MiB | 684,1 MiB |
| rust | Lakekeeper (`docker stats`) | 39,4 MiB | niet leesbaar | 39,6 MiB | niet leesbaar |
| rust | Postgres van Lakekeeper | 151,8 MiB | 155,7 MiB | 146,1 MiB | 149,4 MiB |
| rust | Cube | 122,9 MiB | 142,2 MiB | 122,4 MiB | 141,8 MiB |
| na eerste query | Trino-coordinator | 1466,2 MiB | 1468,3 MiB | 1152,2 MiB | 1155,6 MiB |
| na eerste query | Trino-worker | 1144,0 MiB | 1148,1 MiB | 1097,8 MiB | 1102,5 MiB |
| na eerste query | Lakekeeper (`docker stats`) | 39,7 MiB | niet leesbaar | 39,6 MiB | niet leesbaar |
| na eerste query | Postgres van Lakekeeper | 151,6 MiB | 155,7 MiB | 145,5 MiB | 149,4 MiB |
| na eerste query | Cube | 128,5 MiB | 363,6 MiB | 115,7 MiB | 350,4 MiB |
| na belasting | Trino-coordinator | 2506,4 MiB | 2510,7 MiB | 2139,4 MiB | 2144,4 MiB |
| na belasting | Trino-worker | 2988,6 MiB | 2992,3 MiB | 2478,4 MiB | 2478,5 MiB |
| na belasting | Lakekeeper (`docker stats`) | 43,9 MiB | niet leesbaar | 45,0 MiB | niet leesbaar |
| na belasting | Postgres van Lakekeeper | 158,1 MiB | 163,5 MiB | 156,8 MiB | 161,1 MiB |
| na belasting | Cube | 205,2 MiB | 363,6 MiB | 190,8 MiB | 350,4 MiB |

Het geheugen van Trino groeit boven de heap van 2 GB, door het geheugen buiten de heap en de threads.
Cube zelf blijft klein, want Trino doet het rekenwerk.
Lakekeeper en zijn Postgres horen bij Iceberg, en een opzet met Iceberg zonder Trino heeft ze ook nodig.

### Processen per container

De eerste runs hadden geen `pids_limit` in `compose.yml`, en rootless Podman gaf elke container een grens van 2048 processen.
De 100 query's na elkaar werkten, maar van de 10 gelijktijdige query's faalden er 6, met deze meldingen.

```text
unable to create native thread: possibly out of memory or process/resource limits reached
Expected response code from http://<worker>:8080/v1/task/...?summarize to be 200, but was 500
Encountered too many errors talking to a worker node. The node may have crashed or be under too much load ... 7 failures, failure duration 61.35s
```

De worker had toen ongeveer 1160 processen in rust na de belasting.
In die run gebruikte de worker na belasting 2905,2 MiB.
Met `pids_limit: 8192` voor de coordinator en de worker faalde geen van de 10 gelijktijdige query's.
De worker kwam toen op een piek van 2090 processen op `local` en 2104 op `ovh`, boven de oude grens van 2048.
De coordinator bleef onder 410 processen, en Cube onder 60.
Elke meting is één run per target.

De fout `unable to create native thread` kwam ook één keer voor in vraag 2, bij `max_recursion_depth=7` na een reeks grote query's.
Dat past bij dezelfde grens.

### Beheer

- **Containers.**
  Cube op Trino op Iceberg heeft in de spike vijf diensten, namelijk een Trino-coordinator, een Trino-worker, Lakekeeper, de Postgres van Lakekeeper en Cube, plus de opslag.
  Cube op de ODS heeft er twee, de ODS en Cube, en de ODS draait al in de demo.
- **Image.**
  `dhi.io/trino:484-compat` is 1,14 GB, en de kleinere variant `484` van 520 MB heeft geen Iceberg-plugin.
  `dhi.io` toont alleen de tags van de nieuwste versie, dus een vastgepinde digest van dhi kan later niet meer op te halen zijn.
  Dat raakt een terugval naar een oudere versie.
- **Instellingen.**
  De image van Trino zet de heap standaard met `-XX:InitialRAMPercentage=80` en `-XX:MaxRAMPercentage=80`, en zonder geheugengrens op de container is dat 80 % van het geheugen van de host.
  De spike zet daarom een eigen `jvm.config` met `-Xmx2G`.
  Verder vraagt de spike `pids_limit: 8192`, `max_recursion_depth=3` in Cube en `fs.native-s3.enabled` in de catalogus van Trino.
  Cube leest Trino met `CUBEJS_DB_TYPE=trino`, `CUBEJS_DB_HOST`, `CUBEJS_DB_PORT`, `CUBEJS_DB_PRESTO_CATALOG` en `CUBEJS_DB_NAME`.
  Cube 1.8.46 noemt `CUBEJS_DB_SCHEMA` verouderd.
- **Secrets.**
  Trino leest een S3-sleutel, Lakekeeper een sleutel voor de versleuteling van de S3-sleutels en het wachtwoord van zijn Postgres, en Cube een API-secret en de gebruiker en het wachtwoord van de SQL API.
- **Beveiliging.**
  Trino schrijft `s3.aws-access-key` leesbaar in zijn startlog, en `s3.aws-secret-key` als `[REDACTED]`.
  Wie `docker logs` van Trino kan lezen, ziet dus de sleutel-ID.
  Trino draait in de spike zonder authenticatie en zonder TLS, en Cube logt in als gebruiker `cube` zonder wachtwoord.
  Lakekeeper draait ook zonder authenticatie, alleen bereikbaar in het netwerk van de spike en op loopback.
  Trino in de dhi-image draait als uid 1000.
  Cube draait met `cap_drop: [ALL]` en `no-new-privileges`, zoals in #155.
- **Start en upgrade.**
  De stack startte koud in 15,5 seconden, met de images al op de host.
  De wissel van de image van de coordinator en de worker duurde 9,1 seconden.
- **Releases.**
  Trino bracht van 479 tot en met 484 zes versies uit in ruim elf maanden.
  De upgrade van 479 naar 484 hernoemde een S3-sleutel in de configuratie (vraag 4).

### Cube op Trino tegen Cube op de ODS

De cijfers van de ODS komen uit [de notitie van #155](2026-12-23-cube-core-semantische-laag.md#vraag-4-hoeveel-geheugen-en-beheer-kost-het), route B, met dezelfde belasting van 100 query's na elkaar en 10 tegelijk.

| Punt | Cube op Trino op Iceberg | Cube op de ODS |
|---|---|---|
| Historie | ja, met een historietabel per query en met time travel per start van Cube (vraag 3) | nee, de ODS heeft alleen de actuele goudrijen, zonder platinum |
| Upgrades | een upgrade van Trino of van het Iceberg-formaat raakte Cube niet (vraag 4), en een upgrade van Trino kan de configuratie van Trino raken | de ODS hangt alleen aan het Postgres-protocol en het schema van de ODS |
| Geheugen in rust | Cube 122,9 MiB, plus Trino 1409,4 MiB, plus Lakekeeper en zijn Postgres 191,2 MiB (`local`) | Cube 122,9 MiB, en de ODS draait al |
| Geheugen na belasting | Cube 205,2 MiB, plus Trino 5495,0 MiB, plus Lakekeeper en zijn Postgres 202,0 MiB (`local`) | Cube 359,2 MiB |
| Beheer | vijf diensten, een JVM-cluster met eigen grenzen voor heap en processen, sessie-instellingen per model, en een eigen Cube-image op `dhi.io` | één nieuwe dienst, Cube, met een eigen Cube-image op `dhi.io` |
| Gelijk aan platinum | 21 van 21, en het totaal gelijk | 21 van 21, en het totaal gelijk |

Het geheugen van Lakekeeper is `docker stats`, en het geheugen van de andere diensten is `memory.current`.

## Vraag 6: waar overlappen Trino en Cube?

Trino is een query-engine, en Cube is een semantische laag.
Ze overlappen bij views, toegang per rij en per kolom, en meerdere bronnen.
Alleen Cube kent metingen, dimensies, een cache van resultaten en pre-aggregaties.
Alleen Trino leest de Iceberg-tabellen, en dus de time travel.
De documentatie is opgehaald op 2026-12-24, en de pagina's van Trino zijn die van versie 484.

| Functie | Trino | Cube | Wie levert het |
|---|---|---|---|
| Views | `CREATE VIEW` als opgeslagen query, met `SECURITY DEFINER` of `INVOKER` ([CREATE VIEW](https://trino.io/docs/current/sql/create-view.html)), en de Iceberg-connector ondersteunt views ([Iceberg-connector](https://trino.io/docs/current/connector/iceberg.html)), niet getest | views die de leden van cubes kiezen voor tools en mensen ([datamodel](https://docs.cube.dev/docs/data-modeling/overview)), getest met `workforce`, `workforce_history` en `workforce_snapshot` | allebei |
| Metingen en dimensies | geen, in de spike rekent Trino alleen de SQL die Cube stuurt (getest, `system.runtime.queries`) | metingen en dimensies in het model ([datamodel](https://docs.cube.dev/docs/data-modeling/overview)), getest met `active_employees`, `total_fte` en `org_unit_id` | Cube |
| Cache | een cache van bestanden en metadata per node, zonder cache van resultaten ([file system cache](https://trino.io/docs/current/object-storage/file-system-cache.html)), niet getest | een cache van resultaten met een refresh key, op Trino standaard elke twee minuten ([caching](https://docs.cube.dev/docs/pre-aggregations)), getest in vraag 4 | Cube voor resultaten, Trino voor bestanden |
| Pre-aggregaties | materialized views in de Iceberg-connector ([Iceberg-connector](https://trino.io/docs/current/connector/iceberg.html)), niet getest | rollups in Cube Store ([pre-aggregaties](https://docs.cube.dev/docs/pre-aggregations)), niet getest, want de spike draait zonder Cube Store | allebei, op een andere plek |
| Toegang per rij | `filter` per tabel in de access control op bestand ([file-based access control](https://trino.io/docs/current/security/file-system-access-control.html)), niet getest | `row_level` in een access policy en `query_rewrite` ([row-level security](https://docs.cube.dev/docs/data-modeling/access-control/row-level-security)), niet getest | allebei |
| Toegang per kolom | `mask` per kolom in de access control op bestand ([file-based access control](https://trino.io/docs/current/security/file-system-access-control.html)), niet getest | `member_level` in een access policy en `public` per lid ([member-level security](https://docs.cube.dev/docs/data-modeling/access-control/member-level-security)), niet getest | allebei, Trino maskeert een waarde en Cube verbergt een lid |
| Meerdere bronnen in één query | meerdere catalogi in één SQL-query ([concepten](https://trino.io/docs/current/overview/concepts.html)), niet getest | meerdere databronnen, in één query via de SQL API "in some cases" ([meerdere bronnen](https://docs.cube.dev/admin/connect-to-data/multiple-data-sources)), niet getest | allebei, Trino breder |
| SQL API voor BI | JDBC voor Java-toepassingen ([JDBC-driver](https://trino.io/docs/current/client/jdbc.html)), niet getest, en de CLI van Trino getest | het Postgres-protocol ([SQL API](https://docs.cube.dev/reference/core-data-apis/sql-api)), getest met `psycopg2` | allebei, alleen Cube geeft de metingen |
| Time travel | `FOR TIMESTAMP AS OF` en `FOR VERSION AS OF` ([Iceberg-connector](https://trino.io/docs/current/connector/iceberg.html#time-travel-queries)), getest in vraag 3 | geen eigen time travel, het model geeft Trino-SQL met `FOR TIMESTAMP AS OF` door, getest in vraag 3 | Trino |

Twee lagen met eigen regels voor toegang vragen één plek waar de regels gelden.
Cube logt in bij Trino met één technische gebruiker, dus de regels van Trino zien de BI-gebruiker niet.
Dat volgt uit de opzet van de spike, en de regels zelf zijn niet getest.

## Niet geverifieerd

- Of Qlik de SQL API van Cube kan lezen. Dat is later gemeten in [de Qlik-test](2026-12-24-qlik-cube-voorbereiding.md).
- Of Qlik rechtstreeks op Trino kan lezen.
- Toegang per rij en per kolom, in Trino en in Cube.
- Pre-aggregaties met Cube Store, en materialized views in Trino.
- Meerdere bronnen in één query, in Trino en in Cube.
- Een upgrade met alleen een andere versie van Trino, van dezelfde leverancier. De upgrade van de spike wisselde de versie en de leverancier tegelijk.
- Schrijven door Trino 479 in een tabel met formaat 3, en de functies van formaat 3 zoals deletion vectors en row lineage.
- Time travel met een moment per query, bijvoorbeeld via `FILTER_PARAMS`.
- Een filter `as_of IN (...)` met meer dan één datum, want de callback gebruikt alleen de eerste waarde.
- Een onderdeel zonder actieve contracten op de eerdere peildatum, want de seed heeft er geen.
- Het opruimen van snapshots met `expire_snapshots`, en wat dat met time travel doet.
- Het geheugen bij grote tabellen, bij meer workers en bij meer dan 10 gelijktijdige query's.
- De grens van processen op de Beelink of in Kubernetes. De spike draaide alleen op de Fedora-host.
- Authenticatie en TLS op Trino, en een Trino-gebruiker per BI-gebruiker.
- De andere oplossingen voor de recursie in vraag 2.

## Herhalen

Log in op `dhi.io` voor de images van Trino en Postgres, zoals `docs/reference/srdp.md` beschrijft.
Draai deze commando's in de hoofdmap van de repo.

```bash
just spike-trino-test local
just spike-trino-test ovh
SRDP_SPIKE_TRINO_CLEAN=1 just spike-trino-test ovh -k prefix_empty
just spike-trino-down
docker ps -a --filter label=com.docker.compose.project=srdp-trino-spike --format '{{.Names}}'
```

Voor het bewijs in deze notitie draaide `just spike-trino-test ovh` niet in één stuk, want op `ovh` kwamen de cijfers uit twee runs met `-k`.
De test start het Compose-project `srdp-trino-spike`, draait alle vragen en verwijdert de containers en volumes, ook na een rode test.
Het recept maakt `~/.config/srdp-hhs/trino-spike.secrets` met mode 600 als het bestand ontbreekt.
Dat bestand heeft de sleutels `TRINO_SPIKE_PG_USER`, `TRINO_SPIKE_PG_PASSWORD`, `TRINO_SPIKE_LAKEKEEPER_ENCRYPTION_KEY`, `TRINO_SPIKE_LOCAL_S3_ACCESS_KEY_ID`, `TRINO_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY`, `TRINO_SPIKE_SQL_USER`, `TRINO_SPIKE_SQL_PASSWORD` en `TRINO_SPIKE_API_SECRET`.
Target `ovh` leest de bucket van #94 uit `~/.config/srdp-hhs/iceberg-spike.secrets`, met de sleutels `ICEBERG_SPIKE_S3_BUCKET`, `ICEBERG_SPIKE_S3_ENDPOINT`, `ICEBERG_SPIKE_S3_REGION`, `ICEBERG_SPIKE_S3_ACCESS_KEY_ID` en `ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY`.
Ontbreekt een sleutel, dan leest de spike de outputs van `~/.config/srdp-hhs/ovhcloud-iceberg-spike.tfstate`.
De spike leest beide bestanden alleen.

De derde regel draait `just spike-trino-clean ovh`, dat alle objecten onder `trino-spike/ovh/` wist en de bucket van #94 laat staan.
`just spike-trino-clean local` weigert, want op `local` verdwijnt de opslag met de stack.
`just spike-trino-down` stopt de stack met elk profiel, verwijdert de volumes en verwijdert `trino-spike.secrets`.
Het bestand `iceberg-spike.secrets` en de tfstate blijven staan.

De laatste runs gaven `16 passed, 1 skipped in 568.61s` op `local`.
Op `ovh` draaide de spike in twee delen, met `14 passed, 1 skipped, 2 deselected in 508.90s` voor `-k "not upgrade"` en `2 passed, 15 deselected in 96.67s` voor `-k upgrade`.
De overgeslagen test is de opruimtest, die alleen met `SRDP_SPIKE_TRINO_CLEAN=1` draait.
De opruimtest wiste 57 objecten, en daarna stonden er 0 objecten onder de prefix.
De bucket gaf daarna nog HTTP 200 op een `HEAD`.
Na `just spike-trino-down` gaf de laatste regel geen uitvoer.
Rootless Podman liet daarna een paar minuten `conmon`-processen staan van de verwijderde containers, en die verdwenen vanzelf.

## Advies

Het advies is om de definities nu in Qlik te laten, zoals HHs wil.
De definities in Qlik gelden alleen voor Qlik, en dat is genoeg zolang Qlik de enige afnemer van de metingen is.
Een gedeelde semantische laag is pas nodig als een tweede afnemer dezelfde definities moet gebruiken, zoals een API, een notebook of een tweede BI-tool.
Kies dan Cube op Trino op Iceberg als de metingen ook historie of platinum moeten geven.
Die route vraagt dat de HR-keten op Iceberg draait, en de rij "Tabelformaat" in [de keuzelijst](../reference/keuzes-nu-en-later.md) noemt Iceberg al als latere keuze.
Vraagt de tweede afnemer alleen de actuele stand, dan blijft het advies van #155 geldig, want Cube op de ODS is lichter en vraagt geen nieuwe dienst.
Qlik leest de definities uit de SQL API van Cube met een laadscript, zoals [de Qlik-test](2026-12-24-qlik-cube-voorbereiding.md) later mat.
Of Qlik rechtstreeks op Trino kan lezen, met de historie van Iceberg en de definities nog in Qlik, is niet getest.

Voor een platform in productie tellen nog vier punten.
Het platform heeft een eigen Cube-image op `dhi.io` nodig, zoals #155 al vond.
De Trino-image van `dhi.io` bestaat, maar alleen in de grote variant `484-compat` heeft hij de Iceberg-plugin, en `dhi.io` toont alleen de tags van de nieuwste versie.
Trino draait in de spike zonder authenticatie en zonder TLS, en schrijft de S3-sleutel-ID in zijn startlog.
Trino scoort 10 / 80 / 75 op [EU Sovereignty Score](https://eusovereigntyscore.eu/nl/vendors/trino), gelijk aan Cube en Dagster (volgens #226, opgehaald op 23 december 2026), en de maintainer weegt dat los van deze technische uitkomst.
