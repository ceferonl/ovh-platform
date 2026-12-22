# Ontwerp: echte CDC met Debezium en Kafka naar Bronze (#102)

Status: ontwerp, 2026-12-22.
Issue: #102, milestone Pad D.
"Code" verwijst naar een bestand met regelnummer, "gemeten" naar een meting op de Beelink op 2026-12-22.

## 1. Doel

Pad A simuleert CDC met de kolom `mutatiedatum`: dlt leest per run de rijen met een hogere `mutatiedatum` dan de vorige run (code, `projects/hhs-hr/src/etl/ingest.py:85-130`).
Een DELETE in de bron ziet pad A daardoor nooit, en een wijziging zonder nieuwe `mutatiedatum` ook niet.
Pad D laat echte CDC zien: Debezium leest de write-ahead log van de HR-bron en publiceert elke INSERT, UPDATE en DELETE op Kafka.
Dagster laadt die events append-only naar Bronze, zodat Bronze één schrijver houdt.
Silver leidt uit de events de actuele stand af, ook voor verwijderde rijen.

### Doelen

- Een INSERT, UPDATE en DELETE in de HR-bron staan na één run als drie rijen in Bronze, met `op` en LSN.
- Silver toont de actuele stand per sleutel, met een vlag voor verwijderde rijen.
- De keten draait op de Beelink-stack, en de PR noemt versies en gemeten geheugen.

### Niet-doelen

- Geen wijziging aan de assets van pad A. De drie `bronze.hr_*`-assets, de silver-, quarantaine-, gold- en platinum-assets blijven zoals ze zijn.
- Geen CloudEvents op Gold, geen `publisher`- of `subscriber`-principal en geen listener. Dat is #30.
- Geen Kubernetes. De code location `hhs-hr` bestaat alleen in Compose (code, `deploy/docker/docker-compose.hhs.yml:38`).
- Geen OEAPI op de CDC-stand. De router leest verder uit Gold.

### Anti-doelen

- Debezium of Kafka schrijft zelf in het lakehouse. Dat breekt de regel van één schrijver.
- Een Kafka-storing laat de keten van pad A falen.
- Een replicatieslot dat WAL onbeperkt vasthoudt en de schijf vult.

## 2. Wat er nu is

- De bron `hr-source` is `postgres:18-alpine` met database en gebruiker `hr`, op het netwerk `db` (code, `deploy/docker/docker-compose.hhs.yml:16-32`). `wal_level` staat op de standaard `replica`.
- De bron heeft drie tabellen met een primaire sleutel: `organisation_unit(org_unit_id)`, `employee(employee_id)` en `contract(contract_id)` (code, `projects/hhs-hr/src/seed/source.py:16-50`). Geen foreign keys.
- `hr_bronze` is een dlt-multi-asset met IO manager `dlt_bronze`, die niets opslaat (code, `projects/hhs-hr/src/etl/ingest.py:29`, `:174-220`).
- Silver leest Bronze via de standaard-IO-manager van DuckLake (code, `projects/hhs-hr/src/etl/silver.py:406-408`), en `latest_versions` houdt per sleutel de laatste versie (code, `projects/hhs-hr/src/etl/silver.py:77-88`).
- De chain-job selecteert alle assets behalve de freshness checks, elke tien minuten (code, `projects/hhs-hr/src/etl/orchestration.py:21-32`).
- Runs draaien in het proces van de code server, met `DefaultRunLauncher` (code, `config/dagster/dagster.yaml:20-22`). De omgeving van `dagster-code-hhs` geldt dus ook voor runs.
- Er draait nog geen Kafka. De spec van #30 legt de broker vast in `docker-compose.hhs.yml`, en zegt dat de overlays van pad D hem hergebruiken met een eigen principal en eigen ACL's (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:59-79`, `:580`).

## 3. Aanpakken

### 3.1 Debezium: Kafka Connect of Debezium Server

| | Kafka Connect met de Postgres-connector | Debezium Server met Kafka als sink |
|---|---|---|
| Image | `dhi.io/kafka:4.4.0` bevat Connect (`connect-distributed.sh`, `connect-runtime-4.4.0.jar`, gemeten) | geen dhi.io-image; een eigen image op een JRE-basis met de tarball van Debezium Server |
| Offsets | in een Kafka-topic | in een bestand of een eigen store |
| Productie | OVHcloud biedt managed Kafka Connect (milestone) | geen managed variant |

