# Een semantische laag op het lake

Er draait geen semantische laag.
Het platform en de demo-stack bevatten geen Cube en geen Trino.
De definities van een meting horen in de BI-tool tot een tweede afnemer dezelfde definitie nodig heeft, zoals een API, een notebook of een tweede BI-tool.
Heeft die afnemer alleen de actuele stand nodig, dan past Cube Core op de Gold-ODS.
Heeft die afnemer historie of platinum nodig, dan past Cube Core op Trino op Iceberg.
Die tweede route vraagt dat de HR-keten op Iceberg draait.

De uitkomsten hieronder komen uit losse spikes met synthetische data en 212 contractrijen.
Ze zeggen niets over grote tabellen, snelheid of het gedrag van het platform.
Wat de demo nu doet en wat beter past in productie staat in [keuzes nu en later](keuzes-nu-en-later.md).

## Versies en datum

| Spike | Onderwerp | Datum | Versies |
|---|---|---|---|
| [#155](https://github.com/ceferonl/polder/issues/155) | Cube Core op DuckLake en op de ODS | 23 december 2026 | Cube 1.8.46, DuckDB 1.5.6 in Cube en 2.0.0 in de repo, DuckLake-extensie `ac7595b0` in Cube, PostgreSQL 18 |
| [#226](https://github.com/ceferonl/polder/issues/226) | Cube op Trino op Iceberg | 23 en 24 december 2026 | Cube 1.8.46, Trino 479 en 484, DuckDB 2.0.0, Lakekeeper v0.15.3 zonder login, PostgreSQL 18 |
| [#306](https://github.com/ceferonl/polder/issues/306) | SQL API van Cube voor Qlik | 24 december 2026 | Cube 1.8.46, PostgreSQL 18, Docker Compose v5.8.1 |
| [#317](https://github.com/ceferonl/polder/issues/317) | Qlik Cloud op Cube | 24 december 2026 | Qlik Sense-engine 12.3056.0, Qlik Data Gateway - Direct Access 1.8.3 |

De images staan op digest in de `compose.yml` van elke spike en in `spikes/qlik-gateway/gateway.override.yml`.
De spikes #155 en #226 liepen op een Fedora-host, en #306 en #317 op `demo-host`.
Alle hosts gebruikten rootless Podman.

De spikes bevragen twee metingen, "actieve medewerkers" en "totaal FTE", per organisatieonderdeel en in totaal.
Een onderdeel telt de contracten van zichzelf en van alle onderdelen eronder.
Elke vergelijking met `platinum.fte_per_ou` eist exacte gelijkheid op vier decimalen.
De peildatum was 2027-01-04, de `REFERENCE_DATE` van de seed.
Het platform bouwt platinum voor de huidige UTC-datum, dus een definitie in productie moet dezelfde datum gebruiken.

## Cube op DuckLake

Cube Core 1.8.46 leest de DuckLake-catalogus van de demo niet.
De DuckDB in Cube is versie 1.5.6, en die weigert een catalogus met versie 1.1.
DuckDB 2.0.0 maakt in de demo een catalogus met die versie.
De `ATTACH` gaf deze fout.

```text
Invalid Input Error: DuckLake catalog version mismatch: catalog version is 1.1, but the extension requires version 1.0. To automatically migrate, set AUTOMATIC_MIGRATION to TRUE when attaching.
```

Gebruik `AUTOMATIC_MIGRATION` niet vanuit een lezer, want een migratie wijzigt de catalogus van de schrijver.

Op een catalogus met versie 1.0 werkt Cube wel, met dezelfde cijfers als platinum voor alle 21 onderdelen en het totaal.
DuckDB 2.0.0 schrijft zo'n catalogus met `DUCKLAKE_VERSION '1.0'` in de `ATTACH`.
Die route is afgewezen om drie redenen.

- De demo moet een nieuwe catalogus maken, omdat een catalogus met versie 1.1 niet terug kan.
- De catalogusversie van het hele platform moet daarna vast blijven op wat de driver van Cube leest.
- Cube bepaalt zelf wanneer zijn driver een nieuwere DuckDB krijgt.

Een eigen build van Cube met een nieuwere DuckDB-driver is ook afgewezen.
Die build vraagt een eigen image, en Cube ondersteunt de combinatie niet.

Het verzoek om DuckLake te ondersteunen staat sinds juni 2025 open ([cube-js/cube#9703](https://github.com/cube-js/cube/issues/9703)).
In de 27 releases van v1.8.20 tot en met v1.8.46 ging de driver van `@duckdb/node-api` 1.5.5-r.5 naar 1.5.6-r.2.
De LTS-lijn 1.6 gebruikt in v1.6.79 nog het oudere pakket `duckdb` `^1.4.1`.

Deze route heeft nog drie valkuilen.

- Cube verbergt een mislukte `ATTACH`.
  De driver logt `DuckDB - error on init sql (skipping)` en start door, en `/readyz` blijft gezond.
  Pas de eerste query faalt.
- De `initSql` installeert de extensies `ducklake` en `postgres` bij elke start opnieuw.
  Dat vraagt uitgaand internet en kostte ongeveer 5 seconden per start.
- De driver opent voor een stream een tweede verbinding, en een `USE` geldt per verbinding.
  Het datamodel moet daarom altijd de volledige naam gebruiken, zoals `ducklake.gold.<tabel>`.

De driver heeft geen omgevingsvariabele voor `initSql`, dus de instelling loopt via `driverFactory` in `cube.js`.

## Cube op de ODS

Cube leest de Gold-ODS in PostgreSQL met zijn Postgres-driver en de rol `ods_reader`.
De cijfers zijn gelijk aan platinum voor 21 onderdelen en het totaal.
De ODS draait al in de demo, dus deze route vraagt geen nieuwe opslag.
De route hangt alleen aan het Postgres-protocol en het schema van de ODS.

De route heeft twee beperkingen.

- De ODS bevat alleen de actuele goudrijen, zonder platinum en zonder historie.
  Een eerdere peildatum, een tijdreeks of een vorige stand van het rapport kan Cube hier niet geven.
- De definities staan dan dubbel, omdat Cube de logica van platinum op goud herhaalt.
  Alleen een vergelijking zoals in de spike houdt beide gelijk.

Vraagt de instelling historie zonder Trino, dan zijn views in DuckDB op platinum het alternatief.

### Het model

De definities staan in `spikes/cube-core/cube/model/workforce.js`, met de view `workforce` voor de afnemer.
Eén contract hoort bij maximaal drie onderdelen, dus de join vermenigvuldigt de contractrijen.
Cube telt elk contract toch één keer, maar alleen met de juiste relatie en een primaire sleutel.
Met `one_to_one` in plaats van `one_to_many` gaf de query over de join 429,6000 FTE in plaats van 143,2000.
Zonder primaire sleutel weigert Cube het model.

De SQL API spreekt het Postgres-protocol, en `MEASURE`, `COUNT(DISTINCT ...)` en `SUM` gaven dezelfde cijfers.
`information_schema.columns` toont ook de interne velden `__user` en `__cubeJoinField`.

### Licentie

Cube Core is open source onder Apache 2.0, met MIT voor de clientpakketten.
De controle is van 23 december 2026, op tag `v1.8.46` en de documentatie van die dag.

| Functie buiten Cube Core | Plan |
|---|---|
| [DAX API](https://docs.cube.dev/reference/core-data-apis/dax-api) voor Power BI | alleen Enterprise, met de deployment tier Performance M |
| [MDX API](https://docs.cube.dev/reference/core-data-apis/mdx-api) voor Excel | alleen Enterprise, met Performance M, in preview |
| [Semantic Layer Sync](https://docs.cube.dev/docs/integrations/semantic-layer-sync) | Superset en Preset in elk plan, Tableau in Enterprise |
| SAML en auditlogs in de cloud ([prijzen](https://cube.dev/pricing)) | alleen Enterprise |

Cube en Trino scoren beide 10 / 80 / 75 op de [EU Sovereignty Score](https://eusovereigntyscore.eu/nl/vendors/trino), opgehaald op 23 december 2026.
De maintainer weegt die score los van de technische uitkomst.

### Geheugen en beheer

De meting is van 23 december 2026 met Cube 1.8.46, na 100 query's na elkaar en daarna 10 tegelijk.

| Route | In rust | Na belasting (`memory.current`) |
|---|---|---|
| ODS | 122,9 MiB | 359,2 MiB |
| DuckLake met catalogus 1.0 | 224,2 MiB | 550,8 MiB |

De [richtlijn van Cube voor productie](https://docs.cube.dev/cube-core/deployment) is veel groter, met minstens zes containers en 34 GB geheugen.
Hoeveel daarvan nodig is zonder pre-aggregaties, is niet gemeten.

Buiten de ontwikkelmodus eist Cube `CUBEJS_API_SECRET`.
`CUBEJS_DEV_MODE=false` houdt de login aan, `CUBEJS_CACHE_AND_QUEUE_DRIVER=memory` vervangt Cube Store bij één instantie en `CUBEJS_TELEMETRY=false` zet de telemetrie uit.
De LTS-lijn 1.6 heeft steun tot 10 juli 2027.

## Cube op Trino op Iceberg

Cube 1.8.46 leest via Trino de HR-tabellen die DuckDB 2.0.0 als Iceberg in Lakekeeper schreef.
De cijfers zijn gelijk aan platinum voor 21 onderdelen en het totaal, met opslag in de spike-stack en op OVHcloud.
Cube praat via het netwerk met Trino en bevat zelf geen engine die met het platform mee moet.
De HR-keten op Iceberg is een keuze van de deploy, zie [tabelformaten](tabelformaten.md).
De spike draaide Lakekeeper zonder login, dus Trino met de login van het platform is niet gemeten.

Het model is dat van de ODS, met het filter `is_current` op goud.
Zonder dat filter telt Cube ook gesloten versies mee.

### Recursie

Trino weigert de query per onderdeel met zijn standaardinstellingen, met `Number of stages in the query (171) exceeds the allowed maximum (150)`.
Cube stuurt daarom `X-Trino-Session: max_recursion_depth=3` mee.
Die waarde past bij twee niveaus onder de wortel, met één niveau marge.
Een diepere hiërarchie vraagt een hogere waarde.
Een te kleine waarde geeft `Recursion depth limit exceeded` en nooit verkeerde cijfers.

### Een eerdere peildatum

Beide manieren gaven op de peildatum 2026-06-01 de verwachte cijfers, met 192 medewerkers en 125,6500 FTE in totaal.
De historie in de spike was synthetisch, want de seed heeft geen gesloten versies.

| Punt | Historietabel | Time travel |
|---|---|---|
| Betekenis van het moment | geldigheid in het bedrijf, uit `valid_from` en `valid_to` | moment waarop de lading in de tabel kwam |
| Moment per query | ja, via `FILTER_PARAMS` | nee, het moment ligt vast bij de start van Cube |
| Peildatum vóór de eerste lading | werkt, als de bron de historie levert | faalt, met `No version history table ... at or before ...` |
| Correctie achteraf | geeft de juiste stand | geeft de stand zoals die toen geladen was |

Voor een vraag als "hoeveel FTE op 1 juni" past de historietabel.
Time travel beantwoordt wat het rapport op een eerder moment liet zien.

Drie valkuilen horen hierbij.

- Zonder filter op `as_of` maakt `FILTER_PARAMS` er `(1 = 1)` van, en Trino weigert de SQL met een onduidelijke melding.
- DuckDB schrijft een overschrijving als een `DELETE` en een `INSERT`, met een lege snapshot ertussen.
- `expire_snapshots` wist oude snapshots, met standaard minstens 7 dagen retentie, en dat is in deze spike niet getest.
  [#369](lake-op-objectopslag.md#opruimen-op-iceberg) heeft het wel op Trino gemeten.

### Upgrades

Een upgrade van Trino 479 naar 484 en een upgrade van `hr_contract` naar Iceberg-formaat 3 vroegen geen wijziging en geen herstart van Cube.
De upgrade van Trino wisselde tegelijk van leverancier, van `trinodb/trino` naar `dhi.io`.

- De cache van Cube verbergt een upgrade, want de refresh key op Trino geldt standaard twee minuten.
  Een controle na een upgrade moet een query sturen die niet in de cache staat.
- Trino zelf kan wel een aanpassing vragen.
  Trino 484 noemt `fs.native-s3.enabled` verouderd, en Trino 479 start niet met de nieuwe naam `fs.s3.enabled`.
- `readyz` van Cube is rood zolang Trino weg is.
- Trino 484 noemt formaat 3 experimenteel.
  Trino 479 las de tabel in formaat 3 nog, en schrijven is niet getest.

### Geheugen en beheer

De coordinator en de worker van Trino gebruikten samen 1,3 tot 1,4 GiB in rust en 4,5 tot 5,4 GiB na belasting.
Cube op de ODS gebruikte 359 MiB na belasting.
De meting is van 24 december 2026 met Trino 484, één worker en `-Xmx2G` per node.

| Punt | Cube op Trino op Iceberg | Cube op de ODS |
|---|---|---|
| Nieuwe diensten | coordinator, worker en Cube, plus Lakekeeper met zijn PostgreSQL voor Iceberg | alleen Cube |
| Cube na belasting | 205,2 MiB | 359,2 MiB |
| Historie | ja | nee |

- Stel de heap zelf in, want de image van Trino neemt standaard 80 % van het geheugen.
- Zet `pids_limit` op de containers van Trino ruim.
  Onder rootless Podman faalden 6 van 10 gelijktijdige query's met `unable to create native thread` bij de grens van 2048, en met 8192 faalde er geen.
- Trino schrijft de S3-sleutel-ID leesbaar in zijn startlog.
- Cube logt bij Trino in met één technische gebruiker, dus de toegangsregels van Trino zien de BI-gebruiker niet.

Trino en Cube overlappen bij views, toegang per rij en per kolom en meerdere bronnen.
Alleen Cube kent metingen, een cache van resultaten en pre-aggregaties.

## Qlik

Qlik Cloud leest een meting uit Cube op de ODS met een laadscript, via de Qlik Data Gateway - Direct Access.
Alle 21 onderdelen en het totaal waren gelijk aan platinum.
De gateway gebruikt alleen uitgaand verkeer, dus de SQL API van Cube blijft zonder publieke poort.
De stappen staan in het draaiboek onder [Qlik opnieuw koppelen](../demo/draaiboek.md#qlik-opnieuw-koppelen).

Direct Query werkt niet via die gateway.
Qlik Cloud stopt met `Value cannot be null. (Parameter 'value')` voordat de query de gateway bereikt, en de [documentatie van Qlik](https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/DirectQuery/direct-access-with-direct-query.htm) sluit de combinatie uit.
Of Cube de query's van Direct Query aankan, is niet gemeten.
Een verbinding zonder gateway ondersteunt Direct Query volgens Qlik wel, maar vraagt een poort vanaf internet en is niet getest.

Een geladen meting is niet altijd op te tellen.
Binnen `BEC` is de FTE van de drie onderliggende onderdelen samen precies 30,7.
Het aantal medewerkers klopt daar niet, want Qlik telt 39 op terwijl Cube en platinum er 36 geven.
Sommige medewerkers hebben een contract bij twee onderdelen.
Optellen over alle onderdelen geeft voor beide metingen een te hoog cijfer, omdat een bovenliggend onderdeel zijn onderliggende onderdelen meetelt.
Schrijf het laadscript daarom met `MEASURE()` en een `GROUP BY` per niveau dat de app toont, en laad het totaal als aparte query.
Gebruik de wizard "Add data" niet voor een view met metingen.
Dezelfde kolommen zonder `MEASURE()` gaven via `psql` 576 losse rijen, en de som daarvan was 1197,3 FTE voor `BEC` in plaats van 30,7, zonder foutmelding.
Die som komt niet uit Qlik, en het laden van een app met het script van de wizard zelf is niet getest.

Een geladen meting verliest ook het vrije selecteren van Qlik bij unieke aantallen, en toont de stand van de laatste laadactie.
Qlik op Cube bewijst dus vooral dat een tweede afnemer dezelfde definitie kan gebruiken.
Het advies voor de demo is Qlik op Cube met een laadscript te tonen.

## Voorwaarden voor productie

- Bouw een eigen Cube-image op `dhi.io`, met een eigen gebruiker.
  De image van Cube draait als uid 0, en een eigen image is niet gebouwd.
- Gebruik van Trino de variant `compat`, bij de spike `dhi.io/trino:484-compat` van 1,14 GB.
  Alleen die variant heeft de Iceberg-plugin.
- Houd er rekening mee dat `dhi.io` alleen de tags van de nieuwste versie toont, dus een terugval naar een oudere digest kan mislukken.
- Zet login en TLS op Trino, want de spike draaide zonder beide.
- Test Power BI eerst.
  Power BI is niet getest, ook niet via de Postgres-connector op de SQL API.

Verder zijn niet getest: toegang per rij en per kolom, pre-aggregaties, meerdere bronnen in één query, Qlik rechtstreeks op Trino, meer dan één instantie van Cube en de extra belasting op de ODS.

## Opnieuw meten

| Spike | Recept | Map en test |
|---|---|---|
| #155 | `just spike-cube-test`, opruimen met `just spike-cube-down` | `spikes/cube-core/`, `tests/spikes/test_cube_core.py` |
| #226 | `just spike-trino-test <local\|ovh>`, opruimen met `just spike-trino-clean ovh` en `just spike-trino-down` | `spikes/trino-cube/`, `tests/spikes/test_trino_cube.py` |
| #306 en #317 | `just spike-qlik-check`, `just spike-qlik-open` en `just spike-qlik-close` | `spikes/qlik-gateway/`, `tests/spikes/test_qlik_gateway.py` |

De recepten vragen een login op `dhi.io`, zoals [de SRDP-referentie](srdp.md) beschrijft.
Ze maken de secrets van de spike zelf aan in `~/.config/platform/`.
Twee onderdelen moeten vooraf bestaan.

- Het target `ovh` gebruikt de bucket van #94, en leest de sleutels uit `iceberg-spike.secrets` of uit `ovhcloud-iceberg-spike.tfstate` in die map.
- `just spike-qlik-open` vraagt het compose-bestand uit het beheer van de Qlik-tenant, zoals [het draaiboek](../demo/draaiboek.md#qlik-opnieuw-koppelen) beschrijft.
