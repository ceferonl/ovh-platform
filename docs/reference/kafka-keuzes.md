# Keuzes rond Kafka, schema registry en Flink

Deze pagina is de naslag voor de keuzes rond de broker, Debezium, de rechten, een schema registry en Flink.
Zij beschrijft wat gekozen is, waarom, wat gemeten is en wat niet getest is.
De plaats van Kafka in het platform staat in [Integratie](../architecture/integration.md).
De instellingen van Camel staan in [Aflevering met Camel en Kafka](camel-aflevering.md).

De metingen zijn van 2026-12-23 en 2026-12-24, tenzij een andere datum genoemd staat.
Ze gebruikten synthetische data.
Alle prijzen komen uit de publieke catalogus van OVHcloud, gelezen op 2026-12-23, zonder btw en met 730 uur per maand.

## Broker op OVHcloud

Dev gebruikt de managed Kafka van OVHcloud, met plan `production` en 3 nodes `b3-8` in RBX.
De code staat in `deploy/opentofu/ovhcloud/integration/envs/dev-kafka`.
Het alternatief is een eigen cluster met Strimzi op Managed Kubernetes (MKS), uit het profiel `deploy/kubernetes/kafka-profile/`.

### Managed tegen Strimzi

De managed Kafka is gemeten op 2026-12-23, en ging daarbij van 4.2 naar 4.3.
Strimzi is gemeten op 2026-12-24, met Strimzi 1.4.0, Kubernetes v1.36.6 en MKS-plan `free` in `GRA11`.
Daar draaiden 3 nodes `b3-8`, elk met een pod die broker en controller tegelijk is, en Kafka ging van 4.3.2 naar 4.4.0.
Beide metingen liepen over het publieke netwerk, met een lichte belasting en één partitie per topic.

| Onderwerp | Managed Kafka | Strimzi op MKS |
|---|---|---|
| Prijs per maand | € 609,26 | € 138,19 met MKS `free` en € 203,89 met MKS `standard`. Berekend, met 300 GB schijf als aanname |
| Upgrade | 1440 s, niets verloren en niets dubbel | 154 s, niets verloren en niets dubbel, met de beperking hieronder |
| Uitval van een broker of een node | Niet gemeten, want OVHcloud biedt daar geen knop voor | Niets verloren en niets dubbel, broker terug na 36 tot 80 s |
| Aan en uit | Eén recept: 580 s aan en 104 s uit, met managed Connect en Postgres erbij | Eén recept: 682 s aan en 160 s uit, met MKS erbij. Uit vroeg toen een tweede aanroep |
| Beheer door OVHcloud | Besturingssysteem, brokers en vervanging van nodes | Het control plane van MKS |
| Beheer door het team | Topics, gebruikers en ACL's in OpenTofu | Operator, brokers, schijven, PodDisruptionBudgets, monitoring, topics, gebruikers en upgrades |
| Back-up van berichten | Geen bekend. Een back-up of herstel is niet getest | Geen. Mogelijk zijn snapshots van de schijven of MirrorMaker 2 naar een tweede cluster, beide niet getest |
| Levensduur van een versie | OVHcloud bepaalt hem | Het team kiest het moment, binnen de versies die een release van Strimzi ondersteunt |
| Login | mTLS | mTLS. Strimzi kan ook SCRAM-SHA-512 |
| Netwerk | Eigen endpoint met IP-restricties, ook op het privénetwerk | Binnen het cluster een Service. Een ander cluster vraagt een load balancer of NodePorts |

De CDC-telling van de Strimzi-upgrade is beperkt.
De teller ontving 8.066 wijzigingen, elk één keer en zonder gat.
De bron verdween ruim twee uur na de upgrade door een onbekende oorzaak, dus het aantal verstuurde wijzigingen is niet bekend.
Over de laatste seconden van die run zegt de meting dus niets.

De telling bij de upgrade van de managed Kafka was compleet, met 20.685 probeberichten en 2.068 CDC-wijzigingen.
De twee duren zijn niet één op één te vergelijken, omdat OVHcloud ook alle nodes vervangt.
Geen enkele meting mat de vertraging per bericht, dus een korte stilstand is in de tellingen niet zichtbaar.

Een herhaling van de uitval op 2026-12-25 verloor en verdubbelde ook niets.
De broker was toen na 35 s en 69 s terug.