De keuze valt op Kafka Connect.
De connector-plugin komt uit `quay.io/debezium/connect:3.8.0.Final` in een build-stage, en de runtime staat op `dhi.io/kafka:4.4.0`.
Die Debezium-image draait zelf op `kafka-clients-4.4.0.jar` en `connect-runtime-4.4.0.jar` (gemeten), dus plugin en runtime horen bij dezelfde Kafka-versie.
De plugin-map `debezium-connector-postgres` is 6,5 MB, met de JDBC-driver `postgresql-42.7.15.jar` erin (gemeten).

### 3.2 Broker: die van #30 of een eigen broker

De spec van #30 kiest één broker in de HHs-overlay, en pad D hergebruikt hem.
Die broker bestaat nog niet, dus deze issue bouwt hem, precies volgens §6 en §8 van de spec van #30: image, listeners, SASL/PLAIN, `StandardAuthorizer`, opslag, logging, harding en `kafka-init`.
#30 voegt later de principals `publisher` en `subscriber`, het gold-topic en de listener toe.

Een aparte broker in de overlay van pad D zou na #30 twee brokers op één stack geven, en dat strijdt met de milestone ("alleen Kafka", één broker).

### 3.3 Van Kafka naar Bronze

| | Gepland asset, offsets in dlt-state | Sensor die op nieuwe offsets een run start | Consumer group, commit na de schrijfactie |
|---|---|---|---|
| Dubbel laden na een crash | nee: dlt bewaart de offsets in dezelfde laadactie als de rijen | nee, als de asset de offsets ook zelf bewaart | ja: een crash tussen schrijven en commit laadt opnieuw |
| Extra onderdelen | geen | een sensor | geen |
| Past bij pad A | ja, dezelfde dlt-route | deels | nee |

De keuze valt op een asset in de chain-job dat per run alle berichten tot de high watermark leest.
dlt bewaart de volgende offset per partitie in de resource-state.
Die state komt in hetzelfde laadpakket als de rijen, net als de cursor van pad A, die dlt terughaalt uit `bronze._dlt_pipeline_state` (code, `deploy/docker/docker-compose.hhs.yml:54-56`).

### 3.4 Silver uit de CDC-stroom

| | Laatste event, deletes weglaten | Laatste event, met soft-delete-vlag | SCD2-historie |
|---|---|---|---|
| Verwijderde medewerker zichtbaar | nee | ja | ja |
| Omvang | klein | klein | groot |

De keuze valt op de soft-delete-vlag: de verwijderde medewerker blijft zichtbaar, met `is_deleted = true` en het tijdstip van de DELETE.

## 4. Ontwerp

### 4.1 Overzicht

```text
hr-source (wal_level=logical, publicatie hr_cdc, slot hr_cdc)
  -> kafka-connect (Debezium Postgres-connector, principal cdc-connect)
  -> kafka: topics hr-cdc.public.<tabel>
  -> dagster-code-hhs: asset bronze.hr_cdc_<tabel> (principal cdc-reader, dlt append)
  -> silver.hr_cdc_<tabel> (actuele stand, is_deleted)
```

### 4.2 Compose-bestanden

| Bestand | Inhoud |
|---|---|
| `deploy/docker/docker-compose.hhs.yml` | `kafka` en `kafka-init` volgens de spec van #30, volume `kafka-data`; `hr-source` met `wal_level=logical` (§4.3) |
| `deploy/docker/hhs-kafka-init.sh` (nieuw) | topics en ACL's, idempotent |
| `deploy/docker/docker-compose.pad-d.yml` | de overlay van pad D uit #97 krijgt `hr-source-cdc-init`, `kafka-connect`, en de CDC-omgeving van `dagster-code-hhs` *(na merge met #97: één overlay per pad)* |
| `deploy/docker/hhs-cdc-source.sql` (nieuw) | replicatierol, rechten en publicatie, idempotent |
| `deploy/docker/hhs-kafka-connect/Dockerfile` en `start.sh` (nieuw) | image van Kafka Connect met de Debezium-plugin |
| `deploy/docker/docker-compose.beelink.yml` | bind-mounts met `z`, tmpfs zonder `uid=` |
| `Justfile` | `hhs-cdc-drop-slot` en `hhs-seed cdc-demo`; #97 levert `pad_d_compose`, `pad-d-up` en `pad-d-down` met `_refuse-stack-owner`, en laat `beelink_compose_files` de overlay van pad D laden *(na merge met #97, vervangt de eigen recepten van r1-f5)* |

