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

Dit gebied bevat twee API's op FastAPI.
`create_app` in `src/srdp/api/main.py` bouwt de app met de catalogus-API, en een project voegt daar eigen routers aan toe.
`projects/oeapi` voegt zo de OEAPI-API toe.

### Catalogus-API

De catalogus-API toont wat er in het lake staat en wat Dagster heeft gedaan.
Zij geeft de schema's, de tabellen, en per tabel de kolommen, het aantal rijen en een voorbeeld van de rijen.
Zij geeft ook de laatste runs en de asset-sleutels van Dagster.
De API werkt op het tabelformaat dat het lake gebruikt, zoals [Lakehouse](lakehouse.md#tabelformaat) beschrijft.
Zij is bedoeld voor beheer en verkenning, en is geen leveringskanaal.

### OEAPI

OEAPI is een specificatie, en de OEAPI-API voert daar personen en organisaties van uit, alleen lezen.
De vier routes zijn een lijst en een enkel item voor `/persons` en voor `/organisations`.
`src/srdp/oeapi` bevat de routes, de modellen en de tokencontrole, en kent geen domein.
Een domein levert de gegevens via het protocol `OeapiSource`, en voor HR doet `HrOeapiSource` dat.
[Mapping van het HR-model naar OEAPI](../reference/oeapi-mapping.md) legt vast welk veld uit welke goudkolom komt.

Andere systemen kunnen de OEAPI-API ook via de gateway aanroepen, zoals [Integratie](integration.md#gravitee) beschrijft.

## Hoofdstromen

### Een opvraging van personen

1. De router laat `TokenValidator` het token controleren op handtekening, uitgever, doelgroep, geldigheid en rol.
2. De router controleert de paginering en vraagt de bron om één rij meer dan de pagina groot is.
3. `HrOeapiSource` leest de medewerkers en hun contracten uit de ODS via `OdsReader`.
4. De mapping in `projects/hr/src/hr_model/mapping.py` maakt er personen van.
5. De router geeft de pagina terug, en de extra rij bepaalt of er een volgende pagina is.

Een fout in een OEAPI-route komt terug als `application/problem+json`, zonder de tekst van de oorzaak.

### Een vraag aan de catalogus

1. De API opent bij de eerste vraag één verbinding met de catalogus, en geeft daarna elke vraag een eigen cursor.
2. Zij haalt de schema's en tabellen uit `information_schema` en laat het technische schema `_lake` weg.
3. Vragen over runs en assets stuurt zij door naar de GraphQL-API van Dagster.

## Invarianten

- Een andere applicatie leest alleen uit goud of platinum, via een vastgelegd contract.
  Voor losse opvragingen is dat een API op de ODS: OEAPI waar het past, en anders een eigen endpoint. (no test yet)
- Een token zonder de vereiste rol krijgt 403 van de OEAPI-API: `tests/oeapi/test_auth.py:test_token_without_role_is_403`.
- Een token met `alg: none` krijgt 401: `test_alg_none_is_401` in `tests/oeapi/test_auth.py`.
- De tekst van een fout in de bron staat niet in het antwoord en niet in de log: `tests/oeapi/test_router.py:test_source_error_text_stays_hidden`.
- De lijsten van de catalogus-API tonen het technische schema `_lake` niet: `tests/api/test_main.py:test_catalog_lists_skip_technical_schema`.

## Waar je begint met lezen

- `src/srdp/api/main.py` bevat de catalogus-API en `create_app`.
- `src/srdp/oeapi/router.py` bevat de OEAPI-routes, en `src/srdp/oeapi/source.py` het protocol voor een domein.
- `projects/oeapi/src/api/app.py` voegt de router, de tokencontrole en de HR-bron samen.
- `projects/hr/src/hr_model/oeapi_source.py` leest de ODS.

## Afgewezen aanpakken

[ADR-0002](../adr/0002-api-and-access-strategy.md) legt de keuze voor FastAPI vast.

- Dagster en DuckDB rechtstreeks openstellen is afgewezen, omdat dan de ene plek verdwijnt waar authenticatie, autorisatie en audit samenkomen.
- gRPC is uitgesteld, omdat een externe partij dan een gegenereerde client of grpc-web nodig heeft en het platform de validatie en OpenAPI-documentatie van FastAPI kwijtraakt.
  Na v1 kan gRPC terugkomen voor specifieke hot paths, als metingen daar aanleiding toe geven.

## Bekende valkuilen

- Een `pageSize` buiten 10, 20, 50, 100 en 250 geeft 400.
- Een `affiliations`-waarde die de bron niet heeft, geeft een lege pagina zonder foutmelding.
- Een `changed_since` zonder tijdzone telt als UTC.
- Zijn de sleutels van Zitadel onbereikbaar, dan geeft de OEAPI-API 503.
- Zonder de verplichte `OEAPI_*`-instellingen start de app niet.
  Zonder bereikbare ODS start hij wel, want de verbindingen ontstaan pas bij de eerste opvraging.
- De docstrings in `src/srdp/api/main.py` noemen alleen DuckLake, terwijl de code het ingestelde tabelformaat gebruikt.
