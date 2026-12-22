# Ontwerp: OpenMetadata als opt-in catalogus (#31)

Issue: #31 (S2, stretch), milestone "Pad A: HR-keten lokaal op Docker Compose".
Status: herzien op 2026-12-22 na de merge van #25 (`c572729`), klaar voor review.

## 1. Doel en afbakening

De demo krijgt een OpenMetadata-server als catalogus naast Marquez.
De catalogus toont de tabellen van de HR-keten, met de lineage van de bron tot platinum.

De maintainer heeft op 2026-12-22 vier besluiten genomen.

1. OpenMetadata draait als opt-in profiel in de bestaande HHs-compose.
2. Dagster stuurt OpenLineage ook naar OpenMetadata, naast Marquez.
3. In de catalogus staan de DuckLake-tabellen en de bron `hr-source` (Postgres).
4. De acceptatie is een smoke-test via REST.

Buiten dit issue vallen eigenaren, glossary, beschrijvingen uit de ODCS-contracten, datakwaliteit, pipeline-entiteiten, SSO binnen OpenMetadata zelf en Kubernetes.
OpenMetadata op pad C, op de clusters van OVHcloud, krijgt een eigen ontwerp in #117.
Een demo-overlay is volgens `AGENTS.md` alleen Compose, dus de chart verandert niet.
ADR 0003 blijft gelden, want Marquez blijft de lineage-backend van het platform en OpenMetadata is een extra ontvanger voor de demo.

## 2. Hoe zeker elke bewering is

De spec gebruikt vier soorten bewijs.
De tekst noemt de soort bij elke bewering over OpenMetadata.

| Label | Betekenis |
|---|---|
| **spike** | Getest op 2026-12-19 met OpenMetadata 2.1.2 en de bridge van SRDP op commit `5512ad0`, op een Mac, zonder Zitadel, Traefik en Dagster-daemon |
| **broncode** | Gelezen in de broncode van de genoemde versie, niet uitgevoerd |
| **docs** | Gelezen in de documentatie, niet uitgevoerd |
| **ongetest** | Eigen ontwerp of verwachting |

De spike-code staat niet in deze repo.
Verwijzingen naar de eigen code hebben de vorm `pad:regel` en gelden voor `168f205`, na de merge van #25.

## 3. Containers

De override `deploy/docker/docker-compose.hhs.yml` krijgt vier diensten met `profiles: [openmetadata]`.
Het profiel volgt het patroon van Garage (`deploy/docker/docker-compose.yml:498-499`).

| Dienst | Image | Rol |
|---|---|---|
| `openmetadata-db` | `postgres:18-alpine` met de digest van `hr-source` (`docker-compose.hhs.yml:17`) | database van OpenMetadata |
| `openmetadata-search` | `docker.elastic.co/elasticsearch/elasticsearch:9.3.0@sha256:4f6bdcb742e892539c6ac49b0dd3e4e182e90218546e8c6a22db378c344acb60` | zoekindex, ook nodig voor de lineage-API |
| `openmetadata-migrate` | gelijk aan de server | eenmalige dienst met `./bootstrap/openmetadata-ops.sh migrate`, met dezelfde variabelen voor database en index als de server |
| `openmetadata` | `docker.io/openmetadata/server:2.1.2@sha256:0a9eebfc52f076373d3e4b2fb7cc9986b638f0ee3d75a2ef532ee3eee2ced515` | server met UI en REST op poort 8585 |

De twee nieuwe digests zijn op 2026-12-22 bij de registries opgevraagd.
Beide images bestaan voor `amd64` en `arm64`, dus voor de Beelink en de Mac.

### Geen ingestion-container

De upstream-compose heeft ook een dienst `ingestion` met Airflow.
Die vervalt, en `PIPELINE_SERVICE_CLIENT_ENABLED` staat op `"false"` (spike).
De ingestion-code valt onder de Collate Community License, terwijl de server Apache-2.0 is (broncode, `ingestion/LICENSE` en `LICENSE` op 2.1.2).
Deze repo gebruikt daarom alleen het server-image en gewone REST-aanroepen.

### Regels voor images