De Beelink-stack laadt `docker-compose.pad-d.yml` als het bestand bestaat, tussen de HHs-overlay en de Beelink-overlay.
`tests/deploy/test_compose_beelink.py` volgt dezelfde lijst in `beelink_files()` (code, `tests/deploy/test_compose_beelink.py:30-36`), en krijgt de nieuwe verplichte variabelen in `HHS_REQUIRED_ENV` (code, `:23-27`).

### 4.3 De bron

`docker-compose.hhs.yml` zet het commando van `hr-source` op `postgres -c wal_level=logical -c max_slot_wal_keep_size=1GB`.
Dat staat in de HHs-overlay en niet in die van pad D, omdat Postgres niet start als er een logisch slot bestaat en `wal_level` lager is dan `logical`.
Zonder deze keuze zou `just hhs-up` na `just pad-d-up` de bron niet meer starten, en daarmee de hele HHs-demo niet *(review r1-f2)*.
Een `wal_level=logical` zonder slot kost alleen iets meer WAL, en pad A merkt daar niets van.
`max_slot_wal_keep_size` begrenst de WAL die een stilstaand slot vasthoudt. Een slot dat die grens passeert, vervalt. De connector faalt dan, en het runbook beschrijft hoe het slot en de offsets van Connect opnieuw beginnen.
Een andere `wal_level` vraagt een herstart en geen nieuwe initialisatie, dus het bestaande volume blijft.
Terugdraaien naar een commit zonder `wal_level=logical` vraagt eerst het slot weg te halen. Anders start `hr-source` niet meer *(review r2-f1)*.
Het `Justfile` krijgt daarvoor het recept `hhs-cdc-drop-slot`. Het voert met `{{hhs_compose}} exec hr-source psql` het statement `SELECT pg_drop_replication_slot('hr_cdc')` uit, alleen als het slot bestaat. Op de Beelink draait het via `just beelink-run hhs-cdc-drop-slot` *(review r3-f1)*.
Het runbook (`docs/demo/beelink-runbook.md`) beschrijft terugdraaien in drie stappen, allemaal binnen één lease van `just beelink-claim` tot `just beelink-release`:

1. Rol een commit uit zonder `kafka-connect` en `hr-source-cdc-init` in `docker-compose.pad-d.yml`, met `wal_level=logical` nog in de HHs-overlay. `beelink-up` haalt `kafka-connect` dan weg met `--remove-orphans`, en het slot is niet meer actief.
2. `just beelink-run hhs-cdc-drop-slot`.
3. Rol de oude commit uit.

`hr-source-cdc-init` draait eenmalig met dezelfde image als `hr-source`, als gebruiker `hr`, en voert `hhs-cdc-source.sql` uit met `psql`:

- rol `hr_cdc` met `LOGIN REPLICATION`, aangemaakt als hij ontbreekt, en elke run het wachtwoord uit `HR_SOURCE_CDC_PASSWORD`;
- `GRANT SELECT ON ALL TABLES IN SCHEMA public` en `ALTER DEFAULT PRIVILEGES FOR ROLE hr IN SCHEMA public GRANT SELECT ON TABLES`, zodat ook de tabellen na `seed reset` en `seed init` leesbaar zijn;
- publicatie `hr_cdc` `FOR ALL TABLES`, als hij ontbreekt. Die publicatie overleeft `seed reset`, dat de tabellen dropt (code, `projects/hhs-hr/src/seed/source.py:61-65`).

`hr` is superuser in de officiële Postgres-image, dus `FOR ALL TABLES` mag.
Het script leest het wachtwoord met `\getenv cdc_password HR_SOURCE_CDC_PASSWORD` en geeft het met `format('%L', ...)` en `\gexec` door. Het staat dus niet in een commandoregel *(eigen keuze na spec-review, r1-f7)*.
`hr-source-cdc-init` draait na elke `up` en zet het wachtwoord opnieuw, net als `srdp-setup` dat doet voor de rollen van de platform-Postgres.

### 4.4 Broker en ACL's

De broker volgt §6.1 tot en met §6.5 van de spec van #30, met één verschil in de JAAS-config van de listener `INTERNAL`: de principals zijn `admin`, `cdc-connect` en `cdc-reader`.

