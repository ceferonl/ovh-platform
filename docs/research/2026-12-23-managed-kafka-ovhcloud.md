# Spike: managed Kafka bij OVHcloud (#165)

Gemeten op 2026-12-23 vanaf de Beelink, tegen het project `srdp-hhs-demo` bij OVHcloud.
Het ontwerp staat in [de spec](../specs/2026-12-23-issue-165-managed-kafka-spike-design.md).
De recepten staan in het blok "Kafka spike (#165)" van de `Justfile`, de OpenTofu-code in `deploy/opentofu/ovhcloud/kafka-spike/` en de clients in `docs/research/2026-12-23-managed-kafka-ovhcloud/`.
Alle uitvoer in deze notitie is geredigeerd.
Het project-ID heet `srdp-hhs-demo`, het eigen IP heet `<client-ip>` en een databasehost heet `<host>.database.cloud.ovh.net`.
Het advies staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).

## Opzet

De spike draait met een tijdelijke OAuth2-client `srdp-hhs-kafka-spike`, die `just kafka-spike-access` met het admin-account maakt.
Die client krijgt één policy, `srdp-hhs-kafka-spike-demo`, met `publicCloudProject:apiovh:*` op alleen het project `srdp-hhs-demo`.

De standaardwaarden van `kafka-spike-apply` zetten fase 1 en fase 3 aan, en de terugval-VM blijft uit.
De API toonde na de apply deze drie diensten, alle drie met status `READY` en netwerk `public`:

| Dienst | Engine en versie | Plan | Flavor | Nodes | Regio |
|:---|:---|:---|:---|---:|:---|
| Kafka | `kafka` 4.2 | `production` | `b3-8` | 3 | `RBX` |
| Kafka Connect | `kafkaConnect` 4.3 | `discovery` | `b3-8` | 1 | `RBX` |
| Postgres | `postgresql` 18 | `essential` | `db1-4` | 1 | `GRA` |

Kafka startte op versie 4.2, en fase 4 hoogde die op naar 4.3.

Op Kafka staan vijf topics, elk met replicatie 3, `min_insync_replicas` 2 en één partitie.
Dat zijn `spike.gold.events`, `spike.camel`, `spike.probe`, `spike.hr-cdc.public.employee` en `spike.hr-cdc-managed.public.employee`.
Er zijn vier gebruikers met een eigen certificaat: `spike-connect`, `spike-dagster`, `spike-camel` en `spike-probe`.
De API nam alle zes ACL's aan, ook `admin` voor `spike-connect` op het patroon `spike.connect-*`.
De terugval uit de spec voor die ACL was dus niet nodig, en de worker maakt zijn interne topics zelf.
Een integratie van het type `kafkaConnect` koppelt de managed Connect aan de managed Kafka.

### Beschikbaarheid

`just kafka-spike-availability` gaf deze regels, hier geteld met `sort | uniq -c`:

```text
      4 kafkaConnect advanced b3-16 RBX STABLE
      4 kafkaConnect advanced b3-32 RBX STABLE
      4 kafkaConnect advanced b3-8 RBX STABLE
      4 kafkaConnect discovery b3-16 RBX STABLE
      4 kafkaConnect discovery b3-32 RBX STABLE
      4 kafkaConnect discovery b3-8 RBX STABLE
      4 kafkaConnect production b3-16 RBX STABLE
      4 kafkaConnect production b3-32 RBX STABLE
      4 kafkaConnect production b3-8 RBX STABLE
      2 kafka production b3-8 RBX END_OF_SALE
      6 kafka production b3-8 RBX STABLE
      1 postgresql 18 essential db1-4 BHS STABLE
      1 postgresql 18 essential db1-4 DE STABLE
      1 postgresql 18 essential db1-4 GRA STABLE
      1 postgresql 18 essential db1-4 SBG STABLE
      1 postgresql 18 essential db1-4 SGP STABLE
      1 postgresql 18 essential db1-4 UK STABLE
      1 postgresql 18 essential db1-4 WAW STABLE
```

De regels verschillen per versie en per netwerk (`public` of `private`), en het recept toonde die twee velden toen nog niet.
De ruwe lijst geeft Kafka `production` `b3-8` in RBX voor de versies 3.9, 4.2 en 4.3 met `STABLE`, en voor 4.1 met `END_OF_SALE`.
Kafka Connect is in RBX te bestellen in de versies 3.9 en 4.3.

De beschikbaarheid week op twee punten af van de spec.
Kafka Connect heeft in RBX geen flavor `b3-4`, en het kleinste plan is `discovery` `b3-8`.
De spike gebruikt dat plan, zoals de spec voor fase 3 voorschrijft ("het kleinste plan dat `availability` toont").
Postgres 18 `essential` `db1-4` is niet te bestellen in RBX.
In RBX kent Postgres alleen `discovery`, `production` en `advanced`.
De spike houdt plan en flavor van de spec aan en zet Postgres in GRA, de dichtstbijzijnde regio met `essential` `db1-4`.
De spec noemt geen regio voor Postgres, en GRA ligt vlak bij RBX.
De OpenTofu-code van de spike legt beide keuzes vast, met een tofu-test en een prijs voor `discovery` `b3-8` in `PRICES`.
Sindsdien toont `kafka-spike-availability` ook de regio's van Postgres `essential` `db1-4`.

Het recept las voor Kafka eerst alleen de regels van `production` `b3-8`.
Na de review toont het alle regels van Kafka en Kafka Connect in RBX, met versie en netwerk.
Om 21:29 UTC gaf het voor Kafka 48 regels, hier zonder versie en netwerk geteld met `sort | uniq -c`:

```text
      2 kafka advanced b3-16 RBX END_OF_SALE
      6 kafka advanced b3-16 RBX STABLE
      2 kafka advanced b3-32 RBX END_OF_SALE
      6 kafka advanced b3-32 RBX STABLE
      2 kafka advanced b3-8 RBX END_OF_SALE
      6 kafka advanced b3-8 RBX STABLE
      2 kafka production b3-16 RBX END_OF_SALE
      6 kafka production b3-16 RBX STABLE
      2 kafka production b3-32 RBX END_OF_SALE
      6 kafka production b3-32 RBX STABLE
      2 kafka production b3-8 RBX END_OF_SALE
      6 kafka production b3-8 RBX STABLE
```

In RBX kent Kafka dus alleen de plannen `production` en `advanced`, elk met de flavors `b3-8`, `b3-16` en `b3-32`.
Elke combinatie heeft de versies 3.9, 4.2 en 4.3 met `STABLE` en 4.1 met `END_OF_SALE`, telkens voor `public` en `private`.
De 36 regels van Kafka Connect gaven dezelfde plannen en flavors als de eerste lezing.

Een losse `GET` met `_kafka-spike-api` las daarna de regels van Kafka in alle regio's.
Daarin staan ook de plannen `business`, met de flavors `db1-4` tot `db1-60`, en `enterprise`, met de flavors `db1-7` tot `db1-60`.
Beide plannen staan in BHS, DE, GRA, SBG, SGP, UK en WAW, en niet in RBX.
In GRA heeft `business` `db1-4` precies 3 nodes, en de versies 3.9, 4.2 en 4.3 met `STABLE`.

