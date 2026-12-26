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
Traefik stuurt een aanroep van de catalogus-API, ook van `preview`, eerst langs de login die [Toegang](access.md#inloggen) beschrijft.
De pagina `/token` toont een ingelogde gebruiker het eigen toegangstoken, voor aanroepen buiten de browser.
Zo'n aanroep stuurt dat token mee als bearer-token, en oauth2-proxy controleert het.
`preview` geeft hooguit 100 rijen per aanroep.
De API werkt op het tabelformaat dat het lake gebruikt, zoals [Lakehouse](lakehouse.md#tabelformaat) beschrijft.
Zij is bedoeld voor beheer en verkenning, en is geen leveringskanaal.

### OEAPI

OEAPI is een specificatie, en de OEAPI-API voert daar personen en organisaties van uit, alleen lezen.
De vier routes zijn een lijst en een enkel item voor `/persons` en voor `/organisations`.
`src/srdp/oeapi` bevat de routes, de modellen en de tokencontrole, en kent geen domein.
Een domein levert de gegevens via het protocol `OeapiSource`, en voor HR doet `HrOeapiSource` dat.
[Mapping van het HR-model naar OEAPI](../reference/oeapi-mapping.md) legt vast welk veld uit welke goudkolom komt.
De schema's van OEAPI zijn vastgepind op tag `v6.0-rc.3`, en [de README bij die schema's](../reference/oeapi-v6/README.md) noemt de reden.
Een geslaagd antwoord heeft het media type `application/vnd.oeapi+json`.

De OEAPI-paden hebben een eigen Traefik-router zonder forwardAuth, de inlogstap die Traefik vóór een app uitvoert.
De gewone router van de API maakt van een 401 een doorverwijzing naar de inlogpagina en vervangt de body van een 403.
Een OEAPI-client moet de foutbody zelf krijgen, dus de API controleert het token zelf.
De doelgroep van het token is het project-id van Zitadel.
[Toegang](access.md#rollen) beschrijft welke rol de OEAPI-API eist en hoe een gebruiker die krijgt.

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
- De OEAPI-router van Traefik gebruikt geen forwardAuth: `test_oeapi_router_runs_no_forward_auth` in `tests/deploy/test_compose_oeapi.py`.
- Moet de OEAPI-API een sleutel bij Zitadel ophalen en mislukt dat, ook door een mislukte TLS-controle, dan weigert zij de aanvraag met 503: `test_unreachable_keys_is_503` en `test_tls_failure_is_503` in `tests/oeapi/test_auth.py`.
- Het adres van de sleutels begint met `https://`: `test_non_https_jwks_url_is_rejected` in `tests/oeapi/test_auth.py`.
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
- OIDC-discovery is afgewezen, omdat de uitgever en het adres van de sleutels vast in de instellingen staan en de API de uitgever in het token controleert.
- Sleutels ophalen via het interne adres van Zitadel is afgewezen.
  De naam `zitadel` staat niet in het certificaat, dus de TLS-controle mislukt.
  Zitadel kiest bovendien de instance op de Host-header, en het interne adres geeft daar de verkeerde naam.
  [JWKS over TLS](../reference/srdp.md#jwks-over-tls) beschrijft het adres dat wel werkt.
- `filter_query` van OEAPI in plaats van `changed_since` is afgewezen, omdat de datumvergelijking strikt groter-dan is en `Person` geen wijzigingsveld heeft.
  [De mapping](../reference/oeapi-mapping.md#changed_since) beschrijft wat `changed_since` doet.

## Bekende valkuilen

- Een ongeldige parameter geeft op de OEAPI-routes 400 met een `Problem`-body, terwijl FastAPI standaard 422 geeft.
  Dat geldt ook voor een `pageSize` buiten 10, 20, 50, 100 en 250.
- Een `affiliations`-waarde die de bron niet heeft, geeft een lege pagina zonder foutmelding.
- Een `changed_since` zonder tijdzone telt als UTC.
- Moet de OEAPI-API een sleutel bij Zitadel ophalen en mislukt dat, dan geeft zij 503 en geen 401.
  Zo lijkt een geldig token tijdens een herstart van Zitadel niet ongeldig.
- Zonder de verplichte `OEAPI_*`-instellingen start de app niet.
  Zonder bereikbare ODS start hij wel, want de verbindingen ontstaan pas bij de eerste opvraging.
- De docstrings in `src/srdp/api/main.py` noemen alleen DuckLake, terwijl de code het ingestelde tabelformaat gebruikt.
