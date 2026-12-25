# De publieke ingang van de API-gateway werkt op dev, en het beheer van Gravitee blijft van buiten dicht

Op 25 december 2026 kregen de API-gateway en de developer portal van dev voor het eerst een publiek adres.
Een aanroep met een geldig token krijgt via `https://gateway.dev.hhs.demo-platform.eu` code 200, en zonder token code 401.
De portal op `https://portal.dev.hhs.demo-platform.eu` toont beide API's zonder login.
Geen van de geteste paden gaf van buiten toegang tot de management-API van Gravitee.

Bij de eerste uitrol was het certificaat van Let's Encrypt er niet vanzelf.
Traefik vroeg het aan voordat de DNS-namen bestonden, en liep daardoor tegen de limiet van Let's Encrypt aan.
Na het verlopen van die limiet was één herstart van de publieke Traefik genoeg.

Deze notitie hoort bij [#444](https://github.com/ceferonl/polder/issues/444).
Het ontwerp staat in [de spec](../specs/2026-12-25-issue-444-publieke-ingang-gateway-design.md), en de bediening in [het runbook](../06-deployment.md#public-entry-of-the-gateway-on-dev).
Alle tijden zijn UTC.
De data is synthetisch.

## Doel en versies

De test liep op het datacluster en het integratiecluster van dev bij OVHcloud, in regio RBX.
De test was een upgrade van een bestaande installatie, vanaf de branch van #444 op commit `cc0d8012`.
Een verse installatie met de publieke ingang is niet getest.

| Onderdeel | Versie |
|---|---|
| Kubernetes, beide clusters | v1.35.11, op Managed Kubernetes Service (MKS) |
| `srdp-chart` | `0.1.0-rc.11` |
| `integration-chart` | `0.1.0-rc.9` |
| Publieke Traefik en `gateway-edge` | v3.6.2, met chart `traefik` 37.4.0 |
| Gravitee APIM CE | 4.14.17, met chart `apim` 4.14.17 |

## Verloop

Een eerste poging om 10:55 bleef halverwege steken, want de HelmRelease `srdp` stond toen stil voor [#388](https://github.com/ceferonl/polder/issues/388).
Die poging rolde alleen de edge uit, en maakte de certificaten en twee secrets in Secret Manager.
De tweede poging rolde alles uit.

| Tijd | Stap | Uitkomst |
|---|---|---|
| 11:57 | Beginstand | `api.dev` geeft 401, en alle HelmReleases zijn `Ready` |
| 11:57 | `just padd-apply dev` vanaf de branch | 0 nieuw, 1 gewijzigd (de Flux-sync), 0 verwijderd |
| 11:57 | De Flux-sync van het datacluster naar de branch, met `kubectl patch` | `srdp` rolde uit als revisie 9, zonder fout |
| 11:58 | De EndpointSlice `integration-gateway` | Eén adres, zonder extra annotatie |
| 11:58 | De eerste aanvragen bij Let's Encrypt | Mislukt met `NXDOMAIN`, vijf keer per hostnaam |
| 11:58:55 | external-dns maakt de DNS-namen | Beide namen zijn een CNAME naar `api.dev` |
| 12:00 | De geteste paden naar `/management`, ook gecodeerd, op beide hosts | Overal 400 of 404 |
| 12:05 | EndpointSlice even zonder adres, daarna hersteld | 503 op beide hosts, daarna weer het normale antwoord |
| 12:11:06 | Eén herstart van `srdp-traefik` | Uiterlijk 35 seconden later hadden beide hosts een certificaat van Let's Encrypt |
| 12:11 | Aanroepen met token en met wachtwoord | Zie de metingen |
| 12:13 | Opname van de video | Klaar, 72,1 seconden |
| 12:17 | De Flux-sync van beide clusters terug naar `main` | 0 nieuw, 1 gewijzigd, 0 verwijderd op het integratiecluster. `just padc-plan dev` toont daarna geen verschil |
| 12:21 | Eindstand | De ingang en de namespace `gateway-edge` zijn weg, `api.dev` geeft 401 en alle HelmReleases zijn `Ready` |

De Flux-sync van het datacluster ging met `kubectl patch` in plaats van met `just padc-apply dev`, omdat #388 tegelijk aan dit cluster werkte.

## Metingen via het publieke adres

Alle aanroepen in deze tabel gingen van buiten via de publieke Traefik.
De aanroepen met een token of een wachtwoord, de beelden en de video kwamen pas nadat het certificaat geldig was, en controleerden dat certificaat.
De anonieme aanroepen, de limieten, de registratie, de lege EndpointSlice en de eerste controles van de paden liepen vóór dat moment en zonder controle van het certificaat (`curl -k`).
De rij over het certificaat in de tabel controleerde het certificaat wel.
Het zoeken naar `apim.example.com` in de geladen pagina's was een controle in de browser met een geldig certificaat.
De controles van de paden naar `/management` met `..`, ook gecodeerd, zijn daarna herhaald met controle van het certificaat.
Die herhaling liep over 10 paden per host, meer dan de tabel toont.
Zij gaf dezelfde aantallen, met op de portal 7 keer 400 en 3 keer 404, en op de gateway 10 keer 404.

| Aanroep | Gemeten |
|---|---|
| `gateway /v2/oeapi/persons` en `gateway /oeapi/persons` zonder token | 401 |
| Dezelfde twee adressen met een token van `uc3-camel` | 200, met 10 personen op de eerste pagina |
| `portal /` | 200, `text/html` |
| `portal /portal/environments/DEFAULT/apis` | 200, met `OEAPI` en `OEAPI v2` en hun publieke adressen |
| `portal /management/organizations/DEFAULT/environments/DEFAULT/apis` | 404 |
| `portal /management/` en `gateway /management/` | 404 |
| `portal /_node/health` en `gateway /_node/health` | 404 |
| `portal /portal/../management/` en `portal /portal/%2e%2e/management/` | 404 |
| `portal /portal/..%2fmanagement/` en `portal /portal/..;/management/` | 400 |
| `portal /portal/%2e%2e%2fmanagement/organizations/DEFAULT/console` | 400 |
| `portal /portal/%252e%252e%252fmanagement/` en `portal /portal/..%5cmanagement/` | 400 |
| Dezelfde paden op de gateway | 404 |
| `portal /portal/environments/DEFAULT/user` met en zonder het echte wachtwoord van `admin` | Beide keren 401 met een lege body |
| `POST portal /portal/environments/DEFAULT/users/registration` met een leeg JSON-object of ongeldige JSON | 400, een fout van de invoercontrole |
| `userCreation.enabled` in `portal /portal/environments/DEFAULT/configuration`, apart gelezen | `false`, dus registratie staat uit in de instellingen |
| `apim.example.com` in `assets/config.json` en in de geladen pagina's | 0 treffers |
| 100 aanroepen op `gateway /` in 3,1 seconden | Eerst 404, daarna 429. In totaal 66 keer 404 en 34 keer 429 |
| 400 aanroepen op `portal /` in 20 seconden | 351 keer 200 en 49 keer 429 |
| Beide hosts met een lege EndpointSlice | 503, en `api.dev` bleef 401 geven |
| Certificaat op beide hosts | Van Let's Encrypt, geldig tot 25 maart 2027 |

De limiet geldt per client-adres.
Terwijl de testmachine 43 van haar 46 aanroepen met 429 terugkreeg, kreeg een pod in het datacluster 40 van de 40 keer het normale antwoord 404.
Beide riepen het publieke adres aan.

De code 400 bij de registratie bewijst niet dat registratie uit staat, want de invoercontrole komt eerst.
Een geldige registratie is niet geprobeerd, zodat er geen account kon ontstaan.

## Metingen van binnen het netwerk

Een proefpod in de namespace `default` riep NodePort 30445 van het integratiecluster rechtstreeks aan, zonder clientcertificaat.

| Aanroep | Gemeten |
|---|---|
| Vanaf het datacluster over HTTPS | De TLS-verbinding faalt met `certificate required` |
| Vanaf het datacluster over HTTP zonder TLS, met de hostnamen van de gateway en de portal | 404 op elk getest pad |
| Vanaf het integratiecluster over HTTPS | Time-out na 10 seconden |

De eerste poging mat nog drie dingen via een proefpod met het clientcertificaat, dus niet via het publieke adres.
Een vreemd certificaat met dezelfde naam kreeg `unknown ca`.
De controle van de servernaam `gateway-edge.internal` met de eigen CA slaagde.
Het echte wachtwoord van `admin` gaf rechtstreeks op de Service van Gravitee 200, en via de edge 401.
De edge haalt de header `Authorization` op de portalhost dus weg.

UC3 is niet geraakt.
De Deployment `uc3` had voor en na de uitrol 0 replica's, want Kafka staat uit.
UC3 gebruikt nog steeds het interne adres `http://gravitee-apim-gateway:82/v2/oeapi`.

## Geheugen

| Moment | Node van het integratiecluster |
|---|---|
| Vóór de uitrol | 3225 Mi, dat is 54 % |
| Na de test, vóór de terugkeer naar `main` | 3280 Mi, dat is 55 % |

De edge zelf gebruikte eerst 13 Mi, en 21 Mi na alle aanroepen van de test.
Kafka stond uit, dus het geheugen met Kafka en de edge samen is niet gemeten.

## Het certificaat bij de eerste uitrol

Traefik vroeg de certificaten aan om 11:58, zodra de IngressRoute bestond.
De DNS-namen kwamen er pas om 11:58:55, want external-dns werkt één keer per minuut.
Let's Encrypt gaf daarom `NXDOMAIN`, en na vijf mislukte pogingen per hostnaam `rateLimited` tot ongeveer 12:10:21.
Tot de herstart van 12:11:06 gaf Traefik op beide hosts het certificaat `TRAEFIK DEFAULT CERT`.

Traefik bewaart de certificaten in `/data/acme.json` op het volume `srdp-traefik`, een PersistentVolumeClaim.
Na de terugkeer naar `main` stonden `gateway.dev` en `portal.dev` nog in dat bestand.
De verwachting is dat Traefik ze na de merge opnieuw gebruikt, maar dat is niet getest.

## Beelden

De portal toont bij beide API's het publieke adres van de gateway.

![OEAPI versie 1 in de portal, met het adres van de gateway](../images/ovhcloud-portal-oeapi-v1.png)

![OEAPI versie 2 in de portal, met het adres van de gateway](../images/ovhcloud-portal-oeapi-v2.png)

De demo-video heet `publieke-ingang-gateway.webm` en duurt 72,1 seconden.
De ondertitels staan in `publieke-ingang-gateway.srt`.
Beide bestanden staan buiten git en zijn niet gepubliceerd.
De video toont `curl`-commando's, en het opnamescript deed dezelfde aanroepen met een HTTP-client in Python.

## Wat niet getest is

- Een registratie met geldige gegevens op de portal.
- Een nodewissel op het integratiecluster, en een tweede node.
- Het vernieuwen van het certificaat van Let's Encrypt en van de eigen certificaten tussen de clusters.
- Het hergebruik van de bewaarde certificaten na de merge.
- Een verse installatie met de publieke ingang.
- Het bronadres dat de node van het integratiecluster ziet.
- De edge samen met Kafka op dezelfde node.
- Stage en prod, want die staan in [#280](https://github.com/ceferonl/polder/issues/280).
