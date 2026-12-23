# Spike: schema registry met Apicurio (#166)

Debezium schrijft via Apicurio Registry 3.4.0 berichten met JSON Schema die de Bronze-parser van de demo na een vertaalstap exact zo leest als de huidige berichten.
De berichten zijn 81 tot 84 procent kleiner.
De registry stopt de connector bij een brekende wijziging, voordat er een bericht op het topic komt.
Met de compatibiliteitsregel `FULL` stopt hij de connector ook bij een kolom die erbij komt, dus elke schemawijziging in de bron vraagt dan een beheerder.
Het advies staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).

Deze notitie hoort bij #166 en milestone pad E.
De code staat in `spikes/schema-registry/`, en de recepten heten `spike-registry-run` en `spike-registry-down` in de `Justfile`.
De twee runs van deze notitie draaiden na elkaar op 24 december 2026 op de Beelink, elk vanaf lege volumes en met synthetische data.
Hun logs eindigden om 00:22 en 00:26 (CET) en staan buiten git in `.data/registry-run.log` en `.data/registry-run-2.log`.

## Versies en omgeving

| Onderdeel | Versie | Pin |
|:---|:---|:---|
| Apicurio Registry | 3.4.0, opslag `sql` in PostgreSQL | `quay.io/apicurio/apicurio-registry:3.4.0@sha256:fa2fbfa12a5ab05d76366b91081e50824effb592894487a78c60e454da6533b4` (index voor meerdere platforms) |
| JSON Schema-converter van Confluent | `kafka-connect-json-schema-converter` 8.4.1, Confluent Community License | zip met `--checksum=sha256:4e6801498174d0b422795349990f877cdff84b16c2b4afbd325103d743d52c8e` |
| Debezium PostgreSQL-connector | 3.8.0.Final, gelijk aan de demo | `--checksum=sha256:2c06bbc7e25dda9c7abcd260fff326896a8b6f54b7e7a77beb1867cd27649346` |
| Kafka en Kafka Connect | 4.4.0, één node met KRaft | `dhi.io/kafka:4.4.0@sha256:2d5d8599f091fb056fb890d3fec0c006c3b181e48a2d550c1adcbe67518c5a57` |
| PostgreSQL voor de bron en de registry | 18 | `postgres:18-alpine@sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873` |
| Runner | Python 3.13 met `confluent-kafka` 2.16.2, `httpx` 0.28.1, Polars 2.1.0 en DuckDB 2.0.0 uit `uv.lock` | `ghcr.io/astral-sh/uv:0.9-python3.13-bookworm-slim@sha256:531f855b…` |

De host is de Beelink met Linux (kernel 7.3.9, Fedora 44) en rootless Podman 5.8.4.
De recepten gebruiken de `docker`-CLI 29.10.2, die Podman via `DOCKER_HOST` bereikt.
Elke run begint met `down -v`, dus elke run is een verse installatie zonder oude schemaversies of offsets.

## Opzet en herhalen

De spike is een eigen Compose-project `srdp-registry-spike` zonder gepubliceerde poorten, dus hij raakt de demo-stack niet.
Het project heeft een bron-Postgres met de tabellen `employee` en `contract`, één Kafka-node, Apicurio met een eigen Postgres, één Kafka Connect-worker en een runner in Python.

De worker draait drie Debezium-connectors op dezelfde bron.

- `hr-cdc-inline` gebruikt de `JsonConverter` met `schemas.enable=true`, zoals de demo, en schrijft naar `inline.public.*`.
  Dit is de referentie.
- `hr-cdc-registry` gebruikt de JSON Schema-converter van Confluent tegen de ccompat-API van Apicurio, en schrijft naar `registry.public.*`.
- `hr-cdc-registry-break` gebruikt dezelfde converter op alleen `public.contract`, met het prefix `registrybreak`.
  De run maakt hem pas na de eerste schemawijziging aan, zodat de brekende wijziging los van de eerste wordt getest.

Kafka en de registry draaien zonder TLS, SASL en ACL's.
De spike test de registry, en de SASL-instellingen van de demo (`deploy/docker/hhs-kafka-connect/start.sh:8-16`) veranderen daar niets aan.

