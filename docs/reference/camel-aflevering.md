# Aflevering met Camel en Kafka

Deze pagina is de naslag voor een Camel-route die een event van Kafka aflevert bij een ander systeem.
Zij beschrijft de instellingen, de metingen erachter en wat de leveringsroute van UC3 daarmee doet.
De plaats van deze routes in het platform staat in [Integratie](../architecture/integration.md).
De code van UC3 staat in `integration/uc3`, en die van de SOAP-ontvangst in `integration/camel`.

De routes draaien op Camel Main met de YAML DSL, op de LTS-lijn 4.22.
UC3 en de SOAP-ontvangst delen één Maven-build in `integration/`, met dezelfde Camel-versie en build-image.
Elk heeft een eigen container, zodat hun netwerken en secrets gescheiden blijven.
Bij de keuze op 2026-12-22 viel Camel Quarkus af door de zwaardere build.
Camel JBang viel af omdat het dependencies pas bij runtime ophaalt, en dat past slecht bij een vastgepinde image.

## Instellingen zonder verlies en zonder dubbel

Kafka kent geen bevestiging per bericht, alleen een vastgelegde offset per partitie en consumer group.
Zolang Camel een levering in het geheugen opnieuw probeert, staat de partitie stil.
Duurt dat langer dan `max.poll.interval.ms`, dan haalt Kafka de consumer uit de groep en komt hetzelfde record een tweede keer.
De volgende instellingen vangen dat op.
De namen zijn die van Camel, en UC3 zet ze in `application.properties` en in de routes.

| Instelling | Waarde | Waarom |
|---|---|---|
| `idempotentConsumer` | op de header `ce_id`, met een JDBC-repository in Postgres | Hij houdt de tweede levering na een rebalance tegen (T4). |
| `eager` | `false` | Met `true`, de standaard, gaat een record verloren bij een harde herstart midden in een retry (T5). |
| `completionEager` | `true` | De `ce_id` staat dan vast vóór de commit, zodat een mislukte commit hem niet weghaalt. |
| `autoCommitEnable` en `allowManualCommit` | `false` en `true` | De route legt de offset pas vast na de levering. |
| `kafkaManualCommitFactory` | `DefaultKafkaManualCommitFactory` | Sinds Camel 4.22 legt deze fabriek alleen nog iets vast na een aanroep van `commit()`. |
| plaats van de commit | na het idempotente blok, in een `doTry` | Een `CommitFailedException` of `RebalanceInProgressException` wordt gelogd en gaat niet naar de dead-letter-topic. |
| `breakOnFirstError` en `maxPollRecords` | `true` en `1` | Een latere commit kan zo geen mislukt record overslaan. |
| `autoOffsetReset` | `earliest` | De standaard `latest` slaat records over die vóór de eerste toewijzing van een nieuwe groep kwamen. |
| redelivery-policy | eindig | Daarna volgt de dead-letter-topic, zodat de partitie niet eindeloos stilstaat. |
| `max.poll.interval.ms` | ruim boven de totale retry-tijd | Dit voorkomt de rebalance. Zonder idempotente consumer is het de enige bescherming, en die faalt bij een langere storing. |
| `pollOnError` | `RECONNECT` | De standaard stuurt een pollfout naar de foutafhandeling en stopt de consumer bij een autorisatiefout, zoals een ACL die nog niet is gezet. |

UC3 probeert na de eerste poging nog vier keer, met wachttijden van 2, 4, 8 en 16 seconden.
Dat is 30 seconden wachten bovenop de duur van vijf pogingen.
De SFTP-verbinding heeft een `connectTimeout` van 10 seconden, zodat een onbereikbare ontvanger ongeveer 80 seconden kost (berekend).
UC3 zet `max.poll.interval.ms` niet, dus de standaard van 300 seconden geldt.
Een langere retry-policy of een tragere levering moet daaronder blijven.

