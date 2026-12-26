---
area: integration
summary: Brengt wijzigingen uit bronnen binnen en levert events en berichten aan andere systemen.
paths:
  - path: integration
    summary: Bevat de Java-code voor de SOAP-ontvangst, het SOAP-contract, een testzender en UC3, de levering van gewijzigde medewerkers als CSV-bestand.
  - path: src/srdp/events
    summary: Publiceert goud-events op Kafka en bevat de listener en een controle die nagaat of Kafka ongewenste toegang tot het topic weigert.
  - path: src/srdp/delivery
    summary: Volgt een levering aan een ontvanger met sensors, lineage en een controle.
  - path: src/srdp/cdc.py
    summary: Leest Debezium-wijzigingen van een brondatabase uit Kafka en bouwt daarvan brons- en zilverassets.
  - path: src/srdp/kafka_auth.py
    summary: Levert de aanmeldinstellingen van de Kafka-clients, voor SASL/PLAIN en mTLS.
  - path: config/gravitee
    summary: Vervangt de configuratie van de management-API van Gravitee.
  - path: deploy/opentofu/ovhcloud/integration
    summary: Zet met OpenTofu op OVHcloud het integratiecluster en Kafka neer.
  - path: scripts/gravitee_manifest.py
    summary: Leidt de bestanden af om Gravitee zonder Flux te installeren.
  - path: scripts/gravitee_setup.py
    summary: Richt de OEAPI in Gravitee APIM in.
  - path: scripts/cluster_integration_secrets.py
    summary: Maakt de integratie-Secrets in een cluster zonder secret store.
---

# Integratie

<!-- lighthouse:begin architecture -->
| Unit | Description |
|---|---|
| [integration](../../integration) | Bevat de Java-code voor de SOAP-ontvangst, het SOAP-contract, een testzender en UC3, de levering van gewijzigde medewerkers als CSV-bestand. |
| [src/srdp/events](../../src/srdp/events) | Publiceert goud-events op Kafka en bevat de listener en een controle die nagaat of Kafka ongewenste toegang tot het topic weigert. |
| [src/srdp/delivery](../../src/srdp/delivery) | Volgt een levering aan een ontvanger met sensors, lineage en een controle. |
| [src/srdp/cdc.py](../../src/srdp/cdc.py) | Leest Debezium-wijzigingen van een brondatabase uit Kafka en bouwt daarvan brons- en zilverassets. |
| [src/srdp/kafka_auth.py](../../src/srdp/kafka_auth.py) | Levert de aanmeldinstellingen van de Kafka-clients, voor SASL/PLAIN en mTLS. |
| [config/gravitee](../../config/gravitee) | Vervangt de configuratie van de management-API van Gravitee. |
| [deploy/opentofu/ovhcloud/integration](../../deploy/opentofu/ovhcloud/integration) | Zet met OpenTofu op OVHcloud het integratiecluster en Kafka neer. |
| [scripts/gravitee_manifest.py](../../scripts/gravitee_manifest.py) | Leidt de bestanden af om Gravitee zonder Flux te installeren. |
| [scripts/gravitee_setup.py](../../scripts/gravitee_setup.py) | Richt de OEAPI in Gravitee APIM in. |
| [scripts/cluster_integration_secrets.py](../../scripts/cluster_integration_secrets.py) | Maakt de integratie-Secrets in een cluster zonder secret store. |
<!-- lighthouse:end architecture -->

## Wat het doet

De integratielaag verbindt het lakehouse met andere systemen, en Kafka vervoert de events.
In Compose is zij een aparte laag bovenop het lakehouse.
[Ontsluitingslaag tussen bron en platform](../reference/ontsluitingslaag.md) beschrijft welk onderdeel welk type bron ontsluit, en welk team het beheert.

### Kafka

Elke client meldt zich aan met SASL/PLAIN of met mTLS, en `src/srdp/kafka_auth.py` levert die instellingen voor de Python-clients.
In Compose maakt `deploy/docker/kafka-init.sh` de topics, en geeft het elk account alleen rechten op de topics en groepen die het nodig heeft.
Elk topic heeft één partitie, zodat de events van een run op volgorde blijven.
De CDC-topics bewaren alles, zodat brons opnieuw op te bouwen is.
`srdp.gold.materialized` bewaart zeven dagen en hoogstens 64 MiB, met segmenten van een dag.
De redenen achter de broker, de client en de login staan in [Keuzes rond Kafka](../reference/kafka-keuzes.md).

