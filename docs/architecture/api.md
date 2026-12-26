---
area: api
summary: Bevat alles wat een afnemer aanroept, namelijk de catalogus-API en de OEAPI-API.
paths:
  - path: src/srdp/api
    summary: Biedt alleen-lezen informatie over de catalogus van het lake en de status van Dagster.
  - path: src/srdp/oeapi
    summary: Bevat de OEAPI-routes, de modellen en de tokencontrole, los van een domein.
  - path: projects/oeapi
    summary: Start de OEAPI-API met de gegevensbron van HR.
---

# API

<!-- lighthouse:begin architecture -->
| Unit | Description |
|---|---|
| [src/srdp/api](../../src/srdp/api) | Biedt alleen-lezen informatie over de catalogus van het lake en de status van Dagster. |
| [src/srdp/oeapi](../../src/srdp/oeapi) | Bevat de OEAPI-routes, de modellen en de tokencontrole, los van een domein. |
| [projects/oeapi](../../projects/oeapi) | Start de OEAPI-API met de gegevensbron van HR. |
<!-- lighthouse:end architecture -->

## Wat het doet

## Hoofdstromen

## Invarianten

## Waar je begint met lezen

## Afgewezen aanpakken

## Bekende valkuilen
