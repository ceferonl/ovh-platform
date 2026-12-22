# Ontwerp: API-gateway met developer portal vóór de OEAPI-router (#97)

Issue: #97 (D4, milestone Pad D).
Basis: `origin/main` op `168f205`.

Elke bewering heeft een bron.
"Gemeten" verwijst naar §3, "docs" naar een link en "code" naar een bestand met regelnummer.

## 1. Doel en afbakening

Pad D zet een API-gateway met developer portal vóór de OEAPI-router, voor UC2 (API-management) en als ingang voor de integratielaag van UC3.
De gateway valideert het JWT van Zitadel, past rate limiting toe en publiceert de OpenAPI-specificatie van de router in een portal.
De milestone liet de keuze tussen Apache APISIX en Gravitee CE open, en het issue laat een korte proef beslissen.

Buiten dit issue vallen de beheerconsole van de gateway, Kubernetes en Flux, Kafka, en het verplaatsen van de bestaande route `api.<domein>/persons`.
De directe route naar de router blijft bestaan, zodat pad A niet verandert (milestone, No-Gos).

## 2. Hoe het nu werkt

- De router serveert `/persons`, `/persons/{id}`, `/organisations` en `/organisations/{id}`, met `Depends(authorize)` op de hele router (code, `projects/hhs-hr/src/api/oeapi.py:182-196`).
- `authorize` valideert RS256, issuer, audience en de rol `hr-reader`, en geeft 401 zonder geldig token (code, `projects/hhs-hr/src/api/auth.py:79-136`).
- De API haalt de sleutels op via `https://auth.${SRDP_DOMAIN}/oauth/v2/keys` en vertrouwt de mkcert-root-CA (code, `deploy/docker/docker-compose.hhs.yml:145-158`).
- Traefik draagt `auth.${SRDP_DOMAIN}` als alias op het netwerk `app`, zodat containers Zitadel via Traefik bereiken (code, `deploy/docker/docker-compose.yml:146-149`).
- De router `hhs-oeapi` stuurt `/persons` en `/organisations` op `api.<domein>` zonder forwardAuth naar de dienst `api` (code, `config/traefik/dynamic/hhs-oeapi.yml:9-12`).
- FastAPI publiceert de specificatie op `/openapi.json`, met ook de platformpaden zoals `/catalog/tables` (gemeten).
- De platformpaden `/catalog/*`, `/dagster/*` en `/token` hebben geen eigen autorisatie en leunen op forwardAuth van de router `api` (code, `src/srdp/api/main.py:1-7`, `:103`, `:151-278`; `config/traefik/dynamic/srdp.yml:59-63`).
- Het mkcert-certificaat dekt `*.<domein>`, dus een nieuwe host krijgt zonder extra stap TLS (code, `Justfile:28`).
- `deploy/secrets.toml` levert elk wachtwoord, en `just docker-secrets` vult het in `deploy/docker/.env` (code, `deploy/secrets.toml:1-3`, `Justfile:137-138`).
- De Beelink laadt een vaste lijst Compose-bestanden, met de HHs-overlay alleen als die bestaat (code, `Justfile:30`).

## 3. De proef

Beide kandidaten draaiden op 2026-12-22 op de Beelink, naast de draaiende stack, op het netwerk `srdp-app` met `http://api:8000` als upstream.
Elke proef gebruikte een token van het serviceaccount `hhs-demo-client` uit `~/.config/srdp-hhs/zitadel-service-accounts.secrets`.

| Meting | APISIX 3.21.0 | Gravitee CE 4.14.17 |
|---|---|---|
| Zonder token | 401 | 401 |
| Kapot token | 401 | 401 |
| Geldig token | 200, byte-gelijk aan de router direct | 200, byte-gelijk aan de router direct |
| Rate limiting | `limit-count`, lokale tellers | beleid `rate-limit` met tellers in PostgreSQL; 5 keer 200, daarna 429 |
| JWT-validatie | `openid-connect` met `bearer_only` en `use_jwks` | JWT-plan met resolver `JWKS_URL` |
| Configuratie | declaratief `apisix.yaml`, zonder etcd | REST-aanroepen op de management-API, opgeslagen in PostgreSQL |
| Developer portal | geen; alleen een losse Swagger UI | portal-UI met catalogus, documentatie, applicaties en abonnementen |
| Geheugen | 645 MiB met 32 workers; minder met een kleiner aantal workers | gateway 535 MiB, management-API 650 MiB, portal 25 MiB, PostgreSQL 80 MiB |
| Omwegen | geen | eigen truststore met de mkcert-CA, `vertx.disableDnsResolver`, `clientIdClaim: client_id` |

