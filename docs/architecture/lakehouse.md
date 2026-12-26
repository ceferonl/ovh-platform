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

## Hoofdstromen

## Invarianten

## Waar je begint met lezen

## Afgewezen aanpakken

## Bekende valkuilen
