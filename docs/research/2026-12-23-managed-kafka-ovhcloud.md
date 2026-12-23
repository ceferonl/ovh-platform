# Spike: managed Kafka bij OVHcloud (#165)

Gemeten op 2026-12-23 vanaf de Beelink, tegen het project `srdp-hhs-demo` bij OVHcloud.
Het ontwerp staat in [de spec](../specs/2026-12-23-issue-165-managed-kafka-spike-design.md).
De recepten staan in het blok "Kafka spike (#165)" van de `Justfile`, de OpenTofu-code in `deploy/opentofu/ovhcloud/kafka-spike/` en de clients in `docs/research/2026-12-23-managed-kafka-ovhcloud/`.
Alle uitvoer in deze notitie is geredigeerd.
Het project-ID heet `srdp-hhs-demo`, het eigen IP heet `<client-ip>` en een databasehost heet `<host>.database.cloud.ovh.net`.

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

De regels verschillen per versie en per netwerk (`public` of `private`), en het recept toont die twee velden voor Kafka en Kafka Connect niet.
De ruwe lijst geeft Kafka `production` `b3-8` in RBX voor de versies 3.9, 4.2 en 4.3 met `STABLE`, en voor 4.1 met `END_OF_SALE`.
Kafka Connect is in RBX te bestellen in de versies 3.9 en 4.3.

De beschikbaarheid week op twee punten af van de spec.
Kafka Connect heeft in RBX geen flavor `b3-4`, en het kleinste plan is `discovery` `b3-8`.
De spike gebruikt dat plan, zoals de spec voor fase 3 voorschrijft ("het kleinste plan dat `availability` toont").
Postgres 18 `essential` `db1-4` is niet te bestellen in RBX.
In RBX kent Postgres alleen `discovery`, `production` en `advanced`.
De spike houdt plan en flavor van de spec aan en zet Postgres in GRA, de dichtstbijzijnde regio met `essential` `db1-4`.
De spec noemt geen regio voor Postgres, en GRA ligt vlak bij RBX.
Commit `1a6298a` legt beide keuzes vast, met een tofu-test en een prijs voor `discovery` `b3-8` in `PRICES`.
Sinds die commit toont `kafka-spike-availability` ook de regio's van Postgres `essential` `db1-4`.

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

Kafka Connect geeft de SSL-regels van de worker niet door aan de producer, de consumer en de admin-client, en daarom herhaalt de config ze.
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
In de demo zet `projects/hhs-hr/src/etl/events.py` `SASL_PLAINTEXT` met `PLAIN`, dus #105 vervangt die regels door deze vijf.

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
Voor #105 is het eenvoudiger om de Kafka-regels in `application.properties` zelf door deze SSL-regels te vervangen.

## Aan en uit

| Recept | Exitcode | Duur |
|:---|---:|---:|
| `just kafka-spike-access` | 0 | 3,5 s |
| `just kafka-spike-apply`, standaardwaarden, verse installatie | 0 | 580 s |
| `just kafka-spike-run local`, run `20261223195440` | 0 | 126 s |
| `just kafka-spike-run local`, run `20261223195746` | 0 | 129 s |
| `just kafka-spike-run local`, run `20261223200050` | 0 | 130 s |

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

De eerste twee runs toonden twee fouten in een recept, en elke fix heeft een eigen commit met een test.
Na run 1 stond de regel `CAMEL-SPIKE received` niet in het log, omdat `camel_roundtrip` er alleen met `grep -q` naar zocht.
Commit `30c44a0` drukt die regel nu af.
Na run 1 en run 2 bleef het volume `kafka-spike_uv-cache` staan, omdat de runner alleen in het profiel `run` zit.
Commit `c590f6b` laadt dat profiel bij `down -v` in `kafka-spike-run` en `kafka-spike-destroy`.
Run 3 toonde beide fixes.
