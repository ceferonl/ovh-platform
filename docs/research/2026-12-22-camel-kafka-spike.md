# Spike: Camel met Kafka, retries, dead-letter-topic en replay (#95)

Gemeten op de Beelink op 2026-12-22, met een verse spike-stack (`just spike-camel-up`, `just spike-camel-test`).
Het ontwerp staat in [de spec](../specs/2026-12-22-issue-95-camel-kafka-spike-design.md).
De code staat in `spikes/camel-kafka/`, de test in `tests/spikes/test_camel_kafka.py`.

## Conclusie

Er bestaan instellingen die geen dubbele en geen verloren verwerking geven, in alle negen testgevallen.
De belangrijkste is een idempotente consumer met `eager=false` en `completionEager=true`, met de offset-commit buiten dat blok.
`max.poll.interval.ms` voorkomt dubbele verwerking niet: een retry die langer duurt, geeft zonder idempotente consumer twee leveringen.
De standaard `eager=true` verliest een bericht als Camel midden in een retry stopt.
Een replay van het dead-letter-topic via het hoofdtopic levert precies één keer, ook als de replay twee keer draait.

## Versies

| Onderdeel | Versie |
|---|---|
| Apache Camel (Camel Main, YAML DSL) | 4.22.3 |
| Kafka-broker | 4.4.0, `dhi.io/kafka:4.4.0@sha256:2d5d8599…5a57`, KRaft, één node |
| Kafka-client in Camel | `kafka-clients` 4.3.2 (via camel-kafka 4.22.3) |
| JDK | Temurin 21.0.13.1, `dhi.io/eclipse-temurin:21@sha256:940d52bf…aaa9` |
| Build | `dhi.io/maven:3-jdk21-dev@sha256:f5226909…b9a2` |
| Postgres | `dhi.io/postgres:18-alpine@sha256:8bffc47f…ac75`, driver 42.7.15 |
| OpenTelemetry SDK | 1.64.0, met `camel-opentelemetry2` 4.22.3 |
| Stub-ontvanger | Python 3.13 op `dhi.io/python`, `psycopg` 3.3.10 |

## Opzet

De route `deliver` leest `srdp.gold.materialized` met `autoCommitEnable=false`, `allowManualCommit=true`, `breakOnFirstError=true`, `autoOffsetReset=earliest` en `maxPollRecords=1`.
Een `idempotentConsumer` op `ce_id` met een `JdbcMessageIdRepository` in Postgres omsluit de HTTP-levering aan de stub.
Na het blok commit de route de offset met `KafkaManualCommit.commit()`, in een `doTry` die `CommitFailedException` en `RebalanceInProgressException` vangt en logt.
De `deadLetterChannel` probeert 5 keer opnieuw met 2 seconde ertussen, en schrijft daarna het originele record naar `srdp.gold.materialized.dlt` en commit de offset.
De route `replay-dlt` zet records van het dead-letter-topic ongewijzigd terug op het hoofdtopic, in een eigen container en consumer group.

De stub-ontvanger schrijft elke geslaagde levering als rij in Postgres, en weigert met 503 zolang de tabel `outage` een tijdstip in de toekomst heeft.
Elke test gebruikt een eigen `ce_id`-prefix, zodat de topics, de repository en de teltabel tussen tests blijven staan.

## Resultaten

"Leveringen" telt de rijen bij de stub, en "DLT" telt de records op het dead-letter-topic voor de `ce_id`'s van de test.
De getallen zijn de asserts van de test, en de laatste run van `just spike-camel-test` was groen.

| Nr | Testgeval | Instelling | Leveringen | DLT | Na herstart |
|---|---|---|---:|---:|---|
| T1 | 5 events, ontvanger gezond | standaard | 5 | 0 | niet van toepassing |
| T2 | storing van 4 s | standaard | 1 | 0 | niet van toepassing; minstens 1 geweigerde poging |
| T3 | storing van 120 s | standaard | 0 | 1 | niet van toepassing |
| T4 | storing van 7 s, `max.poll.interval.ms=5000` | idempotent | 1 | 0 | de commit faalt, na de rebalance houdt de repository het record tegen |
| T4 | idem | zonder idempotente consumer | 2 | 0 | de commit faalt, na de rebalance levert Camel opnieuw |
| T5 | `SIGKILL` op Camel tijdens een storing van 20 s | `eager=false` | 1 | 0 | Camel leest het record opnieuw en levert na de storing |
| T5 | idem | `eager=true` | 0 | 0 | het record is verloren: de `ce_id` stond al in de repository |
| T6 | eerst T3, dan `replay-dlt` twee keer, de tweede keer vanaf offset 0 | standaard | 1 | 1 | niet van toepassing |
| T7 | 3 events, dan replay van het hoofdtopic vanaf offset 0 en vanaf een tijdstip | standaard | 3 | 0 | niet van toepassing |
| T8 | hetzelfde event twee keer | standaard | 1 | 0 | niet van toepassing |
| T9 | event met `ce_id`, `ce_type` en `traceparent` | standaard | 1 | 0 | niet van toepassing |