### Kosten

`PRICES` in `cost.py` komt uit `GET /order/catalog/public/cloud?ovhSubsidiary=NL`, gelezen op 2026-12-23, zonder btw.
De schatting per maand rekent met 730 uur:

| Dienst | Prijs per node per uur | Nodes | Per uur | Per 730 uur |
|:---|---:|---:|---:|---:|
| Kafka `production` `b3-8` | € 0,2782 | 3 | € 0,8346 | € 609,26 |
| Kafka Connect `discovery` `b3-8` | € 0,2009 | 1 | € 0,2009 | € 146,66 |
| Postgres `essential` `db1-4` | € 0,0746 | 1 | € 0,0746 | € 54,46 |
| Totaal fase 1 en 3 | | | € 1,1101 | € 810,37 |
| Terugval-VM `d2-2`, standaard uit | € 0,0104 | 1 | € 0,0104 | € 7,59 |

De spec rekende voor Kafka Connect met `discovery` `b3-4` à € 77 per maand.
Het kleinste plan dat nu te bestellen is, kost dus ongeveer het dubbele.
Opslag en verkeer komen er nog bij.

Direct na de apply gaf `kafka-spike-cost` deze schatting:

```text
kafka production b3-8 nodes=3 hours=1 EUR 0.83
kafkaConnect discovery b3-8 nodes=1 hours=1 EUR 0.20
postgresql essential db1-4 nodes=1 hours=1 EUR 0.07
total: EUR 1.10
```

Op het project stond al een budgetalert van € 175 per maand, met een vertraging van 3600 seconden, aangemaakt op 2026-12-22.
`kafka-spike-access` maakt alleen een alert als het project er geen heeft, en meldde daarom `budget alert exists`.

### Netwerk

De spike draait op het publieke netwerk van OVHcloud, met IP-restricties.
Kafka en Postgres laten het publieke adres van de Beelink toe, plus de adressen uit DNS van het endpoint van de managed Connect.
De managed Connect laat alleen de Beelink toe.
#105 zet Kafka op het privénetwerk van het integratiecluster in `srdp-hhs-demo`, dus deze opzet test het privénetwerk niet.

## Vraag 1: Debezium in de catalogus

De catalogus van de managed Kafka Connect 4.3 heeft een Debezium-connector voor PostgreSQL.
Hij heet `Debezium - PostgreSQL`, versie `3.1.0`, type `source`, auteur `Debezium`, met `latest: true` en `preview: false`.
Fase 3 werkte met die connector, de managed Connect en de managed Postgres 18, en de terugval-VM was niet nodig.
Een `UPDATE` in de managed Postgres stond als bericht op `spike.hr-cdc-managed.public.employee` in de managed Kafka.

`GET /cloud/project/{serviceName}/database/kafkaConnect/{clusterId}/capabilities/connector` gaf 43 connectoren, 17 voor een bron en 26 voor een doel.
Dit zijn de bronconnectoren, met naam, versie en type uit de catalogus:

```text
AMQP Source Connector (Early Access) 0.1.0 source
Aiven - Amazon AWS S3 source 3.4.4 source
Azure Blob Storage source 3.4.0 source
Couchbase Source 4.3.6 source
Debezium - MongoDB 3.1.0 source
Debezium - MySQL 3.1.0 source
Debezium - Oracle 3.3.2 source
Debezium - PostgreSQL 3.1.0 source
Debezium - SQL Server 3.1.0 source
Google Cloud Pub/Sub Lite Source 1.0.0 source
Google Cloud Pub/Sub Source 1.0.0 source
JDBC Source 6.12.0 source
MongoDB Kafka Source Connector 1.16.0 source
Salesforce Source Connector (Early Access) 0.4.0 source
Schema Source 5.0.0 source
Stream Reactor Cassandra Source 9.0.1 source
Stream Reactor MQTT Source 9.0.1 source
```

Bij de doelconnectoren staan onder meer `Debezium - MongoDB Sink Connector` 3.1.0, `JDBC Sink` 6.12.0, `Apache Iceberg` 1.11.0, `ClickHouse` 1.2.0 en `HTTP sink` 0.9.0.
De catalogus heeft Debezium 3.1.0, en de lokale Connect van fase 2 draait Debezium 3.8.0.Final.
De beheerder kiest de versie van de connector niet zelf.
De catalogus beschrijft voor de PostgreSQL-connector 146 instellingen, ook `key.converter` en `value.converter`.

### De connector via de API

De provider van OpenTofu heeft geen resource voor een connector, dus de spike maakt hem met `POST .../kafkaConnect/{clusterId}/connector`.
De body heeft drie velden: `name`, `connectorId` met het ID uit de catalogus, en `configuration` met de instellingen als tekst.
`kafka-spike-run managed` geeft het wachtwoord via stdin aan `curl -d @-`.
Het antwoord op de `POST` gaf status `CREATING` en deze configuratie terug:

```json
{
  "database.dbname": "spike",
  "database.hostname": "<host>.database.cloud.ovh.net",
  "database.password": "<redacted>",
  "database.port": "20184",
  "database.sslmode": "require",
  "database.user": "spike_cdc",
  "decimal.handling.mode": "precise",
  "plugin.name": "pgoutput",
  "publication.autocreate.mode": "disabled",
  "publication.name": "spike_pub",
  "slot.name": "spike_managed_20261223201236",
  "snapshot.mode": "when_needed",
  "table.include.list": "public.employee",
  "tombstones.on.delete": "false",
  "topic.prefix": "spike.hr-cdc-managed"
}
```

De body had ook `connector.class` met `io.debezium.connector.postgresql.PostgresConnector`, maar het antwoord liet die regel weg.
Het `connectorId` bepaalt de klasse.
De configuratie van de connector noemt geen Kafka-gebruiker van de spike.
Daaruit leidt de spike af dat de integratie van het type `kafkaConnect` de managed Connect zelf aan de managed Kafka koppelt, en dat is niet apart gemeten.
De managed Connect maakte daarvoor zijn eigen interne topics, met namen als `__connect_configs-<id>`, `__connect_offsets-<id>` en `__connect_status-<id>`.
Het recept vraagt de status op met `GET .../connector/{connectorId}` en per taak met `GET .../connector/{connectorId}/task/{taskId}`.
Een taak heeft een veld `trace`, dat bij een fout de fouttekst geeft.
In beide runs stonden de connector en zijn ene taak op `RUNNING` binnen de grens van 300 seconden, met een lege `trace`:

```json
{"name":"spike-managed-20261223201236","status":"RUNNING","tasks":[{"id":0,"trace":"","status":"RUNNING"}]}
```

### De bron

De managed Postgres staat logische replicatie toe, en de API nam de gebruiker `spike_cdc` met de rol `replication` aan.
De publicatie `spike_pub` en het slot `spike_managed_<run>` met `pgoutput` werkten zonder extra instelling.
`spike_cdc` mag in Postgres 18 geen tabel maken in het schema `public`:

