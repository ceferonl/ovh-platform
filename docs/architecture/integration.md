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

### Kafka

Elke client meldt zich aan met SASL/PLAIN of met mTLS, en `src/srdp/kafka_auth.py` levert die instellingen voor de Python-clients.
In Compose maakt `deploy/docker/kafka-init.sh` de topics en geeft het elke client rechten per topic en per groep.

### Wijzigingen uit een bron

Debezium leest de wijzigingen van de HR-brondatabase en zet ze per tabel op een topic.
`src/srdp/cdc.py` maakt daar assets in brons en zilver van, voor elke bron die een project beschrijft.

### SOAP-ontvangst

De Camel-route in `integration/camel` ontvangt ondertekende SOAP-berichten over contractmutaties.
Zij publiceert elk geldig bericht als CloudEvent op `srdp.hr.contract.changed`.
De module `integration/soap-stub` is de testzender.

### Goud-events en leveringen

De sensor in `src/srdp/events` publiceert na een geslaagde run per goudtabel één CloudEvent op `srdp.gold.materialized`.
Een code location zet die sensor zelf aan, zoals [HR](hr.md#goud-events) doet.
Het event bevat onder meer het aantal rijen en de hoogste wijzigingstijd, en geen rijen uit de tabel.
UC3 is de levering van gewijzigde medewerkers als CSV-bestand.
De Camel-routes in `integration/uc3` voeren die levering na zo'n event uit via SFTP.
`src/srdp/delivery` maakt van elke levering een materialisatie in Dagster en lineage in Marquez.

### Gravitee

Gravitee is de gateway voor de [OEAPI-API](api.md#oeapi).
`scripts/gravitee_setup.py` publiceert twee versies met elk een eigen pad, en versie 1 wordt uitgefaseerd.
De gateway controleert het token van Zitadel en begrenst het aantal aanroepen per abonnement.

## Hoofdstromen

### Van brondatabase naar zilver

1. Debezium zet elke wijziging op het topic van de tabel.
2. De bronsasset leest elk topic tot het einde dat bij de start van het lezen gold.
3. dlt voegt de wijzigingen toe aan brons en bewaart de volgende offset in zijn eigen state.
4. De zilverasset leidt per sleutel de laatste stand af en markeert verwijderde rijen met `is_deleted`.

Een domein kan ook eigen zilverassets op brons bouwen, zoals [HR](hr.md#twee-routes-naar-brons) doet.

### Van goud naar een CSV-bestand

1. De route `uc3-gold-event` reageert alleen op het event van `gold/hr_employee`.
2. Zij haalt de personen die sinds de vorige levering zijn gewijzigd op bij de OEAPI-API, in Compose via de gateway.
3. Zij schrijft het CSV-bestand via SFTP en legt de levering vast in de eigen database.
4. Zij meldt de levering op `srdp.uc3.delivered`.
5. De leveringssensor in Dagster leest dat topic en legt de materialisatie vast.
6. Een tweede sensor stuurt de lineage van de levering naar Marquez.

### Van SOAP-bericht naar event

1. Het endpoint controleert de handtekening en het tijdstempel van het bericht.
2. De route toetst het bericht aan het XSD-schema en zet het om naar JSON.
3. De afzender krijgt een bevestiging nadat het event op Kafka staat.
4. Een afgekeurd bericht gaat met de reden naar `srdp.hr.contract.changed.dlt`.

## Invarianten

- Dezelfde run twee keer publiceren geeft hetzelfde `ce_id`: `tests/events/test_sensor.py:test_twice_gives_same_ce_id`.
- De listener laadt Dagster niet: `tests/events/test_listener.py:test_listener_does_not_import_dagster`.
- Een Kafka-broker die een clientcertificaat verplicht, weigert een vervalst certificaat: `tests/events/test_access_check_broker.py:test_broker_refuses_the_forged_certificate`.
  De test draait op een eigen wegwerpbroker.
- Geen service in Compose heeft Kafka in `depends_on`: `tests/deploy/test_compose_kafka.py:test_nothing_depends_on_kafka`.
- De Camel-services van UC3 delen in Compose geen netwerk met Dagster: `tests/deploy/test_compose_integration_uc3.py:test_camel_networks_skip_dagster`.
- De gateway staat per abonnement zestig aanroepen per minuut toe: `tests/deploy/test_gravitee_setup.py:test_plan_limits_the_rate`.

## Waar je begint met lezen

- `src/srdp/cdc.py` bevat de weg van Kafka naar brons en zilver.
- `src/srdp/events/sensor.py` publiceert de goud-events, en `src/srdp/events/model.py` beschrijft het bericht.
- `src/srdp/events/listener.py` is het kleinste voorbeeld van een afnemer.
- `integration/pom.xml` noemt de vier Java-modules.
- `integration/uc3/src/main/resources/routes/deliver.camel.yaml` bevat de levering van UC3.

## Afgewezen aanpakken

[ADR-0022](../adr/0022-integratiecluster-per-omgeving.md) gaat over het integratiecluster op OVHcloud, en wees deze aanpakken af.

- Eén gedeeld integratiecluster voor alle omgevingen doorbreekt de grens tussen de projecten.
- Een namespace op het datacluster deelt de control plane, de upgrades en de nodes met het dataplatform.
- Een aanroep van de Dagster-webserver door Camel valt af, omdat die server ook de Dagster-UI serveert.
- Een tweede PostgreSQL voor de integratielaag kost meer, en de databaserol is al de grens.

[ADR-0023](../adr/0023-dev-integration-cluster-in-demo-project.md) maakt voor dev een tijdelijke uitzondering op de plek van het cluster.
Wachten op een hoger quotum viel af, omdat het werk dan voor onbekende tijd stilstond.

## Bekende valkuilen

- Eén onleesbaar CDC-bericht laat elke volgende run van de bronsasset falen, en de foutmelding noemt het topic, de partitie en de offset.
- Een goudtabel zonder `max_modified_at` in de metadata laat de eventsensor falen, en dan gaat er geen enkel event van die run uit.
- De listener bevestigt ook een ongeldig bericht, zodat het niet terugkomt.
  Alleen een regel in de log laat zien dat het er was.
- Een ander Kafka-cluster begint weer bij de eerste offset.
  De leveringssensor bewaart daarom ook het id van het cluster, en begint op een nieuw cluster vooraan.
- Kan de SOAP-route niet naar Kafka schrijven, dan krijgt de afzender een serverfout en komt er geen bericht op het dead-letter-topic.
- Een pod van de integratielaag kan `Running` blijven terwijl de Java-heap vol is, zoals [Troubleshooting](../07-troubleshooting.md#a-pod-restarts-with-oomkilled) beschrijft.