### Wijzigingen uit een bron

Debezium leest de wijzigingen van de HR-brondatabase en zet ze per tabel op een topic.
`src/srdp/cdc.py` maakt daar assets in brons en zilver van, voor elke bron die een project beschrijft.
De connector draait in een eigen Kafka Connect uit `deploy/docker/kafka-connect`, die zijn REST-API alleen in de eigen container opent, omdat die API geen login heeft.
Het wachtwoord van de bron staat als verwijzing naar een omgevingsvariabele in de connectorconfig, zodat het topic met de config geen wachtwoord bevat.
In Compose publiceert `deploy/docker/hr-cdc-source.sql` alle tabellen van de bron, zodat de publicatie blijft werken nadat een seed de tabellen opnieuw maakt.

### SOAP-ontvangst

De Camel-route in `integration/camel` ontvangt ondertekende SOAP-berichten over contractmutaties.
Zij publiceert elk geldig bericht als CloudEvent op `srdp.hr.contract.changed`.
Het event heeft het `BerichtId` als `ce_id`, het contractnummer als key en de mutatiedatum in UTC als `ce_time`.
De value is de volledige stand van het contract met de veldnamen van goud, zodat een afnemer niets hoeft op te zoeken.
Dit event bevat dus wel persoonsgegevens, omdat het SOAP-bericht de enige bron van de mutatie is.
Het heeft een eigen type, `srdp.hr.contract.changed`, omdat de mutatie nog niet door goud is gegaan.
Er is nog geen afnemer.
De module `integration/soap-stub` is de testzender.

### Goud-events en leveringen

