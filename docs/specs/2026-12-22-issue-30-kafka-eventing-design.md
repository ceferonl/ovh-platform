# Ontwerp: Kafka-events op de goudlaag (#30)

Issue: #30 (S1, stretch, UC1.8).
Vervangt: [het NATS-ontwerp](2026-12-22-issue-30-nats-eventing-design.md), dat op 2026-12-22 is vervallen.
Basis: `origin/main` op `2aed898`.

Elke bewering heeft een bron.
"Gemeten" verwijst naar §13, "docs" naar een link en "code" naar een bestand met regelnummer.

## 1. Doel en afbakening

Een afnemer krijgt een bericht zodra een goudtabel is vernieuwd, en hoeft de API of de database daarvoor niet te pollen.
De demo laat dat zien met een kleine listener die elk bericht als één logregel toont.

De maintainer heeft op 2026-12-22 in #30 besloten dat Apache Kafka de enige broker wordt, zodat pad A en pad D één broker delen.
De keuzes uit het NATS-ontwerp blijven, behalve de broker.

1. Er komt één event per geslaagde materialisatie van een goudasset, via een run-status-sensor in Dagster.
2. De broker bewaart de events, zodat een consument die later start ze nog kan lezen.
3. Een kleine listener logt het event in de demo.
4. De keten draait door als de broker stilligt.