Drie omwegen van Gravitee bleken nodig.

- De JVM vertrouwt de mkcert-CA niet, dus de gateway krijgt een truststore met die CA erbij.
- De DNS-resolver van Vert.x zet elke `*.localhost`-naam op loopback, zodat `auth.srdp.localhost` "connection refused" gaf. Met `-Dvertx.disableDnsResolver=true` gebruikt de JVM de resolver van het systeem en de Traefik-alias.
- Het JWT-plan zoekt de client-ID standaard in `azp` en daarna in `aud`. Een Zitadel-token heeft geen `azp`, en `aud` is de project-ID, dus de plan-instelling `clientIdClaim` wijst naar `client_id`.

De standaardconfiguratie van de management-API bevat vier gebruikers met bekende wachtwoorden: `admin`, `user`, `api1` en `application1`.
Een eigen `gravitee.yml` met alleen `admin` en een wachtwoord uit de omgeving sloot die af; daarna gaven `admin:admin`, `user:password` en `api1:api1` 401 (gemeten).

## 4. Keuze

Gravitee CE 4.14.17 wordt de gateway.

Gravitee is de enige kandidaat met een open-source developer portal.
UC2 vraagt API-management: een afnemer vindt de API, leest de specificatie en krijgt een abonnement.
Met APISIX blijft alleen een documentatiepagina over, en abonnementen en applicaties moet een ander product leveren.
Gravitee doet JWT-validatie via JWKS en rate limiting in de CE-editie, en draait op PostgreSQL zonder MongoDB en Elasticsearch.

APISIX viel af omdat het geen developer portal heeft.
Het was lichter en declaratief, en had geen omwegen nodig.
Als de portal later bij een ander product komt, blijft APISIX de betere gateway voor alleen verkeer.

De prijs van Gravitee is ongeveer 1,3 GB geheugen, drie omwegen en configuratie via REST in plaats van een bestand in git.

## 5. Ontwerp

### 5.1 Overlay

Een nieuwe overlay `deploy/docker/docker-compose.pad-d.yml` bevat de diensten van pad D.
Deze issue zet daar vijf diensten in.

| Dienst | Image | Taak |
|---|---|---|
| `gravitee-db` | `postgres:18-alpine`, dezelfde digest als `hr-source` | configuratie en rate-limit-tellers van Gravitee |
| `gravitee-management-api` | `graviteeio/apim-management-api:4.14.17` | beheer-API en portal-API |
| `gravitee-gateway` | `graviteeio/apim-gateway:4.14.17` | het verkeer naar de router |
| `gravitee-portal` | `graviteeio/apim-portal-ui:4.14.17` | de developer portal |
| `gravitee-setup` | `dhi.io/python:3.13`, dezelfde digest als de projectimages | zet de API, het plan, de documentatie en het abonnement klaar |

Elke image is op digest vastgepind, zoals `tests/deploy/test_pinning.py` eist.
De Gravitee-images komen niet van `dhi.io`, net als Traefik, Zitadel en Marquez (code, `deploy/docker/docker-compose.yml:125`, `:185`, `:532`).

Gravitee krijgt een eigen PostgreSQL-container, zoals de HR-bron (code, `deploy/docker/docker-compose.hhs.yml:16-32`).
Zo verandert `srdp-setup` niet, en blijft de gedeelde database buiten pad D.
`gravitee-db` zit alleen op een eigen netwerk `gravitee`.
De management-API en de gateway zitten op `gravitee` en `app`; de portal en de setup alleen op `app`.
Traefik zit alleen op `app` (code, `deploy/docker/docker-compose.yml:146-149`), dus elke dienst met een Traefik-route moet op `app` zitten. *(eigen keuze na spec-review, r1-f1)*

De management-API, de gateway, de portal en de setup krijgen `cap_drop: [ALL]` en `no-new-privileges`.
`gravitee-db` krijgt dat niet, net als `hr-source`: de entrypoint van `postgres` wisselt met `gosu` van gebruiker en heeft daarvoor capabilities nodig (code, `deploy/docker/docker-compose.hhs.yml:16-32`). *(eigen keuze na spec-review, r1-f3)*
De Gravitee-images schrijven in hun eigen mappen onder `/opt`, dus ze krijgen geen `read_only`; de setup wel.

### 5.2 Gateway