### De keuze voor dev

De maintainer koos de managed Kafka.
De betrouwbaarheid was in de metingen gelijk en besliste dus niets.
Twee redenen gaven de doorslag.

- Drie brokers op `b3-8` passen niet naast het integratiecluster van dev.
  Een project heeft per regio plaats voor 3 VM's en 6 cores (#264), en dat cluster gebruikt tot 4 van die cores ([ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md)).
  Kafka moet in dezelfde regio staan, omdat hij op het privénetwerk van het integratiecluster staat.
- Met Strimzi neemt het team het beheer van de operator, de brokers en de schijven over.

Voor Strimzi pleiten de prijs, die ongeveer € 405 tot € 471 per maand lager is, en de snellere upgrade.
Die prijs telt geen extra ruimte voor de pods van de operator en van Kafka Connect.
Weeg de keuze opnieuw als het quotum groeit (#264), of als de maandprijs de grens wordt.
De maintainer heeft die grens nog niet gekozen.
Voor de clients wijzigt een overstap alleen het bootstrap-adres, de certificaten en de rechten op consumer groups.

Op andere clouds draait Kafka met Strimzi in hetzelfde cluster als het lakehouse.
De overlays staan in `deploy/kubernetes/kafka-profile/overlays/`.
Voor de overlays van die andere clouds gelden deze keuzes.

- Er is geen externe listener, omdat alle clients in hetzelfde cluster draaien en de interne listener op poort 9093 genoeg is.
  Komt er toch een client van buiten, kies dan het type `loadbalancer`, omdat de nodes daar geen publiek IP hebben.
  Volgens de documentatie maakt Strimzi dan één load balancer per broker en één voor de bootstrap, dus vier in totaal.
- De clients krijgen een kopie van hun certificaat via External Secrets.
  Strimzi zet de Secrets van de gebruikers in de namespace `kafka-profile`, en een pod kan geen Secret uit een andere namespace koppelen.
- Er zijn minstens drie nodes nodig, omdat de base elke broker op een eigen node eist.
  Met twee nodes blijft de derde broker op `Pending` staan (afgeleid uit de `podAntiAffinity`).
- De component `integration-layer` geeft de topic operator en de user operator elk een request van 50m CPU en 256Mi geheugen.
  Zonder request houdt de scheduler geen ruimte voor ze vrij, en in de meting op 2026-12-24 gebruikten ze 206 en 219 MiB.
- De overlay `azure` noemt de StorageClass `managed-csi-premium` bij naam.
  De standaardklasse van AKS gebruikt Standard SSD, en Microsoft raadt Premium SSD aan voor de meeste workloads.

### Plannen en prijzen

In RBX kende Kafka op 2026-12-23 alleen de plannen `production` en `advanced`, met de flavors `b3-8`, `b3-16` en `b3-32`.
Het plan `business` `db1-4` met 3 nodes kost € 353,03 per maand, maar staat niet in RBX.
Het staat wel in GRA en zes andere regio's, en is niet getest.
Ook is niet getest of een Kafka in GRA het privénetwerk in RBX bereikt.
Tegen dat plan is Strimzi maar € 149 tot € 215 per maand goedkoper.

De managed Kafka kost geld zolang hij bestaat.
Dev zet hem daarom aan met `just padd-kafka-up` en uit met `just padd-kafka-down`, zie [Kafka op dev](../06-deployment.md#kafka-on-dev).
Uitzetten wist de berichten, de certificaten, de ACL's en de offsets.
Een nieuwe opbouw geeft nieuwe certificaten en lege topics.

### Valkuilen bij de managed Kafka

- Bij een upgrade zet OVHcloud drie nieuwe nodes naast de oude, en verwijdert de oude daarna één voor één.
  Het bootstrap-adres, de CA en de certificaten bleven bruikbaar, en geen client hoefde te herstarten.
- De API kan `READY` op de nieuwe versie melden terwijl de brokers nog de oude draaien.
  Dat gebeurde op 2026-12-25, en `tofu apply` stopte toen na 41 s.
  `just kafka-spike-settle` wacht daarom tot ook een broker de nieuwe versie meldt.
- Tijdens de upgrade op 2026-12-23 gaf onze eigen, lokale Kafka Connect met clients van Kafka 4.4.0 tien waarschuwingen met `NOT_LEADER_OR_FOLLOWER`.
  Ze horen bij de verhuizing van een partitieleider, en deze Connect herstelde zonder herstart.
  De managed Connect had toen geen connector en is hierop niet gemeten.
- Of OVHcloud de extra nodes tijdens een upgrade rekent, is niet bekend.
- Kafka 4.1 stond op `END_OF_SALE`, terwijl 3.9, 4.2 en 4.3 te bestellen waren.
  Daaruit is afgeleid, uit één lijst, dat een kleine versie elke paar maanden omhoog moet.
  De upgrade zelf is één variabele en één `tofu apply`.

### Valkuilen bij Strimzi

- Het certificaat van een broker noemt bij een listener van het type `nodeport` niet het IP van de node.
  De controle van de hostname slaagt pas met `advertisedHost` per broker en de IP's als `alternativeNames` bij de bootstrap.
- Het MKS-plan `standard` bestaat alleen in de regio's met drie zones, zoals Roubaix.
  In `GRA11` gaf OVHcloud `plan is not compatible with this region`.
- De overlay `ovhcloud` zet Kafka vast op 4.3.2.
  Na een upgrade vraagt een nieuwe uitrol van die overlay dus om een oudere versie, en die terugkeer is niet getest.
- De base zet `deleteClaim: false`, dus een schijf blijft staan als het cluster weg is.
  Verwijder eerst de namespace en wacht tot elke PV weg is.
- De documentatie van Strimzi raadt voor productie aparte brokers en controllers aan.
  Het profiel combineert ze.
- Onder 10 berichten per seconde gebruikte een broker 850 tot 1244 MiB, met 1 GiB heap.
  De operators gebruikten samen ongeveer 700 MiB.

### Waarom Stackable afviel

Stackable Data Platform 26.11.0 is op 2026-12-24 als basis voor een volledig Europees platform beoordeeld.
Het is niet live gemeten, omdat kind op `demo-host` toen geen rootless cluster maakte.
Spike #602 vond twee dagen later [een omweg](openlakeforge.md#vooraf-toegepast), en dat verandert het besluit hieronder niet.
De maintainer besloot op die dag om Stackable niet als basis te nemen, zonder live run (#390).

- Stackable levert van onze stack alleen operators voor Kafka en Trino.
  Dagster, DuckDB met DuckLake, Kafka Connect met Debezium, Lakekeeper, PostgreSQL, de opslag, Zitadel en Apicurio blijven eigen beheer.
- Trino, Superset, OpenSearch en Airflow voegen weinig toe, omdat wij ze deels zelf inbouwen en zo de kennis opbouwen.
- Een instelling krijgt twee loketten voor ondersteuning.
  Bij een storing moet iemand eerst uitzoeken of de fout in een operator of in onze integratie zit.
- De CRD's van Stackable komen in onze chart, terwijl het contract maar een deel van de stack dekt.
- Alles wat wij anders doen dan Stackable blijft onze eigen ondersteuning, zoals Zitadel in plaats van Keycloak, geharde images op `dhi.io`, DuckLake en Dagster.
- De secret-operator heeft geen backend voor een externe kluis, dus External Secrets blijft nodig.
- De betaalde ondersteuning had op 2026-12-24 geen openbare prijs.
- Voor Kafka doen de managed Kafka of Strimzi het dagelijkse beheer al.

Voor Kafka zelf vond de beoordeling op papier nog drie punten.
Stackable heeft geen operator voor Kafka Connect, en kent voor clients alleen TLS-certificaten en Kerberos.
Zijn productimages staan niet op `dhi.io`, en botsen dus met de regel voor geharde images.

## Broker en clients in Compose

Compose draait één broker op `dhi.io/kafka:4.4.0`, die ook controller is.
De metingen in deze sectie zijn van 2026-12-22 op `demo-host`, onder rootless Podman, met losse containers (#30).

| Keuze | Reden |
|---|---|
| JVM-image in plaats van de native image | De native image gebruikte 52 MiB en de JVM-image 423 MiB na 1.000 events. Apache Kafka noemt de native image experimenteel, en zij heeft geen CLI-tools voor de init-container. |
| Heap van 256 MiB | Met 128 MiB stopte de broker bij de start met `OutOfMemoryError` in de LogCleaner. Dat ging pas goed met `log.cleaner.dedupe.buffer.size` op 16 MiB, en die extra afwijking is 110 MiB winst niet waard. |
| Geen `read_only` op de broker | De entrypoint schrijft de variabelen `KAFKA_*` in `server.properties`, en stopte met `Read-only file system`. |
| Geen losse wachtwoorden als `KAFKA_*` op de broker | De entrypoint zou ook die in `server.properties` zetten. |
| SASL `PLAIN` in plaats van SCRAM, zonder TLS | SCRAM vraagt in KRaft een draaiende broker of een extra stap bij het formatteren, en voegt zonder TLS weinig toe. Het verkeer blijft op het interne netwerk. |
| Logs alleen naar stderr | De standaardconfig schrijft zes logbestanden in de map met Kafka-gegevens. |
| Alle accounts in één JAAS-variabele | Twee overlays die dezelfde variabele zetten, wissen elkaars accounts. |
| Geen `depends_on` op Kafka | Een storing van Kafka laat zo de start van de stack niet falen. Kafka Connect wacht zelf op zijn rechten. Draait de stack al, dan faalt `chain_job` bij een storing wel, zie [Bekende valkuilen](../architecture/integration.md#bekende-valkuilen). |
| `kafka-connect` wacht wel op `hr-source-cdc-init` | Zonder de replicatierol kan de connector niet werken, en een stille fout blijkt anders pas in de demo. |
| Eigen topics `srdp.*` met alleen punten | Een punt en een underscore botsen in de metrics van Kafka. `hr-cdc.public.organisation_unit` is de uitzondering, omdat Debezium de tabelnaam overneemt. |
| `cleanup.policy=delete` op de topics met events | Elk event is een feit. Compactie zou oudere events met dezelfde key weggooien. |
| De tabel of het contract als key | Met later meer partities blijft de volgorde per tabel of per contract behouden. |
| Segmenten van een dag op `srdp.gold.materialized` | Kafka verwijdert alleen hele segmenten. Met de standaard van 1 GiB of 7 dagen per segment ruimt het bij dit kleine volume pas laat iets op. |

De Python-client is `confluent-kafka`.
Een sensor van Dagster is een gewone functie, en `flush` met een tijdslimiet past daarbij zonder `asyncio`.
Bij een gepauzeerde broker was `confluent-kafka` 2.16.2 na 10 seconden klaar, volgens de ingestelde `message.timeout.ms`.
`aiokafka` 0.15.0 faalde pas na 40 seconden.

Een goud-event is een CloudEvent in binary mode, want structured mode zet de attributen in de value en dan kan een afnemer niet op headers filteren.
Een Pydantic-model is genoeg voor één eventsoort, dus de demo gebruikt geen CloudEvents-SDK.
De sensor voor goud-events staat los van de andere run-statussensoren, zodat een fout van Kafka de lineage niet raakt.
De producer krijgt een logger van Python, omdat librdkafka anders zelf naar stderr schrijft, met ongeveer één regel per seconde als de broker weg is.

De sensor voor goud-events gebruikt `message.timeout.ms=8000`.
Een publicatie vlak na een herstart van de broker kostte tot 4 seconden, dus daar is marge.
Vijf runs in één tick blijven zo onder de gRPC-limiet van 60 seconden van Dagster.
Dat laatste is afgeleid en niet gemeten.

`confluent-kafka` eist een `group.id`, ook als de consumer alleen `assign` gebruikt.
Daarom heeft `cdc-reader` leesrecht op de groep `hr-cdc-bronze`, terwijl hij daar niets vastlegt.
Een idempotente producer heeft aan `Write` en `Describe` op zijn topic genoeg.

## Debezium in een eigen Kafka Connect

Debezium draait in een eigen Kafka Connect met onze image, op het integratiecluster.
De chart `deploy/kubernetes/integration-chart` rolt hem uit, en Compose gebruikt dezelfde image uit `deploy/docker/kafka-connect`.
`start.sh` van die image schrijft de config voor SASL of mTLS en zet de connector `hr-source-cdc`.

De managed Kafka Connect van OVHcloud werkt ook, maar heeft drie nadelen.

- Hij schrijft JSON zonder schema.
  De klasse `Envelope` in `src/srdp/cdc.py` eist het veld `schema`, dus de converter of de parser moet dan wijzigen.
- De connector komt alleen via de API, want de OpenTofu-provider heeft er geen resource voor.
  De integratielaag moet uit git worden uitgerold.
- Hij kost € 146,66 per maand in het kleinste plan, `discovery` `b3-8`, en OVHcloud kiest de versie van Debezium.
  Op 2026-12-23 was dat 3.1.0, terwijl de demo 3.8.0.Final draait.

De managed Connect blijft de geteste terugval, als een eigen Connect niet op het integratiecluster past.
Op 2026-12-23 bracht zijn connector `Debezium - PostgreSQL` 3.1.0 een `UPDATE` uit een managed Postgres 18 op de managed Kafka.
De managed Postgres stond logische replicatie toe, en de API nam een gebruiker met de rol `replication` aan.
De IP-restrictie van de managed Postgres bevatte de adressen uit DNS van het endpoint van Connect.
Daarmee bereikte Connect de bron, en zonder die adressen is dat niet getest.
Eén punt vroeg extra werk.
In Postgres 18 mocht die gebruiker geen tabel maken in het schema `public`.
Het script maakte de tabellen met de admin-gebruiker en gaf alleen `SELECT` door.

Kafka Connect geeft de SSL-regels van de worker niet door aan zijn producer, consumer en admin-client.
Zet ze daarom ook met de voorvoegsels `producer.`, `consumer.` en `admin.`, zoals `connect-config.sh` doet.
Dit volgt uit de documentatie van Kafka, want de config zonder voorvoegsels is niet getest.

De base van het profiel heeft een eigen Deployment voor Connect, die nergens tegen Strimzi heeft gedraaid.
Zij zet geen connector, haar REST-API luistert alleen op `127.0.0.1`, en zij mist `HR_SOURCE_CDC_PASSWORD`.
De component `integration-layer` verwijdert haar, omdat twee workers in de groep `hr-cdc-connect` botsen.

## Rechten en login

Elke client heeft een eigen Kafka-gebruiker met eigen rechten.
Compose gebruikt SASL `PLAIN`.
De managed Kafka en het Strimzi-profiel gebruiken mTLS, met een certificaat per gebruiker.
De Python-clients kiezen via `src/srdp/kafka_auth.py`, en Camel en Kafka Connect via `KAFKA_SECURITY_PROTOCOL`.

Een nieuwe gebruiker krijgt een nieuw certificaat.
Dat gebeurt ook na een nieuwe opbouw van de dienst.
Elke client moet dus een nieuw certificaat kunnen laden zonder wijziging in git.
Op dev komen de certificaten via Secret Manager van OVHcloud bij de clients.

librdkafka leest de PEM-bestanden van OVHcloud direct.
Voor Java werkte in de meting een PKCS#12-keystore die met `openssl` van de sleutel is gemaakt.
Camel, en Kafka Connect uit de image, krijgen nu PEM.
Een Java-client heeft daarvoor een sleutel in PKCS#8 nodig, en Kafka accepteert een PKCS#1-sleutel niet als PEM (niet getest).
De sleutels van OVHcloud waren [in de proef op dev](../06-deployment.md#measured-results) al PKCS#8.

### ACL's en consumer groups

| Kafka | Rechten op een consumer group |
|---|---|
| Compose | `deploy/docker/kafka-init.sh` geeft rechten per topic en per groep. Een vreemde groep wordt geweigerd |
| Strimzi | Autorisatie `simple` weigert alles zonder ACL. Elke `KafkaUser` die leest, heeft een ACL voor zijn groep nodig |
| Managed Kafka | Een ACL noemt alleen een topic. `readwrite` op het topic was genoeg voor de groepen van elke client |

De toegangscontrole van de testset staat in [Profiel integratie](../demo/testset-cloudrun.md#profiel-integratie).

De foutcodes bij een vreemd certificaat bewijzen op zichzelf niets, want een onbereikbaar cluster geeft dezelfde codes.
In de meting met Strimzi gaf het log van de broker de doorslag, met `SSL handshake failed`.

## Schema registry

De demo heeft nu geen schema registry.
Debezium gebruikt de `JsonConverter` met het schema in elk bericht.
Dat werkt, en een overstap vraagt een nieuwe leesweg in `src/srdp/cdc.py` die de demo niet nodig heeft.

### Advies voor productie

Gebruik een registry met JSON Schema, een gesloten contentmodel en de regel `BACKWARD`.
Zet `object.additional.properties=false` op de key-converter en op de value-converter, en `BACKWARD` als globale regel.
Dit was de enige geteste combinatie die een kolom erbij doorlaat en een verwijderde kolom bij de producent tegenhoudt.
De gekozen registry is Apicurio, met opslag in de PostgreSQL van het platform, naast de eigen Kafka Connect.

Getest op 2026-12-24 op een verse installatie, met Apicurio Registry 3.4.0, Debezium 3.8.0.Final, Kafka 4.4.0 en de converter 8.4.1.
Een weigering zet de taak van de connector op `FAILED`, zonder bericht op het topic.
De connector zelf blijft `RUNNING`, dus bewaak de taak.

| Contentmodel en regel | Kolom erbij | Kolom eraf |
|---|---|---|
| Gesloten en `BACKWARD` | gaat door | geweigerd |
| Open en `FULL`, de standaardinstelling van de converter | geweigerd, dus elke nieuwe kolom stopt de CDC-stroom | geweigerd |
| Open en `BACKWARD` | geweigerd | gaat door |

`FULL` weigerde ook met een gesloten model zowel de toevoeging als de verwijdering.
Een open schema accepteert elke extra eigenschap met elke waarde.
Een nieuwe eigenschap met een type maakt het schema dan smaller, en een eigenschap weghalen maakt het ruimer.
Bij een gesloten schema is dat omgekeerd, en dat past bij de verwachting van een kolom erbij of eraf.

Op papier weigert het gesloten model ook een nieuwe naam voor een kolom en het verwijderen van een kolom met `NULL`.
`BACKWARD` vergelijkt alleen met de vorige versie.
Test vóór productie ook `BACKWARD_TRANSITIVE`, die met alle eerdere versies vergelijkt.

### Volgorde en herstel

`BACKWARD` beschermt alleen lezers met het nieuwste schema.
Werk daarom eerst de afnemers bij en daarna de producent, en bij CDC is dat de bron.
Een afnemer die het schema per bericht ophaalt, leest een nieuwe kolom zonder aanpassing.
Een afnemer die een oud gesloten schema vasthoudt, weigert een bericht met een nieuwe kolom.

Leg vóór productie een procedure vast voor een verwijderde of hernoemde kolom.
Deze stappen zijn op papier bedacht en niet getest.

1. Beslis of de wijziging in de bron gewenst is.
2. Zet de regel van het subject tijdelijk lager.
3. Herstart de taak van de connector.
4. Zet de regel terug.

Een beheerder kan de nieuwe versie van het schema ook registreren voordat de bron wijzigt.
Dat vraagt een vaste afspraak tussen de beheerder van de bron en die van het platform.

De wijziging in de bron terugdraaien helpt niet voor events die al in de WAL staan.
`errors.tolerance=all` slaat de events over die de converter niet kan schrijven, en dat is dataverlies.
Zolang de taak stilstaat, houdt Postgres de WAL vast.
In Compose is de grens 1 GB, en daarna vervalt het replicatieslot (`deploy/docker/docker-compose.hr.yml`).
Op de managed Postgres is die grens er niet, en groeit de WAL tot de schijf vol is.

### Converter en formaat

Apicurio 3.4.0 heeft zelf geen JSON Schema-converter voor Kafka Connect.
De meting gebruikte daarom die van Confluent tegen de ccompat-API.
Die converter valt onder de Confluent Community License.
Dat is volgens OSI geen open-sourcelicentie, en zij verbiedt een dienst die met Confluent concurreert.
Laat die licentie juridisch toetsen vóór gebruik in productie.

Een bericht krijgt dan een prefix van 5 bytes met het schema-ID.
De afnemer splitst dat af, haalt het schema op en bouwt de envelop terug.
Zonder het schema uit de registry komt een datum als getal binnen.
Datum, tijd met zone en decimaal kwamen verder gelijk in Bronze aan, en de berichten waren 81 tot 84 procent kleiner.
Apicurio gebruikte 527 tot 546 MiB geheugen, na een korte run zonder belasting en zonder geheugengrens.

Geef een CloudEvent zijn schema via het attribuut `dataschema`, als header `ce_dataschema` (op papier).
Met het prefix is de value geen gewone JSON meer, en stuurt Camel het prefix mee naar de ontvanger.

Test bij elke upgrade van Apicurio of de converter opnieuw welke wijzigingen de registry weigert.
De compatibiliteitscheck van Apicurio bepaalt dat gedrag, en elke registry heeft een eigen check.

Alleen JSON Schema is getest.
`ExtJsonConverter` van Apicurio valt op papier af, omdat het type `KCONNECT` geen compatibiliteitscheck heeft.
Avro is het alternatief als de licentietoets negatief uitvalt, of als een kolom met `NULL` zonder beheerder weg moet kunnen.
De `AvroConverter` komt van Apicurio zelf, maar vraagt een nieuwe leesweg met `fastavro`.
Protobuf heeft voor CDC geen voordeel boven Avro, omdat zijn deserializer gegenereerde klassen verwacht.

De managed Kafka van OVHcloud kan volgens de documentatie ook een schema registry leveren.
Elke Kafka-gebruiker heeft daarvoor een eigen ACL nodig, en zonder die ACL geeft elk verzoek `401 Unauthorized`.
De software, de formaten, de regels en de prijs staan niet in die documentatie, en hij is niet getest.
Test dan eerst of hij een gesloten JSON Schema onder `BACKWARD` net zo beoordeelt.

## Flink

De demo gebruikt geen Flink.
Een batch in Dagster verwerkt de CDC-events elke tien minuten, en dat is voor de demo genoeg.
De meting was op 2026-12-23, lokaal, met Flink 2.3.1, de Iceberg-connector 1.12.0, Lakekeeper v0.15.3 en DuckDB 2.0.0.
Flink gaf op Iceberg dezelfde versies en dezelfde quarantaine als de Polars-regels, voor de geteste regels.

| Gemeten | Waarde |
|---|---|
| Van commit in de bron tot leesbaar in DuckDB | 1,1 tot 1,3 s mediaan, hoogstens 2,2 s, met een checkpoint per seconde |
| Geheugen van jobmanager en taskmanager | ongeveer 2,0 GiB in rust en 2,3 GiB op het hoogst |

### Waarom nu niet

- Flink houdt het geheugen vast, ook als er niets gebeurt.
- De kwaliteitsregels staan dan in Polars en in SQL, of verhuizen helemaal naar SQL.
  Alleen een vergelijking van de uitkomsten bewaakt dat ze gelijk blijven.
  PyFlink met de Polars-regels houdt één bron voor de regels, maar viel op papier af.
  Elke batch gaat dan heen en weer naar Polars, en de Python-workers vragen extra geheugen.
- De bron vraagt `REPLICA IDENTITY FULL`, anders faalt een `UPDATE` in `debezium-json`.
- Debezium vraagt `decimal.handling.mode=string`, want `debezium-json` leest de base64 van nu niet.
  Die wijziging raakt ook `parse_change`.
- Silver moet van DuckLake naar Iceberg.
- Bijna elke losse wijziging gaf een eigen databestand en delete-bestand, dus een vaste onderhoudstaak is nodig.
- De state groeit ongeveer 0,3 tot 0,4 kB per wijziging en krimpt niet vanzelf.
  Een TTL breekt het herstel van een contract dat vóór de persoon binnenkwam.
- De winst in vertraging bereikt de API pas als ook Gold en de ODS als stream lopen.

Is tien minuten te lang maar zijn seconden niet nodig, laat de batch dan eerst vaker draaien.
Dat is niet gemeten.

### Wanneer wel

Kies Flink als een afnemer Gold binnen seconden nodig heeft en het platform al op Iceberg draait.
Zet Flink dan naast Dagster.
Flink doet het deel van Kafka tot en met Silver, en Dagster houdt Platinum, de rapporten en het onderhoud.
Flink vervangt de integratie-engine niet, dus SFTP en SOAP blijven daar.

### Valkuilen

- De Iceberg-catalogus van Flink heeft Hadoop-jars nodig, ook voor een REST-catalogus.
- Flink schrijft lege snapshots, standaard na tien checkpoints zonder data.
  Een sensor in Dagster moet die overslaan.
- `debezium-json` zet een event om in wijzigingen op de sleutel, en de losse gebeurtenis verdwijnt.
  Lees een topic voor de historie en de quarantaine daarom met gewone `json`.
- De Iceberg-sink doet in upsert-modus niets met een losse `UPDATE_BEFORE`, volgens de broncode van versie 1.12.0.
  Een rij die een tabel moet verlaten, vraagt dus een `DELETE`.
  De query van de spike groepeert op alle kolommen, zodat Flink die `DELETE` stuurt.
- De SQL van de spike vergelijkt offsets, en klopt dus alleen bij één partitie per topic.
- De Iceberg-connector loopt achter op Flink.
  Op 2026-12-23 bestond Flink 2.4.0 al, zonder Iceberg-connector.
- Flink 2.3 kon de sleutel van de versietabel niet zelf afleiden.
  `ON CONFLICT DO DEDUPLICATE` loste dat op, en houdt per sleutel extra state bij.
- De OpenLineage-listener geeft de Iceberg-tabellen een lege namespace.
  Marquez 0.51.1 slaat dat event op en geeft daarna HTTP 500 op `GET /api/v1/namespaces` en `GET /api/v1/jobs`.
  Eén zo'n event maakt de lijst van alle jobs onbruikbaar, ook die van andere tools.

Koppel Flink nooit zonder deze resolver aan een gedeelde Marquez.

```yaml
openlineage.dataset.namespaceResolvers.lakekeeper.type: pattern
openlineage.dataset.namespaceResolvers.lakekeeper.regex: ^$
```

De spike staat in `spikes/flink-iceberg/`, en `just spike-flink-run` herhaalt haar.

## Niet getest

Broker:

- Uitval van een node van de managed Kafka buiten een upgrade.
- Een upgrade van een grote versie en terug naar een oudere versie.
- Back-up en herstel, op de managed Kafka en op Strimzi.
- Vertraging per bericht, zwaardere belasting en meer dan één partitie.
- Het blijvende verlies van een node of schijf, en de uitval van twee brokers tegelijk.
- Een upgrade van de Strimzi-operator of van de nodes van MKS, en een vernieuwing van de certificaten.
- Strimzi op het privénetwerk, en een client in een ander cluster.
- Een verse installatie van het Strimzi-profiel op Kafka 4.4.0.
  De Python-client voor de events en Camel draaiden alleen tegen Strimzi met 4.3.2.
- Het profiel op een andere cloud.
  Die uitrol is alleen offline getest, en de live runs staan in #523 en #541.
- Of een verbinding met de externe listener vanaf een ander adres echt geweigerd wordt.

Debezium en Kafka Connect:

- Het gedrag van de managed Connect bij uitval of een upgrade.
- Een eigen `value.converter` op de managed Connect.
- De Connect uit de base van het profiel tegen Strimzi.
- Het geheugengebruik van een eigen Connect apart op het integratiecluster.

Schema registry:

- `BACKWARD_TRANSITIVE`, `FORWARD` en de andere transitieve regels.
- Herstel na een geweigerde wijziging, en of Bronze een nieuwe kolom uit de registry leest.
- Validatie van de CloudEvents in Camel, en Avro, Protobuf en `ExtJsonConverter`.
- Authenticatie op Apicurio, en het geheugen onder belasting.
- De schema registry van OVHcloud.

Flink:

- Een run op OVHcloud en remote signing vanuit Flink.
- Herstel na uitval van Flink, meer dan één taskmanager en meer dan één partitie.
- Tabelversie 3 met deletion vectors, PyIceberg als lezer en het samenvoegen van bestanden.
- Gold en de ODS als stream, en de sensor in een draaiende Dagster.
- De organisatieregels, `person_deleted` en `cost_centre_unknown`, die niet zijn nagebouwd.

Stackable:

- Alles wat een cluster vraagt: uitval van een node, Debezium ernaast, Trino op Iceberg en het geheugen.
  Een herhaling met `just spike-stackable-run` kan [de omweg voor kind](openlakeforge.md#vooraf-toegepast) uit spike #602 gebruiken, maar die zit niet in dat recept en is met Stackable niet geprobeerd.
  In spike #602 startte kind daarmee zonder hostinstelling en zonder herstart.