```text
psql:/docker-entrypoint-initdb.d/source.sql:8: ERROR:  permission denied for schema public
```

Het recept vangt dat op met de admin-gebruiker van de dienst.
Het zet diens wachtwoord opnieuw met `POST .../postgresql/{clusterId}/user/{userId}/credentials/reset`, draait `source.sql` als die gebruiker en geeft `spike_cdc` daarna `SELECT` op `employee`.
Die reset verandert het admin-wachtwoord van de dienst bij elke run.
Bij het opruimen verwijdert het recept de connector via de API en daarna het slot met `pg_drop_replication_slot`.

Connect bereikte de bron via de IP-restrictie van de managed Postgres.
Die restrictie bevat de adressen uit DNS van het endpoint van de managed Connect, zoals de sectie Netwerk beschrijft.
Er kwam geen netwerkfout, dus het zoeken naar een ander uitgaand adres van stap 3 was niet nodig.

### De envelop

Na de `UPDATE employee SET unit = 'HR-<run>' WHERE id = 2` stond dit bericht op `spike.hr-cdc-managed.public.employee`, uit run `20261223201236`:

```json
{
  "before": null,
  "after": {
    "id": 2,
    "name": "Medewerker Twee",
    "unit": "HR-20261223201236",
    "probe_run": null,
    "probe_seq": 0
  },
  "source": {
    "version": "3.1.0",
    "connector": "postgresql",
    "name": "spike.hr-cdc-managed",
    "ts_ms": 1798056820893,
    "snapshot": "false",
    "db": "spike",
    "sequence": "[null,\"218436632\"]",
    "ts_us": 1798056820893370,
    "ts_ns": 1798056820893370000,
    "schema": "public",
    "table": "employee",
    "txId": 1159,
    "lsn": 218436632,
    "xmin": null
  },
  "transaction": null,
  "op": "u",
  "ts_ms": 1798056821424,
  "ts_us": 1798056821424895,
  "ts_ns": 1798056821424895473
}
```

De managed Connect schrijft JSON zonder schema-omhulsel, dus zonder de velden `schema` en `payload`.
De lokale Connect van fase 2 schrijft wel een schema mee, en daar staat dezelfde inhoud onder `payload`.
Een consumer voor beide ketens moet dus beide vormen lezen, en de parser in `spike.py` leest sinds de spike beide vormen.
De spike testte geen eigen instelling van `value.converter` op de managed Connect.
Debezium 3.1.0 zet in `source` geen velden `origin` en `origin_lsn`, en 3.8.0.Final wel.
Tussen de commit in Postgres (`source.ts_ms`) en de verwerking door Connect (`ts_ms`) zat 0,53 seconde.
In run `20261223200702` stonden voor de `UPDATE` drie berichten met `"op": "r"` op het topic.
Debezium schrijft `"op": "r"` voor een rij die het bij de snapshot leest, en hier waren dat de drie rijen van de tabel.

## Vraag 2: authenticatie per client

Alle drie de clients van de demo werken met mTLS tegen de managed Kafka.
Fase 2 draaide drie keer met `just kafka-spike-run local`, en elke run gaf `OK` op alle acht stappen, zonder `FAILED` of `SKIPPED`.
Geen client kreeg een SSL-fout of een weigering op een ACL.
Elke client gebruikt `security.protocol=SSL`, het certificaat en de sleutel van zijn eigen Kafka-gebruiker en de CA van de dienst.
SASL is niet nodig en niet getest.

| Client | Versie | Kafka-gebruiker | Topic | Uitkomst |
|:---|:---|:---|:---|:---|
| Debezium in een lokale Kafka Connect | Kafka 4.4.0, Debezium 3.8.0.Final | `spike-connect` | `spike.hr-cdc.public.employee` en de interne topics `spike.connect-*` | werkt |
| Python met `confluent-kafka`, zoals Dagster | `confluent-kafka` 2.16.2 | `spike-dagster` | `spike.gold.events` | werkt |
| Camel met `camel-kafka` | Camel 4.22.3 | `spike-camel` | `spike.camel` | werkt |

De ACL `readwrite` op een topic was genoeg voor de consumer groups van elke client.
De groepen heten naar de run, zoals `spike-dagster-<run>` en `spike-camel-<run>`, en geen ACL noemt ze apart.

### Debezium in Kafka Connect

`kafka-spike-apply` zet de sleutel van OVHcloud met `openssl` om naar een PKCS#12-keystore, `spike-connect.p12`.
De CA blijft een PEM-bestand.
De workerconfig `connect-worker.properties` zet dezelfde zeven regels vier keer, voor de worker zelf en met de voorvoegsels `producer.`, `consumer.` en `admin.`:

```properties
security.protocol=SSL
ssl.keystore.type=PKCS12
ssl.keystore.location=/secrets/spike-connect.p12
ssl.keystore.password=<redacted>
ssl.key.password=<redacted>
ssl.truststore.type=PEM
ssl.truststore.location=/secrets/ca.pem
```

Volgens de documentatie van Kafka geeft Kafka Connect de SSL-regels van de worker niet door aan de producer, de consumer en de admin-client, en daarom herhaalt de config ze.
De spike testte de config zonder voorvoegsels niet.
De Compose-service start `connect-distributed.sh` met die config, en `start.sh` van de demo-image blijft ongebruikt.
De worker maakte zijn interne topics `spike.connect-configs`, `spike.connect-offsets` en `spike.connect-status` zelf, met de ACL `admin` op `spike.connect-*`.
De connector stond 6 tot 8 seconden na de `PUT` op `RUNNING`, met één taak.

Na de `UPDATE employee SET unit = 'HR-<run>' WHERE id = 2` stond dit bericht op `spike.hr-cdc.public.employee`.
Het is het veld `payload` van de envelop `spike.hr-cdc.public.employee.Envelope` uit run `20261223200050`, en het bevat geen secret:

```json
{
  "before": null,
  "after": {
    "id": 2,
    "name": "Medewerker Twee",
    "unit": "HR-20261223200050",
    "probe_run": null,
    "probe_seq": 0
  },
  "source": {
    "version": "3.8.0.Final",
    "connector": "postgresql",
    "name": "spike.hr-cdc",
    "ts_ms": 1798056070044,
    "snapshot": "false",
    "db": "hr",
    "sequence": "[null,\"29093848\"]",
    "ts_us": 1798056070044157,
    "ts_ns": 1798056070044157000,
    "schema": "public",
    "table": "employee",
    "txId": 760,
    "lsn": 29093848,
    "xmin": null,
    "origin": null,
    "origin_lsn": null
  },
  "transaction": null,
  "op": "u",
  "ts_ms": 1798056070351,
  "ts_us": 1798056070351659,
  "ts_ns": 1798056070351659584
}
```

`before` is leeg, omdat de tabel de standaard `REPLICA IDENTITY` heeft.
De consumer die het bericht las, is het Python-script met het certificaat van `spike-connect`.

