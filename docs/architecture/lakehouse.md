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

## Bekende valkuilen

- Het platform heeft geen onderhoud voor Iceberg.
  Het schedule slaat dan elke dag over, en de onderhoudsmethoden geven `NotImplementedError`.
- dbt werkt alleen op DuckLake, en de dbt-plugin stopt op Iceberg met een foutmelding.
- Op Iceberg kan DuckDB geen nieuwe of gewijzigde geneste kolom toevoegen aan een bestaande tabel, dus zo'n asset faalt.
- De parameter `writer` van `LakeCatalog.connect` beperkt geen toegang, want de inloggegevens bepalen wat een verbinding mag.
- De IO-managers van de bronsassets en van `gold_ods` kunnen niets laden.
  Een asset die brons leest, zet daarom zelf `input_manager_key`, zoals `src/srdp/cdc.py` doet.
- Een nieuwe installatie op Iceberg start eerst op DuckLake, zoals [Troubleshooting](../07-troubleshooting.md#a-fresh-install-on-iceberg) beschrijft.
- De nachtelijke back-up en het onderhoud delen een bestandsslot, en de back-up kan daarop falen met [`LakeLockedError`](../07-troubleshooting.md#the-nightly-backup-fails-with-lakelockederror).
- Op DuckLake leest de rol `ducklake_reader` elke laag, want `src/srdp/setup/catalog.py` geeft die rol `GRANT SELECT ON ALL TABLES` op de catalogus.
  De catalogus bevat per kolom ook de laagste en hoogste waarde.
  Een recht per laag vraagt dus een eigen catalogus.