De API heet `OEAPI`, met contextpad `/oeapi` en endpoint `http://api:8000`.
`https://gateway.<domein>/oeapi/persons` gaat dus naar `/persons` op de router.

Het plan is een JWT-plan.

- Handtekening RS256, resolver `JWKS_URL` met `https://auth.<domein>/oauth/v2/keys`.
- `clientIdClaim: client_id` (§3).
- `propagateAuthHeader: true`, zodat de router het token zelf nog valideert en de rol `hr-reader` controleert.
- Een flow met het beleid `rate-limit`, 60 aanroepen per minuut per abonnement.
- Een flow die alleen paden onder `/persons` en `/organisations` doorlaat; elk ander pad weigert de gateway met 403 of 404.

De laatste flow is nodig omdat het endpoint de hele app is.
Zonder die flow zou een geldig token via `/oeapi/catalog/*` en `/oeapi/dagster/*` bij de platformpaden komen, die zelf niet autoriseren (§2). *(eigen keuze na spec-review, r1-f2)*
Welk beleid dat doet (bijvoorbeeld `resource-filtering` met een whitelist), kiest de bouwer; de live check in §6 bewijst het.

De gateway leest zijn configuratie en zijn rate-limit-tellers uit `gravitee-db`, met `gravitee_management_type=jdbc`, `gravitee_ratelimit_type=jdbc`, de JDBC-URL, de gebruiker `gravitee` en `GRAVITEE_DB_PASSWORD`. *(r1-f6)*
De reporter naar Elasticsearch staat uit.

Een JWT-plan vraagt een abonnement.
De setup maakt de applicatie `hhs-demo-client` met client-ID `hhs-demo-client`, de gebruikersnaam van het serviceaccount met rol (code, `src/srdp/setup/local_secrets.py:524`), en neemt het abonnement.
Het account `hhs-demo-norole` krijgt geen abonnement, dus de gateway weigert het met 401.

De gateway start met een eigen entrypoint.
Dat kopieert de `cacerts` van de JVM naar `/tmp`, voegt de mkcert-CA toe en start daarna `./bin/gravitee`.
`JAVA_TOOL_OPTIONS` wijst naar die truststore en zet `vertx.disableDnsResolver` (§3).
De truststore houdt zo ook de publieke CA's.

### 5.3 Management-API

`config/gravitee/management-api.yml` vervangt de standaard `gravitee.yml`.
Het bestand bevat alleen de gebruiker `admin`, met `password-encoding-algo: none`, plus de provider `gravitee`.
Het wachtwoord komt uit `GRAVITEE_ADMIN_PASSWORD`, via de omgevingsvariabele `gravitee_security_providers_0_users_0_password`.
`gravitee_jwt_secret` komt uit `GRAVITEE_JWT_SECRET`, zodat de vaste standaardwaarde niet gebruikt wordt.
De rest komt uit omgevingsvariabelen: JDBC naar `gravitee-db`, analytics `none` en de portal-URL `https://portal.<domein>`.

### 5.4 Portal

De portal is openbaar en alleen-lezen: een afnemer ziet de catalogus en de specificatie zonder in te loggen.
De setup zet zelfregistratie in de portal uit.
Achter forwardAuth zetten kan niet zonder de OIDC-redirects van oauth2-proxy uit te breiden, en die komen uit `srdp.yml` (code, `src/srdp/setup/local_secrets.py:479`).

De portal-UI roept de portal-API aan op `https://portal.<domein>/portal/environments/DEFAULT`.
Traefik stuurt alleen `/portal/` op die host naar de management-API.
De beheer-API onder `/management/` krijgt geen route en blijft binnen het Docker-netwerk.

De setup haalt `/openapi.json` van de router, houdt alleen de paden onder `/persons` en `/organisations`, en zet `servers` op `https://gateway.<domein>/oeapi`.
Dat resultaat wordt de gepubliceerde SWAGGER-pagina van de API.
Een nieuwe run werkt de pagina bij, zodat de portal de huidige router volgt.

### 5.5 Traefik

`config/traefik/dynamic/hhs-gateway.yml` krijgt drie routers, zonder forwardAuth en zonder `entryPoints`, zoals `hhs-oeapi`.

| Router | Regel | Dienst |
|---|---|---|
| `gravitee-gateway` | `Host(gateway.<domein>)` | `http://gravitee-gateway:8082` |
| `gravitee-portal` | `Host(portal.<domein>)` | `http://gravitee-portal:8080` |
| `gravitee-portal-api` | `Host(portal.<domein>) && PathPrefix(/portal/)` | `http://gravitee-management-api:8083` |