### Python met `confluent-kafka`

`ssl_config` in `spike.py` geeft librdkafka de PEM-bestanden van OVHcloud direct, zonder keystore:

```python
{
    "bootstrap.servers": settings.bootstrap,
    "security.protocol": "SSL",
    "ssl.ca.location": "/secrets/ca.pem",
    "ssl.certificate.location": "/secrets/spike-dagster.cert",
    "ssl.key.location": "/secrets/spike-dagster.key",
}
```

Het script schreef een CloudEvent in binaire modus naar `spike.gold.events` en las het terug op de header `ce_id`.
Elke run gaf `event ok <run>`, zoals `event ok 20261223200050`.
In de demo zet `projects/hhs-hr/src/etl/events.py` `SASL_PLAINTEXT` met `PLAIN`, dus #105 vervangt de vier SASL-regels door `security.protocol` en de drie paden hierboven.

### Camel

Camel gebruikt dezelfde PKCS#12-keystore, `spike-camel.p12`, en de CA als PEM-bestand.
De route schrijft `spike-<run>` naar `spike.camel` en leest het terug.
Elke run gaf de regel `CAMEL-SPIKE received spike-<run>`, zoals deze uit run `20261223200050`:

```text
[Camel (camel-1) thread #3 - KafkaConsumer[spike.camel]] INFO spike-receive - CAMEL-SPIKE received spike-20261223200050
```

De instellingen staan in `JAVA_TOOL_OPTIONS`, als JVM-properties met Camel-placeholders:

```text
-Dcamel.component.kafka.brokers={{env:KAFKA_SPIKE_BOOTSTRAP}}
-Dcamel.component.kafka.security-protocol=SSL
-Dcamel.component.kafka.ssl-keystore-type=PKCS12
-Dcamel.component.kafka.ssl-keystore-location=/secrets/spike-camel.p12
-Dcamel.component.kafka.ssl-keystore-password={{env:KAFKA_SPIKE_KEYSTORE_PASSWORD}}
-Dcamel.component.kafka.ssl-key-password={{env:KAFKA_SPIKE_KEYSTORE_PASSWORD}}
-Dcamel.component.kafka.ssl-truststore-type=PEM
-Dcamel.component.kafka.ssl-truststore-location=/secrets/ca.pem
```

De spike gebruikt geen `CAMEL_COMPONENT_KAFKA_*`-variabelen.
Camel 4.22 Main laat `application.properties` voorgaan op die variabelen, en de `application.properties` van de demo zet `SASL_PLAINTEXT` voor `kafka:9092`.
Een JVM-property gaat wel voor op het bestand.
Java drukt `JAVA_TOOL_OPTIONS` bij de start af, en de placeholders `{{env:...}}` houden het wachtwoord uit die regel.
De SASL-regels uit `application.properties` bleven staan, en de rondgang werkte toch.
Het advies voor #105 is om de Kafka-regels in `application.properties` zelf door deze SSL-regels te vervangen, omdat dat eenvoudiger is dan JVM-properties.

## Vraag 3: uitval en upgrade

De upgrade van de managed Kafka van 4.2 naar 4.3 gaf geen verloren en geen dubbele berichten.
Hij duurde 1440 seconden, van 20:26:32 tot 20:50:32 UTC, en geen client hoefde opnieuw te starten.
Tijdens de upgrade gaf alleen de lokale Kafka Connect waarschuwingen, en elke waarschuwing herstelde zichzelf met een retry.

### De meting

`just kafka-spike-run probe-start` startte de lokale Postgres en Connect met de connector, en daarna vier probes.
Een producer schrijft elke 100 ms een genummerd bericht op `spike.probe`, met `acks=all` en `enable.idempotence=true`.
Een consumer leest `spike.probe` en telt de gaten en de herhalingen.
De procedure `probe_tick` in de lokale Postgres verhoogt elke seconde `probe_seq` van rij 1, en een tweede consumer telt die wijzigingen op `spike.hr-cdc.public.employee`.
Elk bericht en elke bronrij draagt de run-ID, en de consumers tellen alleen berichten van hun eigen run.

Eerst draaide een proefrun van ongeveer twee minuten, run `20261223201801`, zonder upgrade:

```text
probe: {"sent":655,"received":655,"unique":655,"duplicates":0,"lost":0,"failed":0}
cdc: {"sent":68,"received":68,"unique":68,"duplicates":0,"lost":0,"failed":0}
```

De echte run `20261223202101` liep van 20:21:19 tot 20:55:54 UTC.
De run begon met een nulmeting van 5 minuten.
Daarna liep de upgrade, tot `kafka-spike-bg-wait` 0 gaf.
De run eindigde met een nameting van 5 minuten.
`just kafka-spike-run probe-stop` gaf deze twee regels:

```text
probe: {"sent":20685,"received":20685,"unique":20685,"duplicates":0,"lost":0,"failed":0}
cdc: {"sent":2068,"received":2068,"unique":2068,"duplicates":0,"lost":0,"failed":0}
```

De producer meldde voor geen enkel bericht een mislukte aflevering.
De CDC-keten van Postgres via Debezium naar de consumer verloor geen wijziging en leverde er geen dubbel.
De spike mat geen vertraging per bericht, dus een korte stilstand van een paar seconden valt buiten deze telling.

### De route van de upgrade

Vóór de upgrade toonde `just _kafka-spike-tofu plan` met `-var kafka_version=4.3` alleen een wijziging in place:

```text
  # ovh_cloud_project_database.kafka will be updated in-place
  ~ resource "ovh_cloud_project_database" "kafka" {
      ~ version                 = "4.2" -> "4.3"
        # (19 unchanged attributes hidden)
        # (5 unchanged blocks hidden)
    }
Plan: 0 to add, 1 to change, 0 to destroy.
```

De spike nam daarom de eerste route uit de spec, `just kafka-spike-bg kafka-spike-apply kafka_version=4.3`.
De flavorwissel en de `maintenanceApply` waren niet nodig.
De apply gaf `Modifications complete after 23m49s` en daarna `Apply complete! Resources: 0 added, 1 changed, 0 destroyed.`
`kafka-spike-bg-wait` gaf twee keer 75 en daarna 0, met `duration: 1440 s`.

Een lus vroeg tijdens de upgrade ongeveer elke minuut de status van de dienst en van de nodes op.
OVHcloud herstart de nodes niet op hun plaats.
Het zet drie nieuwe nodes naast de oude en verwijdert de oude daarna één voor één:

| Tijd (UTC) | Dienst | Nodes |
|:---|:---|:---|
| 20:27:01 | `UPDATING`, versie 4.2 | 3 oud `READY` |
| 20:27:45 | `UPDATING`, versie 4.3 | 3 oud `READY` |
| 20:33:55 | `UPDATING` | eerste oude node `DELETING` |
| 20:37:00 | `UPDATING` | 2 oud `READY`, 1 oud `DELETING`, 3 nieuw `UPDATING` |
| 20:39:18 | `UPDATING` | tweede oude node `DELETING` |
| 20:44:16 | `UPDATING` | derde oude node `DELETING` |
| 20:48:24 | `UPDATING` | 2 nieuw `READY`, 1 nieuw `UPDATING` |
| 20:49:30 | `UPDATING` | 3 nieuw `READY` |
| 20:50:36 | `READY`, versie 4.3 | 3 nieuw `READY` |

