# Ontwerp: UC3 eind-tot-eind in Camel (#98)

Issue: #98 (D5, milestone Pad D).
Basis: `origin/main` op `727b559`.
Herzien op 2026-12-22: Camel meldt een levering met een event op Kafka, en spreekt de Dagster-webserver niet aan (besluit bij #104).
Herzien op 2026-12-23 na spec-review: #30, #95, #96, #97, #102 en #103 staan op `main`, en deze spec bouwt op wat zij opleverden *(eigen keuze na spec-review, r1-f1)*.
Vaste contracten: het CloudEvent van #30, de OEAPI-router achter de gateway van #97, de Gold-ODS van #96 en de instellingen uit de spike van #95.
De resterende open punten staan in §16.

Elke bewering heeft een bron.
"Code" verwijst naar een bestand met regelnummer, "docs" naar een link, "gemeten" naar §14 en "besluit" naar een keuze van de maintainer op 2026-12-22.
Een bestand van Dagster verwijst naar versie 1.13.20 uit `uv.lock`.

## 1. Doel en afbakening

Een HR-afnemer krijgt de gewijzigde medewerkers als CSV-bestand op zijn SFTP-server, zonder handwerk, zodra Gold is vernieuwd.
De demo laat zien dat de integratielaag op twee punten aan het dataplatform koppelt, namelijk een event en een API.
De integratielaag leest geen Bronze en schrijft niets in het lakehouse (issue #98).

De keten is als volgt.

1. Dagster publiceert een CloudEvent na een geslaagde run met Gold (#30).
2. Camel leest het event van Kafka.
3. Camel vraagt de gewijzigde medewerkers op bij de OEAPI-router, via de gateway (#97), met `changed_since`. De router leest de actuele stand uit de Gold-ODS (#96).
4. Camel zet het antwoord om naar CSV en schrijft het bestand met `sftp` naar een SFTP-ontvanger in de Compose-stack.
5. Een fout gaat na een aantal retries naar een dead-letter-topic. Een replay levert het bericht na herstel alsnog af.
6. Na een levering publiceert Camel een leverevent op Kafka. Een sensor in Dagster leest dat event en meldt een externe asset-materialisatie. Een tweede sensor stuurt daarna OpenLineage naar Marquez, zodat Marquez de keten van Gold via de API naar de CSV toont.

De maintainer besliste op 2026-12-22 vier punten (besluit).

- De replay is een eenmalige container die een `just`-recept start (§8).
- Een sensor leidt de API-stap in Marquez af uit de asset-graaf, en Camel meldt alleen de levering (§10).
- De CSV heeft één rij per persoon (§6.5).
- Camel meldt een levering met een CloudEvent op Kafka, en een sensor aan de datakant meldt de materialisatie. De integratielaag koppelt zo alleen via events en de API aan het dataplatform, en heeft geen pad naar de Dagster-webserver (§10.2, besluit bij #104).

Buiten dit issue vallen de SOAP-koppeling (#103), Debezium (#102), de gateway zelf (#97), productie op Kubernetes (#105), een beheerconsole en een CSV per contract.

## 2. Wat er al is

### 2.1 Event (#30)

- Het topic is `srdp.gold.materialized`, met één partitie en de asset key als Kafka-key (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:85-97`).
- Het event volgt CloudEvents in binary mode. De headers zijn `ce_specversion`, `ce_id`, `ce_source`, `ce_type`, `ce_time`, `ce_subject` en `content-type` (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:105-116`).
- `ce_id` is `<run_id>:<asset key>`, en `ce_subject` is de asset key, zoals `gold/hr_employee` (code, idem `:111-115`).
- De value bevat `max_modified_at`, de hoogste `modified_at` van de tabel na de run. De spec beschrijft precies het gebruik in #98: een afnemer bewaart de waarde, vraagt de volgende keer `changed_since=<bewaarde waarde>` en bewaart dan de nieuwe waarde (code, idem `:148-156`).
- Elke run publiceert drie events, één per goudtabel, ook als er niets veranderde (code, idem `:18`, `:508`).
- Kafka ontdubbelt niet. Een afnemer met neveneffecten ontdubbelt zelf op `ce_id` (code, idem `:345-356`).
- Camel krijgt een eigen principal en eigen ACL's in het init-script van Kafka (code, idem `:579`).
- #30 is gebouwd. Het event komt uit `projects/hhs-hr/src/etl/events.py` (`ce_id` op `:120`) en de sensor `hhs_hr_gold_event_sensor` uit `projects/hhs-hr/src/etl/event_sensor.py:30` (code).
- Kafka draait in `deploy/docker/docker-compose.hhs.yml:111-164`. De JAAS-regel van de listener `INTERNAL` noemt alle principals, ook die van pad D: `cdc-connect`, `cdc-reader` en `camel-soap` (code, idem `:132-140`).
- `deploy/docker/hhs-kafka-init.sh` maakt alle topics en ACL's, ook die van pad D (code, `deploy/docker/hhs-kafka-init.sh`, de blokken "Pad D" en "SOAP integration (#103)").

### 2.2 OEAPI-router (#108) en de gateway (#97)

- `GET /persons` accepteert `affiliations`, `changed_since`, `pageSize` en `pageNumber` (code, `projects/hhs-hr/src/api/oeapi.py:197-210`).
- `changed_since` is inclusief, want de query gebruikt `modified_at >= %(since)s` (code, `projects/hhs-hr/src/api/oeapi.py:39`).
- De paginagroottes zijn 10, 20, 50, 100 en 250, en het antwoord heeft `hasNextPage` (code, `projects/hhs-hr/src/api/oeapi.py:29`).
- Elke route vraagt een JWT met de rol `hr-reader`. Zonder token geeft de router 401, zonder rol 403 en zonder JWKS-bron 503 (code, `projects/hhs-hr/src/api/auth.py`).
- Een `Person` heeft `personId`, `primaryCode`, `givenName`, `surnamePrefix`, `surname`, `displayName` en `ext.x-ceda-hr.fte` (code, `projects/hhs-hr/src/api/models.py`). `primaryCode.code` is het medewerkernummer (code, `projects/hhs-hr/src/api/mapping.py`).
- De router leest uit de Gold-ODS met `OdsReader` (code, `projects/hhs-hr/src/api/app.py:7-14`).
- Traefik stuurt `api.<domein>` met `/persons` naar de API zonder forwardAuth (code, `config/traefik/dynamic/hhs-oeapi.yml`).
- De gateway van #97 is Gravitee APIM in de overlay van pad D. De dienst `gravitee-gateway` luistert op poort 8082 en zit op de netwerken `app` en `gravitee` (code, `deploy/docker/docker-compose.pad-d.yml:63-99`, `config/traefik/dynamic/hhs-gateway.yml:22`).
- Versie 2 van de OEAPI staat op de gateway onder `/v2/oeapi`, dus `/v2/oeapi/persons` (docs, `docs/demo/api-gateway.md:13`).
- Het JWT-plan van de gateway laat alleen een `client_id` met een abonnement door. `gravitee_setup.py` abonneert alleen `hhs-demo-client` (code, `scripts/gravitee_setup.py:31`, `:395-412`). Een token zonder abonnement krijgt 401 van de gateway (docs, `docs/demo/api-gateway.md:44`).
- Het plan begrenst op 60 aanvragen per minuut (code, `scripts/gravitee_setup.py:32`).

### 2.3 Gold en de seed

- `hr_employee.modified_at` is de hoogste wijziging van de persoon of van een van zijn contracten (code, `projects/hhs-hr/src/etl/gold.py:315-324`).
- `seed mutate-fte` zet de fte van contract `100042-1` op 1,0 en `mutatiedatum` op `now()` (code, `projects/hhs-hr/src/seed/source.py:94-109`). De medewerker van dat contract komt dus mee met `changed_since`.
- De ketenjob selecteert `AssetSelection.all()` zonder de freshness checks en zonder de groep van CDC (code, `projects/hhs-hr/src/etl/orchestration.py:26-31`). `AssetSelection.all()` neemt geen externe assets mee (code, `dagster/_core/definitions/asset_selection.py:110-116`, `:643-644`). Een externe asset verandert de ketenjob dus niet.

### 2.4 Lineage

- De OpenLineage-bridge van SRDP zet elke materialisatie van een run om in een `RunEvent` (code, `src/srdp/lineage/openlineage_bridge.py:122-183`).
- De bridge leest de materialisaties met `get_records_for_run` (code, idem `:138-141`). De datasets heten altijd `ducklake` plus de tabelnaam uit de asset key (code, idem `:51`, `:158-170`).
- De bridge maakt alleen een output-dataset als de materialisatie `dagster/row_count` of `dagster/column_schema` heeft (code, idem `:155`).
- De sensor van `hhs-hr` is een run-status-sensor op `SUCCESS` (code, `projects/hhs-hr/src/etl/lineage.py:56-58`).
- `just hhs-check-lineage` verwacht elke asset key als job, en elke asset key behalve die van de ODS als dataset in `ducklake` (code, `projects/hhs-hr/src/etl/lineage_check.py:21-22`, `:45-79`). `ods_asset_keys` vindt de ODS-asset aan zijn IO manager.
- `openmetadata_check.expected_tables` verwacht elke asset key behalve die van de ODS als tabel in de catalogus van #31 (code, `projects/hhs-hr/src/etl/openmetadata_check.py:67-80`).
- Marquez 0.51.1 draait op de netwerken `app` en `db` (code, `deploy/docker/docker-compose.yml:526-549`).

### 2.5 Externe materialisaties in Dagster

- Een sensor kan een `SensorResult` met `asset_events` teruggeven. Dat veld neemt `AssetMaterialization`, `AssetObservation` en `AssetCheckEvaluation` aan (code, `dagster/_core/definitions/sensor_definition.py:1207`, `:1221-1236`).
- De daemon schrijft elk van die events met `instance.report_runless_asset_event`, en zet daarna de cursor van de tick (code, `dagster/_daemon/sensor.py:865-866`, `:880-919`). Die twee stappen zijn niet één transactie.
- De sensor zelf draait in de code location, dus in `dagster-code-hhs`. De daemon roept hem aan via `get_sensor_execution_data` (code, `dagster/_daemon/sensor.py:844-853`).
- Een runloze materialisatie heeft `run_id = ""` (code, `dagster/_core/instance/utils.py:22`, `dagster/_core/instance/methods/asset_methods.py:636-668`).
- De webserver heeft ook `POST /report_asset_materialization/{asset_key}`, zonder authenticatie (code, `dagster_webserver/external_assets.py:19-27`). UC3 gebruikt dat endpoint niet, omdat de integratielaag geen pad naar de webserver krijgt (besluit bij #104).
- `dagster-webserver` zit op de netwerken `app` en `db` (code, `deploy/docker/docker-compose.yml:293-312`). Een dienst op `app` of `db` bereikt dat endpoint dus.
- Een run-status-sensor ziet een runloze materialisatie niet, omdat er geen run is.
- `@asset_sensor` leest per tick alleen de nieuwste materialisatie (`ascending=False`, `limit=1`) (code, `dagster/_core/definitions/asset_sensor_definition.py:124-130`). Komen er twee leveringen tussen twee ticks, dan ziet die sensor er één.
- `instance.fetch_materializations` met `AssetRecordsFilter(asset_key=..., after_storage_id=...)` geeft de materialisaties na een cursor. `@asset_sensor` gebruikt die aanroep met `ascending=False` (code, idem `:124-130`). Een eigen sensor gebruikt hem met `ascending=True`, zodat hij geen levering overslaat.
- `dagster-code-hhs` zit op het netwerk `db`, net als de broker (code, `deploy/docker/docker-compose.hhs.yml:111-121`). De code location gebruikt `confluent-kafka` al voor de publicatie van #30 en voor CDC (code, `projects/hhs-hr/src/etl/events.py`, `projects/hhs-hr/src/etl/cdc.py`).
- `etl.definitions` neemt de CDC-assets alleen op als `HR_CDC_BOOTSTRAP_SERVERS` gezet is, en alleen de overlay van pad D zet die variabele (code, `projects/hhs-hr/src/etl/definitions.py:42`, `deploy/docker/docker-compose.pad-d.yml`, dienst `dagster-code-hhs`).

### 2.6 Stack, secrets en Zitadel

- Traefik heeft op het netwerk `app` de alias `auth.<domein>` (code, `deploy/docker/docker-compose.yml:148-151`).
- De API vertrouwt de mkcert-root-CA uit `deploy/docker/certs/mkcert-root-ca.pem` (code, `deploy/docker/docker-compose.hhs.yml`, dienst `api`).
- `just docker-secrets` genereert elk secret uit `deploy/secrets.toml` met alleen de standaardbibliotheek van Python, want het recept draait `uv run --no-project` (code, `Justfile:136-138`, `src/srdp/setup/local_secrets.py:53-71`).
- `srdp-setup` maakt elke database en rol uit `srdp.toml` `[setup]` (code, `srdp.toml:18-38`).
- `just hhs-zitadel` maakt de service accounts uit `HHS_ACCOUNTS`, geeft ze zo nodig de rol `hr-reader`, en bewaart hun secrets in `~/.config/srdp-hhs/zitadel-service-accounts.secrets` (code, `src/srdp/setup/local_secrets.py:539-540`, `:653`, `:714`).
- Een service account haalt een token met `grant_type=client_credentials` en de scopes voor audience en rollen (code, `docs/reference/zitadel-entra.md:103-121`).
- `beelink-run` laat alleen recepten met het prefix `hhs-` toe (code, `scripts/beelink_stack.py`, `_recipe_allowed`).
- De overlay van pad D is `deploy/docker/docker-compose.pad-d.yml`, met `pad_d_compose` en de recepten `pad-d-up` en `pad-d-down` (code, `Justfile:181-190`). `beelink_compose_files` laadt hem tussen de HHs-overlay en de Beelink-overlay (code, `Justfile:30`).
- De recepten van #103 starten een eenmalige container met `{{pad_d_compose}} run`, en lezen een topic met `kafka-console-consumer.sh` in de container `kafka` (code, `Justfile:192-198`, `hhs-soap-send` en `hhs-soap-events`).

### 2.7 Camel en images

- De nieuwste LTS-release van Apache Camel is 4.22.3. De nieuwste release is 4.24.0 (gemeten, Maven Central en camel.apache.org/releases).
- `integration/` is de Maven-reactor van #103, met de parent `integration-parent`, Camel 4.22.3 en de modules `soap-contract`, `soap-stub` en `camel` (code, `integration/pom.xml:12-21`).
- `integration/camel/Dockerfile` bouwt op `dhi.io/maven:3-jdk21-dev` en draait op `dhi.io/eclipse-temurin:21`, beide vastgepind op digest, als gebruiker `65532` (code, `integration/camel/Dockerfile`). Het recept `integration-mvn` draait Maven in dezelfde build-image (code, `Justfile:831-833`).
- De SOAP-dienst `camel` zit alleen op het netwerk `db` (code, `deploy/docker/docker-compose.pad-d.yml`, dienst `camel`).
- `integration/camel/src/main/resources/application.properties` zet `camel.main.case-insensitive-headers = false`, omdat de namen van Kafka-headers hoofdlettergevoelig zijn (code).
- dhi.io heeft geen image met sshd of een SFTP-server, wel `alpine-base` en `debian-base` (gemeten, `skopeo list-tags`).

### 2.8 De spike van #95

De resultaten staan in `docs/research/2026-12-22-camel-kafka-spike.md`, gemeten op de Beelink met Camel Main 4.22.3 en de YAML DSL.

- Een idempotente consumer op `ce_id` met een JDBC-repository, `eager=false` en `completionEager=true` geeft geen dubbele en geen verloren verwerking in alle negen testgevallen (gemeten, de tabel "Instellingen zonder dubbele verwerking").
- De consumer gebruikt `autoCommitEnable=false`, `allowManualCommit=true`, `breakOnFirstError=true`, `autoOffsetReset=earliest` en `maxPollRecords=1`, met de handmatige commit in een `doTry` na het idempotente blok (gemeten, "Opzet").
- `latest` slaat records over die vóór de eerste toewijzing kwamen (gemeten, idem).
- Kafka-headers komen standaard als `byte[]` binnen. Een `KafkaHeaderDeserializer` die UTF-8-tekst maakt (`StringHeaderDeserializer`) lost dat op, en hoort in de basisconfiguratie van Camel (gemeten, "Vraagt een omweg" en "Gevolgen voor UC3").
- `max.poll.interval.ms` moet ruim boven de totale retry-tijd liggen (gemeten, idem).
- Camel gebruikte 164 MiB met een heap van 192 MiB (gemeten, "Geheugen").

## 3. Overzicht

```text
dagster-code-hhs: run SUCCESS
  -> sensor hhs_hr_gold_event_sensor (#30)
  -> kafka: topic srdp.gold.materialized
  -> uc3-camel: route uc3-gold-event (consumer group uc3-hr-csv-delivery)
       filter ce_subject = gold/hr_employee
       idempotent op ce_id, watermerk in Postgres-database uc3
       token van Zitadel (client credentials, rol hr-reader)
       GET http://gravitee-gateway:8082/v2/oeapi/persons?affiliations=employee&changed_since=...
       CSV -> sftp naar uc3-sftp-receiver
       leverevent -> kafka: topic srdp.uc3.delivered
  -> fout na retries: kafka topic srdp.uc3.dlt
  -> just hhs-uc3-replay: container uc3-replay (consumer group uc3-replay) levert opnieuw
dagster-code-hhs: sensor hhs_uc3_delivery_sensor leest srdp.uc3.delivered
  -> runloze materialisatie van hhs_uc3/hr_csv_delivery
dagster-code-hhs: sensor hhs_uc3_lineage_sensor -> Marquez
```

| Onderdeel | Plaats | Laag |
|---|---|---|
| Camel-module met routes, pom en Dockerfile | `integration/uc3/` (nieuw), een module van `integration/pom.xml` | demo |
| Image van de SFTP-ontvanger | `deploy/docker/uc3-sftp-receiver/` (nieuw) | demo |
| Diensten `uc3-camel`, `uc3-replay`, `uc3-sftp-keys`, `uc3-sftp-receiver` en `uc3-setup`, en het netwerk `integration` | `deploy/docker/docker-compose.pad-d.yml` | demo |
| Principals `uc3` en `lineage` | de JAAS-regel in `deploy/docker/docker-compose.hhs.yml` | demo |
| Topics en ACL's | `deploy/docker/hhs-kafka-init.sh` | demo |
| Database `uc3` en rol `uc3` | `deploy/docker/pad-d-setup.toml` (nieuw), gelezen door de dienst `uc3-setup` | demo |
| Abonnement van `hhs-uc3-camel` op de gateway | `scripts/gravitee_setup.py` | demo |
| Datasetnaam van de ODS | `projects/hhs-hr/src/etl/gold_ods.py` | demo |
| Secrets | `deploy/secrets.toml` en `deploy/docker/.env.example` | SRDP |
| Format `ssh-ed25519` | `src/srdp/setup/local_secrets.py` | SRDP |
| Service account `hhs-uc3-camel` | `src/srdp/setup/local_secrets.py` | SRDP |
| Externe assets, de leversensor en de lineage-sensor | `projects/hhs-hr/src/etl/uc3.py` (nieuw) | demo |
| Datasetnaam per asset en event per materialisatie | `src/srdp/lineage/openlineage_bridge.py` | SRDP |
| Controle van het lineage-pad | `projects/hhs-hr/src/etl/uc3_check.py` (nieuw), `lineage_check.py` en `openmetadata_check.py` | demo |
| Recepten | `Justfile` | demo |

De module komt in `integration/`, naast de SOAP-koppeling van #103, met een eigen container *(eigen keuze na spec-review, r1-f6)*.
Zo delen beide de Camel-versie, de build-image en het recept `integration-mvn`, en blijven hun netwerken en secrets gescheiden.

## 4. Vaste contracten

### 4.1 Het CloudEvent (#30)

UC3 gebruikt het event zoals #30 het vastlegt en verandert er niets aan.

- Camel filtert op de headers `ce_type = srdp.asset.materialized` en `ce_subject = gold/hr_employee`, zonder de value te parsen. Dat kan omdat #30 binary mode kiest (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:131-134`).
- Camel leest elke header als tekst, met de `StringHeaderDeserializer` van §5. Zonder die deserializer komt een header als `byte[]` binnen (§2.8). Het filter matcht dan niet, en de SQL van stap 2a krijgt een verkeerde sleutel *(eigen keuze na spec-review, r1-f2)*.
- De andere twee goudevents van een run commit Camel zonder actie. `hr_employee.modified_at` dekt ook een wijziging in een contract (§2.3).
- Camel leest uit de value alleen `max_modified_at` en `run_id`.
- De idempotentiesleutel is `ce_id`.

### 4.2 De OEAPI-router via de gateway (#108, #97)

Camel roept de router aan via de gateway, zoals issue #98 vraagt *(eigen keuze na spec-review, r1-f4)*.
De basis-URL is `HHS_UC3_OEAPI_BASE_URL=http://gravitee-gateway:8082/v2/oeapi`, over het netwerk `integration` (§13.1).
Camel spreekt de gateway direct aan, zonder Traefik en zonder TLS binnen het Docker-netwerk, zoals Traefik zelf doet (code, `config/traefik/dynamic/hhs-gateway.yml:22`).

Camel roept `GET <basis-URL>/persons?affiliations=employee&pageSize=250&pageNumber=<n>` aan, met `changed_since=<watermerk>` als er een watermerk is.
Camel vraagt pagina's tot `hasNextPage` onwaar is.
Een 401, 403 of 400 is een configuratiefout en gaat zonder retry naar de dead-letter-topic (§7.2).
Een 429, een 503 of een time-out krijgt wel retries.
Het plan laat 60 aanvragen per minuut toe (§2.2). Een volledige eerste levering vraagt één pagina per 250 medewerkers, dus de demo blijft daar ruim onder.

Het token komt van Zitadel met client credentials, voor het service account `hhs-uc3-camel` met de rol `hr-reader` (§12.3).
Camel bewaart het token tot 60 seconde voor het verloopt.
`scripts/gravitee_setup.py` maakt voor `hhs-uc3-camel` een applicatie met een abonnement op het JWT-plan van elke versie, net als voor `hhs-demo-client`. `CONSUMER_CLIENT_ID` wordt zo een tuple van twee namen. Zonder abonnement geeft de gateway 401 (§2.2), en gaat elk event naar de dead-letter-topic.

### 4.3 De Gold-ODS (#96)

#96 is gebouwd, en UC3 steunt op drie feiten.

1. De ODS-asset `gold_ods` staat in `hhs_hr_chain_job`, want de job selecteert alle assets behalve de freshness checks en CDC (code, `projects/hhs-hr/src/etl/gold_ods.py:20`, `projects/hhs-hr/src/etl/orchestration.py:26-31`). Dan is de ODS bijgewerkt voordat de run `SUCCESS` wordt, en dus voordat het event bestaat.
2. De ODS heeft per medewerker de kolommen van `EMPLOYEE_COLUMNS` uit Gold, met `modified_at` (code, `projects/hhs-hr/src/etl/gold_ods.py:25-34`, `projects/hhs-hr/src/etl/gold.py:68`). `changed_since` geeft dus hetzelfde resultaat als in Gold.
3. De materialisatie van `gold_ods` heeft alleen `<entity>_rows` als metadata (code, `projects/hhs-hr/src/etl/gold_ods.py:116`). De bridge maakt er dus nu geen output-dataset van (§2.4).

#98 geeft `gold_ods` daarom de asset-metadata `openlineage/namespace` en `openlineage/name` *(eigen keuze na spec-review, r1-f5)*.
`make_gold_ods_asset(settings)` leidt beide af uit de `OdsSettings` die hij al krijgt (code, `projects/hhs-hr/src/etl/ods.py:19-28`) *(eigen keuze na spec-review, r2-f1)*.
De namespace is `postgres://<host>:<port>`, en de naam is `<db>.public.<ODS_TABLES["employee"].name>`. Met de standaardwaarden is dat `postgres://postgres:5432` en `ods.public.hr_employee`.
Zo staat er geen hostnaam in de code, en volgt de naam een andere ODS-host, zoals de managed Postgres van #196.
Een test eist dat de naam eindigt op `ODS_TABLES["employee"].name`, de tabel waaruit `/persons` leest (code, `projects/hhs-hr/src/etl/gold_ods.py:27`, `projects/hhs-hr/src/api/oeapi.py:38`).
Met die metadata maakt de bridge een output-dataset voor `gold_ods` (§10.3), en heeft de ODS-dataset in Marquez een inkomende kant.
De naam volgt de OpenLineage-conventie voor Postgres.

## 5. Camel-runtime en image

**Runtime.**
Camel Main 4.22.3 LTS met de YAML DSL, zoals de spike van #95 en de SOAP-koppeling van #103 (§2.7, §2.8).

**Module.**
`integration/pom.xml` krijgt de module `uc3`, en `integration/uc3/pom.xml` heeft `integration-parent` als parent (§2.7).
De module gebruikt `camel-main`, `camel-yaml-dsl`, `camel-kafka`, `camel-ftp`, `camel-http`, `camel-jackson`, `camel-csv`, `camel-sql` (voor de JDBC-repository) en de PostgreSQL-driver.
Routes staan in `src/main/resources/routes/*.camel.yaml`.
Java is alleen voor wat de YAML DSL niet kan, zoals het omzetten van een `Person` naar een CSV-rij.
De Python-regels van de repo gelden niet voor deze module. Namen en commentaar zijn Engels, zoals `code_language` vraagt.
De JUnit-tests draaien met `just integration-mvn verify`, net als die van #103.

**Headers.**
De module heeft een `StringHeaderDeserializer`, een `KafkaHeaderDeserializer` die elke header als UTF-8-tekst teruggeeft (§2.8) *(eigen keuze na spec-review, r1-f2)*.
`application.properties` zet hem voor de hele Kafka-component met `camel.component.kafka.header-deserializer`, zodat elke route van UC3 de `ce_*`-headers als tekst krijgt.
Het bestand zet ook `camel.main.case-insensitive-headers = false`, net als de SOAP-koppeling (§2.7).
Een JUnit-test bewijst dat een header met de bytes van `gold/hr_employee` als de tekst `gold/hr_employee` door het filter van stap 1 komt.

**Image.**
`integration/uc3/Dockerfile` volgt `integration/camel/Dockerfile`, met build-context `integration/` (§2.7).
De build-stage is `dhi.io/maven:3-jdk21-dev` en de runtime is `dhi.io/eclipse-temurin:21`, met dezelfde digests, als gebruiker `65532`.
Beide images staan op een hardened basis, zoals `AGENTS.md` vraagt.
De container krijgt `read_only: true`, een tmpfs op `/tmp`, `cap_drop: [ALL]` en `no-new-privileges:true`, net als de dienst `camel` van #103.

**Heap.**
De heap is `-Xmx192m`, net als in de spike. Daar gebruikte Camel 164 MiB (§2.8).
De PR van de bouw noemt het gemeten geheugen naast de stack, zoals AC9 van #30.

## 6. De leverroute

### 6.1 Stappen

De route `uc3-gold-event` leest `srdp.gold.materialized` en doet stap 1 en 2 zelf.
Daarna roept hij `direct:uc3-deliver` aan, en die route doet stap 2a tot en met 8 *(eigen keuze na spec-review, r3-f1)*.
De replay doet stap 1 en 2 ook zelf, en roept dezelfde `direct:uc3-deliver` aan (§8).
Zo begint elke redelivery en elke replay bij de opzoeking in `uc3_delivery`. Een levering waarvan alleen het leverevent faalde, gaat dan opnieuw naar stap 8, en eindigt niet bij stap 4 omdat het watermerk al omhoog is.

De idempotent consumer staat dus in de aanroepende route, vóór `to(direct:uc3-deliver)` *(eigen keuze na spec-review, r2-f2)*.
Een redelivery draait alleen `uc3-deliver` opnieuw, en komt de idempotent consumer niet nog eens tegen.
Vóór Camel 4.24 zag een idempotent consumer in een sub-route met `noErrorHandler` zo'n redelivery als een dubbel van zichzelf, en sloeg hij het bericht zonder fout over (docs, [upgrade-gids 4.24](https://camel.apache.org/manual/camel-4x-upgrade-guide-4_24.html)). De demo draait 4.22.3 (§5).

1. Filter op `ce_type` en `ce_subject` (§4.1). Een ander event: commit en klaar.
2. Idempotent consumer op `ce_id`, met de JDBC-repository in de database `uc3`, `processorName = uc3-hr-csv-delivery`, `eager=false` en `completionEager=true`, zoals de spike mat (§2.8) *(eigen keuze na spec-review, r1-f3)*. Een dubbel: log, commit en klaar.
2a. Zoek `ce_id` in de tabel `uc3_delivery` (§6.3). Staat hij er met `reported = true`, dan is alles al gedaan: commit en klaar. Staat hij er met `reported = false`, ga dan direct naar stap 8.
3. Lees het watermerk `W` van `gold/hr_employee` uit de tabel `uc3_watermark`. Lees `M = max_modified_at` uit het event.
4. Is `M` leeg, of is `W` gezet en `M <= W`, dan is er niets nieuws. Log "al geleverd", commit en klaar (§6.2).
5. Haal een token (§4.2) en vraag alle pagina's op met `changed_since = W`. Zonder `W` vraagt Camel alles op, zonder `changed_since`.
6. Maak de CSV (§6.5) met de bestandsnaam uit §6.4.
7. Schrijf het bestand met `sftp` (§6.6).
7a. Schrijf in één transactie een rij in `uc3_delivery` met `reported = false`, en zet het watermerk op `greatest(W, M)`.
8. Publiceer het leverevent op `srdp.uc3.delivered` (§10.2), en zet na de bevestiging van de broker `reported = true`.
9. Commit de offset, na het idempotente blok en in een `doTry`, zoals in de spike (§2.8). Een mislukte commit gaat zo niet naar de dead-letter-topic.

Een fout in stap 5 tot en met 8 gaat naar de foutafhandeling (§7).
Stap 6 tot en met 8 zijn veilig om te herhalen, omdat de bestandsnaam vastligt en `fileExist=Ignore` een tweede bestand voorkomt (§9).

Het watermerk gaat direct na het schrijven omhoog, en niet pas na het leverevent *(eigen keuze na spec-review, r1-f5)*.
Faalt alleen het publiceren, dan levert Camel zo geen nieuw bestand met dezelfde rijen bij elk volgend event.
Een event waarvan alleen het leverevent faalde, gaat na de retries naar de dead-letter-topic. De replay vindt de rij in `uc3_delivery` en publiceert alleen het leverevent opnieuw (stap 2a).

### 6.2 Waarom het watermerk een event kan overslaan

Elke run publiceert een event voor `gold/hr_employee`, ook zonder wijziging (§2.1).
`changed_since` is inclusief, dus `changed_since = W` geeft altijd de rijen met `modified_at = W` terug.
Zonder stap 4 zou Camel elke tien minuten een CSV met die grensrijen leveren.

Stap 4 levert alleen als het event iets nieuws meldt.
Het watermerk gaat alleen omhoog na een geslaagde levering.
Na een storing dekt de eerste geslaagde levering dus alle wijzigingen sinds de vorige levering.
Een replay van een ouder event met `M <= W` doet daarna niets, omdat een latere levering die wijzigingen al heeft afgeleverd.

De grensrij komt wel mee in de volgende CSV na een wijziging.
De CSV is de actuele stand van elke gewijzigde persoon, dus een herhaalde rij is onschuldig voor de ontvanger.
#30 accepteert dezelfde dubbele grensrij (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:152`).

Dit veronderstelt dat `modified_at` in Gold oploopt. #30 en de ingestie veronderstellen dat al (code, idem `:155-156`).

### 6.3 Watermerk

De tabel `uc3_watermark` in de database `uc3` heeft de kolommen `subject text primary key` en `max_modified_at timestamptz not null`.
De tabel `uc3_delivery` heeft `ce_id text primary key`, `file_name`, `row_count`, `changed_since`, `max_modified_at`, `delivered_at` en `reported boolean`.
Camel maakt beide tabellen bij de start aan als ze niet bestaan.
Het watermerk in stap 7a is één `INSERT ... ON CONFLICT (subject) DO UPDATE SET max_modified_at = greatest(...)`.
Een leeg watermerk betekent een volledige eerste levering.

### 6.4 Bestandsnaam

De naam is `hhs-hr-medewerkers-<run_id>.csv`, met `run_id` uit de value van het event.
Per event is de naam dus vast, ook bij een retry, een herstart of een replay.
Een tijdstempel in de naam zou bij elke herhaling een nieuw bestand geven.

### 6.5 CSV-formaat (besluit)

Eén rij per persoon, met een kopregel, volgens RFC 4180: UTF-8 zonder BOM, komma als scheidingsteken, CRLF als regeleinde, en aanhalingstekens alleen waar nodig.

| Kolom | Bron in `Person` |
|---|---|
| `person_id` | `personId` |
| `employee_number` | `primaryCode.code` |
| `given_name` | `givenName` |
| `surname_prefix` | `surnamePrefix` |
| `surname` | `surname` |
| `display_name` | `displayName` |
| `fte` | `ext.x-ceda-hr.fte`, met een punt als decimaalteken |

De rijen staan in de volgorde van de API, dus op medewerkernummer (code, `projects/hhs-hr/src/api/oeapi.py:41`).
Een levering zonder rijen geeft een bestand met alleen de kopregel. Elk event met iets nieuws geeft zo precies één bestand.
De kolomnamen zijn Engels, net als de velden van OEAPI *(eigen keuze)*.

### 6.6 SFTP

| Optie | Waarde | Reden |
|---|---|---|
| Host en poort | `uc3-sftp-receiver:2222` | §11 |
| Map | `upload/hr` | |
| `username` | `uc3` | |
| `privateKey` | de bytes uit `UC3_SFTP_CLIENT_PRIVATE_KEY`, base64-gedecodeerd | §12.2 |
| `knownHostsFile` | `/run/uc3-keys/known_hosts`, uit de volume van `uc3-sftp-keys` | §12.2 |
| `strictHostKeyChecking` | `yes` | issue #98; Camel weigert dan een onbekende host (docs, [SFTP](https://camel.apache.org/components/4.22.x/sftp-component.html)) |
| `tempPrefix` | `.part-` | De ontvanger ziet nooit een half bestand. |
| `doneFileName` | `${file:name}.done` | issue #98; een afnemer kan op het done-bestand wachten. |
| `fileExist` | `Ignore` | Een bestaand bestand met dezelfde naam blijft staan en de route gaat door (§9). |
| `connectTimeout` | `10000` | Begrenst een retry (§7.1). |

Of `fileExist=Ignore` samen met `tempPrefix` en `doneFileName` een bestaand bestand overslaat, en wat er dan met het done-bestand gebeurt, staat niet in de docs van 4.22. De upgrade-gids van 4.24 beschrijft een nieuwe controle met één `lstat` voor precies deze opties (docs, [upgrade-gids 4.24](https://camel.apache.org/manual/camel-4x-upgrade-guide-4_24.html)). Dat is dus versie-afhankelijk en hoort bij de test van §9.

## 7. Fouten: retry en dead-letter

### 7.1 Retry

Alleen de route `uc3-gold-event` heeft een `deadLetterChannel` naar `kafka:srdp.uc3.dlt` *(eigen keuze na spec-review, r1-f6)*.
De gedeelde route `uc3-deliver` heeft `noErrorHandler`. Een fout gaat dan terug naar de route die hem aanriep, en een redelivery draait de hele route `uc3-deliver` opnieuw (docs, [Idempotent Consumer](https://camel.apache.org/components/4.22.x/eips/idempotentConsumer-eip.html), over `noErrorHandler` in een sub-route).
De route `uc3-replay` heeft een eigen foutafhandeling zonder dead-letter-topic (§8).

| Instelling | Startwaarde |
|---|---|
| `maximumRedeliveries` | 4 |
| `redeliveryDelay` | 2000 ms |
| `backOffMultiplier` | 2 |
| `maximumRedeliveryDelay` | 16000 ms |
| `useOriginalMessage` | `true` |

Dat geeft wachttijden van 2, 4, 8 en 16 seconde, dus 30 seconde wachten plus vijf pogingen.
Met een `connectTimeout` van 10 seconde duurt een onbereikbare ontvanger dus ongeveer 80 seconde.
Dat blijft ruim onder de standaard `max.poll.interval.ms` van 300 seconde, zoals de spike eist (§2.8). Zolang de retry loopt, staat de partitie stil.
De spike probeerde 5 keer opnieuw met 2 seconde ertussen. UC3 kiest 4 retries met een oplopende wachttijd, en overbrugt zo een korte storing van de ontvanger. Elke eindige policy past bij de spike, want daarna volgt de dead-letter-topic.

Beide consumers, `uc3-gold-event` en `uc3-replay`, hebben de instellingen van de spike: `autoCommitEnable=false`, `allowManualCommit=true`, `breakOnFirstError=true`, `autoOffsetReset=earliest` en `maxPollRecords=1` (§2.8) *(eigen keuze na spec-review, r1-f3)*.
Met `breakOnFirstError=true` en één record per poll kan een latere commit geen mislukt record overslaan.

### 7.2 Wat naar de dead-letter-topic gaat

Na de laatste poging schrijft Camel het oorspronkelijke Kafka-bericht naar `srdp.uc3.dlt`, met alle `ce_*`-headers en dezelfde value.
Camel voegt drie headers toe: `uc3_error` met de klasse van de exception, `uc3_failed_at` met het tijdstip in UTC, en `uc3_attempts`.
De tekst van de exception gaat niet mee, omdat die een URL met token of een pad met een sleutel kan bevatten.
Daarna commit Camel de offset op het hoofdtopic, zodat de partitie verder kan.

Een HTTP 400, 401 of 403 van de API gaat zonder retry direct naar de dead-letter-topic, omdat een retry een configuratiefout niet oplost.

### 7.3 Topic

| Instelling | Waarde | Reden |
|---|---|---|
| Naam | `srdp.uc3.dlt` | Het achtervoegsel `.dlt` volgt #95 en #103. De naamruimte `srdp.uc3` volgt `srdp.uc3.delivered` *(eigen keuze na spec-review, r1-f12)*. |
| Partities | 1 | Volgorde blijft behouden. |
| Replicatie | 1 | Eén node. |
| Key | `ce_subject` | Gelijk aan het hoofdtopic. |
| `cleanup.policy` | `delete` | |
| `retention.ms` | 30 dagen | Een beheerder heeft tijd om de ontvanger te herstellen. |
| `retention.bytes` | 64 MiB | Bovengrens, zoals #30. |
| `segment.ms` | 1 dag | Zoals #30, anders verwijdert de retentie niets (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:96`). |

`deploy/docker/hhs-kafka-init.sh` maakt het topic met `--if-not-exists`, in een eigen blok "UC3 (#98)" naast de blokken van #102 en #103 (§2.1) *(eigen keuze na spec-review, r1-f7)*.
De dienst `kafka-init` draait het script al bij elke start, dus UC3 krijgt geen eigen init-dienst.
Pad A maakt zo ook de topics en ACL's van UC3, net als die van CDC en SOAP.

## 8. Replay (besluit)

`just hhs-uc3-replay` doet drie stappen.

1. Het stopt `uc3-camel`.
2. Het draait `run --rm --name srdp-uc3-replay uc3-replay` met de Compose-bestanden van §13.3, met het argument `halt-after-write` ook met `-e UC3_HALT_AFTER_WRITE=true` (§9.3).
3. Het start `uc3-camel` weer, ook als stap 2 faalt, en eindigt met de exitcode van stap 2.

De dienst `uc3-replay` gebruikt de image van `uc3-camel` met de route `uc3-replay` en de gedeelde route `direct:uc3-deliver`.
Tijdens een replay is er zo maar één consument van het watermerk en de idempotentie-repository *(eigen keuze na builder-check)*.
Een event dat tijdens de replay op het hoofdtopic komt, wacht tot `uc3-camel` weer draait.

- De route leest `srdp.uc3.dlt` in de consumer group `uc3-replay`, met de consumer-instellingen van §7.1.
- Per bericht doet hij stap 1 en 2 van §6.1 zelf, en roept hij daarna `direct:uc3-deliver` aan, met hetzelfde watermerk als de hoofdroute *(eigen keuze na spec-review, r2-f1)*.
- Na een geslaagde levering commit hij de offset.
- Met `camel.main.durationMaxIdleSeconds=15` stopt de JVM als er 15 seconde geen bericht komt (docs, [Camel Main](https://camel.apache.org/components/4.22.x/others/main.html)).

Een bericht op de dead-letter-topic wordt zo hooguit één keer door een geslaagde replay verwerkt, omdat de group zijn offset bewaart.
Een tweede `just hhs-uc3-replay` vindt geen nieuw bericht en stopt na 15 seconde.

De replay schrijft niet terug naar `srdp.gold.materialized`.
Camel heeft dan geen schrijfrecht op het gedeelde topic nodig, en de listener van #30 ziet geen herhaald event.

**Een replay die faalt.**
De route `uc3-replay` krijgt dezelfde redelivery-policy als de hoofdroute (§7.1), maar geen dead-letter-topic *(eigen keuze na spec-review, r1-f6)*.
De redelivery draait alleen `uc3-deliver` opnieuw (§6.1), dus een blijvende fout bereikt echt de laatste poging.
Na de laatste poging commit hij de offset niet, en stopt de JVM met een exitcode ongelijk aan nul.
De idempotent consumer met `eager=false` (§9.2) heeft de `ce_id` dan nog niet opgeslagen. De volgende replay levert het bericht dus.
De volgende replay begint dan weer bij dat bericht, en schrijft niets terug naar `srdp.uc3.dlt`.
Een replay met een kapotte ontvanger loopt zo niet eindeloos rond, en `uc3-camel` start weer na hooguit één ronde retries.
De spike mat geen replay die zelf faalt, want zijn replay schreef terug naar het hoofdtopic (§2.8). Hoe Camel de JVM na de laatste poging stopt, kiest de bouw, en de test van §9.3 bewijst het (§16).

Het recept begint met `hhs-`, dus op de Beelink werkt `just beelink-run hhs-uc3-replay` (§2.6).

## 9. Precies één levering

### 9.1 Wat "één levering" is

Een levering is één CSV-bestand met zijn done-bestand op de ontvanger, voor één event met iets nieuws (§6.2).
Precies één levering betekent dat elke wijziging in Gold in precies één bestand voor het eerst verschijnt, en dat geen event twee bestanden geeft.

### 9.2 Wat het garandeert

| Situatie | Wat het tweede bestand voorkomt |
|---|---|
| Kafka levert hetzelfde event twee keer, of #30 publiceert het twee keer (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:351-354`) | De idempotent consumer op `ce_id`. |
| Retry na een fout ná het schrijven, bijvoorbeeld bij het leverevent | De rij in `uc3_delivery` (stap 2a), en anders de vaste bestandsnaam met `fileExist=Ignore`. |
| Herstart van Camel tussen schrijven en commit | De offset is niet gecommit, dus het event komt terug. De vaste naam en `fileExist=Ignore` voorkomen een tweede bestand. |
| Twee replays van hetzelfde bericht | De offset van de group `uc3-replay`, en daarna de idempotent consumer. |
| Replay van een event dat een latere levering al dekt | Het watermerk (§6.2). |
| Een nieuw event terwijl de ontvanger plat ligt | Dat event gaat ook naar de dead-letter-topic. Na herstel levert het eerste geslaagde event alles, en slaan de oudere replays over. |

**Idempotent consumer.**
Standaard voegt Camel de sleutel direct toe (`eager=true`) en verwijdert hij hem bij een mislukte exchange (`removeOnFailure=true`) (docs, [Idempotent Consumer](https://camel.apache.org/components/4.22.x/eips/idempotentConsumer-eip.html)).
Stopt de JVM midden in een exchange, dan blijft een vroeg toegevoegde sleutel staan in de JDBC-repository.
Het event komt dan terug, Camel ziet een dubbel, en de levering zou verloren gaan als het bestand nog niet geschreven was.
De route zet daarom `eager=false`, zodat de sleutel pas na een geslaagd idempotent blok in de repository komt.
Met `completionEager=true` legt Camel de sleutel vast aan het eind van dat blok, dus vóór de commit van stap 9. Een mislukte commit haalt de sleutel dan niet weg.
De aanroep van `direct:uc3-deliver` staat binnen het blok, dus de sleutel komt pas na de levering.
Gelijktijdige dubbels zijn er niet, want er is één partitie en één consument, en de replay stopt `uc3-camel` eerst (§8).
De spike mat precies deze instellingen: `eager=true` verloor een record bij een harde herstart midden in een retry, en `eager=false` met `completionEager=true` gaf geen verlies en geen dubbel (§2.8).

**Grens.**
De demo-ontvanger laat bestanden staan.
Een echte afnemer die het bestand direct weghaalt, krijgt het bestand bij een herstart tussen schrijven en commit nog een keer, omdat `fileExist=Ignore` dan niets meer vindt.
Die afnemer ontdubbelt dan op de bestandsnaam. Dat staat in `docs/demo/uc3.md`.

### 9.3 Het bewijs

Een pytest-integratietest tegen de draaiende stack bewijst AC3, zoals de triage van #95 voor de spike aanbeveelt (code, issue #95, triage-comment).
De test staat in `tests/integration/test_uc3_replay.py`.
Hij draait alleen met `SRDP_PAD_D_UC3=1` en de CLI's `docker` en `just`, met een `pytest.mark.skipif` zoals `tests/integration/test_soap_contractmutatie.py:66-68` *(eigen keuze na spec-review, r1-f8)*.
Zonder die variabele slaat pytest hem over, dus CI en de commit-gate blijven groen zonder stack.

De test draait op de host en raakt de stack alleen via `hhs-`-recepten (§13.3) *(eigen keuze na builder-check)*.
Met `SRDP_UC3_RUNNER=beelink` draait hij elk recept via `just beelink-run`, net als `SRDP_SOAP_RUNNER` in de test van #103 (code, idem `:6`) *(eigen keuze na spec-review, r1-f12)*.
Zonder die variabele draait hij het recept met `just`.
Zo houdt de test zich op de Beelink aan de regel dat alleen `beelink-*`-recepten de stack wijzigen.

1. Zet de schedule `hhs_hr_chain_schedule` uit met `hhs-uc3-schedule off`, zodat geen nieuw event tussendoor komt. Zet hem aan het eind terug met `on`, ook als de test faalt.
2. Draai `hhs-seed reset`, `hhs-seed init` en `hhs-uc3-reset`, want `mutate-fte` werkt alleen als de fte nog 0,6 is (code, `projects/hhs-hr/src/seed/source.py:104-106`). `hhs-uc3-reset` leegt `uc3_watermark`, `uc3_delivery` en de idempotentie-tabel. Zonder die reset slaat Camel de basisrun over, omdat de seed `mutatiedatum` in een vast venster vóór elke `now()` van een demo kiest (code, `projects/hhs-hr/src/seed/generate.py:132-134`) *(eigen keuze na spec-review, r1-f7)*. Start de keten met `hhs-uc3-chain` en wacht op de volledige levering van die run.
3. Stop de ontvanger met `hhs-uc3 stop uc3-sftp-receiver`.
4. Draai `hhs-seed mutate-fte` en start de keten met `hhs-uc3-chain`.
5. Wacht tot `hhs-uc3-dlt` een bericht toont met de `ce_id` van die run.
6. Controleer met `hhs-uc3-files` dat er geen bestand met die `run_id` staat.
7. Start de ontvanger met `hhs-uc3 start uc3-sftp-receiver`.
8. Draai `hhs-uc3-replay` twee keer na elkaar.
9. Controleer dat er precies één bestand `hhs-hr-medewerkers-<run_id>.csv` en één `.done` staan, dat het bestand de rij van medewerker `100042` met fte `1.0` heeft, en dat Dagster precies één materialisatie van `hhs_uc3/hr_csv_delivery` met die `uc3/ce_id` heeft. De test wacht op die materialisatie met een time-out van 90 seconde, omdat de leversensor elke 30 seconde draait.

`hhs-uc3-dlt` leest de dead-letter-topic met `kafka-console-consumer.sh` in de container `kafka`, als admin en vanaf het begin, net als `hhs-soap-events dump` (§2.6). Het toont per bericht `ce_id`, `uc3_error` en `uc3_failed_at`, en raakt de offsets van `uc3-replay` niet.
De telling in Dagster loopt via GraphQL in `dagster-code-hhs`, net als `orchestration_check` (code, `projects/hhs-hr/src/etl/orchestration_check.py`), met het recept `hhs-check-uc3 deliveries <ce_id>`.

**Herstart midden in een replay.**
Een tweede test bewijst de rij "Herstart van Camel" in §9.2.
De route heeft de instelling `UC3_HALT_AFTER_WRITE`, standaard `false`.
Met `true` roept de route direct na stap 7 van §6.1 `Runtime.getRuntime().halt(137)` aan, dus na het schrijven van het bestand en de `.done`, en vóór de rij in `uc3_delivery`, het watermerk en de commit.
Een `halt` slaat de shutdown-hooks van de JVM over, en is daarmee gelijk aan een `kill -9` in het venster tussen schrijven en commit.
Alleen het recept `hhs-uc3-replay halt-after-write` zet de instelling, met `-e UC3_HALT_AFTER_WRITE=true` op `uc3-replay`.
`uc3-camel` krijgt de variabele nooit.
Een JUnit-test bewijst dat de route met de standaardinstelling na stap 7 gewoon doorgaat en `halt` niet aanroept.

De test verloopt zo.

1. De test doet stap 1 tot en met 7 van de eerste test, zodat hij een eigen bericht op de dead-letter-topic heeft *(eigen keuze na spec-review, r1-f16)*.
2. De test draait `hhs-uc3-replay halt-after-write`. De JVM stopt met exitcode 137, en het recept eindigt met 137. Stap 3 van §8 start `uc3-camel` daarna weer, ook bij deze exitcode.
3. De test controleert met `hhs-uc3-files` dat het bestand en de `.done` er staan, en wacht 60 seconde. Na die tijd heeft Dagster nog geen materialisatie met die `uc3/ce_id`, omdat Camel nog geen leverevent stuurde.
4. De test draait `hhs-uc3-replay` zonder argument. Dat is een nieuwe container en een nieuwe JVM in dezelfde consumer group `uc3-replay`, dus een echte herstart van Camel. De offset is niet gecommit, dus het bericht komt terug. De idempotent consumer met `eager=false` heeft de `ce_id` niet opgeslagen, en `fileExist=Ignore` laat het bestaande bestand staan.
5. De test telt zoals in stap 9 van de eerste test: precies één bestand en één `.done`, en precies één materialisatie met die `uc3/ce_id` binnen 90 seconde. Zo ontbreekt geen levering.
6. De test draait `hhs-uc3-replay` nog een keer, wacht 60 seconde en telt opnieuw. Het aantal bestanden en materialisaties blijft één. Zo is geen levering dubbel, en heeft stap 4 de offset gecommit.

Op de Beelink draait de test via `just beelink-run`, net als de eerste test.
Elk recept is dan één aanroep, en geen recept loopt naast een ander, zodat de stack-lock van `beelink-run` niets blokkeert (code, `scripts/beelink_stack.py:373-389`, `:647-657`).
Deze test bewijst de herstart van de replay. De spike van #95 mat de herstart midden in de hoofdroute met dezelfde instellingen (§2.8).
Een harde stop in het proces raakt het venster tussen schrijven en commit altijd, en past in één aanroep van een recept.
Een pauze met een losse `kill` vraagt twee recepten tegelijk, en dat kan `beelink-run` niet *(eigen keuze na plan-review, r1-f1)*.

## 10. Lineage: van Camel via Dagster naar Marquez

### 10.1 Assets in Dagster

`projects/hhs-hr/src/etl/uc3.py` definieert twee externe assets met `dg.AssetSpec`.

| Asset key | `deps` | Datasetnaam (§10.3) |
|---|---|---|
| `hhs_api/oeapi_persons` | `gold_ods` (§4.3) | namespace `<HHS_UC3_OEAPI_LINEAGE_NAMESPACE>`, naam `/persons` |
| `hhs_uc3/hr_csv_delivery` | `hhs_api/oeapi_persons` | namespace `<HHS_UC3_SFTP_LINEAGE_NAMESPACE>`, naam `/upload/hr` |

Beide komen in `Definitions` van `hhs-hr`.
De ketenjob neemt ze niet mee, omdat `AssetSelection.all()` geen externe assets selecteert (§2.3).
De Dagster-UI toont dan de keten Gold, ODS, API en levering in één graaf.

`etl.definitions` neemt de twee assets en de sensoren van §10.2 en §10.4 alleen op als `HHS_UC3_EVENTS_BOOTSTRAP_SERVERS` gezet is, net als de CDC-assets met `HR_CDC_BOOTSTRAP_SERVERS` (§2.5) *(eigen keuze na spec-review, r1-f14)*.
De overlay van pad D geeft `dagster-code-hhs` de `HHS_UC3_*`-variabelen. Zonder die overlay laadt de code location zoals nu.
Een test laadt de definitions met en zonder die variabelen.
De namespaces komen uit `Uc3LineageSettings` met `env_prefix="HHS_UC3_"`, en alleen `dagster-code-hhs` krijgt ze.
`HHS_UC3_SFTP_LINEAGE_NAMESPACE` is `sftp://uc3-sftp-receiver:2222`.
`HHS_UC3_OEAPI_LINEAGE_NAMESPACE` is `https://api.${SRDP_DOMAIN}`, de publieke naam van de API. Hij staat los van `HHS_UC3_OEAPI_BASE_URL`, de URL van de gateway waarmee Camel de API aanroept (§4.2). Zo verandert de naam in Marquez niet als de gateway of zijn versiepad verandert *(eigen keuze na builder-check)*.
Zo staat er geen hostnaam in de code.

### 10.2 Het leverevent en de leversensor

**Het leverevent.**
In stap 8 van §6.1 publiceert Camel een CloudEvent op het topic `srdp.uc3.delivered`.
Het event volgt de vorm van #30: binary mode, dezelfde headers en dezelfde `ce_type` (§2.1).
Camel schrijft niet op `srdp.gold.materialized`, zodat de listener van #30 het leverevent niet ziet en Camel geen schrijfrecht op het gedeelde topic nodig heeft (§8).

| Header | Waarde |
|---|---|
| `ce_specversion` | `1.0` |
| `ce_id` | `<run_id>:hhs_uc3/hr_csv_delivery`, met `run_id` uit het goudevent |
| `ce_source` | `/srdp/hhs-uc3` |
| `ce_type` | `srdp.asset.materialized` |
| `ce_time` | `delivered_at` uit `uc3_delivery`, in UTC |
| `ce_subject` | `hhs_uc3/hr_csv_delivery` |
| `content-type` | `application/json` |

De Kafka-key is `ce_subject`, net als bij #30.
De `ce_id` hangt alleen af van het goudevent. Een retry of een replay van dezelfde levering geeft dus dezelfde `ce_id`.

De value is deze JSON.

```json
{
  "asset_key": ["hhs_uc3", "hr_csv_delivery"],
  "source_ce_id": "3417c8a5-1430-48af-badb-9518dc7ccccb:gold/hr_employee",
  "run_id": "3417c8a5-1430-48af-badb-9518dc7ccccb",
  "file_name": "hhs-hr-medewerkers-3417c8a5-1430-48af-badb-9518dc7ccccb.csv",
  "changed_since": "2026-12-22T08:00:12.000000Z",
  "max_modified_at": "2026-12-22T08:09:41.123456Z",
  "replay": false,
  "row_count": 1
}
```

De value bevat geen persoonsgegevens: alleen id's, een bestandsnaam, tijdstippen en een aantal.
De producer van Camel heeft `enable.idempotence=true` en `acks=all`.
Geeft de broker geen bevestiging, dan is dat een fout, en gaat die door de retry van §7.

**Het topic.**
`srdp.uc3.delivered` heeft dezelfde instellingen als `srdp.gold.materialized`: één partitie, replicatie 1, `cleanup.policy=delete`, 7 dagen retentie, 64 MiB als bovengrens, en segmenten van 1 dag en 16 MiB (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:85-97`).
`kafka-init` maakt het topic met `--if-not-exists`, met het script van §7.3.

**De leversensor.**
`hhs_uc3_delivery_sensor` is een gewone `@dg.sensor` in `dagster-code-hhs`, met `minimum_interval_seconds=30` en `default_status=RUNNING`, gebouwd met `make_uc3_delivery_sensor(settings)`.
De settings zijn `Uc3DeliveryEventSettings` met `env_prefix="HHS_UC3_EVENTS_"`: `BOOTSTRAP_SERVERS`, `USERNAME` en `PASSWORD` als `Secret[str]`.

Per tick doet de sensor het volgende.

1. Hij leest de cursor als de volgende offset op partitie 0, of begint zonder cursor bij het begin van het topic.
2. Hij maakt een `confluent_kafka.Consumer` met de principal `lineage`, `group.id=hhs-uc3-delivery-sensor` en `enable.auto.commit=false`. Hij wijst de partitie toe met `assign` op die offset, en commit nooit. De cursor in Dagster is de enige plaats van de offset *(eigen keuze)*.
3. Hij leest berichten tot er 2 seconde niets komt, tot 100 berichten, of tot 10 seconde voorbij zijn. Daarna sluit hij de consumer.
4. Een bericht met een andere `ce_type` of `ce_subject` slaat hij over.
5. Een ander bericht parseert hij met het Pydantic-model `Uc3DeliveryEvent`. Hij maakt er een `dg.AssetMaterialization` van voor `hhs_uc3/hr_csv_delivery`, met de metadata uit de tabel hieronder.
6. Hij geeft `dg.SensorResult(asset_events=[...], cursor=<laatste offset + 1>)` terug. De daemon schrijft de materialisaties en daarna de cursor (§2.5).

| Metadata | Bron in de value |
|---|---|
| `uc3/ce_id` | `source_ce_id` |
| `uc3/run_id` | `run_id` |
| `uc3/file_name` | `file_name` |
| `uc3/changed_since` | `changed_since` |
| `uc3/max_modified_at` | `max_modified_at` |
| `uc3/replay` | `replay` |
| `dagster/row_count` | `row_count` |

`uc3/ce_id` blijft de `ce_id` van het goudevent, zodat de telling van §9.3 en het run-id van §10.4 niet veranderen.

Een value die niet parseert, laat de tick falen met de offset in de foutmelding. De cursor blijft dan staan, en de beheerder ziet een rode tick *(eigen keuze)*.
Camel is de enige producer en het contract ligt vast, dus zo'n event is een bug die zichtbaar moet zijn.
Is Kafka onbereikbaar, dan leest de tick niets en blijft de cursor staan.
De tick duurt zo hooguit ongeveer 10 seconde, ruim onder de standaard time-out van 60 seconde voor een sensor.

**Dubbels.**
Een herhaald leverevent geeft een tweede materialisatie met dezelfde `uc3/ce_id`.
Dat gebeurt als de broker het event bewaarde maar Camel de bevestiging niet kreeg, of als de daemon uitvalt tussen de materialisaties en de cursor (§2.5).
De lineage-sensor stuurt dan twee keer hetzelfde run-id naar Marquez (§10.4), en Marquez houdt één run.
In de tests van §9.3 treedt geen van beide op, dus daar telt de test precies één materialisatie.

**Netwerk.**
De leversensor bereikt Kafka vanuit `dagster-code-hhs` over het netwerk `db` (§2.5).
Camel zit niet op `app` of `db`, en deelt dus geen netwerk met `dagster-webserver` of `dagster-code-hhs` (§13.1) *(eigen keuze na spec-review, r1-f9)*.
Zo heeft de integratielaag ook in Compose geen pad naar de webserver, zoals het besluit bij #104 vraagt.
In productie moeten het datacluster en het integratiecluster allebei Kafka bereiken (#104).

### 10.3 Datasetnaam per asset (SRDP)

De bridge krijgt een publieke functie `dataset_identity(node) -> tuple[str, str]`.
Heeft de asset de metadata `openlineage/namespace` en `openlineage/name`, dan geeft de functie die terug.
Anders geeft hij `ducklake` en de tabelnaam uit de asset key, zoals nu (§2.4).
De bridge gebruikt de functie voor de inputs en de outputs.
Heeft een asset `openlineage/namespace`, dan maakt de bridge ook zonder `dagster/row_count` een output-dataset.
Voor de assets zonder die metadata verandert er dus niets. `gold_ods` krijgt de metadata wel (§4.3), en heeft daarna een output-dataset.

De bridge krijgt ook een publieke functie `materialization_events(record, asset_graph, run_key) -> list[RunEvent]`.
Die bevat de lus-body van `emit_openlineage_events` (code, `src/srdp/lineage/openlineage_bridge.py:143-182`), en `emit_openlineage_events` gebruikt hem met `run_key = dagster_run.run_id`.
Het run-id van een event is `uuid5(NAMESPACE_URL, "<run_key>:<asset key>")`, zoals nu op `:153` *(eigen keuze na spec-review, r1-f10)*.
De UC3-sensor geeft `uc3/ce_id` als `run_key` (§10.4), omdat een runloze materialisatie `run_id = ""` heeft (§2.5).
Beide wijzigingen gaan in `DEMO-CHANGES.md` met "Upstream? ja", omdat ze generiek zijn.

Zo gebruiken de run-sensor en de UC3-sensor dezelfde naam voor dezelfde asset, en sluit het pad in Marquez aan.

### 10.4 De sensor

`hhs_uc3_lineage_sensor` is een gewone `@dg.sensor` met `minimum_interval_seconds=30` en `default_status=RUNNING`, gebouwd met `make_uc3_lineage_sensor(settings)` zoals `make_lineage_sensor` (code, `projects/hhs-hr/src/etl/lineage.py:46-69`).

Per tick doet de sensor het volgende.

1. Hij leest de cursor als `storage_id`, of begint zonder cursor bij het begin.
2. Hij haalt de materialisaties van `hhs_uc3/hr_csv_delivery` na de cursor op, oplopend, met `limit=25` (§2.5).
3. Per materialisatie stuurt hij twee `RunEvent`s naar Marquez.
   - Job `srdp` / `hhs_api/oeapi_persons`, met de datasets van de `deps` van die asset als inputs en de API-dataset als output.
   - Job `srdp` / `hhs_uc3/hr_csv_delivery`, met de API-dataset als input en de SFTP-dataset als output, met `outputStatistics.rowCount` uit `dagster/row_count`.
4. Het run-id van elk event is `uuid5(NAMESPACE_URL, "<uc3/ce_id>:<asset key>")`, net als de bridge doet met het run-id van Dagster (code, `src/srdp/lineage/openlineage_bridge.py:153`). Een herhaald leverevent geeft zo hetzelfde run-id.
5. Hij zet de cursor op de laatste `storage_id`.

De `eventTime` is het tijdstip van de materialisatie.
`eventType` is `COMPLETE`.
De API-stap heeft geen eigen materialisatie, omdat de API op elke aanroep de actuele stand teruggeeft. Daarom leidt de sensor die stap uit de asset-graaf af (besluit).

Een `@asset_sensor` valt af, omdat die per tick alleen de nieuwste materialisatie leest (§2.5).
Een run-status-sensor valt af, omdat er geen run is (§2.5).
Faalt het versturen naar Marquez, dan gooit de sensor een fout met de `ce_id`. Of Dagster de cursor van een gewone sensor dan laat staan, is niet getest (§14).

### 10.5 Het pad in Marquez

Na een levering kent Marquez dit pad.

```text
ducklake:ducklake.gold.hr_employee
  -> job srdp:gold_ods
  -> dataset postgres://postgres:5432:ods.public.hr_employee
  -> job srdp:hhs_api/oeapi_persons
  -> dataset <HHS_UC3_OEAPI_LINEAGE_NAMESPACE>:/persons
  -> job srdp:hhs_uc3/hr_csv_delivery
  -> dataset sftp://uc3-sftp-receiver:2222:/upload/hr
```

Het eerste en tweede deel komen uit de run-sensor, het derde en vierde uit de UC3-sensor.

### 10.6 De controle

`projects/hhs-hr/src/etl/uc3_check.py` vraagt Marquez om de lineage van de SFTP-dataset met `GET /api/v1/lineage?nodeId=dataset:<namespace>:<naam>&depth=20`.
Hij loopt de `inEdges` terug en slaagt als hij `dataset:ducklake:ducklake.gold.hr_employee` bereikt.
Marquez slaat een DuckLake-tabel op met de volledige naam van `asset_key_path_to_table_ref` (code, `src/srdp/io/ducklake.py:491-512`, en het opgenomen antwoord in `tests/projects/hhs_hr/etl/test_lineage_check.py:18-21`).
`just hhs-check-uc3` draait de controle in `dagster-code-hhs`, zoals `hhs-check-lineage` (code, `Justfile:213-214`).
Een namespace met `:` en `/` in een `nodeId` is niet getest in Marquez 0.51.1 (§14).

`lineage_check.expected_names` neemt alleen de materialiseerbare assets mee, en bepaalt per asset de verwachte namespace en naam met `dataset_identity`.
`missing_lines` vergelijkt dan paren van namespace en naam, en de parameter `ods_keys` vervalt, omdat `gold_ods` zijn eigen datasetnaam krijgt (§4.3) *(eigen keuze na spec-review, r1-f14)*.
Zonder die wijziging zou `hhs-check-lineage` de twee externe assets als `ducklake`-datasets verwachten, en rood worden (code, `projects/hhs-hr/src/etl/lineage_check.py:45-79`).
`openmetadata_check.expected_tables` neemt om dezelfde reden alleen de materialiseerbare assets mee (§2.4). Zijn parameter `ods_keys` blijft, omdat de ODS geen tabel in DuckLake is.

## 11. SFTP-ontvanger

De dienst `uc3-sftp-receiver` draait OpenSSH `sshd` met alleen `internal-sftp`, als gebruiker `65532`, op poort 2222.

- `PasswordAuthentication no`, `PubkeyAuthentication yes`, `AllowUsers uc3`, `ForceCommand internal-sftp`, en geen TCP- of agent-forwarding.
- De hostsleutel komt uit het secret (§12.2). `authorized_keys` komt uit de volume van `uc3-sftp-keys`.
- De entrypoint wacht tot `authorized_keys` bestaat, en start dan `sshd` *(eigen keuze na spec-review, r1-f14)*.
- De uploadmap staat op de volume `uc3-sftp-data`.
- Geen gepubliceerde poort. De dienst zit alleen op een eigen netwerk `uc3`, samen met `uc3-camel` en `uc3-replay`.

Zonder root kan `sshd` geen chroot doen en alleen inloggen als de gebruiker waaronder hij draait.
Dat past bij één afnemer.
Of OpenSSH zo start op een read-only root-filesystem, is niet gemeten (§14).

**Image.**
dhi.io heeft geen sshd-image (§2.7).
De image komt in `deploy/docker/uc3-sftp-receiver/Dockerfile`, naast `deploy/docker/hhs-kafka-connect/`, op `dhi.io/alpine-base:3.23-dev` met `openssh-server`, vastgepind op digest.
De runtime houdt de shell, omdat `sshd` bij de start zijn sleutels uit de omgeving en de volume moet schrijven *(eigen keuze na spec-review, r1-f9)*.
Dat wijkt af van de regel dat een runtime-stage geen shell heeft (code, `docs/security.md:109`). De afwijking is aanvaardbaar, omdat de ontvanger een testvoorziening van de demo is, geen platformdienst. `DEMO-CHANGES.md` en de PR noemen haar.
De image heeft de gebruiker `uc3` met uid `65532` in `/etc/passwd`, en `uc3-sftp-keys` schrijft `authorized_keys` als `65532` met mode 600, zodat `StrictModes` slaagt *(eigen keuze na spec-review, r1-f15)*.

## 12. Kafka, database en secrets

### 12.1 Kafka

Camel krijgt de principal `uc3`, met het wachtwoord uit het secret (§12.4).

| Resource | ACL |
|---|---|
| topic `srdp.gold.materialized` | `Read`, `Describe` |
| group `uc3-hr-csv-delivery` | `Read` |
| topic `srdp.uc3.dlt` | `Read`, `Write`, `Describe` |
| topic `srdp.uc3.delivered` | `Write`, `Describe` |
| group `uc3-replay` | `Read` |

De leversensor in `dagster-code-hhs` krijgt de principal `lineage` *(eigen keuze)*.
`publisher` van #30 houdt zo alleen schrijfrecht, en `lineage` alleen leesrecht.

| Resource | ACL |
|---|---|
| topic `srdp.uc3.delivered` | `Read`, `Describe` |
| group `hhs-uc3-delivery-sensor` | `Read` |

De idempotente producer van Kafka heeft geen `IdempotentWrite` op het cluster nodig (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:384`).
De JAAS-regel van de listener `INTERNAL` in `deploy/docker/docker-compose.hhs.yml` krijgt `user_uc3="${KAFKA_UC3_PASSWORD:?...}"` en `user_lineage="${KAFKA_LINEAGE_PASSWORD:?...}"`, naast de principals van #30, #102 en #103 (§2.1) *(eigen keuze na spec-review, r1-f7)*.
De overlay van pad D raakt die regel niet. Zo blijft elke principal die later in de basis bijkomt, zoals `camel-soap`, ook met de overlay werken.
De ACL's komen in het blok "UC3 (#98)" van `hhs-kafka-init.sh` (§7.3).

De consumers gebruiken de instellingen van de spike, met `autoOffsetReset=earliest` (§7.1).
Met `earliest` ziet Camel ook het eerste event, als dat er was voordat `uc3-camel` de group binnenkwam. Dat kan, omdat `uc3-camel` geen `depends_on` op `kafka` heeft (§13.1).
Bij de eerste start leest Camel zo tot zeven dagen aan oude events. Het oudste event met nieuws geeft een volledige levering, omdat er nog geen watermerk is. Elk volgend event met een hogere `max_modified_at` geeft een levering van de wijzigingen daarna, en de andere events slaat stap 4 over (§6.2).

### 12.2 SSH-sleutels

`deploy/secrets.toml` krijgt een nieuw format `ssh-ed25519`.
`local_secrets.py` maakt de sleutel met `ssh-keygen -t ed25519 -N "" -q`, en zet de private sleutel base64-gecodeerd op één regel in `.env`.
`ssh-keygen` staat op de Mac en op Linux. De standaardbibliotheek van Python kan zelf geen ed25519-sleutel maken (§2.6).

De init-container `uc3-sftp-keys` draait de image van de ontvanger, leest beide private sleutels, en schrijft de publieke helften.

- `known_hosts` met de host-sleutel van `uc3-sftp-receiver`, naar de volume `uc3-client-keys`. `uc3-camel` en `uc3-replay` mounten die read-only. De regel heeft de vorm `[uc3-sftp-receiver]:2222 ssh-ed25519 <sleutel>`, omdat de poort geen 22 is *(eigen keuze na spec-review, r1-f13)*. Een deploy-test of een JUnit-test controleert die vorm.
- `authorized_keys` met de client-sleutel, naar de volume `uc3-server-keys`. `uc3-sftp-receiver` mount die read-only.

`uc3-camel` krijgt alleen de client-sleutel, en `uc3-sftp-receiver` alleen de host-sleutel.

De runtime-image van Camel heeft geen shell (code, `docs/security.md:109`), dus `uc3-camel` heeft geen entrypoint-script *(eigen keuze na spec-review, r1-f9)*.
Camel geeft de client-sleutel als bytes aan de optie `privateKey` van `sftp`. Of 4.22 die optie als bytes uit een property accepteert, controleert de bouw (§14).
De image van de ontvanger is wel een `-dev`-variant met shell (§11), dus `uc3-sftp-keys` en de ontvanger mogen een script draaien.

### 12.3 Zitadel

`HHS_ACCOUNTS` krijgt `("hhs-uc3-camel", "UC3", True)` (code, `src/srdp/setup/local_secrets.py:539`).
`ensure_compose_hhs` zet `HHS_UC3_CLIENT_ID` en `HHS_UC3_CLIENT_SECRET` ook in `deploy/docker/.env`, zoals `SRDP_PROJECT_ID` (code, idem `:714`).
Het secret blijft ook in `~/.config/srdp-hhs/zitadel-service-accounts.secrets`, met mode 600.
`gravitee_setup.py` abonneert `hhs-uc3-camel` op de gateway (§4.2).

Camel haalt het token bij `https://auth.<domein>/oauth/v2/token`.
De naam `auth.<domein>` wijst naar Traefik. Op het netwerk `integration` krijgt Traefik dezelfde alias `auth.${SRDP_DOMAIN}` als op `app` (§13.1).
Of Compose de netwerken van de overlay samenvoegt met die van de basis, is niet getest (§14). Een test in `tests/deploy/` leest `docker compose config` en eist voor Traefik de netwerken `app` en `integration`, elk met de alias `auth.${SRDP_DOMAIN}`.
Camel vraagt de API op bij de gateway, zonder Traefik (§4.2). Een alias `api.<domein>` is daarom niet nodig *(eigen keuze na spec-review, r1-f4)*.
Camel vertrouwt de mkcert-root-CA voor `auth.<domein>`. Een kleine Java-bean leest `mkcert-root-ca.pem` met `CertificateFactory`, bouwt er een `SSLContext` mee, en geeft die aan de HTTP-component *(eigen keuze na spec-review, r1-f9)*.
Er is dus geen `keytool` en geen script bij de start nodig.

### 12.4 Overzicht van secrets

| Secret en key in `deploy/secrets.toml` | Variabele in `.env` | Format | Gebruikt door |
|---|---|---|---|
| `srdp-kafka` / `uc3-password` | `KAFKA_UC3_PASSWORD` | `alnum:24` | `kafka` (in de HHs-overlay), `uc3-camel`, `uc3-replay` |
| `srdp-kafka` / `lineage-password` | `KAFKA_LINEAGE_PASSWORD` | `alnum:24` | `kafka`, `dagster-code-hhs` |
| `srdp-uc3` / `db-password` | `UC3_DB_PASSWORD` | `alnum:24` | `uc3-setup`, `uc3-camel`, `uc3-replay` |
| `srdp-uc3-sftp` / `client-private-key` | `UC3_SFTP_CLIENT_PRIVATE_KEY` | `ssh-ed25519` | `uc3-sftp-keys`, `uc3-camel`, `uc3-replay` |
| `srdp-uc3-sftp` / `host-private-key` | `UC3_SFTP_HOST_PRIVATE_KEY` | `ssh-ed25519` | `uc3-sftp-keys`, `uc3-sftp-receiver` |
| geen, `just hhs-zitadel` | `HHS_UC3_CLIENT_ID`, `HHS_UC3_CLIENT_SECRET` | Zitadel | `uc3-camel`, `uc3-replay` |

`.env.example` krijgt de vijf regels uit `deploy/secrets.toml` leeg, zoals `tests/setup/test_local_secrets.py` eist.
De vijf variabelen uit `deploy/secrets.toml` gebruiken `${...:?...}` in Compose. `just docker-secrets` maakt ze bij elke `up`.
`kafka` staat in de HHs-overlay, dus ook `just hhs-up` vraagt `KAFKA_UC3_PASSWORD` en `KAFKA_LINEAGE_PASSWORD`, net als `KAFKA_CAMEL_SOAP_PASSWORD` van #103. `just docker-secrets` maakt ze, dus pad A start zoals nu.
`HHS_UC3_CLIENT_ID` en `HHS_UC3_CLIENT_SECRET` gebruiken `${...:-}`, omdat alleen `just hhs-zitadel` ze maakt, en dat recept pas na een geslaagde `beelink-up` mag (code, `scripts/beelink_stack.py:615-623`, `:662-684`) *(eigen keuze na spec-review, r1-f3)*.
Zijn ze leeg, dan start `uc3-camel` wel, logt hij bij elk event dat het token ontbreekt, en gaat het event na de retries naar de dead-letter-topic.
De volgorde op een nieuwe stack is `beelink-up`, `beelink-zitadel`, en dan nog een `beelink-up`, zodat `uc3-camel` de waarden krijgt.
Niets komt in `srdp.toml`.

**Database.**
De database `uc3` komt niet in `srdp.toml` *(eigen keuze na spec-review, r1-f1)*.
`srdp-setup` faalt als een rol uit `[setup]` geen `SETUP_PASSWORDS__<ROLE>` heeft (code, `src/srdp/setup/bootstrap.py:133-144`), en Zitadel, Dagster en Marquez wachten op `srdp-setup`.
Een rol in `srdp.toml` zou dus pad A breken zonder wachtwoord, en de chart moet dezelfde `[setup]` hebben (code, `tests/deploy/test_chart.py:87-93`).
De overlay van pad D krijgt daarom de dienst `uc3-setup`, met `extends` op `srdp-setup`, het bestand `deploy/docker/pad-d-setup.toml` als config, en `SETUP_PASSWORDS__UC3=${UC3_DB_PASSWORD:?...}`.
Dat bestand heeft `manage_databases = true` en één database `uc3` met rol `uc3`.
`srdp-setup` leest zijn config van het vaste pad `/etc/srdp/srdp.toml` (code, `src/srdp/setup/bootstrap.py:27`, `:81`), dus `uc3-setup` mount `pad-d-setup.toml` op dat pad.
`uc3-setup` krijgt een eigen `container_name: srdp-uc3-setup`, want `extends` neemt `container_name: srdp-setup` over (code, `deploy/docker/docker-compose.yml`, dienst `srdp-setup`) *(eigen keuze na spec-review, r1-f11)*.
`dagster-code-hhs` doet hetzelfde na zijn `extends` (code, `deploy/docker/docker-compose.hhs.yml:66-75`).
`uc3-setup` laat ook de volume van DuckLake en de variabelen van Garage weg, want hij maakt alleen de database `uc3`.
De PR van de bouw noemt elk nieuw secret met bestand en key, zoals `AGENTS.md` vraagt.

## 13. Compose, Beelink en recepten

### 13.1 Diensten

Alle diensten van UC3 komen in `deploy/docker/docker-compose.pad-d.yml`, de overlay van pad D (§2.6).

| Dienst | Netwerken | `restart` | Bijzonder |
|---|---|---|---|
| `uc3-camel` | `integration`, `uc3` | `unless-stopped` | geen `depends_on` op `kafka`, zoals de listener van #30 |
| `uc3-replay` | `integration`, `uc3` | `no` | `profiles: [uc3-replay]`, zodat `up` hem niet start |
| `uc3-sftp-keys` | geen | `on-failure` | eenmalig, net als `kafka-init` |
| `uc3-sftp-receiver` | `uc3` | `unless-stopped` | geen `depends_on`; wacht zelf op de sleutelbestanden (§11) |
| `uc3-setup` | `db` | `on-failure` | eenmalig, `extends` op `srdp-setup` (§12.4) |

De topics en ACL's maakt de bestaande dienst `kafka-init` (§7.3).

**Het netwerk `integration`.**
De overlay maakt het netwerk `integration` (naam `srdp-integration`) *(eigen keuze na spec-review, r1-f9)*.
Daarop zitten alleen de diensten die Camel nodig heeft: `kafka`, `postgres` (voor de database `uc3`), `traefik` met de alias `auth.${SRDP_DOMAIN}` (§12.3) en `gravitee-gateway` (§4.2).
De overlay voegt dat netwerk toe aan die vier diensten, en laat hun andere netwerken staan.
`dagster-webserver`, `dagster-code-hhs` en `dagster-daemon` zitten er niet op.
Een test in `tests/deploy/` leest `docker compose config` en eist dat `uc3-camel` en `uc3-replay` geen netwerk delen met `dagster-webserver` of `dagster-code-hhs`.
De SOAP-dienst `camel` van #103 blijft op `db`. Dat verhuizen hoort bij #103.

Geen dienst publiceert een poort.
Elke dienst krijgt `cap_drop: [ALL]` en `no-new-privileges:true`. `read_only: true` geldt voor `uc3-camel` en `uc3-replay`, en voor de andere drie als de meting het toelaat.
De overlay geeft `dagster-code-hhs` ook `HHS_UC3_EVENTS_BOOTSTRAP_SERVERS=kafka:9092`, `HHS_UC3_EVENTS_USERNAME=lineage` en `HHS_UC3_EVENTS_PASSWORD=${KAFKA_LINEAGE_PASSWORD:?...}`.
`uc3-camel` heeft geen `depends_on` op `kafka` of de ontvanger. Een storing van een van die diensten mag `just beelink-up` niet rood maken, om dezelfde reden als in #30 (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:468-472`).

### 13.2 Beelink

`docker-compose.beelink.yml` krijgt de `:ro,z`-labels op elke bind-mount van pad D en vervangt tmpfs-opties met `uid=` (code, `DEMO-CHANGES.md`, regel over `docker-compose.beelink.yml`).
`tests/deploy/test_compose_beelink.py` krijgt de nieuwe variabelen in `HHS_REQUIRED_ENV`, en moet groen zijn na elke Compose-wijziging.

### 13.3 Recepten

| Recept | Wat het doet |
|---|---|
| `pad-d-up` | uit #102; start ook de diensten van §13.1 |
| `hhs-uc3-replay [halt-after-write]` | §8; het argument zet `UC3_HALT_AFTER_WRITE=true` op `uc3-replay`, alleen voor de test van §9.3. Een ander argument geeft exit 2. |
| `hhs-uc3 <actie> <dienst>` | `stop` of `start` op `uc3-camel` of `uc3-sftp-receiver`. Het recept weigert al het andere, net als `hhs-kafka` uit #30. |
| `hhs-uc3-schedule <on\|off>` | zet `hhs_hr_chain_schedule` aan of uit via GraphQL in `dagster-code-hhs` |
| `hhs-uc3-dlt` | toont de berichten op `srdp.uc3.dlt` (§9.3) |
| `hhs-uc3-files` | toont de bestanden in de uploadmap van de ontvanger |
| `hhs-uc3-chain` | start `hhs_hr_chain_job` via GraphQL `launchRun` in `dagster-code-hhs`, wacht tot de run klaar is en toont het run-id *(eigen keuze na spec-review, r1-f11)* |
| `hhs-uc3-reset` | leegt `uc3_watermark`, `uc3_delivery` en de idempotentie-tabel (§9.3) |
| `hhs-check-uc3` | de controle van §10.6 |

Alle recepten behalve `pad-d-up` beginnen met `hhs-`, dus ze werken via `just beelink-run` (§2.6).
Zonder `COMPOSE_FILE` gebruiken de recepten `{{pad_d_compose}}`, net als de recepten van #103 (§2.6).

**Overlays bij `run`.**
`hhs-uc3-replay` maakt een nieuwe container met `run`.
Een recept met expliciete `-f`-bestanden negeert `COMPOSE_FILE` (code, `Justfile:162`), en `beelink-run` geeft geen `COMPOSE_FILE` door (code, `scripts/beelink_stack.py`, de functie die `just` aanroept).
Zonder aanpassing mist zo'n container op de Beelink de `z`-labels en de tmpfs zonder `uid=`.
De `hhs-uc3`-recepten gebruiken daarom `COMPOSE_FILE` als die gezet is, zoals `hhs-zitadel` (code, `Justfile:268`), en `beelink-run` zet `COMPOSE_FILE` op `beelink_compose_files` *(eigen keuze na spec-review, r1-f4)*.
Een test in `tests/scripts/` controleert dat `beelink-run` die variabele doorgeeft.

### 13.4 De demo

`docs/demo/uc3.md` beschrijft de stappen.

1. Draai `just hhs-seed mutate-fte` en materialiseer de keten, of wacht op de schedule.
2. Toon `just hhs-uc3-files`. Er staat een nieuw bestand met medewerker `100042` en fte `1.0`.
3. Toon in Dagster de materialisatie van `hhs_uc3/hr_csv_delivery`, en in Marquez het pad van Gold naar de levering.
4. Stop de ontvanger met `just hhs-uc3 stop uc3-sftp-receiver`, en laat een wijziging door de keten gaan. De log van `uc3-camel` toont de retries, en de dead-letter-topic heeft een bericht.
5. Start de ontvanger en draai `just hhs-uc3-replay`. Het bestand verschijnt één keer.

Komt er tussen stap 4 en 5 een run van de schedule, dan levert `uc3-camel` de wijziging al met dat event, en slaat de replay het oude event over (§6.2).
Het bestand verschijnt dan ook één keer, met de `run_id` van de latere run. Het demoscript zegt dat.

## 14. Wat gemeten is en wat niet

Gemeten op 2026-12-22 op de werkplek van de maintainer (Fedora, x86_64), zonder de stack aan te raken.

- De versies van Camel op Maven Central en camel.apache.org/releases (§2.7).
- De tags van `dhi.io/eclipse-temurin`, `dhi.io/maven`, `dhi.io/alpine-base` en `dhi.io/debian-base`, en dat dhi.io geen sshd-image heeft (§2.7).
- De broncode van Dagster 1.13.20 en `dagster-webserver` 1.13.20 voor §2.5.

Gemeten door de spike van #95 op de Beelink, met Camel 4.22.3 en Kafka 4.4.0 (§2.8).

- Retry, dead-letter, herstart en replay met de idempotente consumer, `eager=false` en `completionEager=true`.
- Kafka-headers als `byte[]`, en de `StringHeaderDeserializer` als oplossing.
- Het geheugen van Camel met een heap van 192 MiB.

Alleen uit documentatie of broncode bekend, en niet getest:

- een replay die zelf faalt en de JVM met een exitcode ongelijk aan nul stopt, want de spike schreef terug naar het hoofdtopic (§8);
- `fileExist=Ignore` samen met `tempPrefix` en `doneFileName` in 4.22 (§6.6);
- een directe aanroep van `gravitee-gateway:8082` zonder de host `gateway.<domein>` (§4.2);
- of Dagster de cursor van een gewone sensor laat staan als de sensor faalt (§10.2, §10.4);
- of een consumer met `assign` en zonder commit een `group.id` en de group-ACL nodig heeft (§10.2);
- hoe lang een tick van de leversensor duurt als de broker onbereikbaar is (§10.2);
- een `nodeId` met `:` en `/` in de namespace bij Marquez 0.51.1 (§10.6);
- `sshd` als `65532` op een read-only root-filesystem, en het kopiëren naar `alpine-base` (§11);
- of `alpine-base` uid `65532` al aan een andere gebruiker geeft (§11);
- of `sftp` in 4.22 de optie `privateKey` als bytes uit een property accepteert (§12.2);
- `extends` op `srdp-setup` met een eigen config op `/etc/srdp/srdp.toml` (§12.4);
- het geheugen van `uc3-camel` en `uc3-sftp-receiver` naast de stack;
- hoe Compose de netwerken en aliassen van een overlay samenvoegt met die van de basis (§12.3, §13.1).

## 15. Zelf gekozen

| Keuze | Reden |
|---|---|
| Camel Main 4.22.3 LTS met YAML DSL | Nieuwste LTS, en dezelfde runtime als de spike van #95 en de SOAP-koppeling van #103 (§5). |
| Module `uc3` in de reactor `integration/` | Eén Camel-versie, één build-image en één recept, met een eigen container (§3, §5). |
| `StringHeaderDeserializer` op de Kafka-component | Elke route krijgt de `ce_*`-headers als tekst, zoals de spike vraagt (§5). |
| Filter op `ce_subject = gold/hr_employee` | `modified_at` van de medewerker dekt ook contracten (§4.1). |
| Watermerk dat een event zonder nieuws overslaat | Geen CSV met grensrijen elke tien minuten, en een verouderde replay doet niets (§6.2). |
| Vaste bestandsnaam per run met `fileExist=Ignore` | Herhalen van de leverstappen geeft geen tweede bestand (§6.4, §9). |
| `eager=false` en `completionEager=true` op de idempotent consumer | Gemeten door de spike: geen verlies en geen dubbel bij een herstart (§9.2). |
| Consumer-instellingen van de spike, met `autoOffsetReset=earliest` | `latest` mist het eerste event, en `breakOnFirstError` met één record per poll slaat geen mislukt record over (§7.1, §12.1). |
| Bestand met alleen een kopregel als er geen rijen zijn | Elk event met nieuws geeft precies één bestand (§6.5). |
| Engelse kolomnamen | Ze volgen de velden van OEAPI (§6.5). |
| 4xx van de API zonder retry naar de dead-letter-topic | Een retry lost een configuratiefout niet op (§7.2). |
| Geen tekst van de exception in de dead-letter-topic | De tekst kan een token of een pad bevatten (§7.2). |
| Naam `srdp.uc3.dlt` | Het achtervoegsel van #95 en #103, in de naamruimte van UC3 (§7.3). |
| Retentie van 30 dagen op de dead-letter-topic | Tijd om de ontvanger te herstellen (§7.3). |
| Topics, ACL's en JAAS in de bestaande bestanden van Kafka | Eén JAAS-regel en één init-script voor alle principals, zoals #102 en #103 (§7.3, §12.1). |
| Replay als eenmalige container (besluit) | Geen beheer-endpoint, en het werkt via `beelink-run` (§8). |
| Replay levert direct, zonder terug te schrijven naar het hoofdtopic | Geen schrijfrecht op het gedeelde topic, en geen herhaald event voor de listener (§8). |
| Leverevent op Kafka (besluit bij #104) | De integratielaag koppelt alleen via events en de API, en heeft geen pad naar de Dagster-webserver (§10.2). |
| Eigen topic `srdp.uc3.delivered` met de vorm van #30 | Geen schrijfrecht op het gedeelde topic, en dezelfde headers voor elke afnemer (§10.2). |
| Kafka-offset als cursor van de leversensor | Eén plaats voor de offset, zonder commit naar de broker (§10.2). |
| Principal `lineage` naast `publisher` | Elke principal schrijft of leest, en doet niet allebei (§12.1). |
| Rode tick bij een onleesbaar leverevent | Een bug in het contract blijft zichtbaar (§10.2). |
| API-stap afgeleid uit de asset-graaf (besluit) | Camel meldt één keer, en de API materialiseert niets (§10.4). |
| Gewone sensor met cursor | `@asset_sensor` slaat leveringen over, en een run-status-sensor ziet geen runloze materialisatie (§10.4). |
| `dataset_identity` en `materialization_events` in de SRDP-bridge | Eén naam per asset in beide sensoren, en de functies zijn generiek (§10.3). |
| Datasetnaam van `gold_ods` uit `OdsSettings`, standaard `postgres://postgres:5432` / `ods.public.hr_employee` | De ODS krijgt een output-dataset met de echte tabelnaam, en het pad in Marquez sluit aan (§4.3). |
| `ssh-keygen` voor het format `ssh-ed25519` | De standaardbibliotheek kan geen ed25519-sleutel maken (§12.2). |
| Init-container voor de publieke sleutels | Elke dienst krijgt alleen zijn eigen private sleutel (§12.2). |
| sshd als `65532` zonder chroot | Eén afnemer, en geen root in de container (§11). |
| Diensten van UC3 in de overlay van pad D | Pad A start geen dienst van UC3 (milestone Pad D) (§13.1). |
| Netwerk `integration` zonder Dagster | De integratielaag bereikt de Dagster-webserver ook in Compose niet (§13.1). |
| Camel roept de gateway direct aan | Issue #98 vraagt de gateway, en een alias `api.<domein>` is dan niet nodig (§4.2). |
| Replay stopt `uc3-camel` zolang hij loopt | Eén consument van watermerk en repository (§8). |
| Stacktest op de host via `hhs-`-recepten, met `SRDP_PAD_D_UC3` en `SRDP_UC3_RUNNER` | Dezelfde test werkt op de Mac en via `beelink-run`, en CI slaat hem over (§9.3). |
| `UC3_HALT_AFTER_WRITE` voor de herstarttest | Het venster tussen schrijven en commit is zo altijd te raken, in één aanroep via `beelink-run` (§9.3). |
| Lineage-namespace van de API los van de aanroep-URL | De naam in Marquez blijft gelijk als de gateway of zijn versiepad verandert (§10.1). |

## 16. Open punten

### 16.1 Voor de bouw

- **Replay die faalt.** Hoe stopt de replay zonder het bericht te verliezen, en met een exitcode ongelijk aan nul (§8)? De spike mat dat geval niet. De test van §9.3 bewijst de gekozen vorm.
- **OpenTelemetry.** De spike toonde dat een trace over de Kafka-header `traceparent` doorloopt (§2.8). Dat is geen eis voor #98.
- **Rate limiting.** Het plan van de gateway laat 60 aanvragen per minuut toe (§2.2). De demo blijft daar ruim onder. Een grotere populatie vraagt een eigen plan voor `hhs-uc3-camel`.

### 16.2 Overig

- **Kafka tussen twee clusters.** Camel in het integratiecluster schrijft het leverevent, en de leversensor in het datacluster leest het (§10.2). #104 legt het netwerkpad naar Kafka vast, en #105 waar Kafka in productie draait.
- **Afnemer die bestanden weghaalt.** Die ontdubbelt op de bestandsnaam (§9.2).
- **De SOAP-dienst op het netwerk `db`.** `camel` van #103 deelt `db` met de Dagster-webserver (§2.7). Of die dienst naar `integration` verhuist, hoort bij #103 of een eigen issue.

## 17. Acceptatiecriteria

De criteria van het issue, met de test die elk bewijst.

- [ ] **AC1.** `just pad-d-up` start pad D. Na `seed mutate-fte` en één run staat er op de ontvanger één bestand `hhs-hr-medewerkers-<run_id>.csv` met medewerker `100042` en fte `1.0`. Bewijs: de PR-body met `just hhs-uc3-files` en de inhoud.
- [ ] **AC2.** Met een gestopte ontvanger toont de log van `uc3-camel` vijf pogingen, en daarna staat er precies één bericht op `srdp.uc3.dlt` met de `ce_id` van die run. Bewijs: stap 2 tot en met 5 van de test in §9.3.
- [ ] **AC3.** Na herstel levert `just hhs-uc3-replay` het bestand precies één keer, ook als het recept twee keer draait en Camel tussendoor herstart. Bewijs: de twee tests van §9.3.
- [ ] **AC4.** Marquez toont een pad van `ducklake:ducklake.gold.hr_employee` naar de SFTP-dataset. Bewijs: `just hhs-check-uc3` geeft exit 0 (§10.6).
- [ ] **AC5.** `DEMO-CHANGES.md` noemt de nieuwe diensten, de overlay, het netwerk `integration`, de topics, de recepten, de secrets, het abonnement op de gateway, de datasetnaam van `gold_ods` en de twee wijzigingen in de SRDP-bridge.

Tests zonder stack dekken de leversensor (offset als cursor, filter op `ce_type` en `ce_subject`, metadata uit de value, fout bij een onleesbaar event), de lineage-sensor (cursor, twee events per levering, run-id, datasetnamen), het model `Uc3DeliveryEvent`, `dataset_identity`, `materialization_events`, de datasetnaam van `gold_ods`, `lineage_check` en `openmetadata_check` met externe assets, het abonnement in `gravitee_setup.py`, het format `ssh-ed25519`, de externe assets in `Definitions` en de controle van §10.6 met een nagemaakt antwoord van Marquez.
JUnit-tests in `integration/uc3` dekken de `StringHeaderDeserializer`, de CSV-rij en `UC3_HALT_AFTER_WRITE` met de standaardwaarde.
De tests in `tests/deploy/` dekken de harding van de vijf diensten van §13.1, de afwezigheid van poorten, de SELinux-labels, de netwerken van §13.1 en de aliassen van Traefik.
AC1 tot en met AC4 vragen een draaiende stack, en het bewijs komt in de PR-body.
Op de Beelink stoppen en starten de tests de diensten alleen met `just beelink-run hhs-uc3 ...`.