`hhs-kafka-init.sh` draait als `admin`. Het maakt eerst alle topics, met `--if-not-exists`, en voegt pas daarna de ACL's toe, zodat Connect nooit start tegen een ontbrekend topic *(eigen keuze na spec-review, r1-f11)*:

| Topic | Instellingen |
|---|---|
| `hr-cdc.public.organisation_unit`, `hr-cdc.public.employee`, `hr-cdc.public.contract` | 1 partitie, `retention.ms=-1` |
| `hr-cdc.connect-configs`, `hr-cdc.connect-offsets`, `hr-cdc.connect-status` | 1 partitie, `cleanup.policy=compact` |

Oneindige retentie op de CDC-topics laat Bronze opnieuw opbouwen na `seed reset`. Het volume is klein: de seed heeft ongeveer 200 medewerkers (code, `projects/hhs-hr/src/seed/generate.py:16-17`).

| Principal | ACL |
|---|---|
| `cdc-connect` | `All` op topics met prefix `hr-cdc.`, `All` op groep `hr-cdc-connect` |
| `cdc-reader` | `Read` en `Describe` op topics met prefix `hr-cdc.public.`, `Read` op groep `hr-cdc-bronze` |

`cdc-reader` kan dus niet schrijven en de config van Connect niet lezen.
`confluent-kafka` eist een `group.id`, ook als de consumer alleen `assign` gebruikt (gemeten: `Failed to create consumer: group.id must be set`). Daarom krijgt `cdc-reader` `Read` op de groep `hr-cdc-bronze`.
Met precies deze ACL's startten Connect en de connector, en las `cdc-reader` de topics (gemeten, prototype met losse containers).

### 4.5 Kafka Connect

De image `${SRDP_REGISTRY:-ghcr.io/srdp-hub}/srdp-hhs-kafka-connect:${SRDP_VERSION:-dev}` heeft twee stages, zoals de image van `api` (code, `deploy/docker/docker-compose.hhs.yml:146`) *(eigen keuze na spec-review, r1-f6)*:

1. `quay.io/debezium/connect:3.8.0.Final`, gepind op digest, levert `/kafka/connect/debezium-connector-postgres`;
2. `dhi.io/kafka:4.4.0`, gepind op dezelfde digest als de broker, met de plugin in `/opt/kafka/plugins/` en `start.sh`.

