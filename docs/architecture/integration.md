---
area: integration
summary: Brengt wijzigingen uit bronnen binnen en levert events en berichten aan andere systemen.
paths:
  - path: integration
    summary: Bevat de Java-code voor de SOAP-ontvangst, het SOAP-contract, een testzender en de levering van UC3.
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
| [integration](../../integration) | Bevat de Java-code voor de SOAP-ontvangst, het SOAP-contract, een testzender en de levering van UC3. |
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

## Hoofdstromen

## Invarianten

## Waar je begint met lezen

## Afgewezen aanpakken

## Bekende valkuilen