De gateway valideert het token zelf, en de portal is openbaar (§5.4).

### 5.6 Setup

`scripts/gravitee_setup.py` draait als eenmalige dienst `gravitee-setup`, met alleen de standaardbibliotheek.
Het script wacht tot de management-API antwoordt en tot de router `/openapi.json` geeft, en is idempotent. *(r1-f7)*

1. Zoek de API `OEAPI`; maak hem aan als hij ontbreekt.
2. Zorg voor het JWT-plan met de rate-limit-flow, en publiceer het.
3. Zet de gefilterde specificatie als gepubliceerde SWAGGER-pagina.
4. Zet de API op `PUBLISHED` en `PUBLIC`, start hem en rol hem uit.
5. Zorg voor de applicatie `hhs-demo-client` en zijn abonnement.
6. Zet zelfregistratie in de portal uit.

De pure functies (spec filteren, payloads bouwen) staan los van de HTTP-aanroepen, zodat tests ze offline controleren.

### 5.7 Geheimen

`deploy/secrets.toml` krijgt drie regels voor de Secret `srdp-gravitee`: `db-password`, `admin-password` en `jwt-secret`.
`just docker-secrets` vult dan `GRAVITEE_DB_PASSWORD`, `GRAVITEE_ADMIN_PASSWORD` en `GRAVITEE_JWT_SECRET` in `.env`.
`.env.example` krijgt dezelfde drie regels (test, `tests/setup/test_local_secrets.py:62-66`).
De overlay leest ze met `${VAR:?}`.

`just local-secrets` maakt daardoor ook een Secret `srdp-gravitee` in kind, die de chart niet leest.
`AGENTS.md` eist dat elk geheim uit `deploy/secrets.toml` komt, dus dat lege Secret is de prijs. `DEMO-CHANGES.md` noemt de wijziging. *(r1-f5)*

### 5.8 Recepten en Beelink

- `beelink_compose_files` laadt `docker-compose.pad-d.yml` na de HHs-overlay en vóór de Beelink-overlay, als het bestand bestaat.
  Dat is bewust: de Beelink is de demohost van alle paden, en heeft 124 GB geheugen voor de extra 1,3 GB. Pad A verandert niet, omdat de overlay alleen diensten toevoegt en de route `api.<domein>` laat staan. *(r1-f9)*
- De Beelink-overlay geeft de nieuwe bind-mounts het label `z`.
- `just pad-d-up` en `just pad-d-down` starten en stoppen op de Mac de HHs-stack met de overlay van pad D. `hhs-up` blijft pad A.
- `tests/deploy/test_compose_beelink.py` laadt de overlay ook, en `HHS_REQUIRED_ENV` krijgt de drie nieuwe variabelen.

## 6. Tests en bewijs

Offline:

- `tests/deploy/test_compose_pad_d.py`: de diensten bestaan, elke image is gepind, de routers hebben geen middlewares, `/management/` heeft geen route, de geheimen komen uit `.env`.
- `tests/deploy/test_gravitee_setup.py`: het filter houdt alleen de OEAPI-paden, `servers` wijst naar de gateway, het plan heeft `clientIdClaim`, de rate-limit-flow en de padfilter.
- `tests/deploy/test_compose_pad_d.py` controleert ook dat elke Traefik-dienst van pad D op `app` zit.
- `uv run pytest tests/deploy/test_compose_beelink.py` is groen.

Live op de Beelink, na `just beelink-up`:

- Zonder token geeft `https://gateway.<domein>/oeapi/persons` 401.
- Met een token van `hhs-demo-client` is het antwoord byte-gelijk aan `https://api.<domein>/persons`.
- Met hetzelfde token geeft `https://gateway.<domein>/oeapi/catalog/tables` 403 of 404. *(r1-f2)*
- Meer dan 60 aanroepen binnen een minuut met dat token geven 429. *(r1-f8)*
- De portal-API toont de API `OEAPI` met een SWAGGER-pagina met alleen de OEAPI-paden.
- `https://portal.<domein>/` geeft 200.

## 7. Documentatie

- `docs/demo/api-gateway.md`: de hosts, een aanroep via de gateway en de portal.
- `DEMO-CHANGES.md`: een regel per gewijzigd SRDP-bestand.

## 8. Open voor later

- De beheerconsole van Gravitee, achter SSO.
- De gateway op Kubernetes via Flux, in de productiefase van pad D.
- Een portal-login via Zitadel.