`just spike-registry-run` doet deze stappen na elkaar.

1. Het recept maakt het secretbestand `~/.config/srdp-hhs/registry-spike.secrets` aan als het ontbreekt, met mode 600 en de sleutel `REGISTRY_SPIKE_PG_PASSWORD`.
2. Het ruimt een oude stack op met `down -v`, bouwt de Connect-image en start alles met `up -d --wait`.
3. De runner zet de globale regels `VALIDITY=FULL` en `COMPATIBILITY=FULL` en test drie schemaversies op een eigen artifact (vraag 2).
4. Het recept voert een `UPDATE` en een `DELETE` uit in de bron en wacht tot beide topics vier berichten per tabel hebben.
5. De runner bouwt de Bronze-rijen van beide topics en vergelijkt ze (vraag 1), en meet daarna de grootte van de berichten (vraag 4).
6. Het recept voegt de kolom `opmerking` toe, schrijft een rij en logt de status van `hr-cdc-registry` (vraag 2).
7. Het maakt `hr-cdc-registry-break` aan, wacht op zijn snapshot, verwijdert de kolom `kostenplaats`, schrijft een rij en logt de status opnieuw (vraag 2).
8. Het logt de grootte van de registry-image en het geheugen van de registry en Connect (vraag 6).

Elke uitkomst staat als regel `RESULT <sleutel> <waarde>` of `MEMORY <container> <gebruik>` in de uitvoer.
Met een gevulde build-cache duurt een run ongeveer 4 minuten.

Herhaal de spike zo.

1. Gebruik een host met de `docker`-CLI en `just`.
2. Voer `mkdir -p .data` uit in de root van de repository.
3. Voer `just spike-registry-run > .data/registry-run.log 2>&1` uit.
4. Zoek de uitkomsten met `grep -E '^(RESULT|MEMORY)' .data/registry-run.log`.
5. Vergelijk de regels met deze notitie.
6. Voer `just spike-registry-down` uit als u klaar bent.

Twee runs na elkaar gaven dezelfde `RESULT`-regels.
Alleen de tijd `_cdc_ts_ms` in de voorbeeldrijen en de `MEMORY`-regels verschilden.

## Vraag 1: Debezium en Bronze

Ja, Debezium werkt met de registry, en de Bronze-rijen zijn gelijk aan die van de huidige converter.

`hr-cdc-registry` heeft deze converterinstellingen.
De worker houdt de `JsonConverter` als standaard voor `hr-cdc-inline`.

```properties
key.converter=io.confluent.connect.json.JsonSchemaConverter
key.converter.schema.registry.url=http://registry:8080/apis/ccompat/v7
key.converter.auto.register.schemas=true
value.converter=io.confluent.connect.json.JsonSchemaConverter
value.converter.schema.registry.url=http://registry:8080/apis/ccompat/v7
value.converter.auto.register.schemas=true
```

Apicurio 3.4.0 levert zelf geen JSON Schema-converter voor Kafka Connect.
Op tag 3.4.0 bevat `utils/converter` alleen `AvroConverter`, `ExtJsonConverter`, `ProtobufConverter` en `SerdeBasedConverter` (geraadpleegd op 24 december 2026 via de GitHub-API op `Apicurio/apicurio-registry`).
De converter van Confluent via de ccompat-API is dus de omweg, en die werkte zonder extra instelling.

Een registry-bericht begint met een prefix van 5 bytes, met byte `0x00` en daarna het schema-ID als 4 bytes big-endian.
Het eerste bericht van `registry.public.contract` begon met `00 00 00 00 04`.
Op een verse registry is dat ID zowel de `contentId` als de `globalId`.
Na het prefix volgt de JSON van het bericht zonder het veld `schema`.
Het schema staat in de registry, met de Connect-semantiek per veld in `title` en `connect.parameters`.
Zo heeft `startdatum` de `title` `io.debezium.time.Date`, en heeft `fte` de `title` `org.apache.kafka.connect.data.Decimal` met `scale` 4 en precisie 5.
De waarde van `fte` blijft base64-tekst (`"fte": "JxA="`), net als bij de huidige converter, dus Decimal vraagt geen omweg.

