# API-gateway en developer portal (pad D)

Pad D zet Gravitee APIM CE vóór de OEAPI-router.
De gateway valideert het JWT van Zitadel en past rate limiting toe.
De portal toont de OEAPI-specificatie van de router.
De werking staat in [Integratie](../architecture/integration.md#gravitee).

## Hosts

| Host | Wat |
|---|---|
| `https://gateway.<domein>/oeapi/persons` | de OEAPI via de gateway, versie 1 (uitgefaseerd) |
| `https://gateway.<domein>/v2/oeapi/persons` | de OEAPI via de gateway, versie 2 |
| `https://portal.<domein>/` | de developer portal, openbaar en alleen-lezen |
| `https://api.<domein>/persons` | de router direct, zoals in pad A |

Het commando `just --evaluate domain` toont het domein.

Voor dev is `<domein>` de waarde van `global.domain` in `deploy/gitops/clusters/ovhcloud/dev/apps/srdp-values.yaml`.
Daar zijn `https://gateway.<domein>` en `https://portal.<domein>` ingesteld als adressen van de gateway en de portal.
Beide adressen werkten op 25 december 2026 in een test op dev, met een geldig certificaat.
De [resultaten van die test](../reference/integratielaag-op-dev.md#test-van-de-publieke-ingang-op-25-december-2026) noemen de metingen.
De lijst [Niet getest](../reference/integratielaag-op-dev.md#niet-getest) noemt wat niet getest is.
De router staat daar op `https://api.<domein>`.
Inloggen op de portal kan daar niet van buiten.
De sectie [Public entry of the gateway on dev](../06-deployment.md#public-entry-of-the-gateway-on-dev) beschrijft de ingang en het beheer ervan.

## Keuzes voor de portal en Gravitee

De portal staat niet achter forwardAuth.
Dat zou extra OIDC-redirects in oauth2-proxy vragen.
De portal is openbaar en alleen-lezen.
Een login op de portal via Zitadel en de beheerconsole achter SSO zijn niet gebouwd.

Gravitee heeft in Compose een eigen PostgreSQL, zodat `srdp-setup` en de gedeelde database buiten pad D blijven.
De container `gravitee-db` houdt zijn capabilities, omdat de entrypoint van `postgres` met `gosu` van gebruiker wisselt.
De images van Gravitee schrijven in hun eigen mappen onder `/opt`, en krijgen daarom geen `read_only`.
De node-API van de gateway op poort 18082 heeft standaard de gebruiker `admin` met een bekend standaardwachtwoord, en luistert alleen op `localhost`.
Prometheus moet die poort vanuit een andere container bereiken, dus Compose laat haar op alle adressen luisteren.
Daarom vervangen Compose en de HelmRelease van Gravitee het standaardwachtwoord door een eigen secret, `GRAVITEE_NODE_PASSWORD` en `node-password`.

## Starten

1. Start op de Beelink de stack met `just beelink-up`.
   De Beelink laadt de overlay `deploy/docker/docker-compose.integration.yml` standaard.
   Met `SRDP_STACK_PROFILE=lakehouse` laadt de Beelink die overlay niet.
2. Start op een laptop de stack met `just integration-up -d`.
   `just platform-up` blijft pad A, zonder gateway en zonder Kafka.
   Stap je over van `integration-up`, draai dan eerst `just integration-down`, want `platform-up` laat de broker, de listener, Debezium en de gateway draaien.
   Heeft een oudere versie de stack met `just platform-up` gestart, draai dan eerst `just platform-down` om de oude broker en listener te verwijderen.
3. Wacht tot de dienst `gravitee-setup` stopt met exitcode 0.
   De dienst publiceert elke API-versie met een JWT-plan en een specificatie.
   Daarna maakt de dienst het abonnement van `demo-client` op elke versie.
   Ten slotte zet de dienst de gateway als Access URL van elke API in de portal.
   De knop "Explore APIs" opent dan de lijst met alle API's, want de portal gebruikt geen categorieën.

`just docker-secrets` maakt `GRAVITEE_DB_PASSWORD`, `GRAVITEE_ADMIN_PASSWORD`, `GRAVITEE_JWT_SECRET`, `GRAVITEE_NODE_PASSWORD` en `GRAVITEE_PROPERTIES_ENCRYPTION_SECRET` in `deploy/docker/.env`.
De beheer-API en de gateway gebruiken `GRAVITEE_PROPERTIES_ENCRYPTION_SECRET` voor versleutelde API-eigenschappen.
Verander die waarde niet, want Gravitee kan bestaande versleutelde eigenschappen dan niet meer lezen.
Voer elke API-eigenschap die vóór #508 versleuteld is opnieuw in.

## Een aanroep via de gateway

Haal een token op zoals `docs/reference/zitadel-entra.md` beschrijft, met het serviceaccount `demo-client`.
Roep daarna de gateway aan.
Gebruik `/v2/oeapi/persons` in plaats van `/oeapi/persons` voor versie 2.

```bash
curl -s -H "Authorization: Bearer $TOKEN" "https://gateway.$(just --evaluate domain)/oeapi/persons"
```

| Aanroep | Antwoord |
|---|---|
| zonder token | 401 van de gateway |
| met een token van `demo-norole` | 401 van de gateway, want dit account heeft geen abonnement |
| met een token van `demo-client` | hetzelfde antwoord als `https://api.<domein>/persons` |
| een pad buiten `/persons` en `/organisations` | 403 van de gateway |
| meer dan 60 aanroepen per minuut per versie | 429 van de gateway |

De gateway geeft het token door, dus de router controleert de rol `hr-reader` ook zelf.

## Monitoring

Prometheus en Grafana horen bij het profiel `monitoring` van het platform en niet meer bij de overlay van pad D.
De overlay breidt Prometheus alleen uit met de scrape-jobs `gravitee-gateway` en `uc3-camel`.
Prometheus schraapt elke 15 seconden de metrics van de gateway en van `uc3-camel`, en bewaart ze 7 dagen.
Grafana toont het dashboard `Pad D: API gateway` op `https://<domein>/grafana/`.
Traefik zet Grafana achter de SRDP-login.
Wie niet is ingelogd, komt eerst bij Zitadel.
Grafana toont elke bezoeker als anonieme kijker, dus een bezoeker kan niets wijzigen.
De eigen login van Grafana staat uit.
Op de Beelink staat het profiel aan.
Elders zet je `monitoring` in `COMPOSE_PROFILES`, bijvoorbeeld met `COMPOSE_PROFILES=monitoring just integration-up`.
Die variabele vervangt de waarde uit `deploy/docker/.env`, dus noem er ook elk ander profiel in dat je gebruikt, zoals `COMPOSE_PROFILES=s3,monitoring`.

Het dashboard heeft zes panels.

| Panel | Wat het toont |
|---|---|
| `API calls` | het aantal aanroepen per seconde op de API-poort van de gateway |
| `API response time (mean)` | de gemiddelde responstijd van die aanroepen |
| `API errors per status code` | het aantal 4xx- en 5xx-antwoorden over 5 minuten, per statuscode |
| `UC3 deliveries` | het aantal leveringen van UC3 over 5 minuten, per uitkomst (`succeeded` en `failed`) |
| `UC3 delivery time (mean)` | de gemiddelde doorlooptijd van een levering over 5 minuten |
| `UC3 dead letters` | het totaal aan dead letters sinds de start van `uc3-camel` |

De betekenis van de drie UC3-panels staat in `docs/demo/uc3.md`, in de sectie "Monitoring".

De gateway geeft de responstijd als samenvatting zonder histogramklassen.
Het panel kan daarom alleen het gemiddelde tonen en geen percentielen.
De metrics hebben de labels `code` en `local`, en `local` is het adres met de poort die de aanroep ontving.
De drie panels kiezen poort 8082, zodat de scrape op poort 18082 niet meetelt.
Het dashboard splitst niet per API-versie, want de gateway heeft geen label voor de API.
Een label met het pad of de methode geeft een nieuwe reeks voor elke waarde die een bezoeker verzint (#567).
Een filter op onbekende paden in Traefik lost dat niet op.
Op 2026-12-25 gaven 20 verzonnen paden onder `/v2/oeapi/persons/` op Gravitee 4.14.17 ook 20 extra reeksen met het padlabel.
De metrics hebben daarom geen label met het pad, en het dashboard kan onbekende paden niet weglaten.
Aanroepen naar een onbekend pad tellen dus mee, met statuscode 404.

Zo wek je fouten op voor het panel `API errors per status code`.

1. Roep de gateway aan zonder token voor een 401.
   Gebruik het commando bij "Een aanroep via de gateway", zonder de header `Authorization`.
2. Roep de gateway meer dan 60 keer binnen een minuut aan met een geldig token voor een 429.
3. Open het dashboard en wacht tot Prometheus de metrics heeft geschraapt.
   Dat duurt maximaal 15 seconden.

De screenshot toont het dashboard op de Beelink op 2026-12-23, na verkeer met een 200, een 401 en een 429 op beide versies.
De screenshot is van vóór #567 en toont nog de oude titels en een lijn per API-versie.

![Het dashboard Pad D: API gateway met de drie gateway-panels](../images/api-gateway.png)

Na een herstart van de gateway verschijnt de eerste aanroep per statuscode niet in de panels.
De gateway maakt een reeks pas bij de eerste aanroep, dus Prometheus ziet in die reeks geen toename.
Herhaal stap 1 en 2 na de eerste scrape, zodat de panels de fouten tonen.

Prometheus en Grafana hebben geen alerting.
Prometheus bewaart geen gegevens ouder dan 7 dagen.

## Beheer

De beheer-API van Gravitee heeft geen route via Traefik.
De beheer-API draait in de dienst `gravitee-management-api` op poort 8083.
Gebruik voor beheer de gebruiker `admin` met `GRAVITEE_ADMIN_PASSWORD`, vanuit het Docker-netwerk.
Elke `just integration-up` draait `gravitee-setup` opnieuw.
`just beelink-up` doet dat alleen met de integratielaag.
De dienst werkt dan het plan en de specificatie van elke versie bij.

## Versies

`VERSIONS` in `scripts/gravitee_setup.py` bepaalt welke versies de gateway publiceert.

| Versie | Pad | Status | Headers |
|---|---|---|---|
| 1 | `/oeapi` | uitgefaseerd | `Deprecation: @1797897600`, `Sunset: Wed, 30 Jun 2027 23:59:59 GMT` |
| 2 | `/v2/oeapi` | actueel | geen |

De header `Deprecation` volgt RFC 9745 en de header `Sunset` volgt RFC 8594.

## Een nieuwe versie publiceren

1. Open `scripts/gravitee_setup.py`.
2. Voeg een `ApiVersion` toe aan `VERSIONS`.
3. Vul alle zes velden van `ApiVersion` in.
   Dat zijn `name`, `context_path`, `api_version`, `page_name`, `description` en `retirement`.
   Zet `retirement` op `None` voor een actuele versie.
   Geef de versie een eigen naam, een eigen paginanaam en een eigen `api_version`.
4. Kies een contextpad dat geen prefix is van een bestaand pad.
   Gravitee weigert paden die elkaars prefix zijn, dus `/oeapi/v3` mag niet.
5. Start de stack opnieuw met `just integration-up -d` of `just beelink-up`.
6. Open de portal en controleer dat de nieuwe versie met haar specificatie in de lijst staat.

## Een versie uitfaseren

1. Geef de versie in `scripts/gravitee_setup.py` een `Retirement` met `deprecated_at` en `sunset_at`.
2. Draai de setup opnieuw met `just integration-up -d` of `just beelink-up`.
3. Controleer de headers met `curl -s -o /dev/null -D - -H "Authorization: Bearer $TOKEN" "https://gateway.$(just --evaluate domain)<pad-van-de-versie>/persons"`.
   Het antwoord bevat `Deprecation` en `Sunset`.
4. Wacht tot de sunset-datum is verstreken.
5. Haal de versie uit `VERSIONS`.
6. Zoek het API-ID met `GET <MGMT_V2>/apis?perPage=100`.
   Zoek het plan-ID met `GET <MGMT_V2>/apis/<api-id>/plans?statuses=PUBLISHED`.
   `<MGMT_V2>` is `/management/v2/environments/DEFAULT`.
7. Stop de API met `POST <MGMT_V2>/apis/<api-id>/_stop`.
8. Sluit elk gepubliceerd plan met `POST <MGMT_V2>/apis/<api-id>/plans/<plan-id>/_close`.
9. Verwijder de API met `DELETE <MGMT_V2>/apis/<api-id>`.

`gravitee-setup` verwijdert nooit een API.
Een versie die alleen uit `VERSIONS` verdwijnt, blijft dus op de gateway staan.
De dienst verwijdert wel een applicatie met een voorvoegsel vóór de naam van een afnemer.
Vanaf dat moment weigert de gateway het oude account.
Gebruik daarna het account met de nieuwe naam.

Roep de beheer-API aan met `curl` in de container `srdp-gravitee-management-api`, als gebruiker `admin`.
De functie leest het wachtwoord van `admin` in de container.
Compose vult die instelling uit `GRAVITEE_ADMIN_PASSWORD`.

```bash
M=http://localhost:8083/management/v2/environments/DEFAULT
gravitee() { docker exec srdp-gravitee-management-api sh -c 'curl -s -u "admin:$gravitee_security_providers_0_users_0_password" "$@"' _ "$@"; }
gravitee "$M/apis?perPage=100"
gravitee "$M/apis/<api-id>/plans?statuses=PUBLISHED"
gravitee -X POST "$M/apis/<api-id>/_stop"
gravitee -X POST "$M/apis/<api-id>/plans/<plan-id>/_close"
gravitee -X DELETE "$M/apis/<api-id>"
```

Op 2026-12-22 zijn al deze aanroepen getest op de Beelink met Gravitee 4.14.17.
De test draaide op een proef-API met een plan van het type KEY_LESS en zonder abonnement.
`_close` sluit in Gravitee ook de abonnementen van het plan, maar dat geval is niet getest.
`DELETE` geeft 400 zolang de API draait of nog een gepubliceerd plan heeft.
In deze volgorde geven `_stop` 204, `_close` 200 en `DELETE` 204.