De sensor in `src/srdp/events` publiceert na een geslaagde run per goudtabel één CloudEvent op `srdp.gold.materialized`.
Een code location zet die sensor zelf aan, zoals [HR](hr.md#goud-events) doet.
Het event gebruikt CloudEvents in binary mode, dus een afnemer filtert op de `ce_`-headers zonder de value te lezen.
De value bevat onder meer het aantal rijen en de hoogste wijzigingstijd (`max_modified_at`).
Zij bevat geen rijen en geen lijst met sleutels, omdat het event dan persoonsgegevens zou dragen.
Een afnemer haalt de wijzigingen zelf op bij de API met `changed_since`.
UC3 is de levering van gewijzigde medewerkers als CSV-bestand.
De Camel-routes in `integration/uc3` voeren die levering na zo'n event uit via SFTP.
`src/srdp/delivery` maakt van elke levering een materialisatie in Dagster en lineage in Marquez.
De API materialiseert zelf niets, dus de lineagesensor leidt die stap af uit de asset-graaf.
De instellingen, het bestand, het watermerk en de replay staan in [Aflevering met Camel en Kafka](../reference/camel-aflevering.md).

### Gravitee

Gravitee is de gateway voor de [OEAPI-API](api.md#oeapi).
`scripts/gravitee_setup.py` publiceert twee versies met elk een eigen pad, en versie 1 wordt uitgefaseerd.
De gateway controleert het token van Zitadel en begrenst het aantal aanroepen per abonnement.
Hij geeft het token door, zodat de router de handtekening en de rol zelf nog controleert.
Een client zonder abonnement krijgt een 401, ook met een geldig token.
De gateway laat alleen de paden van de OEAPI door, omdat zijn achterliggende dienst de hele API-app is.
Op dev begrenst de publieke Traefik ook per client-IP, en die limiet geldt ook zonder token.
De metrics van de gateway hebben de labels `code` (instelling `http_code`) en `local`, en [API-gateway](../demo/api-gateway.md#monitoring) beschrijft het dashboard.

### Integratielaag op OVHcloud

Op OVHcloud draait de integratielaag in een eigen cluster, met de chart `deploy/kubernetes/integration-chart`.
Dev gebruikt daar de managed Kafka, die `just padd-kafka-up` aanzet en `just padd-kafka-down` weer verwijdert.
De ontwerpkeuzes en testresultaten staan in [De integratielaag op dev](../reference/integratielaag-op-dev.md).
De stappen staan in [Kafka on dev](../06-deployment.md#kafka-on-dev).

## Hoofdstromen

### Van brondatabase naar zilver

1. Debezium zet elke wijziging op het topic van de tabel.
2. De bronsasset leest elk topic tot het einde dat bij de start van het lezen gold.
3. dlt voegt de wijzigingen toe aan brons en bewaart de volgende offset in zijn eigen state.
4. De zilverasset leidt per sleutel de laatste stand af en markeert verwijderde rijen met `is_deleted`.
   De volgorde komt van de offset in Kafka, omdat het LSN na een nieuw volume van de bron weer laag begint.

Een domein kan ook eigen zilverassets op brons bouwen, zoals [HR](hr.md#twee-routes-naar-brons) doet.

### Van goud naar een CSV-bestand

1. De route `uc3-gold-event` reageert alleen op het event van `gold/hr_employee`.
2. Zij haalt de personen die sinds de vorige levering zijn gewijzigd op bij de OEAPI-API, in Compose via de gateway.
3. Zij schrijft het CSV-bestand via SFTP en legt de levering vast in de eigen database.
4. Zij meldt de levering op `srdp.uc3.delivered`.
5. De leveringssensor in Dagster leest dat topic en legt de materialisatie vast.
6. Een tweede sensor stuurt de lineage van de levering naar Marquez.
   Het run-id daarvan volgt uit de `ce_id` van het goud-event, zodat een herhaald leverevent hetzelfde run-id geeft.

### Van SOAP-bericht naar event

1. Het endpoint controleert de handtekening en het tijdstempel van het bericht.
   Dat gebeurt vóór de toets aan het schema, zodat de route alleen inhoud van een vertrouwde afzender verwerkt.
2. De route toetst het bericht aan het XSD-schema en zet het om naar JSON.
3. De afzender krijgt een bevestiging nadat het event op Kafka staat.
4. Een afgekeurd bericht gaat met de [reden](../demo/soap-contractmutatie.md#redenen-op-de-dead-letter-topic) naar `srdp.hr.contract.changed.dlt`.
   Eén interceptor schrijft dat topic, voor fouten van het endpoint en van de route.

## Invarianten

- Dezelfde run twee keer publiceren geeft hetzelfde `ce_id`: `tests/events/test_sensor.py:test_twice_gives_same_ce_id`.
- De listener laadt Dagster niet: `tests/events/test_listener.py:test_listener_does_not_import_dagster`.
- Een Kafka-broker die een clientcertificaat verplicht, weigert een vervalst certificaat: `tests/events/test_access_check_broker.py:test_broker_refuses_the_forged_certificate`.
  De test draait op een eigen wegwerpbroker.
- Geen service in Compose heeft Kafka in `depends_on`: `tests/deploy/test_compose_kafka.py:test_nothing_depends_on_kafka`.
- De Camel-services van UC3 delen in Compose geen netwerk met Dagster: `tests/deploy/test_compose_integration_uc3.py:test_camel_networks_skip_dagster`.
- De gateway staat per abonnement zestig aanroepen per minuut toe: `tests/deploy/test_gravitee_setup.py:test_plan_limits_the_rate`.
- Het plan van de gateway laat alleen `/persons` en `/organisations` met hun subpaden door: `tests/deploy/test_gravitee_setup.py:test_plan_passes_only_oeapi_paths`.
- De setup zet zelfregistratie op de portal uit: `tests/deploy/test_gravitee_setup.py:test_portal_keeps_registration_off`.
- De eigen config van de management-API heeft als enige vaste gebruiker `admin`: `tests/deploy/test_compose_integration.py:test_management_config_has_admin_only`.
- De configuratie van de gateway in Compose zet alleen de metriclabels `http_code` en `local` aan: `tests/deploy/test_compose_integration_monitoring.py:test_gateway_metrics_labels_are_bounded`.
- De edge op dev eist een clientcertificaat van de eigen CA: `tests/deploy/test_gateway_entry.py:test_edge_requires_client_cert`.
- De edge op dev haalt `Cookie` weg op beide hosts, en `Authorization` op de portalhost: `tests/deploy/test_gateway_entry.py:test_edge_strips_credentials`.
- De volgorde in zilver komt van de Kafka-offset, ook als het LSN niet oploopt: `tests/test_cdc.py:test_current_state_orders_on_kafka_offset`.
- De fout over een onleesbaar CDC-bericht bevat geen waarde uit dat bericht: `tests/test_cdc.py:test_broken_message_hides_its_values`.
- `kafka-init.sh` geeft de CDC-topics en de contracttopics `cleanup.policy=delete`: `tests/deploy/test_compose_kafka.py:test_history_topics_are_never_compacted`.
- Kan de sensor een goud-event niet afleveren, dan faalt de tick met het run-id: `tests/events/test_sensor.py:test_delivery_error_fails_the_tick`.
- De leveringssensor begint op een nieuw Kafka-cluster vooraan: `tests/delivery/test_delivery_sensor.py:test_new_cluster_starts_at_beginning`.
- De consumer van de leveringssensor heeft automatisch vastleggen van offsets uit: `tests/delivery/test_delivery_sensor.py:test_consumer_never_commits`.
- De lineagesensor slaat geen levering over als er twee tussen twee ticks komen: `tests/delivery/test_lineage_sensor.py:test_sensor_reads_every_delivery_in_order`.
- De replay van UC3 start in Compose alleen op verzoek: `tests/deploy/test_compose_integration_uc3.py:test_replay_starts_only_on_demand`.
- De service `camel` krijgt in Compose geen private key van de afzender: `tests/deploy/test_compose_integration.py:test_camel_sees_no_private_key`.

## Waar je begint met lezen

- `src/srdp/cdc.py` bevat de weg van Kafka naar brons en zilver.
- `src/srdp/events/sensor.py` publiceert de goud-events, en `src/srdp/events/model.py` beschrijft het bericht.
- `src/srdp/events/listener.py` is het kleinste voorbeeld van een afnemer.
- `deploy/docker/kafka-init.sh` noemt elk topic en elk recht in Compose.
- `integration/pom.xml` noemt de vier Java-modules.
- `integration/camel/src/main/java/org/example/integration/soap/SoapEndpointConfiguration.java` bevat de controles van het SOAP-endpoint.
- `integration/uc3/src/main/resources/routes/deliver.camel.yaml` bevat de levering van UC3.

## Afgewezen aanpakken

[ADR-0022](../adr/0022-integratiecluster-per-omgeving.md) gaat over het integratiecluster op OVHcloud, en wees deze aanpakken af.

- Eén gedeeld integratiecluster voor alle omgevingen doorbreekt de grens tussen de projecten.
- Een namespace op het datacluster deelt de control plane, de upgrades en de nodes met het dataplatform.
- Een aanroep van de Dagster-webserver door Camel valt af, omdat die server ook de Dagster-UI serveert.
- Een tweede PostgreSQL voor de integratielaag kost meer, en de databaserol is al de grens.

[ADR-0023](../adr/0023-dev-integration-cluster-in-demo-project.md) maakt voor dev een tijdelijke uitzondering op de plek van het cluster.
Wachten op een hoger quotum viel af, omdat het werk dan voor onbekende tijd stilstond.

Over Kafka en de events:

- NATS als broker (#30) viel af, omdat de goud-events en de integratielaag met Debezium en Camel zo één broker delen.
  OVHcloud biedt ook een managed Kafka.
- Een outbox voor gemiste goud-events (#30) viel af, omdat de volgende geslaagde run dezelfde tabellen meldt.
- Managed Kafka Connect viel af, onder meer omdat die [JSON zonder schema schrijft](../reference/kafka-keuzes.md#debezium-in-een-eigen-kafka-connect).
- Strimzi viel op dev af, omdat drie brokers [niet naast het integratiecluster passen](../reference/kafka-keuzes.md#de-keuze-voor-dev) en het team het beheer dan overneemt.
- Stackable viel af, omdat het van onze stack [alleen Kafka en Trino dekt](../reference/kafka-keuzes.md#waarom-stackable-afviel).
- Een schema registry is er nu niet, omdat het [schema in elk bericht](../reference/kafka-keuzes.md#schema-registry) voor de demo werkt.
- Flink is er nu niet, omdat [een batch elke tien minuten](../reference/kafka-keuzes.md#flink) voor de demo genoeg is.

Over wijzigingen uit een bron (#102):

- Debezium Server viel af, omdat er geen image op `dhi.io` en geen managed variant van is.
- Een consumer group die na de schrijfactie vastlegt, laadt na een crash daartussen dubbel.
  dlt bewaart de offset in dezelfde laadactie als de rijen.
- Een sensor die op nieuwe offsets een run start, is een extra onderdeel, en de asset moet de offsets dan nog steeds zelf bewaren.
- Volledige historie (SCD2) in de zilvertabellen `hr_cdc_*` maakt ze groot, en verwijderde rijen weglaten maakt een vertrokken medewerker onzichtbaar.
  Daarom krijgt een verwijderde rij een vlag.

Over SOAP (#103):

- Een endpoint in `RAW`-modus met een eigen beveiligingsstap viel af, omdat wij vertrouwen, tijdstempel en getekende delen dan zelf moeten controleren.
  Dat is foutgevoeliger.
- Alleen een SOAP-fout zonder dead-letter-topic viel af, omdat een beheerder de reden daar moet kunnen lezen.

Over leveringen (#98):

- `@asset_sensor` voor de lineage viel af, omdat die per tick alleen de nieuwste materialisatie leest.
- Een run-statussensor voor de lineage viel af, omdat een levering geen run in Dagster heeft.
- Een replay die terugschrijft naar het hoofdtopic viel af, omdat Camel dan schrijfrecht op een gedeeld topic krijgt.
  Andere afnemers zien het event dan ook nog eens.
- Een directe koppeling als standaard viel af, zoals [Ontsluitingslaag](../reference/ontsluitingslaag.md#wanneer-gaat-een-koppeling-via-het-lakehouse-en-wanneer-direct) uitlegt.
- Camel die zelf brons schrijft viel af, zoals [dezelfde pagina](../reference/ontsluitingslaag.md#hoe-gaat-één-wijziging-naar-bronze-en-naar-de-servicebus) uitlegt.

Over de gateway:

- APISIX (#97) viel af, omdat het geen developer portal heeft.
  In de proef van 2026-12-22 met APISIX 3.21.0 was het lichter, declaratief en zonder omwegen.
  Voor een gateway die alleen verkeer doorlaat, blijft APISIX de betere keuze.
- `http_path` als label van de metrics (#567) viel af, omdat elk verzonnen pad een nieuwe reeks maakt.
  Op 2026-12-25 gaven 100 onbekende paden op Gravitee 4.14.17 precies 100 extra reeksen.
  `http_method` viel om dezelfde reden af, want HTTP staat elke naam voor een methode toe.
- `http_route` als label (#567) viel af, omdat de gateway het voor API-verkeer leeg laat.

## Bekende valkuilen

Over Kafka en wijzigingen uit een bron:

- Eén onleesbaar CDC-bericht laat elke volgende run van de bronsasset falen, en de foutmelding noemt het topic, de partitie en de offset.
- Ligt Kafka plat, dan faalt `chain_job` op de route met Debezium, omdat brons de topics niet kan lezen.
  De lezer heeft tijdslimieten, zodat de run dan niet blijft hangen.
  De API geeft de laatste stand uit de ODS.
- Een nieuwe Kafka begint op offset 0, terwijl de state van dlt nog een hogere offset heeft.
  De lezer slaat dan berichten over, dus de CDC-tabellen in brons en die state moeten eerst weg.
  `just padd-kafka-up` doet dat zelf.
- Een replicatieslot zonder lezer houdt WAL vast.
  In Compose vervalt het slot boven 1 GB, en daarna is [herstel met de hand](../reference/ontsluitingslaag.md#wie-houdt-de-stand-per-bron-bij-en-wat-gebeurt-er-na-een-storing) nodig.
  Op de managed Postgres groeit de WAL tot de schijf vol is, dus `just padd-kafka-down` verwijdert eerst het slot.
- Postgres start niet als er een logisch slot bestaat en `wal_level` lager is dan `logical`.
  `deploy/docker/docker-compose.hr.yml` houdt die instelling daarom ook aan zonder de integratielaag.
- Bij een `DELETE` vult Debezium de andere kolommen van `before` met nepwaarden, zoals een lege tekst (gemeten in #102).
  `src/srdp/cdc.py` neemt daarom alleen de sleutel over.
- Logische replicatie stuurt geen event voor `DROP TABLE`.
  `just hr-seed reset` verwijdert daarom eerst de rijen, zodat zilver ze als verwijderd ziet.
- `kafka-init.sh` maakt een topic alleen als het ontbreekt.
  Een gewijzigde bewaartijd in het script verandert een bestaand topic dus niet, en vraagt `kafka-configs.sh`.

Over goud-events en leveringen:

- Ligt Kafka plat na een geslaagde run, dan zijn de goud-events van die run weg.
  Een run-statussensor zet zijn cursor ook na een fout verder, dus alleen de rode tick laat het verlies zien.
- Een run die na goud faalt, geeft geen event.
  De volgende geslaagde run meldt de goudtabellen alsnog.
- Stopt de tick na het publiceren, dan kan hetzelfde event twee keer op het topic komen.
  Kafka ontdubbelt niet tussen producers, dus een afnemer met neveneffecten ontdubbelt zelf op `ce_id`.
- Met de standaard `eager=true` verliest een Camel-route een bericht bij een harde herstart, zoals [Aflevering met Camel en Kafka](../reference/camel-aflevering.md#instellingen-zonder-verlies-en-zonder-dubbel) uitlegt.
- Een onleesbaar leverevent maakt de tick van de leveringssensor rood, en een gewone sensor laat zijn cursor dan staan.
  Elke volgende tick stopt dus op hetzelfde bericht.
- Een goudtabel zonder `max_modified_at` in de metadata laat de eventsensor falen, en dan gaat er geen enkel event van die run uit.
- De listener bevestigt ook een ongeldig bericht, zodat het niet terugkomt.
  Alleen een regel in de log laat zien dat het er was.
- Een ander Kafka-cluster begint weer bij de eerste offset.
  De leveringssensor bewaart daarom ook het id van het cluster, en begint op een nieuw cluster vooraan.

Over SOAP:

- Zonder een vast `signatureAlgorithm` en `signatureDigestAlgorithm` accepteert `WSS4JInInterceptor` ook RSA-SHA1 met SHA-1 (gemeten bij de bouw van #103).
  De test `sha1SignatureIsRejected` in `SoapRouteTest.java` bewaakt de instelling in `SoapEndpointConfiguration.java`.
- Zonder `DefaultCryptoCoverageChecker` is een geldige handtekening over een ander element ook genoeg, volgens de broncode en documentatie van CXF.
- De cache tegen herhaalde berichten is na een herstart van Camel leeg, volgens de broncode van CXF.
  Dan begrenst alleen de geldigheid van 300 seconden een herhaling.
- Het schema is XSD 1.0 en toetst geen regels tussen velden, zoals een einddatum vóór de startdatum.
  Een afnemer van het topic moet die regels zelf toetsen.
- Kan de SOAP-route niet naar Kafka schrijven, dan krijgt de afzender een serverfout en komt er geen bericht op het dead-letter-topic.

Over de gateway en het geheugen:

- De JVM van de gateway kent de lokale CA niet, dus het startcommando in Compose voegt die toe aan een kopie van de truststore.
- De DNS-resolver van Vert.x zet elke naam op `*.localhost` op loopback.
  `vertx.disableDnsResolver=true` laat de JVM de resolver van het systeem gebruiken.
- `clientIdClaim` moet `client_id` zijn, omdat een token van Zitadel geen `azp` heeft.
- De standaardconfig van de management-API heeft vier gebruikers met bekende wachtwoorden.
  `config/gravitee/management-api.yml` vervangt die config, dus houd die mount in stand.
- De reporter naar Elasticsearch moet uit staan.
  Anders blokkeert de gateway zijn event-loop, en bleef de scrape hangen (gemeten op 2026-12-23 met 4.14.17).
- De metrics hebben geen label voor de API en geen `_bucket`-reeksen, dus een dashboard toont alleen de gemiddelde responstijd over beide versies samen.
- De eerste aanroep van een nieuwe reeks telt niet mee in `rate`, omdat Gravitee de reeks pas bij die aanroep maakt.
- UC3 heeft dezelfde limiet van zestig aanroepen per minuut als elke andere client.
  Een grotere populatie kan een eigen plan vragen.
- Een pod van de integratielaag kan `Running` blijven terwijl de Java-heap vol is, zoals [Troubleshooting](../07-troubleshooting.md#a-pod-restarts-with-oomkilled) beschrijft.