De runner leest elk registry-bericht in vier stappen (`spikes/schema-registry/runner/decode.py`).

1. Hij splitst het prefix af en leest het schema-ID.
2. Hij haalt het schema één keer per ID op met `GET /apis/ccompat/v7/schemas/ids/<id>`.
3. Hij zet het JSON Schema om naar het Connect-schema dat `etl.cdc` leest, met de velden in de volgorde van `connect.index` en de objectvariant van `oneOf` met `null`.
4. Hij bouwt de envelop met `schema` en `payload` terug en geeft die ongewijzigd aan `parse_change` (`projects/hhs-hr/src/etl/cdc.py:107`).

Beide runs gaven deze regels.

```text
RESULT bronze-employee-rows 4 4
RESULT bronze-employee-diff 0
RESULT bronze-contract-rows 4 4
RESULT bronze-contract-diff 0
RESULT bronze-contract-sample {"_cdc_lsn": "29094544", "_cdc_op": "r", "_cdc_ts_ms": "1798067957763", "_kafka_offset": "0", "_kafka_partition": "0", "contract_id": "C001", "contracttype": "permanent", "einddatum": "None", "employee_id": "E001", "fte": "1.0000", "kostenplaats": "KP-100", "mutatiedatum": "2026-01-05 09:00:00+00:00", "org_unit_id": "OU-1", "startdatum": "2024-09-01"}
```

Het eerste getal van `rows` telt de rijen uit het inline-topic en het tweede die uit het registry-topic.
De vier rijen per tabel zijn drie snapshot-rijen (`op` `r`) en een `UPDATE` (`u`) voor `employee` of een `DELETE` (`d`) voor `contract`.
`diff 0` betekent dat geen rij in maar één van de twee Bronze-tabellen staat, zonder de kolommen van partitie, offset, LSN en brontijd.
De datum, de tijd met zone en het decimale getal komen dus met hun type door de registry heen.

De omweg zit aan de kant van de afnemer.
Als de demo naar de registry overstapt, moet de CDC-job in `projects/hhs-hr/src/etl/cdc.py` het prefix afsplitsen, het schema ophalen en bewaren, en de envelop terugbouwen of de semantiek uit het JSON Schema lezen.
Zonder het schema uit de registry komt `startdatum` als getal binnen (test `test_fixture_without_semantics_gives_int`).
De demo verandert in deze spike niet.

## Vraag 2: brekende wijziging

De registry weigert een brekende wijziging, en de connector stopt dan zonder bericht op het topic.
Met JSON Schema weigert de registry onder `FULL` ook de compatibele wijziging die de spike testte.

### De regels op een eigen artifact

