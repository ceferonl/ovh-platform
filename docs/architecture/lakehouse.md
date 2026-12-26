---
area: lakehouse
summary: Slaat de data op in lagen, bewaakt de kwaliteit en vult de ODS vanuit goud.
paths:
  - path: src/srdp/io
    summary: Leest en schrijft de tabellen van het lake op DuckLake of Iceberg, met de IO-managers en de opslag van de databestanden.
  - path: src/srdp/assets
    summary: Is de plek voor gedeelde assetpatronen en bevat nu alleen de package.
  - path: src/srdp/orchestration
    summary: Bouwt de chain-job van een code location met zijn schedule, sensors en versheidscontroles.
  - path: src/srdp/lineage
    summary: Zet Dagster-runs en kolomafleidingen om in OpenLineage voor Marquez.
  - path: src/srdp/openmetadata
    summary: Vult en controleert de optionele OpenMetadata-catalogus.
  - path: src/srdp/ods
    summary: Projecteert de actuele goudrijen naar de ODS in PostgreSQL en leest ze alleen-lezen terug.
  - path: src/srdp/duckdb_ui
    summary: Maakt de ingebouwde UI van DuckDB bereikbaar voor andere containers via een reverse proxy.
  - path: src/srdp/resources
    summary: Bevat de gedeelde Kubernetes-resourceprofielen voor Dagster-jobs.
  - path: src/srdp/__init__.py
    summary: Markeert de Python-package van de platformbibliotheek.
  - path: src/srdp/layers.py
    summary: Legt de namen van de lagen vast en de rijselecties die de lagen delen.
  - path: src/srdp/quarantine.py
    summary: Houdt de afgekeurde nieuwste versies apart in een quarantainetabel, met een waarschuwende controle.
  - path: src/srdp/maintenance.py
    summary: Definieert de onderhoudsjob van het lake met zijn schedule en instellingen.
  - path: config/dagster
    summary: Stelt de Dagster-instantie en de lijst met code locations in.
  - path: services/duckdb-ui
    summary: Koppelt de catalogus van het lake (DuckLake of Iceberg) en serveert daarop de UI van DuckDB.
  - path: services/quarto
    summary: Bouwt met Quarto een statische voorbeeldsite en serveert die met Nginx.
---

# Lakehouse

<!-- lighthouse:begin architecture -->
| Unit | Description |
|---|---|
| [src/srdp/io](../../src/srdp/io) | Leest en schrijft de tabellen van het lake op DuckLake of Iceberg, met de IO-managers en de opslag van de databestanden. |
| [src/srdp/assets](../../src/srdp/assets) | Is de plek voor gedeelde assetpatronen en bevat nu alleen de package. |
| [src/srdp/orchestration](../../src/srdp/orchestration) | Bouwt de chain-job van een code location met zijn schedule, sensors en versheidscontroles. |
| [src/srdp/lineage](../../src/srdp/lineage) | Zet Dagster-runs en kolomafleidingen om in OpenLineage voor Marquez. |
| [src/srdp/openmetadata](../../src/srdp/openmetadata) | Vult en controleert de optionele OpenMetadata-catalogus. |
| [src/srdp/ods](../../src/srdp/ods) | Projecteert de actuele goudrijen naar de ODS in PostgreSQL en leest ze alleen-lezen terug. |
| [src/srdp/duckdb_ui](../../src/srdp/duckdb_ui) | Maakt de ingebouwde UI van DuckDB bereikbaar voor andere containers via een reverse proxy. |
| [src/srdp/resources](../../src/srdp/resources) | Bevat de gedeelde Kubernetes-resourceprofielen voor Dagster-jobs. |
| [src/srdp/__init__.py](../../src/srdp/__init__.py) | Markeert de Python-package van de platformbibliotheek. |
| [src/srdp/layers.py](../../src/srdp/layers.py) | Legt de namen van de lagen vast en de rijselecties die de lagen delen. |
| [src/srdp/quarantine.py](../../src/srdp/quarantine.py) | Houdt de afgekeurde nieuwste versies apart in een quarantainetabel, met een waarschuwende controle. |
| [src/srdp/maintenance.py](../../src/srdp/maintenance.py) | Definieert de onderhoudsjob van het lake met zijn schedule en instellingen. |
| [config/dagster](../../config/dagster) | Stelt de Dagster-instantie en de lijst met code locations in. |
| [services/duckdb-ui](../../services/duckdb-ui) | Koppelt de catalogus van het lake (DuckLake of Iceberg) en serveert daarop de UI van DuckDB. |
| [services/quarto](../../services/quarto) | Bouwt met Quarto een statische voorbeeldsite en serveert die met Nginx. |
<!-- lighthouse:end architecture -->