Het veld `version` stond al op 4.3 voordat er een node was vervangen.
Na de upgrade hebben alle drie de nodes een nieuw ID.
Eén nieuwe node verdween tussen 20:37:00 en 20:38:10 uit de lijst en kreeg een opvolger met een ander ID, zonder melding in de status of de nodelijst.
De bootstrap-host, de CA en de certificaten van de gebruikers bleven bruikbaar, want de clients draaiden met hun oude instellingen door.
`kafka-spike-apply` schreef na de upgrade de sleutelbestanden en `spike.env` opnieuw, en de clients hadden die nieuwe bestanden niet nodig.

Bij de herhaling voor video 5 op 2026-12-25 ([#447](https://github.com/ceferonl/polder/issues/447)) stopte `tofu apply` al na 41 seconden.
De API meldde toen `READY` op versie 4.3, terwijl de brokers nog 4.2 draaiden.
Daarna ging de dienst terug naar `UPDATING`, en de upgrade duurde in totaal 1369 seconden.
Het recept `kafka-spike-settle` wacht daarom tot ook een broker de nieuwe versie meldt.
Het testprogramma stuurde in die run 14.045 berichten, zonder verlies en zonder dubbele berichten.

### De fouten bij de clients

De drie Python-containers met `confluent-kafka` 2.16.2 schreven na de installatie van hun pakketten geen enkele regel in hun log.
Het script zet geen `error_cb` en geen `debug`, dus librdkafka meldt alleen wat het zelf als fout naar stderr schrijft.
Er kwam geen zichtbare fout en geen mislukte aflevering.

De lokale Kafka Connect, met de clients van Kafka 4.4.0, gaf tijdens de upgrade 0 regels `ERROR` en 10 regels `WARN`.
Alle tien gingen over `NOT_LEADER_OR_FOLLOWER`, telkens een paar regels per verhuizing van een partitieleider:

```text
[2026-12-23 20:31:50,990] WARN [Producer clientId=connector-producer-spike-local-20261223202101-0] Got error produce response with correlation id 639 on topic-partition spike.hr-cdc.public.employee-0, retrying (2147483646 attempts left). Error: NOT_LEADER_OR_FOLLOWER (org.apache.kafka.clients.producer.internals.Sender)
[2026-12-23 20:33:16,907] WARN [Producer clientId=spike-connect-offsets] Got error produce response with correlation id 23 on topic-partition spike.connect-offsets-16, retrying (2147483646 attempts left). Error: NOT_LEADER_OR_FOLLOWER (org.apache.kafka.clients.producer.internals.Sender)
```

Die waarschuwingen kwamen om 20:31:50, 20:33:16, 20:41:50, 20:43:17 en 20:45:20 UTC.
Op `INFO` meldde Connect een `NOT_COORDINATOR` van de groepscoördinator om 20:32:55, en een verbroken verbinding met node 2 om 20:36:18, node 1 om 20:41:28 en node 3 om 20:46:28.
Twee verzoeken om metadata liepen tegen de time-out van 30 seconden, om 20:40:41 en 20:48:15.
De worker begon geen rebalance en herstartte de connector en de taak niet.
De hele logs staan geredigeerd in `~/.config/srdp-hhs/kafka-spike-logs/probe-20261223202101-*.log` op de Beelink.

De managed Kafka Connect had tijdens de upgrade geen connector, dus de spike mat zijn gedrag bij uitval niet.
De spike mat ook geen uitval van een node buiten een upgrade, want OVHcloud biedt daar geen knop voor.

## Vraag 4: kosten en upgrade

In RBX toonde `kafka-spike-availability` voor Kafka alleen de plannen `production` en `advanced`, met de flavors `b3-8`, `b3-16` en `b3-32` (Beschikbaarheid).
Het kleinste daarvan is `production` met 3 nodes `b3-8`, en dat plan mat de spike.
Dat kost € 0,2782 per node per uur, dus € 0,8346 per uur en € 609,26 per 730 uur, zonder btw.
Het plan `business` `db1-4` met 3 nodes staat in GRA en zes andere regio's, en niet in RBX.
Volgens `PRICES` in `cost.py` kost het € 0,1612 per node per uur, dus € 353,03 per 730 uur, zonder btw.
Het integratiecluster van #105 draait in RBX (`deploy/opentofu/ovhcloud/pad-c/envs/dev/main.tf:3`).
De spike bestelde `business` niet, en testte dus ook niet of een Kafka in GRA het privénetwerk in RBX bereikt.
De managed Kafka Connect kost in het kleinste plan, `discovery` `b3-8`, € 146,66 per 730 uur.
Kafka met Connect komt zo op € 755,92 per maand, zonder opslag en verkeer.
De sectie Kosten onder Opzet geeft de hele tabel.

De upgrade van een kleine versie kost de beheerder één regel in de tfvars en één `tofu apply`.
OpenTofu ziet de upgrade als een wijziging in place, en OVHcloud doet de rest zonder onderhoudsvenster.
De upgrade duurde 24 minuten en de clients merkten niets dat een herstart vroeg.
Van uiterlijk 20:37:00 tot minstens 20:44:16 UTC had de dienst meer dan drie nodes.
Of OVHcloud die extra nodes rekent, toont pas de factuur, en `kafka-spike-cost` rekent alleen met drie nodes.
Na de upgrade gaf `kafka-spike-cost` deze schatting voor de eerste twee uur:

```text
kafka production b3-8 nodes=3 hours=2 EUR 1.67
kafkaConnect discovery b3-8 nodes=1 hours=2 EUR 0.40
postgresql essential db1-4 nodes=1 hours=2 EUR 0.15
total: EUR 2.22
```

De lijst van `kafka-spike-availability` toont dat OVHcloud een oude versie uit de verkoop neemt.
Kafka 4.1 stond op `END_OF_SALE`, terwijl 3.9, 4.2 en 4.3 `STABLE` waren.
Daaruit leidt de spike af dat een platform op managed Kafka elke paar maanden een kleine versie moet ophogen.
De spike las de lijst op één dag, dus die termijn is afgeleid uit één lijst.
Deze spike laat zien dat die stap met OpenTofu werkt.
De spike testte geen upgrade van een grote versie, en geen terugkeer naar een oudere versie.

## Vraag 5: eigen cluster

Deze vraag is een vergelijking op papier, en de spike bouwde geen eigen cluster.
Het eigen cluster is Strimzi op Managed Kubernetes (MKS) van OVHcloud, met drie nodes `b3-8` die elk een broker en een KRaft-controller draaien.
De kolom van de managed Kafka steunt op de metingen van deze spike.
De kolom van Strimzi steunt op de [documentatie van Strimzi](https://strimzi.io/docs/operators/latest/overview.html) en op de catalogus van OVHcloud, en is niet getest.

De prijzen komen uit `GET /order/catalog/public/cloud?ovhSubsidiary=NL`, gelezen op 2026-12-23, zonder btw en met 730 uur per maand.
Een instance `b3-8` kost € 0,0512 per uur, dus € 37,38 per maand.
Een schijf `high-speed` kost € 0,000119 per GB per uur, dus € 0,087 per GB per maand.
De rekensom gaat uit van 100 GB per broker, en die grootte komt niet uit een meting.
Het plan `free` van MKS kost niets voor het control plane, en het plan `standard` kost € 0,09 per uur, dus € 65,70 per maand.
Het integratiecluster van #104 gebruikt `standard`.

| Onderwerp | Managed Kafka van OVHcloud | Eigen cluster met Strimzi op MKS |
|:---|:---|:---|
| Kosten per maand | € 609,26 voor `production` met 3 nodes `b3-8` in RBX (vraag 4). Extra opslag kost € 0,31 per GB per maand. `business` `db1-4` met 3 nodes kost € 353,03, maar staat alleen buiten RBX en is niet getest | € 112,13 voor 3 nodes en € 26,06 voor 300 GB schijf, dus € 138,19 met MKS `free` en € 203,89 met MKS `standard`. Pods van de operator en van Connect vragen meer ruimte |
| Beheer | OVHcloud beheert het besturingssysteem, de brokers en de vervanging van nodes (vraag 3). Het team beheert topics, gebruikers en ACL's in OpenTofu | Het team beheert de operator, de brokers, de schijven, de PodDisruptionBudgets en de monitoring. Topics en gebruikers staan als `KafkaTopic` en `KafkaUser` in git, en Flux rolt ze uit |
| Back-up | #165 noemt als bekend risico dat de dienst geen back-up heeft. De spike testte geen back-up of herstel | Strimzi heeft geen back-up van berichten. Een instelling kan snapshots van de schijven maken, of met MirrorMaker 2 naar een tweede cluster spiegelen |
| Levensduur van een versie | OVHcloud bepaalt hem. Kafka 4.1 stond op `END_OF_SALE` terwijl 3.9, 4.2 en 4.3 `STABLE` waren (vraag 4). #165 noemt ongeveer een jaar tot end-of-life, en dat is niet gemeten | Het team kiest het moment. Elke release van Strimzi ondersteunt een paar versies van Kafka, dus ook een eigen cluster moet op tijd mee |
| Upgrades | Eén regel in de tfvars en één `tofu apply`. De upgrade van 4.2 naar 4.3 duurde 24 minuten, zonder verloren of dubbele berichten (vraag 3) | Het team wijzigt `spec.kafka.version`, en de operator herstart de brokers één voor één. Ook de operator en de nodes van MKS hebben eigen upgrades, en elke nodewissel herstart een broker |
| Authenticatie | Alleen mTLS met een certificaat per gebruiker, en dat werkte voor alle drie de clients (vraag 2) | mTLS of SCRAM-SHA-512 per `KafkaUser`. De clients van de demo gebruiken nu `PLAIN`, dus ook hier wijzigen ze |
| Netwerk | Een eigen endpoint met IP-restricties. De spike testte alleen het publieke netwerk | Binnen het integratiecluster een Service zonder load balancer. Dagster draait op het datacluster, en bereikt een broker dan alleen via een load balancer of NodePorts. `srdp-hhs-demo` heeft geen load balancer meer vrij (#236, #264) |
| Aan en uit | Eén recept aan in 580 seconden en één recept uit in 104 seconden, met Connect en Postgres erbij (Aan en uit). De certificaten zijn na elke nieuwe apply anders | Op een bestaand MKS-cluster zet Flux een `Kafka`-resource aan of uit. Of de schijven blijven staan, hangt af van `deleteClaim`. Hoe lang dat duurt, is niet gemeten |

Het eigen cluster is op papier ongeveer € 405 tot € 471 per maand goedkoper.
Tegen `business` `db1-4` buiten RBX is dat verschil € 149 tot € 215.
Daar staat tegenover dat het team het beheer van OVHcloud overneemt.
Dagster bereikt een broker op het integratiecluster dan alleen via een load balancer of NodePorts, en ook dat is niet getest.
De maintainer bepaalt later de grens voor de maandprijs.
#176 bouwt daarop voort, met een Kafka-cluster van Stackable met drie nodes op Kubernetes.

## Aan en uit

| Recept | Exitcode | Duur |
|:---|---:|---:|
| `just kafka-spike-access` | 0 | 3,5 s |
| `just kafka-spike-apply`, standaardwaarden, verse installatie | 0 | 580 s |
| `just kafka-spike-run local`, run `20261223195440` | 0 | 126 s |
| `just kafka-spike-run local`, run `20261223195746` | 0 | 129 s |
| `just kafka-spike-run local`, run `20261223200050` | 0 | 130 s |
| `just kafka-spike-run managed`, run `20261223200702` | 1 | 262 s |
| `just kafka-spike-run managed`, run `20261223201236` | 0 | 81 s |
| `just kafka-spike-run probe-start`, proefrun `20261223201801` | 0 | 20 s |
| `just kafka-spike-run probe-start`, run `20261223202101` | 0 | 18 s |
| `just kafka-spike-apply kafka_version=4.3`, upgrade | 0 | 1440 s |
| `just kafka-spike-run probe-stop`, run `20261223202101` | 0 | 67 s |
| `just kafka-spike-destroy` | 0 | 104 s |
| `just kafka-spike-access-destroy` | 0 | 2,9 s |
| `just kafka-spike-access`, tweede venster | 0 | 2,8 s |
| `just kafka-spike-availability`, breder filter | 0 | 6,5 s |
| `just _kafka-spike-api GET` op `database/availability`, alle regio's | 0 | 5,1 s |
| `just kafka-spike-access-destroy`, tweede venster | 0 | 2,2 s |

`kafka-spike-access` maakte de client en de policy elk in minder dan één seconde.
`kafka-spike-apply` draaide in een eigen user-unit via `just kafka-spike-bg`, en `just kafka-spike-bg-wait` gaf eerst 75 en daarna 0.
De apply maakte 21 resources.
De managed Connect kwam eerst, na 3 min 7 s, omdat de IP-restricties van Kafka en Postgres zijn adres uit DNS nodig hebben.
Kafka en Postgres begonnen pas na Connect, en hun tijden tellen vanaf het einde van Connect.
Kafka was klaar na 4 min 51 s en Postgres na 6 min 15 s.
Gebruikers, topics, ACL's, de database en de integratie duurden elk 10 tot 13 seconden.

### Fase 2

Een run van `kafka-spike-run local` start de lokale Postgres en Connect in het Compose-project `kafka-spike`, en ruimt ze bij het einde op.
Camel neemt ongeveer 90 seconden van elke run, omdat de route met `camel.main.duration-max-seconds = 90` stopt.
De run leest bij OVHcloud alleen de kosten, en Kafka, Connect en Postgres draaien na fase 2 door voor fase 3.
Na de runs stond er geen container en geen volume van het project `kafka-spike` meer.

De eerste twee runs toonden twee fouten in een recept, en elke fix kreeg een test.
Na run 1 stond de regel `CAMEL-SPIKE received` niet in het log, omdat `camel_roundtrip` er alleen met `grep -q` naar zocht.
Sindsdien drukt `camel_roundtrip` die regel af.
Na run 1 en run 2 bleef het volume `kafka-spike_uv-cache` staan, omdat de runner alleen in het profiel `run` zit.
Sindsdien laden `kafka-spike-run` en `kafka-spike-destroy` dat profiel bij `down -v`.
Run 3 toonde beide fixes.

### Fase 3

Een run van `kafka-spike-run managed` draait geen lokale Connect.
Ze maakt de tabellen in de managed Postgres, kiest de connector uit de catalogus, maakt de connector via de API en wacht tot `RUNNING`.
Daarna doet ze de `UPDATE` en leest ze het topic met het Python-script.
Bij het einde verwijdert ze de connector en het slot, en ruimt ze het Compose-project op.
Kafka, Connect en Postgres draaien na fase 3 door voor fase 4.
Na de runs stond er op de managed Connect geen connector meer, en lokaal geen container en geen volume van het project `kafka-spike`.

Run 1 gaf `FAILED cdc read`.
Het log gaf daarbij de regel `no change event of unit HR-20261223200702 on spike.hr-cdc-managed.public.employee within 180.0 s`.
Een losse consumer las het topic daarna vanaf het begin, en het bericht stond er wel, als vierde na de drie berichten met `"op": "r"` van de snapshot.
De parser in `spike.py` zocht alleen `payload.after`, en de managed Connect schrijft geen veld `payload`.
Sindsdien leest de parser ook een envelop zonder schema, met een test.
Run 2 toonde de fix en gaf `OK` op alle stappen.
De terugval-VM en een extra uitgaand adres voor Connect waren niet nodig.

### Fase 4

De probe draait in drie containers van het Compose-project `kafka-spike`, naast de lokale Postgres en Connect.
`probe-start` laat het project na een geslaagde start staan, en `probe-stop` haalt het weg.
De upgrade draaide in een eigen user-unit via `just kafka-spike-bg`, terwijl de probe doorliep.
Kafka, Connect en Postgres draaien na fase 4 door, met Kafka op versie 4.3.
Na de run stond er lokaal geen container, geen volume en geen user-unit van de spike meer.
Fase 4 vond geen fout in een recept.

### Fase 5

`kafka-spike-destroy` draaide in een eigen user-unit via `just kafka-spike-bg`, en `just kafka-spike-bg-wait` gaf meteen 0.
De eerste destroy was schoon, dus een tweede run was niet nodig.
`kafka-spike-access-destroy` draaide daarna in de voorgrond.
Fase 5 vond één fout in een recept.
Elk recept van de spike maakt in zijn prelude de map `~/.config/srdp-hhs/kafka-spike/` aan.
Een `GET` met `_kafka-spike-api` na de destroy maakte de map daardoor opnieuw, leeg.
Sindsdien verwijdert `kafka-spike-access-destroy` die map als ze leeg is, met een test.

### Tweede venster voor de beschikbaarheid

Na de review las de spike de beschikbaarheid opnieuw, op 2026-12-23 van 21:28:52 tot ongeveer 21:29:48 UTC.
Dat venster maakte alleen de tijdelijke client en zijn policy, en las daarna alleen.
`kafka-spike-access` vond de budgetalert van € 175 en maakte geen nieuwe.
De tofu-uitvoer van `kafka-spike-access` en `kafka-spike-access-destroy` ging in dit venster voor het eerst door `redact`.
De policy toonde daardoor `publicCloudProject:srdp-hhs-demo`, en de uitvoer bevatte het project-ID niet.
`kafka-spike-access-destroy` gaf `Destroy complete! Resources: 2 destroyed.`
Daarna stond er geen regel `KAFKA_SPIKE_CLIENT_` meer in `ovhcloud-kafka-spike.secrets`, en bestond de map `kafka-spike/` niet.

## Opruimen

Direct voor het opruimen gaf `kafka-spike-cost` deze schatting:

```text
kafka production b3-8 nodes=3 hours=2 EUR 1.67
kafkaConnect discovery b3-8 nodes=1 hours=2 EUR 0.40
postgresql essential db1-4 nodes=1 hours=2 EUR 0.15
total: EUR 2.22
```

De schatting telt elk begonnen uur, en de destroy eindigde om 21:02:39 UTC, binnen het tweede uur van elke dienst.
Het geschatte totaal van de spike is dus € 2,22, zonder btw, opslag en verkeer.
De extra nodes tijdens de upgrade zitten niet in die schatting.
De factuur van OVHcloud volgt later en geeft het echte bedrag.

`kafka-spike-destroy` duurde 104 seconden en verwijderde 21 resources.
ACL's, topics, de integratie, de gebruikers en de database duurden elk 10 tot 13 seconden.
Postgres en Kafka waren elk na ongeveer 30 seconden weg, en daarna Connect na 31 seconden.
De Compose-down vond geen container en geen volume van het project `kafka-spike`.
Na `tofu destroy` toonde het recept deze vier lijsten, nog met de spike-client:

```text
Destroy complete! Resources: 21 destroyed.
GET database/kafka:
GET database/kafkaConnect:
GET database/postgresql:
{"path":"instance","names":[]}
no spike resource left
```

Een losse `GET` met `_kafka-spike-api` op dezelfde vier paden gaf daarna vier keer `[]`.
Het recept verwijderde daarop het variabelenbestand `kafka-spike.tfvars` en de map `kafka-spike/` met de sleutels.

`kafka-spike-access-destroy` duurde 2,9 seconden en gaf `Destroy complete! Resources: 2 destroyed.`
Dat waren de policy `srdp-hhs-kafka-spike-demo` en de client `srdp-hhs-kafka-spike`.
Daarna stond er geen regel `KAFKA_SPIKE_CLIENT_` meer in `ovhcloud-kafka-spike.secrets`.
De budgetalert van € 175 bestond al voor de spike, en blijft op het project staan.

Na het opruimen draait er lokaal geen user-unit, container, volume of netwerk van de spike.
De logs in `kafka-spike-logs/` en de state-bestanden blijven staan als bewijs, en de state noemt geen resource meer.
De twee bestanden `.tfstate.backup` onder `~/.config/srdp-hhs/` bevatten nog de state van vóór de destroy, met de certificaten en het client secret van de verwijderde resources.
Ze geven geen toegang meer tot een dienst, omdat die resources weg zijn, en ze blijven buiten de repository met mode 600.

Bij het uitzetten gaat dit verloren:

- de berichten in de vijf topics en de interne topics van de lokale Connect;
- de certificaten en sleutels van de vier gebruikers, en de keystores in `kafka-spike/`;
- de zes ACL's;
- de offsets van de consumer groups en van de connectors;
- de tabellen in de managed Postgres en de gebruiker voor CDC;
- het variabelenbestand `kafka-spike.tfvars`, met `kafka_version = "4.3"`.

Een nieuwe `kafka-spike-apply` maakt alles weer aan, met nieuwe certificaten en lege topics.
Hij begint dan op Kafka 4.2, omdat zonder variabelenbestand de standaardwaarden gelden.

## Verschillen met #105

De spike en #105 verschillen op vier punten, en #105 moet die punten zelf testen.

- Het netwerk is anders.
  De spike draaide op het publieke netwerk van OVHcloud, met IP-restricties voor de Beelink en voor de adressen uit DNS van de managed Connect.
  #105 zet Kafka op het privénetwerk van het integratiecluster in `srdp-hhs-demo` (ADR 0023).
  De spike testte geen privé-endpoint, geen DNS op het privénetwerk en geen IP-restrictie met een subnet.
  Of Dagster op het datacluster de brokers op het privénetwerk bereikt, is dus nog open.
- De authenticatie van de clients verandert.
  De clients van de demo kennen alleen `SASL_PLAINTEXT` met `PLAIN`, en de managed Kafka werkt alleen met mTLS.
  #105 zet elke client om naar de instelling uit vraag 2.
  Dagster vervangt de vier SASL-regels in `projects/hhs-hr/src/etl/events.py:193-196` en `projects/hhs-hr/src/etl/cdc.py:232-235` door `security.protocol=SSL` en de drie paden van `ssl_config` in `spike.py`.
  Kafka Connect krijgt de zeven SSL-regels van `connect-worker.properties` vier keer, met een PKCS#12-keystore die van de sleutel van OVHcloud is gemaakt.
  De SASL-regels in `deploy/docker/hhs-kafka-connect/start.sh:13-15` vervallen dan.
  Camel vervangt de drie SASL-regels in `integration/camel/src/main/resources/application.properties:18-20` en `integration/uc3/src/main/resources/application.properties:35-37` door de SSL-regels uit vraag 2.
- De certificaten komen op een andere manier bij de clients.
  In de spike schreef `kafka-spike-apply` de certificaten en sleutels naar `~/.config/srdp-hhs/kafka-spike/`.
  In #105 komen ze via External Secrets in het cluster.
  Een nieuwe Kafka-gebruiker krijgt een nieuw certificaat, dus elke client moet een nieuw certificaat kunnen laden zonder wijziging in git.
- De uitrol is anders.
  De spike draaide de clients in Compose op de Beelink, met de recepten `kafka-spike-*`.
  #105 rolt de integratielaag met Flux uit op Kubernetes, en een connector op de managed Connect valt daarbuiten (Samenvatting en advies).

## Samenvatting en advies

De spike beantwoordt de vijf vragen van #165 met metingen op OVHcloud, behalve vraag 5, die een vergelijking op papier is.

1. De catalogus van de managed Kafka Connect 4.3 heeft `Debezium - PostgreSQL` 3.1.0.
   Fase 3 bracht daarmee een `UPDATE` uit een managed Postgres 18 op de managed Kafka.
   De beheerder kiest die versie niet, en de managed Connect schrijft JSON zonder schema (vraag 1).
2. Debezium in een eigen Kafka Connect, Python met `confluent-kafka` zoals Dagster, en Camel werkten alle drie met mTLS.
   Elke client gebruikt `security.protocol=SSL` met het certificaat van zijn eigen Kafka-gebruiker, en SASL is niet nodig (vraag 2).
3. De upgrade van Kafka 4.2 naar 4.3 verving alle drie de nodes in 24 minuten.
   Van 20.685 probeberichten en 2.068 CDC-wijzigingen ging er geen verloren en kwam er geen dubbel aan (vraag 3).
   Uitval van een node buiten een upgrade kon de spike niet uitlokken.
4. Het kleinste plan voor Kafka in RBX is `production` met 3 nodes `b3-8`, voor € 609,26 per maand zonder btw, en dat plan mat de spike.
   Met de kleinste managed Connect komt dat op € 755,92 per maand.
   Het plan `business` `db1-4` kost volgens de catalogus € 353,03 per maand, maar staat niet in RBX en is niet getest.
   Een kleine versie-upgrade is één regel in de tfvars en één `tofu apply` (vraag 4).
5. Een eigen cluster met Strimzi op drie nodes `b3-8` kost op papier € 138 tot € 204 per maand.
   Het team beheert dan zelf de brokers, de operator, de schijven en de upgrades (vraag 5).

De hele opzet ging met één recept aan in 580 seconden en met één recept uit in 104 seconden (Aan en uit).
Na de spike toonde de API geen resource van de spike meer (Opruimen).

### Advies

Neem voor #105 de managed Kafka van OVHcloud.
De upgrade in vraag 3 verloor geen bericht en vroeg van geen client een herstart, en de opzet gaat met één recept aan en uit.
Dat is voorlopig de maatstaf van de maintainer.
Een eigen cluster is op papier ongeveer € 405 tot € 471 per maand goedkoper, maar het team neemt dan het beheer over dat OVHcloud in vraag 3 deed (vraag 5).
Ligt de grens voor de maandprijs die de maintainer later kiest onder de € 609 van `production` in RBX, dan past deze managed Kafka niet, en vergelijkt #176 een eigen cluster met Stackable.
Het plan `business` `db1-4` voor € 353 past dan alleen als Kafka buiten RBX mag staan, en dat testte de spike niet (vraag 4).

Laat Debezium in #105 draaien in een eigen Kafka Connect met de image van de demo, op het integratiecluster.
Die opzet werkte in fase 2 met mTLS tegen de managed Kafka, met Debezium 3.8.0.Final zoals de demo (vraag 2).
De managed Connect werkt ook (vraag 1), maar heeft drie nadelen voor #105.

- De managed Connect schrijft JSON zonder schema, en `Envelope` in `projects/hhs-hr/src/etl/cdc.py:79-85` eist het veld `schema`.
  Met de managed Connect moet #105 dus de converter of de parser van de demo wijzigen.
  Een eigen instelling van `value.converter` op de managed Connect testte de spike niet.
- De connector komt alleen via de API, want de provider van OpenTofu heeft er geen resource voor.
  #105 eist dat Flux de integratielaag uit git uitrolt, en de image van de demo zet de connector zelf bij de start (`deploy/docker/hhs-kafka-connect/start.sh`).
- De managed Connect kost € 146,66 per maand, en OVHcloud kiest de versie van Debezium, nu 3.1.0.
  Een eigen Connect gebruikt alleen capaciteit op de nodes van het integratiecluster, en die is niet gemeten.

De managed Connect blijft een geteste terugval, als een eigen Connect op het integratiecluster niet past.
De eerste stap van #105 is de test op het privénetwerk, want de spike draaide publiek (Verschillen met #105).