Een configuratiefout probeert UC3 niet opnieuw, omdat een retry die niet oplost.
Dat geldt onder meer voor HTTP 400, 401 en 403 van de API en voor een goud-event dat niet te lezen is.

De idempotent consumer staat in de route die leest, vóór de aanroep van de sub-route `direct:uc3-deliver`.
Die sub-route heeft `noErrorHandler`, zodat een redelivery haar in zijn geheel opnieuw draait.
Volgens de [upgradegids van Camel 4.24](https://camel.apache.org/manual/camel-4x-upgrade-guide-4_24.html) zag een oudere idempotent consumer binnen zo'n sub-route een redelivery als een dubbel van zichzelf, en sloeg hij het bericht zonder fout over.
De demo draait Camel 4.22.3, dus zet de idempotent consumer niet in de sub-route.

De producers van UC3 en van de SOAP-route gebruiken `acks=all` en idempotentie, met `maxBlockMs` en `requestTimeoutMs` op 5000 en `deliveryTimeoutMs` op 10000.
Met de standaardwaarden wacht een publicatie bij een gestopte broker tot 120 seconden.
De afzender van een SOAP-bericht krijgt dan een time-out in plaats van een fault.
Kafka eist dat `deliveryTimeoutMs` minstens `lingerMs` plus `requestTimeoutMs` is.

### Login bij de broker

Camel 4.22 Main laat `application.properties` voorgaan op de variabelen `CAMEL_COMPONENT_KAFKA_*`.
Zo'n variabele verandert de login dus niet zolang het bestand dezelfde instelling zet.
Daarom leest `application.properties` de broker, het protocol en de certificaten met placeholders `{{env:...}}`.
De standaardwaarden zijn die van Compose, en de chart zet `KAFKA_SECURITY_PROTOCOL=SSL` met de variabelen `KAFKA_SSL_*`.
De SASL-regels blijven in het bestand staan.
Hun wachtwoord heeft een lege standaard, omdat Camel de placeholder ook bij `SSL` invult.

## Metingen

De metingen zijn van 2026-12-22 op `demo-host`, met Apache Camel 4.22.3 (`kafka-clients` 4.3.2) en een Kafka-broker 4.4.0 met één node.
Een stub-ontvanger telde de geslaagde leveringen, en weigerde tijdens een storing elke aanvraag.
De standaardinstelling van de spike was een idempotente consumer met `eager=false` en `completionEager=true`, met de handmatige commit erna in een `doTry`.
De consumer had `breakOnFirstError=true`, `maxPollRecords=1` en `autoOffsetReset=earliest`, en de route probeerde vijf keer opnieuw met 2 seconden ertussen.
`pollOnError=RECONNECT` en de expliciete `kafkaManualCommitFactory` uit de tabel hierboven kwamen met UC3, en zijn in deze metingen niet gemeten.
De route en de test staan in [`spikes/camel-kafka`](../../spikes/camel-kafka) en [`tests/spikes/test_camel_kafka.py`](../../tests/spikes/test_camel_kafka.py), en `just spike-camel-test` draait ze.

| Nr | Testgeval | Instelling | Leveringen | DLT | Na herstart of rebalance |
|---|---|---|---:|---:|---|
| T1 | 5 events, ontvanger gezond | standaard | 5 | 0 | niet van toepassing |
| T2 | storing van 4 s | standaard | 1 | 0 | niet van toepassing, minstens één geweigerde poging |
| T3 | storing van 120 s | standaard | 0 | 1 | niet van toepassing |
| T4 | storing van 7 s, `max.poll.interval.ms=5000` | idempotent | 1 | 0 | De commit faalt, en na de rebalance houdt de repository het record tegen. |
| T4 | idem | zonder idempotente consumer | 2 | 0 | De commit faalt, en na de rebalance levert Camel opnieuw. |
| T5 | `SIGKILL` op Camel tijdens een storing van 20 s | `eager=false` | 1 | 0 | Camel leest het record opnieuw en levert na de storing. |
| T5 | idem | `eager=true` | 0 | 0 | Het record is verloren, omdat de `ce_id` al in de repository stond. |
| T6 | eerst T3, dan twee replays via het hoofdtopic, de tweede vanaf offset 0 | standaard | 1 | 1 | niet van toepassing |
| T7 | 3 events, dan het hoofdtopic opnieuw lezen vanaf offset 0 en vanaf een tijdstip | standaard | 3 | 0 | niet van toepassing |
| T8 | hetzelfde event twee keer | standaard | 1 | 0 | niet van toepassing |
| T9 | event met `ce_id`, `ce_type` en `traceparent` | standaard | 1 | 0 | niet van toepassing |

T6 werd rood met een route zonder idempotente consumer, omdat de tweede replay dan opnieuw leverde.
T6 bleef groen met `removeOnFailure=false`, omdat de `ce_id` met `eager=false` pas na een geslaagde levering in de repository komt.
In T9 nam Camel met `camel-opentelemetry2` de trace-id uit de Kafka-header `traceparent` over.
Zonder inkomende `traceparent` begint Camel een nieuwe trace.
UC3 en de SOAP-route gebruiken die module niet.

De metingen draaiden tegen een eigen broker.
Tegen een managed Kafka zijn ze niet herhaald.
Het zijn instellingen van de client, dus de verwachting is dat ze daar ook gelden.

## Wat één levering betekent

Precies één keer betekent hier ten minste één keer leveren plus ontdubbelen op `ce_id`.
De ontvanger krijgt alleen iets dubbel als de levering slaagt en Camel stopt voordat het blok de `ce_id` vastlegt.
Dat venster is in de metingen hierboven niet gemeten, en het bestaat bij elke ontvanger zonder eigen ontdubbeling.

Voor UC3 is een levering één CSV-bestand met een `.done`-bestand, voor één goud-event met iets nieuws.
Vier dingen houden een tweede bestand tegen.

- De idempotent consumer slaat een `ce_id` over die al verwerkt is.
- De tabel `uc3_delivery` onthoudt een geschreven bestand, zodat een retry na een mislukt leverevent alleen dat event opnieuw stuurt.
- De bestandsnaam is `hr-medewerkers-<run_id>.csv`, en blijft gelijk bij een retry, een herstart en een replay.
- De SFTP-optie `fileExist=Ignore` laat een bestaand bestand staan.

Een tijdstempel in de bestandsnaam zou bij elke herhaling een nieuw bestand geven.
`tempPrefix=.part-` zorgt dat de ontvanger geen half bestand ziet, en op het `.done`-bestand kan een afnemer wachten.
`strictHostKeyChecking=yes` weigert een onbekende host.
De herstarttest in `tests/integration/test_uc3_replay.py` stopt de JVM na het schrijven en eist daarna precies één bestand.
Camel 4.24 verandert hoe `fileExist` met `tempPrefix` en `doneFileName` een bestaand bestand controleert, dus draai die test bij een upgrade.

`eager=false` sluit twee gelijktijdige dubbele records niet uit.
UC3 heeft die niet, omdat de topics één partitie hebben en er één consument leest.
Meer partities of meer replica's vragen een nieuwe afweging.

Een afnemer die bestanden direct weghaalt, krijgt een bestand na een herstart tussen schrijven en commit nog een keer.
Zo'n afnemer ontdubbelt op de bestandsnaam.

### Het bestand en de ontvanger

Het CSV-bestand volgt RFC 4180 in UTF-8 zonder BOM, met komma's en CRLF, en met aanhalingstekens alleen waar nodig.
De kolommen zijn `person_id`, `employee_number`, `given_name`, `surname_prefix`, `surname`, `display_name` en `fte`.
Zij hebben Engelse namen, net als de velden van OEAPI.
Een levering zonder rijen geeft een bestand met alleen de kopregel, zodat elk event met iets nieuws precies één bestand geeft.

De runtime-image van Camel heeft geen shell.
Camel krijgt de clientsleutel daarom als bytes via `privateKey`, en leest de lokale CA met `PemTrust` in plaats van met `keytool`.
`PemTrust` vertrouwt precies één certificaat, en leest van een bundel alleen het eerste.
Op Kubernetes is dat het rootcertificaat ISRG Root X1 van Let's Encrypt, uit `deploy/kubernetes/integration-chart/files/uc3-ca.pem`.
Komt het certificaat van Zitadel van een andere CA, dan krijgt UC3 geen token tot dat bestand of `uc3.caFile` wijzigt.
De regel in `known_hosts` heeft de vorm `[host]:2222`, omdat de poort geen 22 is.
De SFTP-ontvanger is een testvoorziening van de demo.
Zijn image houdt een shell, omdat `sshd` bij de start zijn sleutels moet klaarzetten.
`sshd` draait zonder root, en kan daardoor geen chroot doen en maar één gebruiker bedienen.

### De aanroep van de API

In Compose roept UC3 de gateway direct aan over het netwerk `integration`, zonder Traefik en zonder TLS.
Een alias voor `api.<domein>` is daardoor niet nodig.

### Het leverevent

UC3 meldt een levering op een eigen topic, zodat Camel geen schrijfrecht op `srdp.gold.materialized` nodig heeft.
De sensor in Dagster leest met het account `lineage`, dat alleen leest, terwijl `publisher` alleen schrijft.
De offset staat alleen in de cursor van die sensor, zodat er één plaats voor de stand is.
Dagster schrijft de materialisatie en de cursor niet in één transactie.
Valt de daemon daartussen uit, dan komt er een tweede materialisatie met dezelfde `ce_id` van het goud-event.
Dat volgt uit de broncode van Dagster 1.13.20 en is niet gemeten.
De naam van de API in de lineage staat los van het adres dat UC3 aanroept.
Een ander versiepad van de gateway wijzigt de naam in Marquez dus niet.

### Het watermerk

Het goud-event komt bij elke run, ook zonder wijziging, en `changed_since` van de API is inclusief.
UC3 levert daarom alleen als `max_modified_at` van het event later is dan het bewaarde watermerk.
Zonder die stap zou elke run de rijen op de grens opnieuw leveren.
Het watermerk gaat omhoog direct na het schrijven van het bestand, en niet pas na het leverevent.
Zo geeft een mislukt leverevent geen nieuw bestand met dezelfde rijen bij het volgende goud-event.
De eerste geslaagde levering na een storing dekt alle wijzigingen sinds de vorige levering.
Een ouder event dat daarna nog komt, levert niets.

UC3 houdt zijn eigen watermerk bij, en het goud-event bevat de vorige stand niet.
Met de vorige stand in het event zou een afnemer die één event mist, een gat krijgen.

UC3 reageert alleen op `gold/hr_employee`, omdat `modified_at` van een medewerker ook wijzigingen in zijn contracten dekt.

Het watermerk kan een wijziging overslaan.
Dat gebeurt als een rij later in goud verschijnt met een `modified_at` die niet hoger is dan het watermerk.
De route veronderstelt dus dat `modified_at` in goud oploopt.
Om dezelfde reden slaat UC3 na een nieuwe seed met oude wijzigingsdatums de levering over, tot `just uc3-reset` het watermerk leegt.
Bij de allereerste start is er nog geen watermerk, en leest UC3 tot zeven dagen aan oude goud-events.
Het eerste event met een wijzigingstijd geeft dan een volledige levering.
Een rij op de grens komt wel mee in de volgende levering, wat onschuldig is omdat de CSV de actuele stand geeft.

## Dead-letter en replay

Na de laatste poging schrijft UC3 het oorspronkelijke record naar `srdp.uc3.dlt`, met de `ce_`-headers, dezelfde value en `ce_subject` als key.
Camel voegt `uc3_error` (de klasse van de exception), `uc3_failed_at` en `uc3_attempts` toe.
De tekst van de exception gaat niet mee, omdat die een token of een pad naar een sleutel kan bevatten.
Daarna legt Camel de offset vast, zodat de partitie verder kan.
Lukt het schrijven naar de dead-letter-topic niet, dan blijft de offset staan en komt het record terug.
De topic bewaart 30 dagen en hoogstens 64 MiB, zodat een beheerder tijd heeft om de ontvanger te herstellen.
In Compose en met Strimzi heeft zij `segment.ms` van een dag, omdat Kafka alleen hele segmenten verwijdert.
De topics op dev hebben geen eigen instelling voor segmenten, dus daar kan een record langer blijven staan.

De replay van UC3 is de route `uc3-replay` in een eigen, eenmalige container met de consumer group `uc3-replay`.
Camel Main kan een route in een lopend proces niet starten zonder JMX of een CLI.
De replay levert direct via `direct:uc3-deliver`, met hetzelfde watermerk en dezelfde idempotentie-repository als de hoofdroute.
Zij schrijft niet terug naar `srdp.gold.materialized`.
Camel heeft daarom geen schrijfrecht op die gedeelde topic nodig, en andere afnemers zien geen herhaald event.
Een replay via het hoofdtopic levert volgens T6 ook precies één keer, maar vraagt dat schrijfrecht wel.

In Compose stopt `just uc3-replay` eerst `uc3-camel`, zodat er één consument van het watermerk is, en start het die daarna weer.
Op Kubernetes start `just padd-uc3-replay <env>` een Job uit een stilgezette CronJob, en `uc3-camel` blijft dan draaien.
Daar kunnen een replay en een nieuw goud-event dus hetzelfde watermerk lezen en elk een bestand met dezelfde rijen schrijven.

De replay stopt als er 15 seconden geen bericht komt.
Haar consumer heeft `sessionTimeoutMs=6000` en `heartbeatIntervalMs=2000`.
De reden voor deze waarden is afgeleid en niet gemeten.
Een JVM die hard stopt, verlaat de groep waarschijnlijk niet, zodat de volgende replay de partitie pas na de session timeout krijgt.
Met de standaard van 45 seconden zou die replay dan al na 15 seconden stoppen zonder iets te lezen.

Een replay die na vijf pogingen faalt, legt de offset niet vast, schrijft niets naar de dead-letter-topic en eindigt met een exitcode ongelijk aan nul.
De volgende replay begint bij hetzelfde bericht, zodat een blijvend falend bericht elke latere replay tegenhoudt.
De stappen om dat op te lossen staan in de [demo van UC3](../demo/uc3.md#een-replay-die-blijft-falen).

De SOAP-route heeft geen replay.
Een afgekeurd bericht is blijvend fout, en de afzender herstelt het en stuurt het opnieuw.
De [redenen op haar dead-letter-topic](../demo/soap-contractmutatie.md#redenen-op-de-dead-letter-topic) staan bij de demo.

## Kafka-headers als tekst

Camel krijgt Kafka-headers standaard als `byte[]`.
De idempotent consumer maakt van `ce_id` wel tekst, maar `camel-http` stuurde de header als `ce_id: [100, 98, 103, 45, 49]`.
UC3 zet daarom `camel.component.kafka.header-deserializer` op een eigen `StringHeaderDeserializer` die UTF-8-tekst maakt.
Zet die bij elke nieuwe route die Kafka leest, zodat de CloudEvents-headers tekst zijn.

Bij het publiceren gelden nog drie valkuilen.

- Zet `camel.main.case-insensitive-headers=false`. Anders maakt Camel van `content-type` de naam `Content-Type`, en Kafka-headers zijn hoofdlettergevoelig.
- De header voor de key heet `CamelKafkaKey`. Een header `kafka.KEY` gebruikt `camel-kafka` niet als key.
- Verwijder eerst alle headers die niet op de topic horen. `camel-kafka` stuurt elke header zonder Camel-prefix mee, ook de HTTP-headers van een binnengekomen SOAP-verzoek.