`start.sh` schrijft `/tmp/connect.properties`, wacht maximaal 180 seconden tot `cdc-connect` het topic `hr-cdc.connect-offsets` mag beschrijven (#152), en start `connect-distributed.sh`:

- `bootstrap.servers=kafka:9092`, SASL/PLAIN als `cdc-connect`, ook voor de prefixen `producer.`, `consumer.` en `admin.`;
- `group.id=hr-cdc-connect` en de drie interne topics uit §4.4, met replicatiefactor 1;
- `JsonConverter` met `schemas.enable=true` voor waarde en sleutel;
- `listeners=http://127.0.0.1:8083`: de REST-API is alleen in de container bereikbaar, want hij heeft geen authenticatie;
- `config.providers=env` met `EnvVarConfigProvider`, zodat de connectorconfig het wachtwoord als `${env:HR_SOURCE_CDC_PASSWORD}` noemt en de config-topic geen wachtwoord bevat.

Na de start zet `start.sh` de connector met `PUT /connectors/hr-source-cdc/config`. Dat is idempotent.
De image heeft geen `curl`, dus het script gebruikt `/dev/tcp` van bash (gemeten: `bash` aanwezig, `curl` en `wget` niet).
De healthcheck vraagt `/connectors/hr-source-cdc/status` op dezelfde manier en is gezond bij `"state":"RUNNING"` voor connector en taak.

Connectorconfig:

| Sleutel | Waarde |
|---|---|
| `connector.class` | `io.debezium.connector.postgresql.PostgresConnector` |
| `database.hostname`, `database.port`, `database.dbname` | `hr-source`, `5432`, `hr` |
| `database.user`, `database.password` | `hr_cdc`, `${env:HR_SOURCE_CDC_PASSWORD}` |
| `topic.prefix` | `hr-cdc` |
| `plugin.name`, `publication.name`, `publication.autocreate.mode`, `slot.name` | `pgoutput`, `hr_cdc`, `disabled`, `hr_cdc` |
| `table.include.list` | de drie tabellen van `public` |
| `snapshot.mode` | `when_needed`: een snapshot bij de eerste start, en opnieuw als het slot of de offset niet meer bestaat *(keuze bij de bouw)* |
| `tombstones.on.delete` | `false` |
| `decimal.handling.mode` | `precise` |

`kafka-connect` krijgt `cap_drop: [ALL]` en `no-new-privileges:true`.
Het krijgt ook `read_only: true` met een tmpfs op `/tmp`, als Connect dat verdraagt.
Het publiceert geen poort, zit alleen op het netwerk `db` en draait met een heap van `-Xmx256m`.
`kafka-connect` heeft `depends_on` op een gezonde `hr-source` en een geslaagde `hr-source-cdc-init`, en geen op `kafka`, zoals #30 dat voor de broker vastlegt (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:468-472`). `start.sh` wacht op de ACL's van `kafka-init`, en `restart: on-failure` vangt een broker op die nog later start.
Een mislukte `hr-source-cdc-init` laat de `up` dus falen. Dat is bedoeld: zonder rol kan de connector niet werken, en een stille fout zou pas in de demo blijken.
In het prototype draaiden Connect en de connector met `read_only: true`, een tmpfs op `/tmp`, `cap_drop: [ALL]` en `no-new-privileges:true` (gemeten).

### 4.6 Bronze

Nieuwe module `projects/hhs-hr/src/etl/cdc.py`:

- `CdcSettings`, een `BaseSettings` met `env_prefix="HR_CDC_"`, `hide_input_in_errors=True`, en de velden `bootstrap_servers`, `username` en `password: Secret[str]`, zonder defaults.
- `parse_change(key: bytes, value: bytes, partition: int, offset: int) -> ChangeRow`: leest de sleutel en de Debezium-envelope (`schema` en `payload`). Bij `c`, `u` en `r` komt de rij uit `after`. Bij `d` komen alleen de sleutelkolommen uit de berichtsleutel, en zijn de andere kolommen leeg. `before` vult Debezium bij een DELETE met de standaard `REPLICA IDENTITY` namelijk met nepwaarden voor NOT NULL-kolommen, zoals `''` en `1970-01-01T00:00:00Z` (gemeten). De semantische typen `io.debezium.time.Date`, `io.debezium.time.ZonedTimestamp` en `org.apache.kafka.connect.data.Decimal` worden `date`, `datetime` en `Decimal`. Een onbekende `op` of een envelope zonder rij geeft een `ValueError` met topic-positie.
- `KafkaChangeReader` krijgt in `__init__` een consumer die de asset aan de rand bouwt, en maakt zelf geen client *(eigen keuze na spec-review, r1-f12)*. Hij leest per topic vanaf de bewaarde offsets tot de high watermark bij de start van de run. Hij gebruikt `assign`, zonder commit.
- Elke broker-aanroep heeft een timeout: de metadata en de watermarks 10 seconden, en de leeslus stopt met een `TimeoutError` als 30 seconden lang geen bericht komt terwijl de high watermark nog niet bereikt is. Een Kafka-storing laat de run dus binnen een minuut falen *(review r1-f1)*.
- `make_cdc_assets(settings, ducklake, s3)` bouwt de multi-asset `hr_cdc_bronze` met de keys `bronze.hr_cdc_<tabel>` en IO manager `dlt_bronze`. De dlt-pipeline heet `hhs_hr_cdc`, met dataset `bronze` en `write_disposition="append"`.

Kolommen van `bronze.hr_cdc_<tabel>`:

| Kolom | Bron |
|---|---|
| de kolommen van de brontabel | `after`, of `before` bij een DELETE (dan alleen de primaire sleutel, door de standaard `REPLICA IDENTITY`) |
| `_cdc_op` | `op`: `r` (snapshot), `c`, `u` of `d` |
| `_cdc_lsn` | `source.lsn` |
| `_cdc_ts_ms` | `source.ts_ms`, het tijdstip van de wijziging in de bron |
| `_kafka_partition`, `_kafka_offset` | positie van het bericht |

De client is `confluent-kafka`, de keuze van #30 (code, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:277-293`), in de extra `hhs`.

### 4.7 Silver

`silver.hr_cdc_<tabel>` is per tabel een asset met de actuele stand:

- de laatste versie per sleutel op `(_kafka_partition, _kafka_offset)`. Debezium zet de sleutel van de rij als berichtsleutel, dus alle versies van één rij staan in één partitie, in volgorde. LSN's beginnen na een nieuw bronvolume opnieuw laag, en de offset niet *(eigen keuze na spec-review, r1-f9)*;
- de waarden van de laatste versie die geen DELETE is;
- `is_deleted`: true als de laatste versie een DELETE is;
- `deleted_at`: `_cdc_ts_ms` van die DELETE, anders null.

De functie `current_state(changes, key)` is puur en staat in `etl/cdc.py`.
De assets lezen Bronze via de standaard-IO-manager, net als `_bronze_in` (code, `projects/hhs-hr/src/etl/silver.py:406-408`).
Silver van pad D past geen regels van pad A toe: het toont de stand van de bron.

### 4.8 Code location

`etl.definitions` voegt de CDC-assets alleen toe als `HR_CDC_BOOTSTRAP_SERVERS` gezet is, zoals `S3StorageSettings` alleen bij backend `s3` wordt gemaakt (code, `projects/hhs-hr/src/etl/definitions.py:27`).
Zonder overlay van pad D blijven de assets en de test met vaste asset-keys gelijk (code, `tests/projects/hhs_hr/etl/test_definitions.py:9-38`).

De CDC-assets staan in de groep `hr_cdc` en draaien in een eigen job, `hhs_hr_cdc_job`, met een eigen schedule van elke tien minuten en dezelfde skip-regel als de chain-job (code, `projects/hhs-hr/src/etl/orchestration.py:26-47`).
De chain-job selecteert nu alle assets (code, `projects/hhs-hr/src/etl/orchestration.py:21-23`), en sluit daarna ook de groep `hr_cdc` uit.
Een Kafka-storing laat dan alleen de CDC-job falen, en de chain-job van pad A en `just hhs-check-orchestration` blijven groen *(review r1-f1)*.
Job en schedule komen alleen in de definitions als de CDC-assets er zijn.

### 4.9 Demo-commando

`python -m seed cdc-demo` doet in één transactie per stap:

1. INSERT van medewerker `999001`, buiten het bereik van de seed (100001 tot en met 100200, code, `projects/hhs-hr/src/seed/generate.py:16-17`), met `mutatiedatum` 2000-01-01, onder elke cursor van pad A *(eigen keuze na spec-review, r1-f10)*;
2. UPDATE van zijn achternaam;
3. DELETE van die medewerker.

Het commando raakt de seed-data niet, en de UPDATE laat `mutatiedatum` staan. Pad A leest alleen rijen met een hogere `mutatiedatum` dan zijn cursor (code, `projects/hhs-hr/src/etl/ingest.py:99-102`), dus het merkt de demo niet, ook niet als een run van pad A tussen de stappen valt.
Dat is ook het verhaal van de demo: pad A ziet een verwijderde medewerker nooit, pad D ziet drie events.

### 4.10 Reset

`seed reset` dropt de lakehouse-schema's en de lokale state van `hhs_hr_ingest` (code, `projects/hhs-hr/src/seed/lakehouse.py:17-20`, `projects/hhs-hr/src/seed/__main__.py:35-37`), en daarna de brontabellen (code, `projects/hhs-hr/src/seed/source.py:61-65`).
Twee wijzigingen houden de CDC-stand daarna juist *(review r1-f3)*:

- `drop_pipeline_state` dropt ook de lokale state van `hhs_hr_cdc`. Met de schema's verdwijnt ook `bronze._dlt_pipeline_state`, dus de volgende CDC-run leest de topics weer vanaf offset 0.
- `drop_tables` verwijdert eerst alle rijen met `DELETE` en dropt daarna de tabellen. Logische replicatie stuurt geen event voor `DROP TABLE`, en wel een `d` per verwijderde rij.

Na `seed reset` en `seed init` bouwt de volgende CDC-run Bronze dus opnieuw op uit de volledige stroom, en toont Silver de rijen van vóór de reset als verwijderd.
Voor pad A verandert er niets, want de tabellen verdwijnen in beide gevallen.

### 4.11 Secrets

| Secret | Key | Variabele in `.env` | Gebruikt door |
|---|---|---|---|
| `srdp-kafka` | `admin-password` | `KAFKA_ADMIN_PASSWORD` | `kafka`, `kafka-init` |
| `srdp-kafka` | `cdc-connect-password` | `KAFKA_CDC_CONNECT_PASSWORD` | `kafka`, `kafka-connect` |
| `srdp-kafka` | `cdc-reader-password` | `KAFKA_CDC_READER_PASSWORD` | `kafka`, `dagster-code-hhs` |
| `srdp-hr-source` | `cdc-password` | `HR_SOURCE_CDC_PASSWORD` | `hr-source-cdc-init`, `kafka-connect` |

Alle vier staan in `deploy/secrets.toml` met `format = "alnum:24"`, en `.env.example` krijgt een lege regel per variabele (code, `tests/setup/test_local_secrets.py`, `test_example_lists_every_credential`).
`alnum` heeft geen aanhalingstekens, dus de waarden passen in JAAS en SQL zonder escaping.

## 5. Testen

| Wat | Test |
|---|---|
| Envelope naar rij, per `op`, met de drie semantische typen | `tests/projects/hhs_hr/etl/test_cdc.py`, offline met vaste JSON-berichten |
| INSERT, UPDATE en DELETE geven drie Bronze-rijen met `_cdc_op` en `_cdc_lsn` | asset-test met een nep-reader en de bestaande DuckLake-fixture (code, `tests/projects/hhs_hr/etl/conftest.py:33-45`) |
| Tweede run laadt niets dubbel | dezelfde test, tweede materialisatie |
| Actuele stand met `is_deleted` voor de verwijderde medewerker | `current_state` en de silver-asset |
| Definitions met en zonder `HR_CDC_BOOTSTRAP_SERVERS` | `test_definitions.py` |
| `seed cdc-demo` | `tests/projects/hhs_hr/seed/test_source.py` |
| `drop_tables` verwijdert eerst de rijen, `drop_pipeline_state` dropt beide pipelines | `tests/projects/hhs_hr/seed/test_source.py`, `test_lakehouse.py` |
| Chain-job sluit `hr_cdc` uit, CDC-job selecteert alleen `hr_cdc` | `tests/projects/hhs_hr/etl/test_orchestration.py` |
| Reader faalt met `TimeoutError` als de high watermark niet komt | `test_cdc.py`, met een nep-consumer |
| Compose | `uv run pytest tests/deploy/test_compose_beelink.py tests/deploy/test_pinning.py tests/setup/test_local_secrets.py` |

De test-JSON komt uit een echte run van Debezium 3.8.0 op de Beelink, met synthetische data.

Op de Beelink, na `just beelink-up`:

1. `kafka`, `kafka-connect` worden gezond, `kafka-init` en `hr-source-cdc-init` eindigen met exit 0;
2. `just beelink-run hhs-seed cdc-demo`;
3. één run van de chain-job;
4. Bronze toont drie rijen voor `999001` met `_cdc_op` `c`, `u`, `d`, en Silver toont `999001` met `is_deleted = true`;
5. `docker stats` van `kafka` en `kafka-connect` naast de rest van de stack.

## 6. Documentatie

- `DEMO-CHANGES.md`: een rij per gewijzigd SRDP-bestand.
- `docs/demo/beelink-runbook.md`: de overlay van pad D, het demo-commando, een vervallen slot en terugdraaien (§4.3).

## 7. Open voor de bouwer

- De Beelink-meting van het geheugen. Het prototype gebruikte 404 MiB voor `kafka` en 500 MiB voor `kafka-connect`, met een heap van 256 MiB voor beide (gemeten).

## Open na review

Ronde 3 haalde de rondegrens met deze punten open. Ze zijn aanvaard als `accepted_open`;
de volgende fase of de PR-review weegt ze opnieuw.

- **r3-f1** (MAJOR, §4.3 De bron, §6 Documentatie): The fix names the right order (stop `kafka-connect`, drop slot `hr_cdc`, then roll out the old commit), and `beelink-up` removes the orphan `kafka-connect` through `--remove-orphans`. But the first step, "stop `kafka-connect`", has no sanctioned mechanism on the Beelink. No `beelink-*` recipe stops a single service, `beelink-run` only runs `hhs-*` recipes, and no `hhs-*` recipe for this exists or is specified. An `hhs-*` recipe built on `hhs_compose` could not stop it either, because `hhs_compose` uses explicit `-f` files without `docker-compose.padd.yml`. The step therefore requires a raw `docker stop`/`docker compose stop`, which AGENTS.md forbids for the Beelink stack. The step also does not say to hold the lease (`just beelink-claim`) across the three steps, unlike the existing Zitadel-reset procedure in the runbook.

De spec verwerkt r3-f1 in §4.3 met het recept `hhs-cdc-drop-slot` en een terugdraaiprocedure in drie stappen binnen één lease. Geen reviewer heeft die fix nog gezien.