## Wat het doet

Dagster is de orkestrator.
Een code location levert de assets, en het platform levert de bouwstenen daarvoor in `src/srdp`.
[Dagster](../04-architecture.md#dagster) beschrijft de containers.

### Tabelformaat

Het lake heeft een instelbaar tabelformaat, met DuckLake als standaard en Iceberg als keuze via `LAKE_FORMAT`.
`get_lake_catalog(LakeSettings())` geeft de catalogus van het gekozen formaat.
Beide formaten voeren dezelfde basisklasse `LakeCatalog` uit, en DuckDB koppelt de catalogus altijd onder de naam `ducklake`.
[Lake catalog and table format](../04-architecture.md#lake-catalog-and-table-format) beschrijft de modules en de grenzen van Iceberg.

Op DuckLake hoort een snapshot bij de hele catalogus, en op Iceberg heeft elke tabel eigen snapshots.
Een versie op Iceberg is de laatste snapshot van één schrijfactie, en het technische schema `_lake` houdt een register van die versies bij voor elke tabel die `LakeIOManager` schrijft.
dlt schrijft brons via een eigen destination, dus die tabellen hebben geen register.
[Versions and resets on Iceberg](../04-architecture.md#versions-and-resets-on-iceberg) beschrijft hoe dat werkt.

### Lagen

`src/srdp/layers.py` legt de schemanamen `bronze`, `silver`, `gold` en `quarantine` vast.
Het schema `platinum` staat in het project `hr`, in `projects/hr/src/etl/platinum_columns.py`.
Bij een asset-sleutel van meer delen is het eerste deel het schema, en vormen de overige delen samen de tabelnaam.
Een sleutel van één deel komt in het schema `main`.

### Quarantaine

De quarantainetabel bevat de afgekeurde rijen uit zilver die niet door een nieuwere versie zijn vervangen, met het id van de run.
De controle `no_rejected_rows` waarschuwt als er rijen in staan, en houdt de keten niet tegen.

### ODS

De ODS is een PostgreSQL-database met alleen de actuele goudrijen.
De OEAPI-API leest daaruit, zoals [API](api.md) beschrijft.

### Pseudonimisering

Het platform pseudonimiseert nu niets, en de bouw staat in [#474](https://github.com/ceferonl/polder/issues/474).
Het advies uit twee spikes is om in zilver pseudoniemen te berekenen met een HMAC in OpenBao.
De canonieke laag is de laag met één opgeschoonde versie van elk gegeven, en in deze keten is dat goud.
Het advies splitst die laag daarna over aparte catalogi, met een eigen leesrecht per gevoeligheid.
In dat advies koppelt de ODS-taak de echte nummers terug, zodat koppelingen met andere systemen blijven werken.
[Pseudonimisering](../reference/pseudonimisering.md) beschrijft de techniek, de metingen en de voorwaarden.
Welke velden het betreft, staat in het document van het domein, zoals [HR](hr.md#gevoelige-velden).

### Lineage en datacatalogus

Marquez krijgt na elke geslaagde run de lineage in het formaat OpenLineage.
OpenMetadata is een optionele datacatalogus, die in `hr` alleen meedoet met `OPENMETADATA_ENABLED=true`.
Elke ontvanger heeft een eigen sensor, zodat een fout bij OpenMetadata de lineage in Marquez niet raakt.
[OpenMetadata als datacatalogus](../reference/datacatalogus.md) beschrijft hoe een event bij een tabel komt.

### Semantische laag

Het platform heeft geen semantische laag, en [Een semantische laag op het lake](../reference/semantische-laag.md) beschrijft wanneer die nodig wordt en wat daarvoor is getest.

## Hoofdstromen

### Een run van de keten

1. Het schedule `chain_schedule` vraagt elke tien minuten een run van `chain_job` aan, en slaat over zolang er in dezelfde code location nog een run van `chain_job` actief is.
2. De job draait alle uitvoerbare assets en de controles van de code location, behalve de versheidscontroles.
3. `LakeIOManager` vervangt de tabel van een asset die hem gebruikt, en meldt het schema en het aantal rijen aan Dagster.
4. Een sensor controleert of de assets die de code location aanwijst in de laatste dertig minuten zijn bijgewerkt.

[HR](hr.md#van-bron-tot-dashboard) beschrijft de stappen van de keten in dat domein.

### Van goud naar de ODS

1. De asset `gold_ods` leest de goudtabellen en houdt de rijen met `is_current` over.
2. Hij werkt alle ODS-tabellen in één transactie bij, en verwijdert daarbij de rijen die niet meer in goud staan.
3. De controle `ods_matches_gold` vergelijkt per entiteit het aantal rijen en een checksum.

### Van run naar lineage

1. De sensor `openlineage_sensor` leest de materialisaties van een geslaagde run uit Dagster.
2. Hij maakt per asset één OpenLineage-event en stuurt dat naar Marquez.
3. `openmetadata_sensor` bouwt dezelfde events, houdt alleen de tabellen van het lake over en stuurt ze naar OpenMetadata.

### Onderhoud

Het schedule `lake_maintenance_schedule` start elke dag om 04:30 een onderhoudsrun.
De run voegt kleine bestanden samen, laat oude snapshots verlopen en verwijdert daarna oude en verweesde bestanden.
Snapshots blijven standaard zeven dagen bewaard, en de nieuwste snapshot blijft altijd staan.
Een code location kan van een tabel ook na die termijn een vast aantal nieuwste versies bewaren, zoals [HR](hr.md#het-dashboard) doet.

## Invarianten

- De apps marimo, Streamlit, de API en de DuckDB UI koppelen de DuckLake-catalogus in Compose alleen-lezen: `tests/deploy/test_compose.py:test_apps_attach_the_catalog_read_only`.
- De ODS-lezer opent een alleen-lezen sessie, en PostgreSQL weigert daarin een schrijfactie: `tests/ods/test_reader.py:test_reader_session_is_read_only`.
- Een rij die niet meer in de aangeleverde goudrijen staat, verdwijnt uit de ODS: `tests/ods/test_tables.py:test_project_deletes_stale_rows`.
- Platformcode importeert geen project: `tests/test_boundaries.py:test_platform_imports_no_project`.
- Projectcode roept de DuckLake-functies voor snapshots, opties en onderhoud niet zelf aan: `tests/projects/test_lake_boundary.py:test_projects_do_not_use_ducklake_directly`.
- Het onderhoud voert zijn vier stappen altijd in dezelfde volgorde uit: `tests/test_maintenance.py:test_job_runs_each_step_in_order`.
- Het onderhoud geeft de versies die een code location wil bewaren door als snapshots die niet mogen verlopen: `tests/test_maintenance.py:test_expiry_uses_retention_and_keep`.
- Zonder de instelling `LAKE_FORMAT` is het tabelformaat DuckLake: `tests/io/test_lake.py:test_lake_format_defaults_to_ducklake`.
- Elke onderhoudsmethode weigert op Iceberg met een fout die naar de documentatie wijst: `tests/io/test_iceberg.py:test_maintenance_is_refused`.
- De controle op het antwoord van OpenMetadata, waarmee de sensor zijn tick afsluit, geeft een fout bij een mislukt event: `tests/openmetadata/test_sensor.py:test_failed_events_fail_the_tick`.
- De setup van OpenMetadata probeert het standaardwachtwoord één keer, en stopt als ook die login faalt: `tests/openmetadata/test_setup.py:test_wrong_default_stops_after_one_try`.
- De setup van OpenMetadata registreert geen tabellen waarvan de naam met `_dlt_` begint: `tests/openmetadata/test_setup.py:test_dlt_tables_are_skipped`.

## Waar je begint met lezen

- `src/srdp/io/lake.py` bevat de keuze van het formaat en de interface `LakeCatalog`.
- `src/srdp/io/io_manager.py` laat zien hoe een asset een tabel wordt.
- `src/srdp/layers.py` bevat de namen van de lagen.
- `src/srdp/ods/assets.py` bevat de Dagster-delen van de ODS, en `src/srdp/ods/tables.py` schrijft de tabellen.
- `projects/hr/src/etl/definitions.py` laat zien hoe een code location alle bouwstenen samenvoegt.

## Afgewezen aanpakken

- [ADR-0003](../adr/0003-data-catalog-lineage-and-observability.md) koos DuckLake boven Iceberg, omdat Iceberg meestal extra diensten vraagt en DuckLake de bestaande PostgreSQL gebruikt.
  Iceberg is inmiddels wel een keuze in de code, en DuckLake bleef de standaard.
- [ADR-0003](../adr/0003-data-catalog-lineage-and-observability.md) wees schrijven zonder verplichte catalogus af, omdat datawijzigingen dan ongezien blijven, tenzij elke dienst zelf bijhoudt wat hij wijzigt.
- [ADR-0004](../adr/0004-data-organization-and-ingestion.md) wees één plat schema af, omdat het volledig op naamdiscipline leunt en de opbouw in lagen verliest.
- [ADR-0012](../adr/0012-dlt-alongside-dagster.md) wees een export met dlt af, omdat die de autorisatie, de datacontracten en het auditspoor van de API omzeilt.
- [Pseudonimisering](../reference/pseudonimisering.md#afgewezen-plekken) wijst pseudonimiseren in dlt vóór brons af, omdat de ODS dan de echte nummers verliest.
  Bij de route met Debezium blijven dan ook de Kafka-topics leesbaar.

### Een ander platform als geheel

Deze vergelijking komt uit #446, met 24 december 2026 als peildatum, en geen van de platforms is geïnstalleerd.

- Een ander open source platform in plaats van dit platform valt af, omdat geen enkel platform uit de vergelijking het hele platform vervangt.
- OpenLakeForge was als enige een serieus alternatief als geheel, en was toen bèta.
  Het valt af omdat het Compose, streaming, een integratielaag en de OEAPI mist en vooral aan één ontwikkelaar hangt.
  Versie 1.0 is het moment om opnieuw te kijken.
- Afhankelijk worden van datavloot valt af, omdat het project jong en klein is en zich op een kleiner team richt.
  Samenwerken past beter in SRDP, waar beide op bouwen.

[De roadmap](../reference/roadmap.md#6-er-komt-een-nieuwe-manier-om-het-lake-te-lezen-of-te-beheren) noemt twee producten die wel een spike verdienen, met het moment waarop die zinvol wordt.

### Formaten en catalogi

- Delta Lake valt af, omdat DuckDB daarop geen `MERGE` en `DELETE` doet en het platform dan een tweede engine nodig heeft, zoals [de vergelijking per formaat](../reference/tabelformaten.md#duckdb-per-formaat) toont.
- Apache Polaris werkt ook, maar Lakekeeper kreeg de voorkeur.
  Polaris gebruikte in de spike meer geheugen, vraagt een aparte bootstrap-tool en komt van een Amerikaanse stichting, terwijl Lakekeeper een Duitse leverancier heeft.
  Het geheugen is niet onder gelijke omstandigheden gemeten.
  Polaris blijft de terugvaloptie, en [Catalogi](../reference/tabelformaten.md#catalogi) geeft de metingen.
- Unity Catalog valt af, omdat zijn voordeel van tijdelijke sleutels per tabel op OVHcloud wegvalt, zoals [Catalogi](../reference/tabelformaten.md#catalogi) beschrijft.
- SQLite als catalogus van DuckLake valt af, omdat het niet past bij meerdere diensten naast elkaar.
  Met PostgreSQL is de opzet op een laptop en een server gelijk, zijn er aparte rollen voor schrijven en lezen, en is er later geen migratie van de catalogus nodig (#446).

### Eén formaat per deploy

Deze aanpakken vielen af in #382.

- Een kopie van het project per formaat zet alle logica dubbel neer, en de code die alleen DuckLake kent blijft dan in de projecten staan.
- Een `if` op het formaat bij de koppeling is snel gebouwd, maar laat verschillen in dlt, time travel en setup verspreid over de projecten staan.
  Elke volgende stap raakt dan weer overal code, en daarom verbergt `LakeCatalog` het formaat.
- Eén gedeeld register van versies op Iceberg valt af, omdat assets die tegelijk draaien dan op dezelfde Iceberg-tabel committen.
- Een tweede code location met dezelfde projectcode valt af voor de vergelijking van beide formaten.
  Dagster houdt per asset-sleutel één historie bij, dus de runs, sensors en versheid van beide formaten lopen dan door elkaar.
- Een prefix op de asset-sleutels valt af, omdat die de tabelnamen, de lineage en de sensors raakt en zo weer een formaatverschil in de code brengt.
- Een tweede Dagster-instantie naast de eerste valt af, omdat die te zwaar is voor `demo-host`.
  De vergelijking draait daarom als losse test, zoals [Comparing both formats](../04-architecture.md#comparing-both-formats) beschrijft.

### Engine, transformatie en onderhoud

- Trino of Spark als vaste engine valt af, omdat verdeeld rekenen op deze schaal niet nodig is.
  De coordinator en de worker van Trino 484 gebruikten op 24 december 2026 samen 4,5 tot 5,4 GiB na belasting, zoals [Cube op Trino op Iceberg](../reference/semantische-laag.md#cube-op-trino-op-iceberg) beschrijft.
- dbt voor de HR-keten valt af, omdat SRDP met Polars-assets werkt en alleen die assets hier lineage per kolom krijgen.
  Voor een team dat vooral SQL kent, blijft dbt op DuckLake een tweede route.
- Het dbt-pakket van datavloot valt af, omdat het geen historie met geldigheidsperioden (SCD2) heeft en goud die wel nodig heeft (#446).
- Een indeling in twee lagen, zoals datavloot die gebruikt, valt af voor HR-gegevens met historie (#446).
  De medallion-lagen houden de ruwe data apart, zodat audit en herbouw daaruit mogelijk blijven, zoals [ADR-0004](../adr/0004-data-organization-and-ingestion.md) vastlegt.
- Laden met `merge` in dlt valt af, omdat brons alleen nieuwe rijen krijgt en het auditspoor zo heel blijft, zoals [ADR-0012](../adr/0012-dlt-alongside-dagster.md) beschrijft.
- `CHECKPOINT` als onderhoud valt af ten gunste van losse stappen, zoals [Opruimen op DuckLake](../reference/lake-op-objectopslag.md#opruimen-op-ducklake) uitlegt.

### Catalogus, scherm en semantische laag

- Eén `CompositeTransport` voor Marquez en OpenMetadata samen valt af, omdat hij een fout van Marquez verbergt of bij de eerste fout stopt, zoals [Keuzes](../reference/datacatalogus.md#keuzes) beschrijft.
- DataHub valt af, omdat het meer geheugen en meer extra diensten vraagt en bij rollen, datacontracten en asset checks dezelfde gaten heeft, zoals [de vergelijking met DataHub](../reference/datacatalogus.md#vergeleken-met-datahub) toont.
- Cube op een DuckLake-catalogus met versie 1.0 valt af, omdat de catalogus van het hele platform dan vastzit aan de versie die Cube leest, zoals [Cube op DuckLake](../reference/semantische-laag.md#cube-op-ducklake) beschrijft.
- Een eigen scherm voor het lakehouse valt af, omdat eigen frontend blijvend onderhoud vraagt.
  Een datacatalogus geeft al één pagina per tabel (#446).

## Bekende valkuilen

### Schrijven

- Valt op DuckLake het antwoord op een `COMMIT` weg, dan wist DuckLake de databestanden van die transactie en is de tabel onleesbaar.
  Bij een load van dlt naar brons kan de run in Dagster dan toch slagen.
  De fout ([duckdb/ducklake#1985](https://github.com/duckdb/ducklake/issues/1985)) treft DuckDB 2.0.0 uit `uv.lock` en ook 2.0.1, en [#449](https://github.com/ceferonl/polder/issues/449) staat er nog voor open.
  `tests/io/test_commit_reply_lost.py` speelt de fout na en staat op `xfail`.
  [Databestanden weg na een verloren antwoord op `COMMIT`](../reference/srdp.md#databestanden-weg-na-een-verloren-antwoord-op-commit) beschrijft hoe je de schade herkent.
- Twee schrijvers op dezelfde tabel kunnen botsen, en DuckLake weigert dan een van de commits, zoals [Twee schrijvers](../reference/lake-op-objectopslag.md#twee-schrijvers) laat zien.
  Het platform dwingt één schrijver per tabel niet af, want `config/dagster/dagster.yaml` staat drie runs tegelijk toe en heeft geen pool.
  `chain_schedule` wacht alleen op een lopende run van `chain_job`, dus een handmatige materialisatie van losse assets kan er nog tegelijk mee schrijven.
  Een pool per tabel is het advies voor later, en die moet ook de plekken van afgebroken runs vrijgeven.
- Een snapshot draagt geen run-id, dus de catalogus vertelt niet welke run in Dagster een versie schreef.
- `LakeIOManager` vervangt altijd de hele tabel, terwijl [ADR-0004](../adr/0004-data-organization-and-ingestion.md) ook `append` en `merge` noemt.

### Onderhoud en versies

- Alleen de code location `hr` voegt de onderhoudsjob toe, dus zonder `hr` groeit de opslag van het lake door.
- Samenvoegen en snapshots laten verlopen wissen zelf geen objecten in de opslag, zoals [Opruimen op DuckLake](../reference/lake-op-objectopslag.md#opruimen-op-ducklake) toont.
  Alleen de laatste twee stappen van het onderhoud wissen bestanden.
  Ze houden daarbij een marge van twee dagen aan, dus de opslag krimpt pas dagen na het verlopen.
- Het HR-rapport telt in versies, en het onderhoud ruimt op naar leeftijd.
  Het rapport kijkt hooguit 144 versies terug, en dat is minstens 24 uur bij een run per tien minuten.
  De termijn van zeven dagen dekt dat alleen zolang de keten draait, en daarom bewaart het onderhoud ook altijd de nieuwste 145 versies van `platinum.fte_per_ou`.
  Een rapport op een andere tabel heeft dat vangnet pas als de code location er `KeepVersions` voor opgeeft.
- Het platform heeft geen onderhoud voor Iceberg.
  Het schedule slaat dan elke dag over, en de onderhoudsmethoden geven `NotImplementedError`.
- De nachtelijke back-up en het onderhoud delen een bestandsslot, en de back-up kan daarop falen met [`LakeLockedError`](../07-troubleshooting.md#the-nightly-backup-fails-with-lakelockederror).

### Formaat, rechten en catalogus

- Een wissel van formaat verplaatst geen data, en [Turn on Iceberg](../04-architecture.md#turn-on-iceberg) beschrijft wat je daarna met de lokale staat van dlt doet.
- De rechten in Lakekeeper schermen alleen de catalogus af, en de S3-sleutel van een dienst bepaalt of die bij de bestanden in de bucket kan.
- In Compose heeft Iceberg een eigen bucket, los van die van DuckLake.
  Garage geeft rechten alleen per bucket, dus een prefix scheidt de formaten daar niet.
- OpenMetadata werkt de kolommen van een bestaande tabel niet bij uit een event.
  Draai daarom na een wijziging in kolommen de setup opnieuw, met `just openmetadata-setup` in Compose of `just padc-openmetadata-setup <env>` op pad C.
- dbt werkt alleen op DuckLake, en de dbt-plugin stopt op Iceberg met een foutmelding.
- Op Iceberg kan DuckDB geen nieuwe of gewijzigde geneste kolom toevoegen aan een bestaande tabel, dus zo'n asset faalt.
- De parameter `writer` van `LakeCatalog.connect` beperkt geen toegang, want de inloggegevens bepalen wat een verbinding mag.
- De IO-managers van de bronsassets en van `gold_ods` kunnen niets laden.
  Een asset die brons leest, zet daarom zelf `input_manager_key`, zoals `src/srdp/cdc.py` doet.
- Een nieuwe installatie op Iceberg start eerst op DuckLake, zoals [Troubleshooting](../07-troubleshooting.md#a-fresh-install-on-iceberg) beschrijft.
- Op DuckLake leest de rol `ducklake_reader` elke laag, want `src/srdp/setup/catalog.py` geeft die rol `GRANT SELECT ON ALL TABLES` op de catalogus.
  De catalogus bevat per kolom ook de laagste en hoogste waarde.
  Een recht per laag vraagt dus een eigen catalogus.
