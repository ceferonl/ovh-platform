# Ontwerp: spike Camel met Kafka, retries, dead-letter-topic en replay (#95)

Issue: #95 (D2, milestone Pad D).
Basis: `origin/main` op `168f205`.

"Code" verwijst naar een bestand met regelnummer, "docs" naar een link en "gemeten" naar een meting op de Beelink op 2026-12-22.

## 1. Doel

Pad D kiest Apache Camel als integratie-engine en Kafka als enige broker (#30, #102).
Kafka kent geen ack per bericht, alleen een vastgelegde offset per partitie en consumer group.
Camel's `deadLetterChannel` probeert een bericht in het geheugen opnieuw, en zolang dat duurt staat de partitie stil.
Duurt dat langer dan `max.poll.interval.ms`, dan haalt Kafka de consumer uit de groep, en kan hetzelfde bericht twee keer verwerkt worden.

De spike beantwoordt één vraag met metingen.
Welke instellingen van Camel en Kafka geven bij een kapotte ontvanger, een herstart en een replay precies één verwerking per event, of bestaan die instellingen niet?
Het antwoord bepaalt hoe UC3 (#98) zijn route bouwt.

## 2. Doelen, niet-doelen en anti-doelen

Doelen:

- Een losse spike-stack met Kafka, Postgres, Camel en een stub-ontvanger, die een `just`-recept start.
- Een Camel-route met handmatige offset-commit, een idempotente consumer op `ce_id` (JDBC-repository in Postgres) en een `deadLetterChannel` naar een dead-letter-topic.
- Een replay-route voor het dead-letter-topic, en een replay vanaf een offset of tijdstip op het hoofdtopic.
- Een pytest-integratietest die per testgeval de verwerkingen telt, en die bewijst dat een replay van het dead-letter-topic het bericht precies één keer verwerkt.
- Een notitie in `docs/research/` met versies, resultaten per testgeval en de aanbevolen instellingen.

Niet-doelen:

- De Kafka-service van #30. Die bestaat nog niet: #30 staat open, en geen Compose-bestand noemt Kafka (code, `deploy/docker/docker-compose*.yml`, grep op `kafka` leeg).
- Een overlay op de SRDP-stack of de Beelink-stack. De spike raakt `docker-compose.hhs.yml`, `beelink_compose_files` (code, `Justfile:30`) en `deploy/secrets.toml` niet.
- SASL, ACL's en TLS. #30 ontwerpt die voor de gedeelde broker (docs, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:216-245`).
- De UC3-route zelf (#98), Debezium (#102) en een OpenTelemetry-collector.
- Kubernetes en de chart.

Anti-doelen:

- Een spike die alleen het gelukkige pad laat zien. Elk testgeval meldt ook de dubbele en de verloren verwerkingen.
- Een conclusie zonder meting. Wat niet gemeten is, staat in de notitie als niet gemeten.

## 3. Randvoorwaarden

- Deze machine is de Beelink (gemeten, `hostname`). De gedeelde stack verandert alleen via `beelink-*`-recepten (`AGENTS.md`). De spike is een eigen Compose-project met een eigen naam, eigen netwerk en eigen volumes, en publiceert geen poort.
- Elke runtime-image staat op een hardened basis van `dhi.io`, vastgepind op digest (`AGENTS.md`). dhi.io heeft `kafka`, `eclipse-temurin`, `maven` en `python` (gemeten, `skopeo list-tags`).
- Geen secret in de repo. Het Postgres-wachtwoord komt uit een bestand in `~/.config/srdp-hhs/` met mode 600 (`AGENTS.md`).
- Synthetische data. De events volgen het formaat van #30 (docs, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:105-129`) met verzonnen waarden.
- De test draait niet in de commit-gate. De gate draait de hele pytest-suite (gemeten, `lighthouse config test_gate.command`), en een Kafka-stack starten kost minuten.

## 4. Aanpakken

Drie keuzes lagen open. De maintainer koos op 2026-12-22 elke aanbevolen optie.

| Vraag | Gekozen | Afgewezen, met reden |
|---|---|---|
| Waar draait de spike? | Losse spike-stack in `spikes/camel-kafka/` | Overlay op de SRDP-stack: raakt de Beelink-bestanden, `deploy/secrets.toml` en botst straks met #30 in `docker-compose.hhs.yml`. |
| Welke Camel-runtime? | Camel Main 4.22.3 | Camel Quarkus: zwaardere build voor een spike van één dag. Camel JBang: haalt dependencies bij runtime op, past slecht bij een vastgepinde image. |
| Hoe bewijst de test het? | pytest plus een stub-ontvanger die leveringen in Postgres telt | camel-test met Testcontainers: een tweede testtaal naast pytest. |

De replay van het dead-letter-topic is een eigen keuze.
Een aparte Camel-route met een eigen consumer group leest het dead-letter-topic en schrijft elk bericht terug naar het hoofdtopic.
Zo loopt een replay door dezelfde idempotente consumer als het origineel.
De afgewezen opties waren een replay die direct aan de ontvanger levert, en dus de idempotente consumer omzeilt, en een handmatige `kafka-consumer-groups --reset-offsets` op het dead-letter-topic, die geen route oplevert die UC3 kan hergebruiken.

Camel 4.22.3 is de nieuwste patch van de LTS-lijn 4.22 (gemeten, `maven-metadata.xml` van `camel-main` op Maven Central).
Sinds 4.22 commit `allowManualCommit=true` met `DefaultKafkaManualCommitFactory` geen offset meer zonder expliciete `KafkaManualCommit.commit()` (docs, [upgrade-gids 4.22](https://github.com/apache/camel/blob/camel-4.23.0/docs/user-manual/modules/ROOT/pages/camel-4x-upgrade-guide-4_22.adoc)).
De spike gebruikt dus 4.22 en niet een oudere LTS.

## 5. Opbouw

```text
spikes/camel-kafka/
  compose.yml              # project srdp-camel-spike: kafka, kafka-init, postgres, receiver, camel
  kafka-init.sh            # creates the topics
  camel/
    Dockerfile             # build: dhi.io/maven jdk21, runtime: dhi.io/eclipse-temurin 21
    pom.xml                # camel-main, camel-kafka, camel-yaml-dsl, camel-sql, camel-http, camel-opentelemetry2
    src/main/resources/
      application.properties
      routes/deliver.camel.yaml
      routes/replay-dlt.camel.yaml
      routes/replay-main.camel.yaml
  receiver/
    Dockerfile             # build: dhi.io/python 3.13-dev, runtime: dhi.io/python 3.13
    receiver.py            # HTTP stub, counts deliveries in Postgres, fails on command
tests/spikes/test_camel_kafka.py
docs/research/2026-12-22-camel-kafka-spike.md
```

`spikes/` is een nieuwe map op de root, omdat de spike geen SRDP-deploy en geen Dagster-project is.
`tests/spikes/` volgt de regel dat tests de bronboom spiegelen.

### 5.1 Compose

Het project heet `srdp-camel-spike` (`name:` in `compose.yml`), zodat het nooit het project van de gedeelde stack raakt.
Alle services zitten op één netwerk met `internal: true`, en geen service publiceert een poort.
De test bereikt de containers met `docker compose exec`.

| Service | Image | Rol |
|---|---|---|
| `kafka` | `dhi.io/kafka:4.4.0` op digest, zoals #30 (docs, `...issue-30-kafka-eventing-design.md:179`) | KRaft, één node, `PLAINTEXT`, `auto.create.topics.enable=false`, heap 256 MiB |
| `kafka-init` | dezelfde image | maakt `srdp.gold.materialized` en `srdp.gold.materialized.dlt`, elk met 1 partitie |
| `postgres` | `dhi.io/postgres:18-alpine` op digest (gemeten, tag bestaat) | idempotente repository van Camel en de teltabel van de stub |
| `receiver` | eigen build | HTTP-stub |
| `camel` | eigen build | de routes |

De keuze voor `PLAINTEXT` is een eigen keuze.
Het netwerk is intern en zonder gepubliceerde poort, en de spike meet retries, geen beveiliging.
#30 houdt SASL voor de gedeelde broker.

Het Postgres-wachtwoord staat als `CAMEL_SPIKE_PG_PASSWORD` in `~/.config/srdp-hhs/camel-spike.secrets`, met de gebruikersnaam op de regel ervoor.
Het recept leest het bestand, en `compose.yml` eist de variabele met `${CAMEL_SPIKE_PG_PASSWORD:?...}`.
Ontbreekt het bestand, dan maakt het recept een nieuw wachtwoord en schrijft het bestand met mode 600.

### 5.2 Stub-ontvanger

`receiver.py` is een kleine HTTP-server.
`POST /deliveries` slaat per levering een rij op in de tabel `deliveries`, met `ce_id`, `ce_type`, `traceparent` en het tijdstip.
`POST /outage?seconds=<n>` laat elke levering de komende `n` seconden falen met status 503.
Een mislukte levering komt niet in `deliveries`, en wel in de teller `failed_attempts`.
De stub telt dus wat er werkelijk geleverd is, los van wat Camel denkt.

### 5.3 Routes

Alle routes zijn YAML DSL.
De instellingen staan in `application.properties`, zodat een testgeval ze per run met een omgevingsvariabele kan overschrijven.

`deliver` leest `srdp.gold.materialized`.

1. De Kafka-consumer heeft `autoCommitEnable=false`, `allowManualCommit=true` en `breakOnFirstError=true`.
2. De `idempotentConsumer` op header `ce_id` gebruikt een `JdbcMessageIdRepository` in Postgres.
3. De route levert met `camel-http` aan `receiver`, met `ce_id`, `ce_type` en `traceparent` als HTTP-headers.
4. Na een geslaagde levering roept de route `KafkaManualCommit.commit()` aan.
5. De `deadLetterChannel` probeert opnieuw volgens de redelivery-policy, en stuurt daarna het originele bericht met alle headers naar `srdp.gold.materialized.dlt`. Daarna commit hij de offset.

`replay-dlt` leest `srdp.gold.materialized.dlt` met de consumer group `camel-spike-replay-dlt`, start niet vanzelf, en schrijft elk bericht ongewijzigd terug naar het hoofdtopic.
De test start hem met de `camel`-CLI van Camel Main of met een JMX-aanroep, wat de bouwer het eenvoudigst vindt.

`replay-main` leest het hoofdtopic met de consumer group `camel-spike-replay-main` en levert via dezelfde stappen als `deliver`.
De offset van die groep zet de test vooraf met `kafka-consumer-groups.sh --reset-offsets --to-offset` of `--to-datetime`.

### 5.4 Bekende valkuilen die de spike meet

Deze punten zijn verwachtingen uit de docs, geen metingen.
De notitie meldt per punt wat de meting liet zien.

- **Afgehandeld is geslaagd.** Als de `deadLetterChannel` een fout afhandelt, rondt Camel de exchange af als geslaagd. De idempotente consumer bewaart dan de `ce_id`, en een replay via het hoofdtopic wordt als dubbel overgeslagen. Kandidaat-oplossing: de dead-letter-stap haalt de `ce_id` uit de repository voordat hij naar het dead-letter-topic schrijft.
- **Eager en herstart.** Met `eager=true` (de standaard) staat de `ce_id` in de repository voordat de levering slaagt. Stopt Camel midden in een retry, dan is de offset niet gecommit, maar bij de herstart slaat de idempotente consumer het bericht over. Dat is een verloren bericht. Kandidaat-oplossing: `eager=false`.
- **Lange retry.** Duurt de retry langer dan `max.poll.interval.ms`, dan faalt de commit na het herstel met een `CommitFailedException`, en leest de consumer het bericht na de rebalance opnieuw. Zonder idempotente consumer geeft dat twee leveringen.
- **Headers als bytes.** `camel-kafka` zet Kafka-headers standaard om naar `byte[]` in Camel-headers. Of `ce_id` als string in de idempotente consumer en de HTTP-header aankomt, meet de spike.

## 6. Testgevallen

Elk testgeval start met lege topics, een lege repository en een lege teltabel.
Elk stuurt synthetische events met `kafka-console-producer.sh --property parse.headers=true`.
Elk meet drie getallen: de rijen in `deliveries` per `ce_id`, het aantal berichten op het dead-letter-topic, en het gedrag na een herstart.

| Nr | Testgeval | Opzet | Verwachting bij de aanbevolen instellingen |
|---|---|---|---|
| T1 | Gelukkig pad | 5 events, ontvanger gezond | 5 leveringen, 0 op het DLT |
| T2 | Kort falen | storing korter dan de totale retry-tijd | 1 levering, 0 op het DLT |
| T3 | Lang falen | storing langer dan de totale retry-tijd | 0 leveringen, 1 op het DLT |
| T4 | Langer dan `max.poll.interval.ms` | `max.poll.interval.ms` laag, retry-tijd erboven, storing ertussen | 1 levering, ook na de rebalance |
| T5 | Herstart midden in een retry | storing, dan `docker compose restart camel` tijdens de retry | 1 levering na herstel, geen verlies |
| T6 | Replay van het DLT | na T3: ontvanger gezond, `replay-dlt` starten; daarna de offset van `camel-spike-replay-dlt` terugzetten naar 0 en opnieuw starten | precies 1 levering, ook na de tweede replay |
| T7 | Replay van het hoofdtopic | na T1: `replay-main` vanaf offset 0 en vanaf een tijdstip | 0 extra leveringen, omdat de `ce_id`'s al verwerkt zijn |
| T8 | Dubbele `ce_id` | hetzelfde event twee keer gepubliceerd | 1 levering |
| T9 | Headers en trace | event met `ce_id`, `ce_type` en `traceparent` | de stub ziet dezelfde `ce_id` en `ce_type` als string, en dezelfde trace-id |

T4 en T5 draaien ook zonder idempotente consumer of met `eager=true`, zodat de notitie laat zien wat die instelling oplost.
T6 is het acceptatiecriterium "een test bewijst dat een replay van het dead-letter-topic het bericht precies één keer verwerkt".
De tweede replay zet de offset terug, zodat het bericht echt opnieuw op het hoofdtopic komt en de idempotente consumer het moet tegenhouden *(eigen keuze na builder-check)*.
Een tweede start met de gecommitte offset zou niets lezen en niets bewijzen.

**Wat de tests assert'en** *(eigen keuze na builder-check)*.
Elke test assert het gemeten gedrag van de configuratie die hij draait, ook als dat een dubbele of verloren levering is.
Zo blijven de tests groen en leggen ze vast wat de notitie beweert.
Alleen T6 en T8 eisen precies één levering, omdat het acceptatiecriterium dat eist.
De notitie neemt de getallen over uit de asserts van de test.

**Als de opzet uit §5.3 geen precies-één-keer geeft** *(eigen keuze na builder-check)*.
De bouwer probeert eerst de kandidaat-oplossingen uit §5.4.
Werken die niet, dan vervangt hij de `deadLetterChannel` door een `onException` met `handled(true)` en een eigen stap die de `ce_id` uit de repository haalt, naar het dead-letter-topic schrijft en de offset commit.
De route die werkt, is de route die UC3 (#98) overneemt, en de notitie meldt welke varianten faalden.
Geeft geen variant precies één levering in T6, dan meldt de notitie dat, en wacht de merge op een besluit van de maintainer.

## 7. Test

`tests/spikes/test_camel_kafka.py` heeft één testfunctie per testgeval uit §6.
Een module-fixture start de stack met `docker compose -p srdp-camel-spike up -d --build --wait`, en ruimt hem op met `down -v`.
De module slaat over zonder Docker, en ook zonder `SRDP_SPIKE_CAMEL=1`, zodat de commit-gate hem niet draait.
Een functie-fixture leegt topics, repository en teltabel.
De test leest de getallen met `docker compose exec postgres psql` en `kafka-get-offsets.sh`.
De bestaande helper `docker()` (code, `tests/conftest.py:24-29`) is het voorbeeld voor de subprocess-aanroepen.

Op de Beelink praat de `docker`-CLI met rootless Podman via `DOCKER_HOST` (`AGENTS.md`).
Zonder die variabele weigert de Docker-socket (gemeten, `permission denied ... /var/run/docker.sock`).
Het recept zet `DOCKER_HOST` alleen als het nog leeg is en de Podman-socket van de gebruiker bestaat.

## 8. Recepten

| Recept | Doet |
|---|---|
| `spike-camel-up` | maakt zo nodig het secret-bestand, en start de stack detached met `--build --wait` |
| `spike-camel-test` | draait `tests/spikes/test_camel_kafka.py` met `SRDP_SPIKE_CAMEL=1` |
| `spike-camel-down` | stopt de stack en verwijdert zijn volumes |

De recepten heten niet `hhs-*` en niet `beelink-*`, omdat ze de gedeelde stack niet raken.

## 9. Notitie

`docs/research/2026-12-22-camel-kafka-spike.md` bevat:

- de versies van Camel, Kafka, de JDK en de images met digest;
- per testgeval uit §6 het aantal leveringen, het aantal berichten op het dead-letter-topic en het gedrag na een herstart, met en zonder de aanbevolen instellingen;
- de instellingen (`max.poll.interval.ms`, redelivery-policy, offset-commit, `eager`) die geen dubbele verwerking geven, of de vaststelling dat die er niet zijn;
- wat werkt, wat een omweg vraagt en wat faalt, zoals de DoD van de milestone vraagt;
- het geheugengebruik van de spike-stack (`docker stats`), omdat de milestone dat als risico noemt.

`DEMO-CHANGES.md` krijgt rijen voor `spikes/camel-kafka/`, de recepten, de test, de wijziging in `tests/deploy/test_pinning.py` en de notitie.

## 10. Wat de bouwer zelf kiest

- Hoe de test `replay-dlt` start: Camel-CLI, JMX of een tweede Camel-container met alleen die route.
- De exacte tijden in T2 tot en met T5, zolang de verhouding uit §6 klopt.
- Hoe `traceparent` doorloopt: met `camel-opentelemetry2` zonder exporter, of als gewone header als de trace-module zonder collector niet start. De notitie meldt welke het werd.
- `tests/deploy/test_pinning.py` controleert nu alleen `deploy/docker/docker-compose*.yml` (code, `tests/deploy/test_pinning.py:68-71`). De bouwer breidt het patroon uit met `spikes/*/compose.yml`, zodat de spike-images ook op digest staan.