In T4 logde Camel voor beide varianten `CommitFailedException: Offset commit cannot be completed since the consumer is not part of an active group`.
Daarna verloor de consumer zijn partitie en kreeg hij hem terug, en las hij het record vanaf de laatst gecommitte offset.

T6 werd rood met de route zonder idempotente consumer (mutatiecheck): de tweede replay leverde dan opnieuw.
T6 bleef groen met `removeOnFailure=false`, omdat de `ce_id` met `eager=false` pas na een geslaagde levering in de repository komt.

## Instellingen zonder dubbele verwerking

| Instelling | Waarde | Waarom |
|---|---|---|
| `idempotentConsumer` | op `ce_id`, JDBC-repository in Postgres | de enige bescherming tegen de tweede levering na een rebalance (T4) |
| `eager` | `false` | met `true` gaat een record verloren bij een harde herstart midden in een retry (T5) |
| `completionEager` | `true` | legt de `ce_id` vast vóór de commit, zodat een mislukte commit hem niet weghaalt |
| offset-commit | handmatig, na het idempotente blok, in een `doTry` | een mislukte commit na een rebalance gaat niet naar het dead-letter-topic |
| `autoOffsetReset` | `earliest` | de standaard `latest` slaat records over die vóór de eerste toewijzing kwamen |
| redelivery-policy | eindig, hier 5 × 2 s | daarna het dead-letter-topic, zodat de partitie niet eindeloos stilstaat |
| `max.poll.interval.ms` | ruim boven de totale retry-tijd | voorkomt de rebalance in T4; zonder idempotente consumer is het de enige bescherming, en die faalt bij een langere storing |

Precies één keer betekent hier ten minste één keer leveren plus ontdubbelen op `ce_id`.
De ontvanger ziet een dubbele levering alleen als de levering slaagt en Camel stopt voordat het blok de `ce_id` vastlegt.
Dat venster is niet gemeten, en bestaat bij elke ontvanger zonder eigen ontdubbeling.

## Wat werkt, wat een omweg vraagt en wat faalt

Werkt zoals verwacht:

- Handmatige commit met camel-kafka 4.22: zonder expliciete `commit()` blijft de offset staan.
- De `deadLetterChannel` met `useOriginalMessage=true` schrijft het record met alle `ce_`-headers naar het dead-letter-topic.
- De replay via het hoofdtopic loopt door dezelfde idempotente consumer, dus een dubbele replay is onschadelijk (T6).
- Replay vanaf een offset of tijdstip met `kafka-consumer-groups.sh --reset-offsets` op een eigen consumer group (T7).
- OpenTelemetry: met `camel-opentelemetry2` en de SDK-autoconfiguratie (`OTEL_TRACES_EXPORTER=none`) neemt Camel de trace-id uit de Kafka-header `traceparent` over, en geeft de ontvanger een eigen span-id mee (T9). Zonder inkomende `traceparent` begint Camel een nieuwe trace.

Vraagt een omweg:

- Kafka-headers komen standaard als `byte[]` binnen. De idempotente consumer zet `ce_id` goed om naar tekst, maar camel-http stuurde `ce_id: [100, 98, 103, 45, 49]`. Een eigen `KafkaHeaderDeserializer` die UTF-8-tekst maakt (`StringHeaderDeserializer`) lost dat op.
- Camel Main kan een route in een lopend proces niet zonder JMX of een CLI starten. De replay draait daarom in een eigen container in het Compose-profiel `replay`.
- Op de Beelink hing de gedeelde buildkit-container op pulls van dhi.io. De spike-recepten bouwen daarom met de klassieke builder (`DOCKER_BUILDKIT=0`). De eerste pull van `dhi.io/maven` via de Podman-API hing ook; `skopeo copy` naar `containers-storage` haalde hem in 27 s op.

Faalt:

- `eager=true`, de standaard van de idempotente consumer, verliest een record bij een harde herstart midden in een retry (T5).
- Een retry langer dan `max.poll.interval.ms` geeft zonder idempotente consumer een dubbele levering (T4).

## Geheugen

Na `just spike-camel-up` gaf `docker stats` 394 MiB voor Kafka (heap 256 MiB), 164 MiB voor Camel (heap 192 MiB), 26 MiB voor Postgres en 26 MiB voor de stub, samen ongeveer 609 MiB.

## Gevolgen voor UC3 (#98)

- De UC3-route neemt de opbouw van `deliver` over: idempotente consumer met `eager=false` en `completionEager=true`, handmatige commit in een `doTry`, en een dead-letter-topic.
- Een SFTP-levering is niet idempotent bij de ontvanger. Een bestandsnaam op basis van `ce_id` maakt een dubbele levering onschadelijk.
- De header-deserializer hoort in de basisconfiguratie van Camel, zodat elke route CloudEvents-headers als tekst krijgt.
- De managed Kafka van OVHcloud is niet getest. De instellingen hierboven zijn client-instellingen en gelden daar naar verwachting ook.