De runner zet de globale regels `VALIDITY=FULL` en `COMPATIBILITY=FULL`.
Daarna maakt hij het artifact `spike/compat-probe` van het type `JSON` met deze eerste versie.

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "type": "object",
  "properties": {"employee_id": {"type": "string"}, "achternaam": {"type": "string"}},
  "required": ["employee_id", "achternaam"]
}
```

De brekende versie mist `achternaam` in `properties` en in `required`.
De compatibele versie voegt de optionele eigenschap `roepnaam` toe.
Geen van de versies zet `additionalProperties`, dus alle drie hebben een open contentmodel.
Een tweede artifact `spike/compat-probe-backward` heeft een eigen regel `BACKWARD` en krijgt eerst de compatibele en dan de brekende versie.

| Artifact en regel | Nieuwe versie | HTTP | Melding van Apicurio |
|:---|:---|---:|:---|
| `compat-probe`, `FULL` | zonder `achternaam` | 400 | `A property was made 'required'.` op `/required/1` en `The 'properties' constraints were narrowed to accept fewer objects.` op `/properties` |
| `compat-probe`, `FULL` | met `roepnaam` | 400 | de run logt alleen de status |
| `compat-probe-backward`, `BACKWARD` | met `roepnaam` | 400 | `The 'properties' constraints were narrowed to accept fewer objects.` op `/properties` |
| `compat-probe-backward`, `BACKWARD` | daarna zonder `achternaam` | 200 | geen |

De melding bij `roepnaam` onder `FULL` gaf een losse proef tijdens het bouwen van de runner, met dezelfde Apicurio-versie.
Die proef herhaalde de vergelijking met `additionalProperties` op `true` en op `false`, en `FULL` weigerde in beide gevallen zowel de toevoeging als het verwijderen.

De uitleg zit in het open contentmodel van JSON Schema.
Een schema zonder `additionalProperties: false` accepteert elke extra eigenschap met elke waarde, dus versie 1 accepteert ook `{"roepnaam": 42}`.
De versie met `roepnaam` eist een string, en accepteert daarom minder documenten dan versie 1.
Apicurio noemt dat een vernauwing, en een vernauwing is niet backward compatibel, omdat een lezer met het nieuwe schema oude data kan weigeren.
Het verwijderen van de verplichte `achternaam` verruimt het schema, want de nieuwe versie accepteert alles wat de oude accepteerde.
Dat is backward compatibel, en daarom accepteert `BACKWARD` die wijziging.
`FULL` eist ook forward compatibiliteit, en een lezer met versie 1 weigert nieuwe data zonder `achternaam`, dus `FULL` weigert hem.
Bij een gesloten contentmodel draait het om.
Een nieuwe eigenschap verruimt dan het schema, en `FULL` weigert de toevoeging omdat een oude lezer de extra eigenschap weigert.

De intuïtie van Avro, waarin een optioneel veld erbij compatibel is en een verplicht veld eraf brekend, geldt hier dus niet.
Op papier past bij het open model van Debezium de regel `FORWARD`, die de toevoeging accepteert en het verwijderen van een verplichte eigenschap weigert.
Bij een gesloten model past op papier `BACKWARD`.
Beide combinaties zijn niet getest.
Bij de connector meldt Apicurio het verschil binnen de `oneOf` van `before` en `after` (hieronder), en of `FORWARD` daar hetzelfde uitpakt als bij de proef, is ook niet getest.

### De connector bij een schemawijziging

Het JSON Schema dat de converter van Confluent registreert, heeft geen `required` en geen `additionalProperties`.
Elke kolom staat in `properties` van de objectvariant van `before` en `after`, een kolom met `NULL` als `oneOf` met `null`.

De eerste wijziging is `ALTER TABLE contract ADD COLUMN opmerking text`, met daarna een `INSERT` van contract `C004`.
De taak van `hr-cdc-registry` ging naar `FAILED`, en de connector zelf bleef `RUNNING`.

```text
RESULT wait-timeout registry.public.contract 5
RESULT step after-compatible
RESULT connector hr-cdc-registry RUNNING
RESULT task hr-cdc-registry FAILED org.apache.kafka.connect.errors.ConnectException: Tolerance exceeded in error handler
RESULT subject-versions-after-compatible registry [1]
```

Het topic bleef op vier berichten, dus het nieuwe contract kwam er niet op.
Het subject `registry.public.contract-value` bleef op versie 1.
De trace van de taak, die we na de tweede run alleen lezend uit de REST-API van Connect haalden, noemt de oorzaak.

```text
Caused by: org.apache.kafka.common.errors.SerializationException: Error registering JSON schema: {"type":"object","title":"registry.public.contract.Envelope",...
Caused by: io.confluent.kafka.schemaregistry.client.rest.exceptions.RestClientException: Schema being registered is incompatible with an earlier schema for subject "registry.public.contract-value", details: Incompatible artifact: registry.public.contract-value [JSON], num of incompatible diffs: {2}, list of diff types: [A composition subschema (allOf/anyOf/oneOf) is not compatible. at /properties/before/oneOf, A composition subschema (allOf/anyOf/oneOf) is not compatible. at /properties/after/oneOf]; error code: 409
```

De brekende wijziging draait op `hr-cdc-registry-break`, dat na de eerste wijziging start.
Zijn snapshot schreef drie berichten, en zijn subject kreeg versie 1 met de kolom `opmerking`.
Daarna volgde `ALTER TABLE contract DROP COLUMN kostenplaats` en een `INSERT` van contract `C005`.

```text
RESULT step before-breaking
RESULT task hr-cdc-registry-break RUNNING -
RESULT subject-versions-before-breaking registrybreak [1]
RESULT step after-breaking
RESULT connector hr-cdc-registry-break RUNNING
RESULT task hr-cdc-registry-break FAILED org.apache.kafka.connect.errors.ConnectException: Tolerance exceeded in error handler
RESULT offset-after-breaking 3
RESULT subject-versions-after-breaking registrybreak [1]
```

De trace noemt dezelfde fout met dezelfde twee verschillen, nu voor `registrybreak.public.contract-value`.
Het topic bleef op de drie berichten van de snapshot.

In dezelfde stack bleef `hr-cdc-inline` na beide wijzigingen `RUNNING`, en `inline.public.contract` had na de tweede run zes berichten.
Zonder registry kwamen beide wijzigingen dus zonder controle op het topic.
Of de Bronze-job van de demo die berichten goed leest, is niet getest.

De registry stopt dus de producent voordat een afnemer stukgaat.
Met de schema's van Debezium en `FULL` stopt elke schemawijziging de CDC-stroom, ook een kolom die erbij komt, totdat een beheerder ingrijpt.
Zolang de taak stilstaat, schuift het replicatieslot in de bron niet op, en bewaart Postgres de WAL (op papier).

### Herstel door een beheerder

Deze stappen zijn op papier en niet getest.

1. Beslis of de wijziging in de bron gewenst is.
2. Zet voor een gewenste wijziging de regel van het subject tijdelijk lager, met `PUT /apis/ccompat/v7/config/<subject>` of met een regel op het artifact in de API van Apicurio.
3. Herstart de taak met `POST /connectors/<connector>/tasks/0/restart` op de REST-API van Connect.
   De converter registreert dan de nieuwe versie, en Debezium gaat verder vanaf de laatste vastgelegde offset.
4. Zet de regel daarna terug.

Een beheerder kan de nieuwe versie ook vooraf met de hand registreren, voordat de wijziging in de bron draait.
Dat vraagt een vaste afspraak tussen de beheerder van de bron en die van het platform.
Een ongewenste wijziging terugdraaien in de bron helpt niet voor de events die al in de WAL staan, omdat Debezium ze met het nieuwe schema blijft lezen.
`errors.tolerance=all` laat de taak doorlopen en slaat de events over die de converter niet kan schrijven, en dat is dataverlies.

## Vraag 3: CloudEvents en Camel

Deze vraag is niet getest.
De antwoorden volgen uit `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md` en de routes in `spikes/camel-kafka/`.

De events van #30 volgen de Kafka-binding van CloudEvents in binary mode.
De attributen staan in headers met het prefix `ce_`, de header `content-type` is `application/json`, en de value is het `data`-deel met zes velden.
Dagster bouwt die value met het Pydantic-model `GoldMaterializedEvent` in `projects/hhs-hr/src/etl/events.py`, met `extra="forbid"`.
De route `deliver` in `spikes/camel-kafka/camel/src/main/resources/routes/deliver.camel.yaml` ontdubbelt op de header `ce_id` (regel 20) en stuurt de value ongewijzigd naar de ontvanger.
Camel leest de value dus niet.

Het `data`-deel kan een JSON Schema in de registry krijgen, bijvoorbeeld als subject `srdp.gold.materialized-value`.
Pydantic kan dat schema uit het model maken, en door `extra="forbid"` is het een gesloten contentmodel.
Dan past op papier de regel `BACKWARD` uit vraag 2.

Er zijn twee manieren om een bericht aan zijn schema te koppelen.

- De serializer van Confluent zet het prefix van 5 bytes voor de value.
  Dan is de value geen gewone JSON meer, en klopt `content-type: application/json` niet meer.
  Camel stuurt het prefix dan mee naar de ontvanger, tenzij de route het eerst afhaalt.
- Het attribuut `dataschema` van CloudEvents, als header `ce_dataschema`, wijst naar de schemaversie in de registry.
  De value blijft dan gewone JSON, en binary mode blijft zoals in #30.

De tweede manier past beter bij #30, omdat afnemers dan niets aan de value veranderen.
Camel kan de value valideren in de route `deliver`, vóór de stap naar de ontvanger, met de component `json-validator` en het schema uit de registry.
Een ongeldig bericht gaat dan via de `deadLetterChannel` van de route naar het dead-letter-topic.
Een producent die zelf valideert, zoals het Pydantic-model in Dagster, vangt de fout eerder af.

## Vraag 4: formaat

Alleen JSON Schema is getest.
Beide runs gaven dezelfde gemiddelde grootte van de value in bytes.

| Tabel | Inline (`JsonConverter`) | Registry (JSON Schema) | Kleiner |
|:---|---:|---:|---:|
| `employee` | 3259,8 | 606,8 | 81 % |
| `contract` | 4052,0 | 663,0 | 84 % |

Het verschil is het schema dat de `JsonConverter` in elk bericht meestuurt.

`ExtJsonConverter` van Apicurio is alleen op papier bekeken.
Die converter legt het Connect-schema vast als artifact-type `KCONNECT`.
In [`StandardArtifactTypeProviderRegistry` op tag 3.4.0](https://github.com/Apicurio/apicurio-registry/blob/3.4.0/schema-util/util-provider/src/main/java/io/apicurio/registry/types/provider/StandardArtifactTypeProviderRegistry.java#L177-L181) krijgt `KCONNECT` alleen een contenttype, een canonicalizer en een validator (geraadpleegd op 24 december 2026).
Het type `JSON` krijgt daar wel een compatibiliteitscheck, de `ApitomyJsonSchemaCompatibilityChecker` (regel 145).
Een regel `COMPATIBILITY` kan voor `KCONNECT` dus geen brekende wijziging weigeren, en daarmee beantwoordt die converter vraag 2 niet.

Avro is op papier bekeken.
Apicurio levert een eigen `AvroConverter` voor Kafka Connect en heeft een compatibiliteitscheck voor Avro.
Debezium maakt van een kolom met `NULL` een union met `null` en de standaardwaarde `null`.
In Avro is een veld met een standaardwaarde erbij of eraf compatibel onder `FULL`, en een verplicht veld zonder standaardwaarde eraf is brekend.
Dan zou `ADD COLUMN opmerking` onder `FULL` doorgaan, en zou `DROP COLUMN kostenplaats` (`NOT NULL`) geweigerd worden.
Dat gedrag past beter bij de CDC-keten dan dat van JSON Schema in vraag 2.
Aan de kant van Dagster vraagt Avro de `AvroDeserializer` van `confluent-kafka` met `fastavro`, en een nieuwe leesweg in `etl/cdc.py`, omdat de envelop dan geen JSON meer is.

Protobuf is op papier bekeken.
Apicurio levert ook een `ProtobufConverter` en een compatibiliteitscheck voor Protobuf.
De `ProtobufDeserializer` van `confluent-kafka` werkt met gegenereerde berichtklassen, en die passen slecht bij CDC-tabellen waarvan de kolommen wijzigen.
Voor de CDC-keten heeft Protobuf daarom geen voordeel boven Avro.

## Vraag 5: registry bij OVHcloud

De managed Kafka van OVHcloud levert een schema registry, volgens de documentatie die op 24 december 2026 is geraadpleegd.
Deze spike heeft die registry niet getest, en de notitie van #165 noemt hem niet.

- [Enable the Schema Registry](https://docs.ovhcloud.com/en/guides/public-cloud/data-analytics/analytics/kafka-enable-schema-registry.md) (bijgewerkt op 6 november 2026) beschrijft een schakelaar *Schema registry* bij *Kafka features* en de API-instelling `"schemaRegistry": true`.
  Daarna heeft de dienst een endpoint `kafkaSchemaRegistry` over HTTPS, met het CA-certificaat van de dienst en de naam en het wachtwoord van een Kafka-gebruiker.
  Elke gebruiker heeft een ACL voor de schema registry nodig, anders geeft elk verzoek `401 Unauthorized`.
  De voorbeelden gebruiken de paden van de API van Confluent (`/subjects/<subject>/versions`) en tonen alleen Avro.
- [Capabilities and Limitations of Analytics with Kafka](https://docs.ovhcloud.com/en/guides/public-cloud/databases/kafka-capabilities.md) (bijgewerkt op 20 oktober 2026) zegt dat de schema registry op een draaiende Kafka-dienst aan kan.

De documentatie noemt de software achter de registry niet, dus of het Karapace is, blijft open.
Ook JSON Schema, de compatibiliteitsregels en de prijs noemt de documentatie niet.
Als de API die van Confluent volgt, kan de converter uit deze spike er op papier mee werken, met HTTPS en de gegevens van een Kafka-gebruiker.

#166 koos Apicurio als enige registry.
Apicurio hoort dan op het integratiecluster naast de eigen Kafka Connect, zoals #165 voor Connect adviseert.

## Vraag 6: geheugen en beheer

`docker stats --no-stream` gaf aan het einde van elke run dit geheugengebruik.

| Container | Run 1 | Run 2 |
|:---|---:|---:|
| Apicurio Registry | 531 MiB | 540,4 MiB |
| Kafka Connect met drie connectors | 568,5 MiB | 572,6 MiB |

De registry heeft in de spike geen geheugengrens en geen heap-instelling, en Connect heeft `-Xmx512m`.
De meting is na een korte run met weinig schema's, dus onder belasting is het gebruik niet gemeten.
De image van Apicurio is 699.252.236 bytes, ongeveer 667 MiB.

Apicurio bewaart de schema's en regels in PostgreSQL, in de spike in een eigen database `registry`.
Dat past op papier bij de ene Postgres-instantie van het platform, als extra database en rol die `srdp-setup` aanmaakt.
Een back-up van die database is dan een back-up van de registry.

Het beheer vraagt op papier deze taken.

- Een beheerder houdt Apicurio en de converter actueel, en test bij elke upgrade de compatibiliteitscheck opnieuw, omdat die het gedrag van vraag 2 bepaalt.
- De registry heeft in de spike geen authenticatie.
  Apicurio kan OIDC gebruiken, en Zitadel zou dan de tokens uitgeven, maar dat is niet getest.
  Connect, Dagster en Camel hebben dan elk een eigen client nodig.
- Elke schemawijziging in de bron vraagt de stappen van [Herstel door een beheerder](#herstel-door-een-beheerder), zolang de regel van vraag 2 elke wijziging weigert.

## Wat werkt, wat een omweg vraagt en wat faalt

| Bevinding | Uitkomst |
|:---|:---|
| Debezium 3.8.0.Final met de JSON Schema-converter 8.4.1 tegen de ccompat-API v7 van Apicurio 3.4.0 registreert de schema's zelf en schrijft berichten met een prefix van 5 bytes. | werkt |
| Bronze uit het registry-topic is gelijk aan Bronze uit het inline-topic, 4 van 4 rijen per tabel met `r`, `u` en `d`, met datum, tijd met zone en Decimal. | werkt |
| De berichten zijn 81 tot 84 procent kleiner. | werkt |
| `FULL` weigert de versie zonder de verplichte `achternaam` (400). | werkt |
| `DROP COLUMN kostenplaats` zet de taak op `FAILED`, en er komt geen bericht op het topic. | werkt |
| De spike start met één recept vanaf lege volumes en raakt de demo-stack niet. | werkt |
| Apicurio 3.4.0 heeft geen eigen JSON Schema-converter, dus de spike gebruikt die van Confluent onder de Confluent Community License. | omweg |
| `parse_change` leest de berichten pas nadat de afnemer het prefix afsplitst, het schema ophaalt en de envelop terugbouwt. | omweg |
| Na een geweigerde wijziging moet een beheerder de regel aanpassen en de taak herstarten (op papier). | omweg |
| `FULL` weigert ook de optionele `roepnaam` (400). | faalt |
| `ADD COLUMN opmerking` zet de taak op `FAILED` onder `FULL`, en de CDC-stroom van die tabel stopt. | faalt |
| `BACKWARD` weigert de optionele `roepnaam` (400) en accepteert het verwijderen van de verplichte `achternaam` (200). | faalt |
| `ExtJsonConverter` met `KCONNECT` kan geen wijziging weigeren, omdat Apicurio voor dat type geen compatibiliteitscheck heeft (op papier). | faalt |

## Opruimen

`just spike-registry-down` stopt de stack en verwijdert de containers, de volumes, het netwerk en het secretbestand `~/.config/srdp-hhs/registry-spike.secrets`.
Bij het schrijven van deze notitie draait de stack van de tweede run nog op de Beelink, en het opruimen volgt bij het afronden van #166.
De logs in `.data/` blijven staan als bewijs, buiten git.
Er draait niets van deze spike op OVHcloud.

## Samenvatting en advies

1. Debezium werkt met Apicurio via de JSON Schema-converter van Confluent, en Bronze is gelijk aan de huidige keten, 4 van 4 rijen per tabel met diff 0.
   De afnemer moet daarvoor het schema uit de registry halen (vraag 1).
2. De registry weigert een brekende wijziging, en de connector stopt dan zonder bericht op het topic.
   Met JSON Schema weigert `FULL` ook een kolom die erbij komt, en `BACKWARD` weigert die ook en laat een verwijderde verplichte eigenschap toe.
   De spike vond dus geen regel die de brekende wijziging weigert en de compatibele accepteert (vraag 2).
3. De CloudEvents van #30 kunnen een JSON Schema krijgen via `ce_dataschema`, zonder prefix in de value, en Camel kan dat valideren met `json-validator` (op papier, vraag 3).
4. Met de registry zijn de berichten 81 tot 84 procent kleiner.
   Avro past op papier beter bij Debezium dan JSON Schema, en `ExtJsonConverter` past niet (vraag 4).
5. OVHcloud levert een schema registry bij de managed Kafka, maar de software, de formaten en de regels staan niet in de documentatie, en hij is niet getest (vraag 5).
6. Apicurio gebruikte ongeveer 530 tot 540 MiB geheugen, met opslag in Postgres (vraag 6).

### Advies

Voer de registry nu niet in de demo in.
De huidige `JsonConverter` werkt, en met JSON Schema zou elke kolom erbij of eraf de CDC-keten van de demo stilzetten.

Neem voor productie wel een registry, omdat hij een brekende wijziging tegenhoudt voordat een afnemer stukgaat.
Kies het formaat pas na een korte vervolgtest met Avro en de `AvroConverter` van Apicurio, met dezelfde twee schemawijzigingen als in deze spike.
Avro laat op papier een kolom met `NULL` erbij toe onder `FULL` en weigert een verplichte kolom eraf.
De `AvroConverter` komt van Apicurio zelf, dus de Confluent Community License valt dan weg.
Blijft het JSON Schema, test dan eerst `FORWARD` op de schema's van Debezium, omdat die regel op papier past bij hun open contentmodel.
De Confluent Community License is geen open-sourcelicentie volgens OSI, en verbiedt het aanbieden van de software als dienst die met Confluent concurreert.
Laat die licentie juridisch toetsen voordat de converter van Confluent in productie gaat.
Leg in elk geval een procedure vast voor een schemawijziging in de bron, met de stappen uit vraag 2.

Zet Apicurio in #105 op het integratiecluster, naast de eigen Kafka Connect die #165 adviseert, met opslag in de Postgres van het platform.
De registry van OVHcloud is een alternatief als #105 de managed Kafka neemt, maar test dan eerst of hij JSON Schema of Avro en de regels uit vraag 2 ondersteunt.
#176 kan dezelfde opzet met Apicurio op Kubernetes hergebruiken, en neemt de keuze van het formaat over uit de vervolgtest.