De regel over `dhi.io` in `AGENTS.md` geldt voor runtime-images die SRDP zelf bouwt.
Dit ontwerp bouwt geen image.
De opgehaalde images krijgen een versie en een digest, en `tests/deploy/test_pinning.py:68-78` controleert dat voor elk `docker-compose*.yml`.

### Database en zoekindex

- `openmetadata-db` is een eigen container. Een database in de gedeelde Postgres zou een vaste rij in `srdp.toml` `[setup]` vragen, ook als het profiel uit staat. De verbindingspool van OpenMetadata mag bovendien tot 100 verbindingen groeien (broncode, `conf/openmetadata.yaml`), en de gedeelde Postgres heeft er 200 (`docker-compose.hhs.yml:7`).
- OpenMetadata vraagt PostgreSQL 15 of hoger (docs). De spike gebruikte versie 15, dus versie 18 is ongetest. Faalt de migratie op versie 18, dan pint de bouwer `postgres:15-alpine` op digest.
- `POSTGRES_USER` en `POSTGRES_DB` zijn `openmetadata`. De server krijgt dezelfde waarden via `DB_USER` en `OM_DATABASE`.
- Elasticsearch 9.3.0 is de versie uit de upstream-compose (spike) en de aanbevolen versie (docs).

### Geheugen

