# Labels van de gateway-metrics zonder bovengrens (#567)

Gemeten op de Beelink op 2026-12-25, met wegwerpcontainers op een eigen netwerk.
De stack `srdp-*` en dev zijn niet geraakt.
`scripts/gravitee_setup.py` publiceerde beide API-versies voor een stub-backend met een eigen JWKS.
De image is `graviteeio/apim-gateway:4.14.17@sha256:45454728e38f9cd0c8845580153321f769448030a9eb3409b5bf429a6aedb2b5`.

## Conclusie

De gateway krijgt de labels `http_code` en `local`.
Geen enkel verzoek van een bezoeker kan met die labels een onbegrensd aantal reeksen maken.
De gateway kan de API niet als label geven, dus het dashboard splitst niet meer per API-versie.

## Welke labels bestaan

De gateway zet elke waarde van `services.metrics.labels` om naar de enum `Label` van Vert.x Micrometer 5.0.12.
Voor een HTTP-server zijn dat `local`, `remote`, `http_path`, `http_route`, `http_method` en `http_code`.
Een label met de naam of het id van de API bestaat niet.

`http_route` lijkt een alternatief, maar de gateway vult het niet voor API-verkeer.
`DefaultHttpRequestDispatcher` schrijft de route van de API alleen naar de context voor tracing.
De metrics lezen de route uit `requestRouted`, en alleen de router van de node-API roept dat aan.

## Aantal reeksen

De tabel telt de reeksen van `http_server_requests_total`.

| Labels | Vooraf | Na 100 onbekende paden | Na 20 paden onder `/v2/oeapi/persons/` |
|---|---|---|---|
| `http_method`, `http_code`, `http_path` | 9 | 109 | 129 |
| `http_method`, `http_code`, `http_route` | 5 | 5 | 5 |
| `http_method`, `http_code`, `local` | 5 | 5 | 5 |

De laatste kolom laat zien dat een filter op onbekende paden in Traefik niet genoeg is.
Een pad onder een bekende API geeft met `http_path` ook een nieuwe reeks, zelfs bij een 401.

Een verzoek zonder bekende API krijgt één vaste waarde.
Dat is `route=""` bij `http_route` en `local="0.0.0.0:8082"` bij `local`.
Een verzoek naar een bekende API krijgt dezelfde waarde.

## De methode is ook vrij

HTTP staat elke naam voor een methode toe, en de gateway neemt die over in het label `method`.
De tabel telt alle reeksen van de gateway bij 50 verzoeken met verzonnen methoden, zoals `FOO1`.

| Labels | Vooraf | Achteraf |
|---|---|---|
| `http_method`, `http_code`, `local` | 146 | 546 |
| `http_code`, `local` | 146 | 146 |

Geen panel gebruikt de methode, dus het label vervalt.

## Dashboard

Een wegwerp-Prometheus 3.17.0 las de gateway met de labels `http_code` en `local`.
De drie API-panels gaven data met de selector `local=~".*:8082"`.
Die selector houdt de scrape op poort 18082 buiten de panels.