Pad D bouwt hierop voort.
Camel leest deze goudevents voor UC3 (#98), Debezium publiceert CDC op dezelfde Kafka (#102), en de spike in #95 test Camel met Kafka.
In productie gebruikt pad D de managed Kafka van OVHcloud.
De demo draait Apache Kafka zelf, in KRaft-modus met één node.

Buiten dit issue vallen events per gewijzigde rij, events op andere lagen, een Kafka-cluster, Kafka op Kubernetes, Schema Registry, TLS en toegang van buiten het Docker-netwerk.
Het issue is een stretch en valt als eerste af als de tijd niet past.

## 2. Wat er al is

- De goudlaag heeft drie assets, namelijk `gold/hr_organisation`, `gold/hr_contract` en `gold/hr_employee` (code, `projects/hhs-hr/src/etl/gold.py:417-466`).
- Elke goudtabel heeft de kolom `modified_at` (code, `projects/hhs-hr/src/etl/gold.py:22`). Die komt uit `mutatiedatum` van de bron (code, `projects/hhs-hr/src/etl/silver.py:204`).
- De ketenjob draait alle assets (code, `projects/hhs-hr/src/etl/orchestration.py:21-23`), elke tien minuten (`:29`). Een volledige dag geeft dus hooguit 144 runs en 432 goudevents.
- De IO-manager zet `dagster/row_count` op elke materialisatie (code, `src/srdp/io/ducklake.py:579-586`).
- De naam van de DuckLake-tabel volgt uit de asset key via `asset_key_path_to_table_ref` (code, `src/srdp/io/ducklake.py:491`).
- De lineage-sensor van `hhs-hr` is een run-status-sensor die een fabrieksfunctie met de settings bouwt (code, `projects/hhs-hr/src/etl/lineage.py:46-69`). De eventsensor volgt dat patroon.
- De OpenLineage-bridge leest de materialisaties van een run met `get_records_for_run` (code, `src/srdp/lineage/openlineage_bridge.py:138-148`).
- De sensoren staan in `projects/hhs-hr/src/etl/definitions.py:39-44`.
- De chart kent alleen de code location `cbs-example` (code, `deploy/kubernetes/srdp-chart/values.yaml:447-450`). De code location `hhs-hr` bestaat alleen in Compose (code, `deploy/docker/docker-compose.hhs.yml:38`).
- `just docker-secrets` maakt elk secret uit `deploy/secrets.toml` aan in `deploy/docker/.env` (code, `Justfile:137-139`). `just hhs-up` en `just beelink-up` roepen dat recept aan (code, `Justfile:143`, `:172`, `:236-237`).
- Dagster behandelt hooguit vijf runs per tick van een run-status-sensor (code, `dagster/_core/definitions/run_status_sensor_definition.py:80-81`, versie 1.13.20 uit `uv.lock`).
- De gRPC-limiet van een sensor is standaard 60 seconden (code, `dagster/_grpc/utils.py:15`, `:101-106` en `:125-130`).
- Na een fout in een run-status-sensor schuift de cursor toch door (code, `dagster/_core/definitions/run_status_sensor_definition.py:961-971` en `dagster/_daemon/sensor.py:1008-1015`).

## 3. Overzicht

```text
Dagster-run SUCCESS
  -> sensor hhs_hr_gold_event_sensor (dagster-code-hhs)
  -> Kafka, topic srdp.gold.materialized (kafka)
  -> consumer group gold-event-listener
  -> logregel (gold-event-listener)
```

| Onderdeel | Plaats | Laag |
|---|---|---|
| Broker, init-container en listener | `deploy/docker/docker-compose.hhs.yml` | demo |
| Script dat topic en ACL's aanmaakt | `deploy/docker/hhs-kafka-init.sh` | demo |
| SELinux-label op het script | `deploy/docker/docker-compose.beelink.yml` | demo |
| Secrets | `deploy/secrets.toml` en `deploy/docker/.env.example` | SRDP |
| Eventmodel, settings en publiceren | `projects/hhs-hr/src/etl/events.py` | demo |
| Sensor | `projects/hhs-hr/src/etl/event_sensor.py` | demo |
| Listener | `projects/hhs-hr/src/etl/event_listener.py` | demo |
| `max_modified_at` als metadata | `projects/hhs-hr/src/etl/gold.py` | demo |
| Client | `confluent-kafka` in de extra `hhs` van `pyproject.toml` | demo |

### 3.1 Waar de broker landt

De broker staat alleen in de HHs-overlay `docker-compose.hhs.yml`, en krijgt geen Kubernetes-template in de chart.
Het NATS-ontwerp koos voor de SRDP-bestanden met een gelijke manifest (§3.1 daar).
Voor Kafka wegen vijf punten anders.

- De publisher en de listener zijn HHs-code, en `hhs-hr` zit niet in de chart. Een template in de chart zou een broker zonder publisher geven.
- Pad D draait in productie op de managed Kafka van OVHcloud. Een chart die zelf Kafka draait, past dus niet bij het doel van pad D.
- Kafka kost ongeveer 400 MiB geheugen (§6), en NATS veel minder. SRDP-gebruikers zonder eventing hoeven dat niet te dragen.
- De overlays van pad D (#95, #102) zijn Compose-overlays en kunnen deze dienst hergebruiken.
- `AGENTS.md` staat toe dat een demo-overlay alleen Compose is.

Alleen `deploy/secrets.toml` en `.env.example` zijn SRDP-bestanden.
Dat is nodig, omdat `just docker-secrets` alleen uit `deploy/secrets.toml` genereert.
Een bijwerking is dat `just local-secrets` in kind ook een Secret `srdp-kafka` maakt, dat daar niemand leest.

## 4. Topic

| Instelling | Waarde | Reden |
|---|---|---|
| Naam | `srdp.gold.materialized` | Eén topic voor één eventsoort op één laag. |
| Partities | 1 | De volgorde over de drie tabellen van een run blijft behouden, en 432 events per dag passen ruim in één partitie. |
| Replicatie | 1 | Er is één node. |
| Key | de asset key, zoals `gold/hr_employee` | Komen er later meer partities, dan blijft de volgorde per tabel behouden. |
| `cleanup.policy` | `delete` | Elk event is een feit. Compactie zou oudere events van dezelfde tabel weggooien. |
| `retention.ms` | 7 dagen | Dat zijn ongeveer 3.000 events. |
| `retention.bytes` | 64 MiB | Een bovengrens tegen een volle schijf, ruim boven de verwachte paar megabyte. |
| `segment.ms` | 1 dag | Kafka verwijdert alleen hele segmenten (docs, [Deletes](https://github.com/apache/kafka/blob/trunk/docs/implementation/log.md)). Met de standaard van 1 GiB per segment zou de retentie bij dit kleine volume nooit iets weggooien. |
| `segment.bytes` | 16 MiB | Om dezelfde reden. |

`auto.create.topics.enable` staat uit.
Een init-container maakt het topic aan (§8.3).
De punt en de underscore botsen in Kafka-metrieken, dus de naam gebruikt alleen punten (gemeten, de CLI waarschuwt).

## 5. Payload

Het bericht volgt de [Kafka-binding van CloudEvents](https://github.com/cloudevents/spec/blob/main/cloudevents/bindings/kafka-protocol-binding.md) in binary mode.
De attributen staan als headers met het prefix `ce_` (§3.2.3.1 daar), de header `content-type` draagt `datacontenttype` (§3.2.1), en de value is `data` (§3.2.2).

| Header | Voorbeeld |
|---|---|
| `ce_specversion` | `1.0` |
| `ce_id` | `3417c8a5-1430-48af-badb-9518dc7ccccb:gold/hr_employee` |
| `ce_source` | `/srdp/hhs-hr` |
| `ce_type` | `srdp.asset.materialized` |
| `ce_time` | `2026-12-22T08:10:03Z` |
| `ce_subject` | `gold/hr_employee` |
| `content-type` | `application/json` |

De value is deze JSON.

```json
{
  "asset_key": ["gold", "hr_employee"],
  "table": "ducklake.gold.hr_employee",
  "run_id": "3417c8a5-1430-48af-badb-9518dc7ccccb",
  "job_name": "hhs_hr_chain_job",
  "row_count": 200,
  "max_modified_at": "2026-12-22T08:09:41.123456Z"
}
```

**Binary mode.**
Camel en andere consumenten kunnen op headers filteren zonder de value te parsen.
#95 controleert of `ce_id` en `ce_type` als Camel-headers binnenkomen.
Structured mode zou de headers in de value stoppen en dat filteren onmogelijk maken.

**Geen SDK.**
Een Pydantic-model en een functie die de headers bouwt zijn genoeg voor één eventsoort.
De CloudEvents-SDK blijft eruit.
De specificatie raadt een reverse-DNS-prefix aan voor `type`, en de demo gebruikt `srdp.` omdat hij geen eigen domein heeft.

**`time`.**
Dit is het tijdstip van de materialisatie, in UTC, uit het Dagster-record.
Het tijdstip van publiceren staat al in de timestamp van het Kafka-bericht.

**`table`.**
Een afnemer haalt de gegevens zelf op, met zijn eigen rechten.

**`max_modified_at`.**
Dit is de hoogste `modified_at` in de tabel na deze materialisatie, of `null` voor een lege tabel.
Een afnemer zoals Camel in #98 bewaart de waarde van het laatste event dat hij verwerkte.
Bij het volgende event vraagt hij `GET /persons?changed_since=<bewaarde waarde>`, en daarna bewaart hij de nieuwe waarde.
`changed_since` is inclusief, dus de grensrij komt twee keer mee, en dat is onschuldig.
Zo blijft de afnemer goed als hij een event mist, omdat hij zijn eigen watermerk bijhoudt.
Een veld met de vorige stand in het event zou bij een gemist event een gat geven.
Dit veronderstelt dat `mutatiedatum` in de bron oploopt.
De incrementele ingestie veronderstelt dat al.

Een lijst met gewijzigde sleutels komt er niet in.
Medewerkernummers zijn persoonsgegevens, en de lijst groeit met de mutatie.

**Geen persoonsgegevens.**
Het model bouwt het event uit genoemde velden en kopieert de metadata van de materialisatie niet door.
Het model weigert onbekende velden met `extra="forbid"`.
`null_counts` en `dagster/column_schema` (code, `src/srdp/io/ducklake.py:582-585`) komen dus niet in het bericht.
Ontbreekt `dagster/row_count` of `hhs/max_modified_at`, dan faalt het bouwen van het event met de asset key in de foutmelding.

### 5.1 `max_modified_at` als metadata

Elke goudasset zet `hhs/max_modified_at` in de metadata van zijn `Output`.
De waarde is `MetadataValue.text` met een ISO 8601-tijdstip in UTC tot op de microseconde, of `MetadataValue.null()` voor een lege tabel *(eigen keuze na spec-review, r1-f7)*.
Een `datetime` is geen geldige metadatawaarde, en een timestamp als float kan bij de terugweg microseconden verliezen.
De sensor leest die waarde uit het materialisatierecord, en heeft dus geen databaseverbinding nodig.
`gold_hr_contract` geeft nu een kaal `DataFrame` terug (code, `projects/hhs-hr/src/etl/gold.py:438-440`) en gaat over op `dg.Output`.

## 6. Broker

### 6.1 Image

De broker is `dhi.io/kafka:4.4.0@sha256:2d5d8599f091fb056fb890d3fec0c006c3b181e48a2d550c1adcbe67518c5a57`.

- dhi.io heeft een Kafka-image (gemeten, `skopeo list-tags`). Daarmee geldt de regel uit `AGENTS.md` dat een runtime-image op een hardened basis staat.
- 4.4.0 is de nieuwste release van Apache Kafka (gemeten, tags van `apache/kafka` op Docker Hub; docs, [Docker-pagina](https://github.com/apache/kafka/blob/trunk/docs/getting-started/docker.md)).
- De digest is een index voor amd64 en arm64 (gemeten). De Mac en de Beelink gebruiken dus dezelfde pin.
- De image draait als `65532` en bevat Temurin JRE 21 (gemeten, `skopeo inspect --config`).
- De image zet elke `KAFKA_*`-variabele om naar een regel in `server.properties`, en formatteert de opslag bij de eerste start (gemeten, `docker-entrypoint.sh` in de image). De init-container gebruikt dezelfde image voor `kafka-topics.sh` en `kafka-acls.sh`.

De native variant `4.4.0-native` (GraalVM) gebruikte 106 MiB in plaats van 429 MiB, startte binnen een seconde en draaide met een read-only root-filesystem (gemeten).
Upstream noemt die image experimenteel en alleen bedoeld voor lokale ontwikkeling en tests (docs, [Docker-pagina](https://github.com/apache/kafka/blob/trunk/docs/getting-started/docker.md)).
De keuze valt op de JVM-variant, omdat #95 en #102 het gedrag van Kafka meten en de managed Kafka van OVHcloud ook een JVM-broker is.
De native image heeft bovendien geen CLI-tools, zodat de init-container toch de JVM-image nodig heeft.
Wordt geheugen later een probleem, dan is de native image de eerste stap (§15).

### 6.2 Geheugen

Zonder `KAFKA_HEAP_OPTS` start Kafka met `-Xmx1G -Xms1G` (code, `bin/kafka-server-start.sh` in de image).
De demo zet `KAFKA_HEAP_OPTS=-Xmx256m -Xms256m`.

| Variant | RSS van het proces | Geheugen volgens `docker stats` |
|---|---:|---:|
| JVM, `-Xmx256m -Xms256m`, na 435 events | 429 MiB | 413 MiB |
| JVM, `-Xmx256m -Xms256m`, na 1.000 events | 439 MiB | 423 MiB |
| JVM, `-Xmx128m -Xms128m`, kleinere dedupebuffer, na 1.000 events | 317 MiB | 300 MiB |
| native, na 1.000 events | 106 MiB | 52 MiB |
| draaiende HHs-stack, 17 containers | | 2.357 MiB |

Alle cijfers zijn gemeten op de Beelink onder rootless Podman (§13).
Kafka met een heap van 256 MiB maakt de stack dus ongeveer 18 procent groter.
De Beelink heeft 125 GiB, en de Mac-check uit het plan vraagt 8 GB voor Docker (code, `docs/specs/2026-12-19-pad-a-plan-f1-f4.md:88-96`).

Een heap van 128 MiB is mogelijk, maar alleen met `log.cleaner.dedupe.buffer.size` op 16 MiB.
Met de standaard van 128 MiB stopte de broker bij het starten met `java.lang.OutOfMemoryError: Java heap space` in de LogCleaner (gemeten).
De demo blijft op 256 MiB, omdat de winst van 110 MiB een extra afwijking van de standaard niet waard is.

### 6.3 Listeners, KRaft en SASL

Dit is de volledige omgeving van `kafka`, gelijk aan de meting in §13 *(eigen keuze na spec-review, r1-f3)*.
`<admin>`, `<publisher>` en `<subscriber>` staan voor `${KAFKA_ADMIN_PASSWORD:?...}`, `${KAFKA_PUBLISHER_PASSWORD:?...}` en `${KAFKA_SUBSCRIBER_PASSWORD:?...}` (§8.2).

| Variabele | Waarde |
|---|---|
| `KAFKA_PROCESS_ROLES` | `broker,controller` |
| `KAFKA_NODE_ID` | `1` |
| `KAFKA_LISTENERS` | `INTERNAL://0.0.0.0:9092,CONTROLLER://127.0.0.1:9093` |
| `KAFKA_ADVERTISED_LISTENERS` | `INTERNAL://kafka:9092` |
| `KAFKA_LISTENER_SECURITY_PROTOCOL_MAP` | `INTERNAL:SASL_PLAINTEXT,CONTROLLER:SASL_PLAINTEXT` |
| `KAFKA_CONTROLLER_LISTENER_NAMES` | `CONTROLLER` |
| `KAFKA_INTER_BROKER_LISTENER_NAME` | `INTERNAL` |
| `KAFKA_CONTROLLER_QUORUM_VOTERS` | `1@127.0.0.1:9093` |
| `KAFKA_SASL_ENABLED_MECHANISMS` | `PLAIN` |
| `KAFKA_SASL_MECHANISM_INTER_BROKER_PROTOCOL` | `PLAIN` |
| `KAFKA_SASL_MECHANISM_CONTROLLER_PROTOCOL` | `PLAIN` |
| `KAFKA_LISTENER_NAME_INTERNAL_PLAIN_SASL_JAAS_CONFIG` | `org.apache.kafka.common.security.plain.PlainLoginModule required username="admin" password="<admin>" user_admin="<admin>" user_publisher="<publisher>" user_subscriber="<subscriber>";` |
| `KAFKA_LISTENER_NAME_CONTROLLER_PLAIN_SASL_JAAS_CONFIG` | `org.apache.kafka.common.security.plain.PlainLoginModule required username="admin" password="<admin>" user_admin="<admin>";` |
| `KAFKA_AUTHORIZER_CLASS_NAME` | `org.apache.kafka.metadata.authorizer.StandardAuthorizer` |
| `KAFKA_SUPER_USERS` | `User:admin` |
| `KAFKA_AUTO_CREATE_TOPICS_ENABLE` | `false` |
| `KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR` | `1` |
| `KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR` | `1` |
| `KAFKA_TRANSACTION_STATE_LOG_MIN_ISR` | `1` |
| `KAFKA_SHARE_COORDINATOR_STATE_TOPIC_REPLICATION_FACTOR` | `1` |
| `KAFKA_SHARE_COORDINATOR_STATE_TOPIC_MIN_ISR` | `1` |
| `KAFKA_LOG_DIRS` | `/opt/kafka/logs` |
| `KAFKA_HEAP_OPTS` | `-Xmx256m -Xms256m` (§6.2) |
| `KAFKA_LOG4J_OPTS` | `-Dlog4j2.configurationFile=file:/opt/kafka/config/tools-log4j2.yaml` (§6.4) |
| `KAFKA_GC_LOG_OPTS` | `-Xlog:disable -Xlog:all=warning:stderr` (§6.4) |

Elke listener heeft een eigen JAAS-config.
De controller kent alleen `admin`, en de listener `INTERNAL` kent alle drie de principals.
In Compose staat elke JAAS-waarde op één regel, of als folded scalar (`>-`) die één regel oplevert.

De controller luistert alleen op loopback, dus geen andere container bereikt hem.
Beide listeners gebruiken SASL, zodat de broker zichzelf als `admin` aanmeldt en geen anonieme super-user nodig is.

### 6.4 Opslag en logging

Het volume `kafka-data` staat op `/opt/kafka/logs`, en `log.dirs` wijst daarheen.
De handleiding van DHI gebruikt dat pad (docs, [DHI Kafka guides](https://hub.docker.com/hardened-images/catalog/dhi/kafka/guides)).
In de image is die map van `kafka:kafka` (gemeten), en Docker neemt de eigenaar van een bestaande map over in een nieuw volume.
Onder rootless Podman was het volume schrijfbaar (gemeten).
Onder Docker op de Mac is dat niet gemeten.

De standaard-log4j-config schrijft zes logbestanden met een uurlijkse rotatie in dezelfde map (gemeten).
De demo zet daarom `KAFKA_LOG4J_OPTS=-Dlog4j2.configurationFile=file:/opt/kafka/config/tools-log4j2.yaml`.
Die config staat in de image en logt alleen `WARN` en hoger naar stderr (gemeten).
`KAFKA_GC_LOG_OPTS=-Xlog:disable -Xlog:all=warning:stderr` zet het GC-logbestand uit.
Met beide instellingen stonden er na een start, 435 events en een herstart alleen Kafka-gegevens in het volume, en had `docker logs` zes regels (gemeten).

### 6.5 Harding

- `cap_drop: [ALL]`, `no-new-privileges:true` en een tmpfs op `/tmp` werken (gemeten).
- `read_only: true` werkt niet. De entrypoint schrijft de `KAFKA_*`-variabelen met `sed -i` in `/opt/kafka/config/server.properties` en stopte met `Read-only file system` (gemeten). Een tmpfs op die map zou de standaardconfig van de image verbergen. De container draait wel als `65532`, dus hij kan alleen in de mappen van `kafka` schrijven.
- Geen gepubliceerde poort. De broker zit alleen op het netwerk `db`, net als `dagster-code-hhs` (code, `deploy/docker/docker-compose.yml:381-382`).
- De healthcheck is `["CMD", "bash", "-c", "</dev/tcp/127.0.0.1/9092"]`, met `interval: 5s`, `timeout: 5s`, `retries: 10` en `start_period: 120s`. De check kost 0,07 seconde (gemeten). De poort ging na 4,0 seconde open bij een eerste start en na 2,6 seconde bij een herstart (gemeten). De `start_period` volgt `dagster-code-hhs`, omdat alle containers bij de start om CPU wachten (code, `deploy/docker/docker-compose.hhs.yml:9-14`) *(eigen keuze na spec-review, r1-f2)*.

## 7. Publiceren vanuit Dagster

### 7.1 Client

De client is `confluent-kafka` 2.16.2, onder Apache 2.0 (docs, [PyPI](https://pypi.org/project/confluent-kafka/)).
Er is een wheel voor CPython 3.13 op `manylinux_2_28` voor x86_64 en aarch64, met librdkafka erin (docs, PyPI).
De wheel draaide in de bestaande `hhs-hr`-image op `dhi.io/python` (gemeten).

| | `confluent-kafka` 2.16.2 | `aiokafka` 0.15.0 |
|---|---|---|
| Licentie | Apache 2.0 | Apache 2.0 |
| API | synchroon, met een achtergrondthread in librdkafka | asyncio |
| Broker gepauzeerd | `flush` klaar na 10,00 s (`message.timeout.ms=10000`) | `start()` faalt na 40,05 s |
| Broker gestopt | klaar na 10,00 s, opruimen 1,15 s | `start()` faalt na 1,71 s |
| Naam onbekend of poort dicht | klaar na 10,00 s | niet gemeten |

De keuze valt op `confluent-kafka`.
Een run-status-sensor is een gewone functie, en `flush(timeout)` begrenst de wachttijd zonder `asyncio.run` en `asyncio.timeout`.
Met idempotentie aan laat `aiokafka` een batch niet verlopen na `request_timeout_ms` (docs, [aiokafka producer](https://aiokafka.readthedocs.io/en/stable/producer.html)), dus daar zou de sensor zelf een tijdslimiet moeten zetten.
De listener is met de synchrone `Consumer` ook een eenvoudige lus.

### 7.2 Sensor

`hhs_hr_gold_event_sensor` is een run-status-sensor op `SUCCESS`, met `default_status=RUNNING`.
`make_gold_event_sensor(settings)` bouwt hem, zoals `make_lineage_sensor` (code, `projects/hhs-hr/src/etl/lineage.py:46-69`).
Hij staat los van `hhs_hr_run_success_sensor`, omdat `projects/hhs-hr/src/etl/orchestration_check.py` die sensor als bewijs voor P9 gebruikt.

Per run doet de sensor het volgende.

1. Hij leest de `ASSET_MATERIALIZATION`-records van de run en houdt de records met `gold` als eerste deel van de asset key.
2. Hij stopt zonder producer als er geen goudmaterialisatie is.
3. Hij bouwt alle events, maakt één producer en roept per event `produce` aan.
4. Hij roept `flush(10)` aan. Blijft er een bericht over of meldt een delivery-callback een fout, dan gooit hij een fout met het run-id en de eerste Kafka-fout.
5. Hij logt per event de key, de partitie en de offset.

De producer krijgt deze instellingen.

| Instelling | Waarde | Reden |
|---|---|---|
| `enable.idempotence` | `true` | Een retry binnen de producer schrijft geen dubbel bericht (§7.4). |
| `message.timeout.ms` | `8000` | Begrenst elke publicatie (§7.3). |
| `security.protocol` | `SASL_PLAINTEXT` | §8.1. |
| `sasl.mechanisms` | `PLAIN` | §8.1. |
| `client.id` | `hhs-hr-gold-event-sensor` | De broker toont dan wie publiceert. |

De producer krijgt `logger=logging.getLogger(__name__)`.
librdkafka schrijft anders zelf naar stderr, met ongeveer één regel per seconde als de broker weg is (gemeten).

### 7.3 Kafka is onbereikbaar

De sensor draait na de run, dus een fout in de sensor verandert de status van de run niet.
De fout gaat zonder `except` de sensor uit, en Dagster zet de tick op `FAILURE` (code, `dagster/_daemon/sensor.py:1008-1012`).
De code location start ook zonder Kafka, omdat het laden alleen de settings leest en geen verbinding maakt.

In alle vier de gemeten storingen gaf `flush` na precies `message.timeout.ms` de fout `_MSG_TIMED_OUT` terug, en kwam `Producer()` direct terug (gemeten).
Een fout wachtwoord gaf hetzelfde beeld, met `Authentication failed` in de log van librdkafka (gemeten).
Opruimen kostte hooguit 1,15 seconde (gemeten).
Met `message.timeout.ms=8000` duurt één run dus hooguit ongeveer 9,2 seconde, en vijf runs in één tick ongeveer 46 seconde.
Dat is afgeleid van de meting met 10 seconde en blijft onder de gRPC-limiet van 60 seconde.

Een gezonde publicatie van drie events kostte 0,5 tot 1,0 seconde in het Docker-netwerk, en tot 4,0 seconde vlak na een herstart van de broker (gemeten).
Een limiet van 8 seconde laat daar marge voor.

Dagster probeert een mislukte run niet opnieuw, omdat de cursor toch doorschuift (§2).
De events van die run zijn dan weg.
De demo accepteert dat verlies.
Elke run berekent goud volledig opnieuw, dus het volgende event dekt ook de gemiste wijziging.
Een afnemer die `changed_since` met zijn eigen watermerk gebruikt, mist ook geen rijen (§5).
De mislukte tick noemt de run, zodat het verlies zichtbaar is.

### 7.4 Dubbele events

Het NATS-ontwerp ontdubbelde op de server met `Nats-Msg-Id`.
Kafka heeft geen ontdubbeling op een bericht-id.
De idempotente producer voorkomt alleen dubbele berichten door retries binnen één producer, omdat een nieuwe producer een nieuw producer-id krijgt (docs, [Message Delivery Semantics](https://github.com/apache/kafka/blob/trunk/docs/design/design.md)).

Een dubbele publicatie ontstaat als de tick stopt nadat er al is gepubliceerd, bijvoorbeeld door een herstart van de daemon of de code location.
Dagster heeft de cursor dan niet opgeslagen en biedt dezelfde run opnieuw aan.
Dat geeft twee berichten met dezelfde `ce_id`.
Een afnemer met neveneffecten ontdubbelt daarom zelf op `ce_id`.
#95 test precies dat met een idempotent consumer in Camel.
De listener logt alleen en toont het id, zodat een dubbele regel herkenbaar is.

### 7.5 Runs die later falen

Slaagt goud en faalt daarna platinum, dan eindigt de run niet in `SUCCESS` en komt er geen event.
Dit volgt uit keuze 1.
De eerstvolgende geslaagde run meldt de goudtabellen alsnog.

## 8. Authenticatie, ACL's en secrets

### 8.1 SASL/PLAIN

De broker gebruikt SASL/PLAIN zonder TLS.
De gebruikers staan in de JAAS-config van de listener, die Compose uit de secrets samenstelt.
SCRAM vraagt in KRaft dat de broker eerst draait, of dat de credentials bij het formatteren worden toegevoegd, en voegt zonder TLS weinig toe.
Het verkeer blijft in het interne netwerk en bevat alleen metadata.

| Principal | Gebruikt door | Rechten |
|---|---|---|
| `admin` | broker zelf, init-container | super-user |
| `publisher` | `dagster-code-hhs` | `Write` en `Describe` op het topic |
| `subscriber` | `gold-event-listener` | `Read` en `Describe` op het topic, `Read` op de group `gold-event-listener` |

De broker gebruikt `StandardAuthorizer` met `super.users=User:admin`.
Zonder ACL weigert hij alles (gemeten, de broker logt `default result=DENIED`).

Gemeten met deze ACL's:

- `publisher` kreeg met alleen `Write` en `Describe` op het topic een producer-id, dus een idempotente producer heeft geen `IdempotentWrite` op het cluster nodig;
- `subscriber` kon niet publiceren en kreeg `CLUSTER_AUTHORIZATION_FAILED`;
- een andere consumer group kreeg `GROUP_AUTHORIZATION_FAILED`;
- een fout wachtwoord gaf `Authentication failed: Invalid username or password`.

### 8.2 Secrets

`deploy/secrets.toml` krijgt drie regels met `secret = "srdp-kafka"` en `format = "alnum:24"`.

| Key | Variabele in `.env` | Gebruikt door |
|---|---|---|
| `admin-password` | `KAFKA_ADMIN_PASSWORD` | `kafka`, `kafka-init` |
| `publisher-password` | `KAFKA_PUBLISHER_PASSWORD` | `kafka`, `dagster-code-hhs` |
| `subscriber-password` | `KAFKA_SUBSCRIBER_PASSWORD` | `kafka`, `gold-event-listener` |

`.env.example` krijgt drie lege regels, want `tests/setup/test_local_secrets.py:62-65` eist ze.
`alnum` bevat geen aanhalingsteken of backslash, dus de waarden passen zonder escaping in de JAAS-config.
Niets komt in `srdp.toml`.

Compose zet de wachtwoorden alleen in de JAAS-variabele van `kafka`.
De drie `KAFKA_*_PASSWORD`-variabelen gaan niet als losse variabele de broker in, omdat de entrypoint elke `KAFKA_*`-variabele als property in `server.properties` zou schrijven.
Alle drie gebruiken `${...:?...}`, zoals `HR_SOURCE_PASSWORD` (code, `deploy/docker/docker-compose.hhs.yml:22`).
Een bestaande `.env` zonder deze waarden laat andere HHs-recepten falen tot `just docker-secrets` of een `up`-recept heeft gedraaid.

De HHs-code leest `GOLD_EVENTS_BOOTSTRAP_SERVERS`, `GOLD_EVENTS_USERNAME` en `GOLD_EVENTS_PASSWORD` in `GoldEventSettings`.
Die klasse heeft `env_prefix="GOLD_EVENTS_"`, `hide_input_in_errors=True` en een `Secret[str]` voor het wachtwoord, en geen defaults.
Het prefix is geen `KAFKA_`, zodat de namen niet botsen met de variabelen van de broker.

### 8.3 Init-container

`kafka-init` draait `deploy/docker/hhs-kafka-init.sh` met dezelfde image, als `admin`.
Het script schrijft de admin-config naar `/tmp`, maakt het topic met `--if-not-exists` en voegt de ACL's toe.
Twee runs na elkaar eindigden allebei met exit 0, in ongeveer 4 seconde (gemeten).
Een fout admin-wachtwoord gaf exit 1 (gemeten).

De container vervangt de entrypoint van de image door `entrypoint: ["bash", "/usr/local/bin/hhs-kafka-init.sh"]` *(eigen keuze na spec-review, r1-f1)*.
De entrypoint van de image zou anders eerst `server.properties` herschrijven en de opslag formatteren, en dat faalt op een read-only root-filesystem (§6.5).
Zo gemeten draaide het script met `--read-only`, een tmpfs op `/tmp`, `cap_drop ALL` en `no-new-privileges` (gemeten).
Het script komt als read-only bind-mount binnen, en de container krijgt `ADMIN_PASSWORD`, `BOOTSTRAP=kafka:9092` en de `KAFKA_LOG4J_OPTS` uit §6.4.

`kafka-init` heeft geen `depends_on` op `kafka`, en krijgt `restart: on-failure` *(eigen keuze na spec-review, r1-f2)*.
Is de broker nog niet klaar, dan stopt `kafka-topics.sh` na de API-timeout van de admin-client met een fout, en start Compose het script opnieuw.
Die timeout is standaard 60 seconde (gemeten, `default.api.timeout.ms = 60000` in de log van de CLI).
Zo maakt een trage of kapotte broker `docker compose up -d` niet rood (§10).
Wie later de retentie wijzigt, moet het topic met `kafka-configs.sh` bijwerken, omdat `--if-not-exists` een bestaand topic niet aanpast.

## 9. Listener

`gold-event-listener` draait `python -m etl.event_listener` met de image van `hhs-hr`.
De module importeert `etl.events` en geen Dagster.

De listener is een `Consumer` in de group `gold-event-listener`, met `auto.offset.reset=earliest` en `enable.auto.commit=false`.
Per bericht doet hij het volgende.

1. Hij leest de headers en de value in het Pydantic-model.
2. Hij logt één regel en commit daarna de offset.
3. Bij een ongeldig bericht logt hij de fout met partitie en offset, en commit hij toch, zodat het bericht niet blijft terugkomen.

De regels gaan via `logging` met een `StreamHandler` op stdout, die na elk record flusht *(eigen keuze na spec-review, r1-f5)*.
Een kale `print` naar een stdout zonder terminal blijft in de buffer hangen.
Een handler voor `SIGTERM` stopt de lus en roept `consumer.close()` aan, zodat de consumer de group netjes verlaat en `docker stop` niet op de grace period wacht *(eigen keuze na spec-review, r1-f6)*.

```text
2026-12-22T08:10:03Z gold/hr_employee rows=200 max_modified_at=2026-12-22T08:09:41.123456Z run=3417c8a5-1430-48af-badb-9518dc7ccccb
```

Een consumer die na het publiceren voor het eerst start, kreeg de eerdere drie events (gemeten).
De gecommitte offset overleefde een herstart van de broker (gemeten).
De listener heeft geen `depends_on` op `kafka` of `kafka-init` *(eigen keuze na spec-review, r1-f2)*.
Bestaat het topic nog niet, of is de broker weg, dan logt hij de fout uit `poll` en blijft hij pollen.
librdkafka blijft zelf verbinden.
Dat gedrag bij een ontbrekend topic is niet gemeten.

## 10. Compose

In `docker-compose.hhs.yml` komt het volgende.

- `kafka` met de image, de instellingen uit §6, `container_name: srdp-kafka`, het netwerk `db`, het volume `kafka-data` en de harding uit §6.5.
- `kafka-init` uit §8.3, met `restart: on-failure`.
- `gold-event-listener` met dezelfde image en `build` als `dagster-code-hhs`, `container_name: srdp-gold-event-listener`, `restart: unless-stopped`, het netwerk `db`, `read_only: true`, een tmpfs op `/tmp`, `cap_drop: [ALL]` en `no-new-privileges:true`.
- `gold-event-listener` krijgt `GOLD_EVENTS_BOOTSTRAP_SERVERS=kafka:9092`, `GOLD_EVENTS_USERNAME=subscriber` en `GOLD_EVENTS_PASSWORD=${KAFKA_SUBSCRIBER_PASSWORD:?...}` *(eigen keuze na spec-review, r1-f6)*.
- `dagster-code-hhs` krijgt `GOLD_EVENTS_BOOTSTRAP_SERVERS=kafka:9092`, `GOLD_EVENTS_USERNAME=publisher` en `GOLD_EVENTS_PASSWORD=${KAFKA_PUBLISHER_PASSWORD:?...}`. Hij krijgt geen `depends_on` op `kafka`, omdat de keten zonder Kafka moet starten.
- Een volume `kafka-data` met `name: srdp-kafka-data`, zoals `dlt-state` (code, `deploy/docker/docker-compose.hhs.yml:162-163`).

Geen enkele dienst krijgt een `depends_on` op `kafka` of `kafka-init` *(eigen keuze na spec-review, r1-f2)*.
`just beelink-up` draait `docker compose up --build -d` met `--force-recreate --remove-orphans` (code, `Justfile:236-237`, `scripts/beelink_stack.py:30`).
Alleen bij exit 0 legt het de gedeelde stack vast als uitgerold, en zonder die stand weigert `beelink-run` elk recept (code, `scripts/beelink_stack.py:620-623` en `:650`).
Een `depends_on` op een gezonde `kafka` of een geslaagde `kafka-init` zou een Kafka-storing bij de start dus laten doorwerken in de hele demo, en dat strijdt met keuze 4.
Zonder die koppeling start de keten ook als Kafka faalt, en is de storing alleen zichtbaar in de status van `kafka`, `kafka-init` en de sensortick.
`just hhs-down` verwijdert de nieuwe containers, omdat het recept dezelfde overlay laadt (code, `Justfile:176-178`).

### 10.1 Beelink

De Beelink-override krijgt één regel, namelijk de bind-mount van `hhs-kafka-init.sh` met `:ro,z`.
`tests/deploy/test_compose_beelink.py:133-145` eist dat label op elke bind-mount.
`HHS_REQUIRED_ENV` (`tests/deploy/test_compose_beelink.py:23-27`) krijgt de drie wachtwoorden.

Er is geen gepubliceerde poort en geen tmpfs met `uid=`, en `kafka` draait als `65532`.
Broker, init-script en client zijn op de Beelink onder rootless Podman gemeten, met losse containers op een eigen netwerk (§13).
De volledige Compose-stack met Kafka is daar niet gestart.

## 11. De demo

Een nieuw recept `just hhs-events` volgt de log met `docker logs --follow srdp-gold-event-listener`.
Het recept heeft zo geen `.env` nodig en werkt vanuit elke worktree.
Het leest alleen, dus het verandert de gedeelde stack niet.
`docs/demo/kafka-events.md` beschrijft de stappen.

1. Start `just hhs-events` in een tweede terminal.
2. Draai `just hhs-seed mutate-fte` en materialiseer de keten, of wacht op de schedule.
3. Er verschijnen drie regels, één per goudtabel, met hetzelfde run-id als in Dagster.
4. Stop de listener, laat een run slagen en start de listener weer. De drie gemiste regels verschijnen alsnog.

Een tweede nieuw recept `just hhs-kafka <actie> <dienst>` draait `{{hhs_compose}} stop` of `start` op `kafka` of `gold-event-listener` *(eigen keuze na spec-review, r1-f4)*.
Het weigert elke andere actie en elke andere dienst.
`beelink-run` laat alleen recepten met het prefix `hhs-` toe (code, `scripts/beelink_stack.py:783-785`), dus op de Beelink werkt `just beelink-run hhs-kafka stop gold-event-listener`.
Zo gaan stap 2 en 4 en het bewijs voor AC2 en AC4 op de Beelink via `just beelink-run`, omdat alleen de `beelink-*`-recepten de stack wijzigen.
Het demoscript van #29 kan deze stappen overnemen en werkt ook zonder Kafka-stap.

## 12. Tests en acceptatiecriteria

Het issue heeft geen acceptatiecriteria.
Dit is het voorstel.

- [ ] **AC1.** Een geslaagde run van `hhs_hr_chain_job` geeft precies drie berichten op `srdp.gold.materialized`, één per goudasset, met de asset key als Kafka-key en het run-id van die run in `ce_id`.
- [ ] **AC2.** Een listener die stilstond tijdens een geslaagde run, toont na de start de drie events van die run.
- [ ] **AC3.** Twee keer publiceren voor dezelfde run geeft twee berichten met dezelfde `ce_id`, en de listener toont beide met hetzelfde run-id.
- [ ] **AC4.** Met een gestopte `kafka` eindigt een run in `SUCCESS`, en eindigt de tick van `hhs_hr_gold_event_sensor` binnen 60 seconde in `FAILURE`. Na het starten van `kafka` geeft de volgende run weer events.
- [ ] **AC5.** De headers zijn precies de zeven uit §5, en de value bevat precies de zes velden uit §5. Een test vergelijkt beide verzamelingen exact.
- [ ] **AC6.** `max_modified_at` in het event van `gold/hr_employee` is gelijk aan de hoogste `modified_at` in `gold.hr_employee` na die run.
- [ ] **AC7.** `subscriber` kan niet publiceren, een andere consumer group dan `gold-event-listener` wordt geweigerd, en een verbinding met een fout wachtwoord wordt geweigerd.
- [ ] **AC8.** Op de Beelink worden `kafka` en `gold-event-listener` `healthy` of `running`, eindigt `kafka-init` met exit 0, en publiceert geen van de drie een poort.
- [ ] **AC9.** De PR noemt het gemeten geheugen van `kafka` naast de stack, met de versie van Kafka.

Tests zonder broker dekken het eventmodel, de headers, de filtering op goud, de tijdslimiet en de foutweg van de sensor, met een nagemaakte producer.
Ze staan in `tests/projects/hhs_hr/etl/`.
De tests in `tests/deploy/` dekken de harding van de drie diensten, de afwezigheid van poorten en het SELinux-label.
De fixtures die `etl.definitions` laden, krijgen de drie `GOLD_EVENTS_*`-variabelen.
AC1 tot en met AC4 en AC6 tot en met AC9 vragen een draaiende stack, en het bewijs komt in de PR-body.
Op de Beelink stopt en start het bewijs voor AC2 en AC4 de diensten alleen met `just beelink-run hhs-kafka ...` (§11).

`DEMO-CHANGES.md` krijgt een rij voor `deploy/secrets.toml` en `.env.example`, en een rij voor de nieuwe diensten en het recept.

## 13. Wat gemeten is en wat niet

Gemeten op 2026-12-22 op de Beelink (x86_64, 32 cores, 125 GiB, Fedora, kernel 7.3.9), onder rootless Podman 5.8.4 met de `docker`-CLI 29.10.2.
Alle containers waren losse `docker run`-containers op een eigen netwerk, met een eigen naam en eigen volumes, naast de draaiende HHs-stack.
De stack zelf is niet aangeraakt, en de testcontainers, volumes en images zijn daarna verwijderd.
De wachtwoorden waren synthetisch en wegwerp.

Versies: `dhi.io/kafka:4.4.0` en `4.4.0-native` met de digests uit §6.1, `confluent-kafka` 2.16.2 met librdkafka 2.16.0, `aiokafka` 0.15.0, Python 3.13 in `ghcr.io/srdp-hub/hhs-hr:dev`.

- De broker startte met SASL/PLAIN op beide listeners, `StandardAuthorizer`, `cap_drop ALL` en `no-new-privileges`.
- Met `read_only` stopte de JVM-image met exit 4 en `sed: couldn't open temporary file /opt/kafka/config/...: Read-only file system`.
- Geheugen, starttijden en de healthcheck staan in §6.2 en §6.5.
- Het init-script maakte topic en ACL's aan, ook twee keer na elkaar, in een container met `--entrypoint bash`, `--read-only` en een tmpfs op `/tmp`. `kafka-configs.sh --describe` toonde de vier topic-instellingen uit §4.
- Publiceren, ACL's, de late consumer en de offset na een herstart staan in §7 tot en met §9.
- De vier storingen waren een gepauzeerde broker (`docker pause`), een gestopte broker, een onbekende hostnaam en een gesloten poort. De laatste twee zijn alleen met `confluent-kafka` gemeten.
- 1.000 events van ongeveer 500 byte publiceren kostte ongeveer 1 seconde, en de consumer las ze alle 1.000.

Alleen uit documentatie of broncode bekend, en niet getest:

- het gedrag van de Dagster-daemon bij een mislukte tick, en een echte sensor in de daemon met Kafka;
- de tijd van vijf runs in één tick met `message.timeout.ms=8000`, die is afgeleid van de meting met 10 seconde;
- het daadwerkelijk verwijderen van segmenten na 7 dagen of 64 MiB;
- de image onder Docker op de Mac, en de eigenaar van een nieuw volume daar;
- de volledige Compose-stack met Kafka, op de Mac en op de Beelink.

## 14. Zelf gekozen

| Keuze | Reden |
|---|---|
| Broker alleen in de HHs-overlay, zonder Kubernetes-template | `hhs-hr` zit niet in de chart, en pad D gebruikt in productie managed Kafka (§3.1). |
| `dhi.io/kafka:4.4.0`, JVM-variant | Hardened basis, nieuwste release, en hetzelfde gedrag als een productiebroker (§6.1). |
| Heap van 256 MiB | Ongeveer 430 MiB in totaal, zonder extra afwijking van de standaard (§6.2). |
| Logs alleen naar stderr | Geen groeiende logbestanden in het volume (§6.4). |
| Geen `read_only` op de broker | De entrypoint van de image schrijft zijn config (§6.5). |
| `confluent-kafka` | Synchrone API met een begrensde `flush` in een synchrone sensor (§7.1). |
| `message.timeout.ms=8000` | Vijf runs per tick blijven onder 60 seconde, met marge na een herstart (§7.3). |
| Aparte sensor | Een Kafka-fout raakt het bewijs van P9 en de lineage niet (§7.2). |
| CloudEvents binary mode zonder SDK | Afnemers filteren op headers, en een model is genoeg (§5). |
| `max_modified_at` en geen sleutellijst | Een afnemer kan `changed_since` gebruiken zonder persoonsgegevens in het event (§5). |
| Eén topic met één partitie, key per tabel | Volgorde per run, en klaar voor meer partities (§4). |
| Retentie van 7 dagen en 64 MiB, segmenten van 1 dag | Ruim genoeg voor een demo, en de retentie werkt ook bij weinig berichten (§4). |
| Events van een run gaan verloren als Kafka dan plat ligt | De volgende run meldt dezelfde tabellen, en een outbox past niet bij een stretch (§7.3). |
| Ontdubbelen bij de afnemer op `ce_id` | Kafka ontdubbelt niet over producers heen (§7.4). |
| SASL/PLAIN met drie principals en ACL's, zonder TLS | De listener krijgt alleen leesrechten, en het verkeer blijft intern (§8.1). |
| Init-container met de CLI van Kafka | Topic en ACL's staan vast vóór de eerste publicatie, en de publisher heeft geen beheerrechten nodig (§8.3). |
| Geen `depends_on` op `kafka` of `kafka-init` | Een Kafka-storing bij de start laat `beelink-up` niet falen (§10). |
| Recept `hhs-kafka` voor stop en start | De Beelink-regels staan stack-wijzigingen alleen via `beelink-*` en `hhs-*`-recepten toe (§11). |
| De listener logt en heeft geen webpagina | Een logregel naast de Dagster-UI is genoeg om het event te laten zien (§11). |

## 15. Nog niet vastgelegd

- **Native image bij geheugendruk.** De native variant scheelt ongeveer 320 MiB. De init-container heeft dan nog steeds de JVM-image nodig. Dit is alleen een terugvaloptie en vraagt een besluit als het geheugen op de Mac krap wordt.
- **Kafka voor pad D op Kubernetes.** De managed Kafka van OVHcloud gebruikt een eigen authenticatie, en `GoldEventSettings` kent nu alleen SASL/PLAIN. Pad D kiest de instellingen voor productie.
- **Principals van pad D.** Camel (#98) en Debezium (#102) krijgen elk een eigen principal en eigen ACL's in het init-script. Dat hoort bij die issues.