De spike mat in rust ongeveer 2,8 GB, met 1,2 GB voor de server, 1,5 GB voor Elasticsearch en 0,1 GB voor Postgres.
De heaps blijven op de upstream-waarde van 1 GB (`OPENMETADATA_HEAP_OPTS` en `ES_JAVA_OPTS`), omdat de meting met die waarden is gedaan.
De bouwer controleert vóór de eerste start dat Docker minstens 3 GB vrij heeft naast de draaiende stack.
De Beelink heeft 124 GiB, waarvan ongeveer 100 GiB vrij (maintainer op #31).

### Netwerk, opslag en hardening

- `openmetadata-db` en `openmetadata-search` staan alleen op een nieuw netwerk `openmetadata`. Elasticsearch draait zonder eigen beveiliging (`xpack.security.enabled=false`, zoals upstream), dus geen andere dienst mag erbij.
- `openmetadata` staat op `openmetadata`, op `app` voor Traefik en op `db` voor Dagster. `dagster-code` staat alleen op `db` (`docker-compose.yml:381-382`), en `dagster-code-hhs` erft dat.
- `openmetadata-migrate` staat ook op `openmetadata`, want het bereikt de database en de index. Server en migratie delen hun variabelen via een YAML-anker. *(own choice after spec review, r1-f5)*
- Database en index krijgen elk een named volume. Het volume van de database komt op `/var/lib/postgresql`, zoals bij `hr-source` (`docker-compose.hhs.yml:28`), want `postgres:18` gebruikt die indeling.
- Geen dienst publiceert een hostpoort.
- `openmetadata` en `openmetadata-migrate` draaien als `65532` (broncode, `Dockerfile`) en krijgen `cap_drop: [ALL]` en `no-new-privileges:true`. `openmetadata-search` krijgt `no-new-privileges:true`. Dat is ongetest. `read_only` vervalt, omdat de server naar `/opt/openmetadata/logs` schrijft.
- De healthchecks volgen upstream. De server gebruikt `http://localhost:8586/healthcheck`.
- Geen bestaande dienst krijgt een `depends_on` op een OpenMetadata-dienst.

## 4. Aan- en uitzetten

Twee regels in `deploy/docker/.env` zetten OpenMetadata aan.

```text
COMPOSE_PROFILES=openmetadata
OPENMETADATA_ENABLED=true
```

Het profiel start de containers.
`openmetadata` komt bij de profielen die de stack al heeft, gescheiden door een komma. De Beelink-stack heeft nu geen profiel, want hij gebruikt lokale opslag en geen Garage.
`OPENMETADATA_ENABLED` zet de tweede sensor in Dagster aan, want een container kan niet zien welk profiel actief is.
SRDP doet hetzelfde met `SETUP_GARAGE_ENABLED` (`docker-compose.yml:93-98`).

### Volgorde bij het aanzetten

De sensor gaat pas aan als de setup het standaardwachtwoord heeft vervangen.
Anders logt de sensor bij elke run in met het nieuwe wachtwoord, terwijl OpenMetadata nog `admin` heeft.
Elke poging telt als mislukte login, en na een paar pogingen blokkeert OpenMetadata het account (§8).
*(own choice after spec review, r1-f1)*

1. `just hhs-openmetadata-env` zet het profiel aan en vult de drie secrets uit §8 aan in `.env`. `OPENMETADATA_ENABLED` blijft `false`.
2. De stack start opnieuw, en de keten draait minstens één keer, zodat de tabellen bestaan.
3. `just hhs-openmetadata-setup` vervangt het wachtwoord en vult de catalogus (§7).
4. `just hhs-openmetadata-env sensor=on` zet `OPENMETADATA_ENABLED=true`, en de stack start opnieuw, zodat `dagster-code-hhs` de sensor laadt.

`hhs-openmetadata-env` is een recept op de host en geen handwerk in `.env`.
Het schrijft met `set_env` uit `src/srdp/setup/local_secrets.py:202`, zoals `ensure_compose_hhs` dat doet voor `SRDP_PROJECT_ID` (`:717-720`).
Het maakt alleen een secret dat nog ontbreekt, en het schrijft de secrets ook naar `~/.config/srdp-hhs/openmetadata.secrets` (§8).
`just hhs-openmetadata-env off` haalt het profiel en de sensor weer weg.
Op de Beelink draaien alle drie de recepten met `just beelink-run`, want daar mag niemand de `.env` van de eigenaar-clone met de hand wijzigen (`docs/demo/beelink-runbook.md:63-64`).
*(own choice after spec review, r1-f2)*

`dagster-code-hhs` krijgt drie variabelen.

| Variabele | Waarde |
|---|---|
| `OPENMETADATA_ENABLED` | `${OPENMETADATA_ENABLED:-false}` |
| `OPENMETADATA_URL` | `http://openmetadata:8585` |
| `OPENMETADATA_ADMIN_PASSWORD` | `${OPENMETADATA_ADMIN_PASSWORD:-}` |

De secrets krijgen in Compose de vorm `${NAAM:-}`.
Met `:?` zou de hele stack niet meer starten zonder het profiel, omdat Compose ook inactieve diensten interpoleert.
Een settings-validator weigert een leeg wachtwoord als `OPENMETADATA_ENABLED` op `true` staat.

Wie OpenMetadata uitzet, stopt eerst de stack en draait dan `just hhs-openmetadata-env off`.
In de omgekeerde volgorde kunnen de OpenMetadata-containers blijven draaien, omdat Compose een inactief profiel overslaat (ongetest).

## 5. Lineage naar twee ontvangers

### Een eigen sensor per ontvanger

`hhs-hr` krijgt een tweede run-status-sensor, `hhs_hr_openmetadata_sensor`, naast de Marquez-sensor `hhs_hr_openlineage_sensor`.
Die komt uit `make_lineage_sensor` en leest `MARQUEZ_URL` via `LineageSettings` (`projects/hhs-hr/src/etl/lineage.py:21-26` en `:46-69`).
De sensor staat alleen in de definitions als `OPENMETADATA_ENABLED` op `true` staat.
De Marquez-sensor verandert niet.

```text
geslaagde run ─┬─ hhs_hr_openlineage_sensor ───► marquez:5000
               └─ hhs_hr_openmetadata_sensor ──► openmetadata:8585
```

Elke sensor heeft een eigen tick, cursor en foutmelding, dus een fout bij OpenMetadata raakt de Marquez-lineage niet.

| Situatie | Gevolg |
|---|---|
| `OPENMETADATA_ENABLED=false` | De tweede sensor bestaat niet. Alles werkt zoals nu. |
| Sensor aan, server uit of nog niet klaar | De tick van de tweede sensor faalt zichtbaar. De run blijft geslaagd en Marquez krijgt zijn events. |
| Server weer bereikbaar | Dagster 1.13.20 schuift de cursor ook na een fout door (broncode, `run_status_sensor_definition.py`), dus de gemiste run komt niet terug. De volgende run van het schema, elke tien minuten (`orchestration.py:29`), stuurt de hele keten opnieuw. |

Het alternatief is de `CompositeTransport` van `openlineage-python`.
Die slikt met `continue_on_failure=True` ook een fout van Marquez in zodra OpenMetadata wel slaagt (broncode, versie 1.55.0).
Met `False` stopt hij bij de eerste fout.
Beide gedragingen breken de eis dat een Marquez-fout zichtbaar is en een OpenMetadata-fout Marquez niet raakt.

### Wijzigingen in de bridge

`src/srdp/lineage/openlineage_bridge.py` krijgt twee kleine wijzigingen, elk met een rij in `DEMO-CHANGES.md`.

1. De lus op `:143-183` bouwt en verstuurt de events nu in één functie. Het bouwen gaat naar `build_run_events(dagster_run, instance, repository_def) -> list[RunEvent]`. `emit_openlineage_events` houdt zijn signatuur en verstuurt de events van die functie naar Marquez.
   De functie heeft twee aanroepers, `projects/cbs-example/src/etl/sensors.py` en `projects/hhs-hr/src/etl/lineage.py:62`, en die veranderen niet.
2. `eventTime` eindigt op `Z`. De bridge schrijft nu `+00:00` (`:174`), en OpenMetadata weigert dat met HTTP 400 (spike). `Z` is dezelfde tijd in ISO 8601. De bouwer controleert op de draaiende stack dat Marquez het accepteert.

### Versturen

De tweede sensor haalt de events op met `build_run_events` en stuurt ze in één verzoek naar `POST /api/v1/openlineage/lineage/batch`.
De sensor logt de samenvatting uit het antwoord.
De tick faalt als het antwoord `failedEvents` of `unresolvedDatasets` bevat.
`unresolvedJobs` telt niet als fout, omdat OpenMetadata nooit pipelines maakt uit OpenLineage-events (spike en broncode).
De lijnen tussen tabellen krijgen daardoor geen verwijzing naar een Dagster-job.

De spike gebruikte het losse endpoint `/lineage`.
Het batch-endpoint is alleen in de broncode gelezen.
De batch geeft één antwoord met alle onopgeloste namen, en één fout houdt de andere events niet tegen.

## 6. Hoe een event bij een tabel komt

De bridge noemt elke dataset met namespace `ducklake` en naam `ducklake.<schema>.<tabel>` (`openlineage_bridge.py:51`, `:158-170` en `src/srdp/io/ducklake.py:491`).
OpenMetadata zoekt een tabel op `<service>.<database>.<schema>.<tabel>`.
De instelling `openLineageSettings` koppelt de namespace aan de service (spike).

| Bron | Naam in OpenMetadata |
|---|---|
| Event `ducklake` en `ducklake.gold.hr_contract` | `srdp_ducklake.ducklake.gold.hr_contract` |
| Brontabel `contract` in `hr-source` | `hr_source.hr.public.contract` |

De inhoud van de instelling is als volgt.

| Veld | Waarde |
|---|---|
| `enabled` | `true` |
| `autoCreateEntities` | `true` |
| `namespaceToServiceMapping` | `{"ducklake": "srdp_ducklake"}` |
| `defaultPipelineService` | `openlineage` |

OpenMetadata kan een ontbrekende tabel zelf maken, maar alleen als het event inputs, outputs en een schema-facet heeft (spike en broncode).
Dat is voor deze keten niet genoeg.
De bronslaag heeft geen upstream in Dagster.
Haar materialisatie draagt `dlt_load_ids` en `dagster/column_schema` (`projects/hhs-hr/src/etl/ingest.py:198-201`), dus de bridge geeft het event wel een output (`openlineage_bridge.py:155-166`).
Het event heeft geen inputs, en OpenMetadata slaat een event zonder inputs over (broncode, `OpenLineageMapper`).
Brons moet daarom al in de catalogus staan voordat zilver ernaar kan verwijzen.

Kolomlineage komt mee als het input-veld dezelfde naam heeft als de input-dataset (broncode, `OpenLineageMapper`).
Sinds #25 is dat zo, want het input-veld krijgt zijn naam van `asset_key_path_to_table_ref` (`openlineage_bridge.py:96-100`).
Dit issue eist geen kolomlineage.

## 7. De catalogus vullen

OpenMetadata 2.1.2 heeft geen DuckLake-connector (broncode, `databaseService.json`).
Een klein commando registreert de tabellen daarom via REST.

`just hhs-openmetadata-setup` draait `python -m etl.openmetadata_setup` in `dagster-code-hhs`, zoals `hhs-check-orchestration` dat doet (`Justfile:184-185`).
Die container kan zowel bij DuckLake als bij de bron.
Het commando doet deze stappen in volgorde.

1. Het logt in en vervangt zo nodig het standaardwachtwoord (§8).
2. Het maakt de services `srdp_ducklake` en `hr_source`, allebei van het type `CustomDatabase`. De spike gebruikte dat type voor `srdp_ducklake`. OpenMetadata krijgt geen wachtwoord van een bron.
3. Het zet `openLineageSettings` (§6).
4. Het maakt de databases en schema's, en registreert elke DuckLake-tabel met haar kolommen uit `information_schema.columns`. De verbinding komt van `setup_ducklake` (`src/srdp/io/ducklake.py:317`). Tabellen van dlt zelf, met een naam die begint met `_dlt_`, vallen af.
5. Het registreert de drie tabellen uit `seed.source.TABLES` (`projects/hhs-hr/src/seed/source.py:16`) op dezelfde manier uit `hr-source`.
6. Het legt met `PUT /api/v1/lineage` drie lijnen, van elke brontabel naar `bronze.hr_<tabel>`. OpenLineage levert die niet, omdat brons geen upstream in Dagster heeft.

Elke schrijfactie op een entiteit is een `PUT`, zodat het commando opnieuw mag draaien.
Een onbekend kolomtype wordt `UNKNOWN`.
Een `VARCHAR` zonder lengte wordt `STRING`, net als in de eigen mapper van OpenMetadata (broncode).

Het commando draait één keer na de eerste geslaagde run van de keten, en opnieuw na een wijziging in kolommen.
Ontbreekt een bronstabel nog, dan stopt het met een melding die de tabel noemt.
Een nieuwe tabel in zilver, goud of platinum verschijnt vanzelf via `autoCreateEntities`, bij het eerste event met inputs en een schema.
Vóór de setup staat de sensor nog uit (§4), dus er is geen tick die faalt op een ontbrekende koppeling of op het standaardwachtwoord.

### Code

| Bestand | Inhoud |
|---|---|
| `projects/hhs-hr/src/etl/openmetadata.py` | `OpenMetadataSettings` (`env_prefix="OPENMETADATA_"`), een kleine REST-client op `urllib` en `make_openmetadata_sensor(settings)` |
| `projects/hhs-hr/src/etl/openmetadata_setup.py` | tabellen lezen, naar verzoeken omzetten en versturen |
| `projects/hhs-hr/src/etl/openmetadata_check.py` | de smoke-test uit §10 |
| `projects/hhs-hr/src/etl/definitions.py` | de sensor toevoegen als de instelling aan staat |

`urllib` volstaat en geeft geen nieuwe dependency, want `src/srdp/setup/local_secrets.py:319-326` gebruikt het ook voor REST.
Het omzetten van kolommen naar verzoeken is een pure functie, zodat een test geen server nodig heeft.

## 8. Authenticatie en secrets

OpenMetadata gebruikt zijn eigen basic-login.
De eerste start maakt `admin@open-metadata.org` met het wachtwoord `admin` (broncode, `UserUtil.java`), en er is geen variabele om dat vooraf te zetten.

Het setup-commando logt eerst in met `OPENMETADATA_ADMIN_PASSWORD`.
Lukt dat niet, dan logt het één keer in met het standaardwachtwoord en vervangt het dat via `PUT /api/v1/users/changePassword`.
Meer pogingen doet het niet, omdat OpenMetadata een account na te veel mislukte logins tijdelijk blokkeert (broncode).

De sensor en de smoke-test loggen bij elke uitvoering in op `POST /api/v1/users/login` en gebruiken het kortlevende token uit het antwoord.
Daarmee hoeft geen bot-token in `.env` te staan en hoeft `dagster-code-hhs` niet opnieuw te starten nadat OpenMetadata een token heeft gemaakt.
Zelf-registratie staat uit met `AUTHENTICATION_ENABLE_SELF_SIGNUP: "false"`.

| Secret in `deploy/docker/.env` | Eis |
|---|---|
| `OPENMETADATA_DB_PASSWORD` | willekeurig, minstens 24 tekens |
| `OPENMETADATA_ADMIN_PASSWORD` | 8 tot 56 tekens met een hoofdletter, kleine letter, cijfer en leesteken (broncode, `PasswordUtil.java`) |
| `OPENMETADATA_FERNET_KEY` | 32 willekeurige bytes in base64, als vervanging van de publieke standaardsleutel |

`just hhs-openmetadata-env` maakt de drie secrets (§4) en bewaart ze ook in `~/.config/srdp-hhs/openmetadata.secrets` met mode 600, met `OPENMETADATA_ADMIN_EMAIL` naast het wachtwoord.
Ze komen niet in `deploy/secrets.toml`, omdat dat bestand ook de Kubernetes-secrets van het platform maakt.
`HR_SOURCE_PASSWORD` staat er ook niet in.

Het image bevat een vaste, publiek bekende sleutel waarmee de server zijn tokens ondertekent (broncode, `conf/openmetadata.yaml`).
Wie de server kan bereiken, kan daarmee zelf een admin-token maken.
De demo accepteert dat, omdat de route achter de SRDP-login zit, de Beelink alleen op loopback luistert en de data synthetisch is.
Voor een publieke URL moet eerst een eigen RSA-sleutel in de container komen.

## 9. Route en login

De UI komt op `https://openmetadata.<domein>`, dus lokaal `https://openmetadata.srdp.localhost`.
Het mkcert-certificaat heeft een wildcard voor het domein (`Justfile:25-27`).

Een nieuw bestand `config/traefik/dynamic/hhs-openmetadata.yml` krijgt drie routers en één service.

| Router | Regel | Middleware |
|---|---|---|
| `oauth2-proxy-openmetadata` | host en `PathPrefix(/oauth2/)` | geen, service `oauth2-proxy` |
| `openmetadata` | host | `zitadel-errors` en `zitadel-auth` |
| `openmetadata-api` | host en `PathPrefix(/api/)` | alleen `zitadel-auth` |

De aparte API-router is nodig omdat `zitadel-errors` elke 401 of 403 vervangt door de loginpagina (`config/traefik/dynamic/srdp.yml:160-169`).
OpenMetadata geeft zelf ook 401 bij een verlopen token, en de UI moet dat antwoord zien.
DuckDB UI heeft om dezelfde reden een eigen router (`srdp.yml:70-85`).

De gebruiker logt twee keer in, eerst bij Zitadel en daarna bij OpenMetadata met het admin-account.
De UI stuurt een eigen Bearer-token mee, en oauth2-proxy staat op `--skip-jwt-bearer-tokens=true` (`docker-compose.yml:272`).
Een token dat oauth2-proxy niet kent, leidt in v7.13.0 standaard tot de gewone cookiecontrole (broncode, `jwt_session.go`).
De combinatie in de browser is ongetest.

### Callback in Zitadel

Zitadel accepteert alleen callbacks die `just docker-oidc` heeft geregistreerd.
Dat recept leest de hosts uit de router `oauth2-proxy` in `srdp.yml` alleen (`src/srdp/setup/local_secrets.py:90`, `:479-486` en `:509`).
De host daar toevoegen kan niet, want `tests/deploy/test_chart.py:1275-1281` eist dat die lijst gelijk is aan de hosts van de chart.

`ensure_compose_oidc` voegt daarom ook de hosts toe van elke router waarvan de naam begint met `oauth2-proxy-`, in de andere bestanden in `config/traefik/dynamic/`.
`compose_gated_hosts` zelf verandert niet.
Na de eerste start draait de bouwer één keer `just docker-oidc`, of `just beelink-oidc` op de Beelink.
Bestaande callbacks blijven staan (`local_secrets.py:372-388`).

`traefik` mount het routebestand altijd, ook als het profiel uit staat.
De mount komt in `docker-compose.hhs.yml` naast die van `hhs-login.yml` en `hhs-oeapi.yml` (`:85-87`).
`hhs-oeapi.yml` is ook het voorbeeld voor de vorm van het nieuwe routebestand.
De host geeft dan een foutpagina van Traefik (502), wat `srdp.yml:17-19` voor een gestopte dienst al beschrijft.

## 10. Beelink onder rootless Podman

`docker-compose.beelink.yml` krijgt één regel, de mount van `hhs-openmetadata.yml` met `ro,z` bij `traefik`, naast de bestaande regels voor `hhs-login.yml` en `hhs-oeapi.yml` (`:30-31`).
De rest van het ontwerp vermijdt de bekende problemen.

- De vier diensten gebruiken named volumes en geen bind-mounts, dus SELinux vraagt geen label.
- Er is geen `tmpfs` met `uid=` of `gid=`, en geen dienst draait als `SRDP_UID`.
- Er is geen hostpoort.
- Elasticsearch draait met `discovery.type=single-node`. De bootstrap-checks, waaronder `vm.max_map_count`, geven dan alleen een waarschuwing (docs).

De lease uit de [spec van #72](2026-12-22-issue-72-gedeelde-compose-stack-design.md) bestaat sinds `07b44ab`, dus de setup en de check draaien op de Beelink met `just beelink-run hhs-openmetadata-setup` en `just beelink-run hhs-check-openmetadata`.
Voor AC5 stopt en start `just beelink-run hhs-openmetadata-stop` en `hhs-openmetadata-start` alleen de dienst `openmetadata`, met `docker compose stop` en `start`. *(own choice after spec review, r1-f2)*
`_recipe_allowed` laat elk recept met `hhs-` toe, behalve `hhs-up`, `hhs-down` en `hhs-zitadel` (`scripts/beelink_stack.py:31` en `:783-785`).
`just beelink-run hhs-openmetadata-env` schrijft de regels uit §4 in de `.env` van de stack-eigenaar.

Het starten onder rootless Podman is ongetest.

De bestaande tests renderen zonder profiel en zien de nieuwe diensten dus niet.
Een nieuw testbestand rendert daarom met het profiel `openmetadata` (§11).

## 11. Testen en acceptatiecriteria

Het issue heeft nog geen acceptatiecriteria.
Dit voorstel vervangt de lege sectie.

- [ ] **AC1, opt-in.** Zonder het profiel en zonder `OPENMETADATA_*` in `.env` rendert de HHs-compose zonder OpenMetadata-diensten, en de definitions van `hhs-hr` bevatten de tweede sensor niet.
- [ ] **AC2, server.** Met het profiel eindigt `openmetadata-migrate` met code 0 en is `openmetadata` healthy.
- [ ] **AC3, catalogus.** Na `just hhs-openmetadata-setup` staan de drie tabellen van `hr_source` en alle tabellen van de `hhs-hr`-assets in OpenMetadata. Een tweede uitvoering eindigt ook met code 0.
- [ ] **AC4, lineage.** Na de setup, het aanzetten van de sensor en daarna één geslaagde run eindigt `just hhs-check-openmetadata` met code 0. Het commando meldt minstens één upstream-lijn naar `srdp_ducklake.ducklake.platinum.fte_per_ou`.
- [ ] **AC5, isolatie.** Met de sensor aan en `openmetadata` gestopt met `just hhs-openmetadata-stop` slaagt een run, faalt alleen de tick van `hhs_hr_openmetadata_sensor` en slaagt de tick van de Marquez-sensor.
- [ ] **AC6, toegang.** Zonder SRDP-login stuurt `https://openmetadata.<domein>/` door naar de login. Na de setup weigert OpenMetadata het wachtwoord `admin`.
- [ ] **AC7, Beelink.** `uv run pytest tests/deploy/test_compose_beelink.py` is groen, en de rendertests hieronder zijn groen met het profiel aan.

De smoke-test in `just hhs-check-openmetadata` draait `python -m etl.openmetadata_check` in `dagster-code-hhs`.
Hij logt in, leest `/api/v1/system/version`, zoekt de tabellen op naam op en leest `/api/v1/lineage/getLineage` voor `platinum.fte_per_ou`.
Het setup-commando legt alleen lijnen naar brons, dus een lijn naar platinum bewijst dat een OpenLineage-event is aangekomen.
Bij een ontbrekende tabel of lijn schrijft hij een regel `MISSING:` en eindigt hij met code 1.

De offline tests in CI zijn klein.

| Test | Bewijst |
|---|---|
| `tests/deploy/test_compose_openmetadata.py` | AC1 voor Compose, geen hostpoorten, db en index alleen op het eigen netwerk, en op de Beelink-lijst het label `z`, geen `uid=` en geen `SRDP_UID` |
| `tests/lineage/` | `build_run_events` geeft `eventTime` met `Z`, en `emit_openlineage_events` verstuurt dezelfde events |
| `tests/projects/hhs_hr/etl/test_openmetadata*.py` | AC1 voor Dagster, de omzetting van kolommen, de fout bij `failedEvents` en `unresolvedDatasets`, en de exitcodes van de check |
| `tests/setup/test_local_secrets.py` | de extra host krijgt een callback, en de lijst uit `srdp.yml` blijft gelijk |

AC2 tot en met AC6 vragen een draaiende stack en zijn handmatig bewijs in de PR, met doel, versie en verse installatie of upgrade.

## 12. Bestanden en `DEMO-CHANGES.md`

Nieuw zijn `config/traefik/dynamic/hhs-openmetadata.yml`, de drie Python-modules uit §7 en de tests uit §11.
Gewijzigd worden `deploy/docker/docker-compose.hhs.yml`, `deploy/docker/docker-compose.beelink.yml`, `projects/hhs-hr/src/etl/definitions.py`, `src/srdp/lineage/openlineage_bridge.py`, `src/srdp/setup/local_secrets.py` en `Justfile`.
`local_secrets.py` krijgt naast de callback-hosts (§9) ook de functie achter `hhs-openmetadata-env` (§4), naast `ensure_compose_hhs`.
De `Justfile` krijgt de recepten `hhs-openmetadata-env`, `hhs-openmetadata-setup`, `hhs-check-openmetadata`, `hhs-openmetadata-stop` en `hhs-openmetadata-start`.
Elke wijziging aan een SRDP-bestand krijgt een rij in `DEMO-CHANGES.md`.
De regel over `Z` is een kandidaat voor upstream.

`docs/reference/srdp.md` krijgt een korte sectie met aanzetten, setup, check en uitzetten.
`docs/demo/beelink-runbook.md` noemt het profiel en `openmetadata-migrate` als eenmalige dienst.

## 13. Risico's

- **Geheugen.** De volledige stack met OpenMetadata is nooit samen gemeten. Past het niet, dan is de eerste stap een kleinere heap voor Elasticsearch, en die is ongetest.
- **Verouderde tabellen.** OpenMetadata werkt kolommen van een bestaande tabel niet bij uit een event. Het setup-commando opnieuw draaien lost dat op.
- **Licentie van Elasticsearch.** De standaarddistributie van Elasticsearch valt volgens Elastic onder de Elastic License 2.0. Voor een lokale demo is dat werkbaar. Voor een open-source-eis is OpenSearch 3.4 of hoger de vervanger, want OpenMetadata ondersteunt die ook (docs, ongetest).

## 14. Zelf gekozen

| Keuze | Reden |
|---|---|
| Geen ingestion-container | Hij is niet nodig en valt onder een andere licentie dan de server. |
| Eigen Postgres-container | Het profiel laat zo geen sporen na in `srdp.toml` en belast de gedeelde Postgres niet. |
| Elasticsearch 9.3.0 en geen OpenSearch | De spike is met Elasticsearch gedaan en het is de standaard van upstream. |
| Aparte sensor en geen composite transport | De ontvangers raken elkaars fouten niet. |
| Batch-endpoint | Eén antwoord noemt alle datasets die niet gevonden zijn. |
| Tabellen registreren met een eigen commando | Er is geen DuckLake-connector, en brons komt niet uit de events. |
| Alle DuckLake-tabellen behalve `_dlt_*` | Eén regel zonder lijst die iemand moet bijhouden. |
| Vaste lijnen van bron naar brons | De lineage is dan compleet zonder een nep-upstream in Dagster. |
| Basic-login achter de SRDP-login | OIDC tussen OpenMetadata en Zitadel vraagt een extra client en vertrouwen in het lokale certificaat, en voegt niets toe aan de acceptatie. |
| Dagster logt in als admin | Een eigen rol met minder rechten is veiliger, maar vraagt extra gebruikers- en policybeheer. OpenMetadata bevat hier alleen metadata van synthetische data. |
| Smoke-test buiten CI | Het besluit vraagt een smoke-test, en CI heeft geen draaiende stack. |

## 15. Open vragen

Geen.
