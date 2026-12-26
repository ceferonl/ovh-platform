# Ontsluitingslaag tussen bron en platform

Deze pagina beschrijft hoe data van een bron het platform bereikt, en welk onderdeel de bron daarvoor uitleest of haar berichten ontvangt.
Het ontwerp staat in `docs/specs/2026-12-23-issue-157-ontsluitingslaag-design.md`.
Een verwijzing naar code noemt een pad vanaf de root van de repo en de naam van een functie, test of route.
Code die alleen in een open pull request staat, krijgt het nummer van die pull request en geen pad.

## Wat de ontsluitingslaag is

Elke bron heeft een laag nodig die haar uitleest of haar berichten ontvangt, de stand bijhoudt en de data doorgeeft.
Deze pagina noemt dat de ontsluitingslaag.

| Begrip | Betekenis op deze pagina |
|:---|:---|
| Ontsluitingslaag | De onderdelen die een bron uitlezen of haar berichten ontvangen, namelijk Debezium, dlt en de ontvangende Camel-routes. |
| Integratieplatform | De ontsluitingslaag, de servicebus, de gateway en de Camel-routes die aan afnemers leveren. |
| Servicebus | Kafka met zijn topics. |
| Lakehouse | De lagen Bronze tot en met Platinum in DuckLake, met Dagster als orkestratie. |
| Pad A en pad D | Pad A leest de bron met dlt. Pad D leest haar met Debezium en Kafka. De variabele `HR_CDC_BOOTSTRAP_SERVERS` kiest het pad in `_build_definitions` van `projects/hr/src/etl/definitions.py`. |

De status van een onderdeel heeft drie waarden.
"Gebouwd" betekent dat de code op `main` staat, en de tekst noemt het als een test ontbreekt.
"Deels gebouwd" betekent dat een deel van de keten op `main` staat, en de tekst noemt welk deel ontbreekt.
"Niet gebouwd" geldt voor al het andere, ook voor code in een open pull request.

De ontsluitingslaag hoort bij het integratieplatform.
Naast het lakehouse bedient zij ook de servicebus en directe afnemers, en haar onderdelen delen Kafka en Camel met de rest van het integratieplatform.
Het lakehouse heeft de laag als eerste nodig, en dat bepaalt alleen de volgorde van levering.
Vraagt de eerste bron om Debezium of Camel, dan komt met die bron ook het eerste deel van het integratieplatform mee.

| Onderdeel | Hoort bij | Levert en beheert | In de demo |
|:---|:---|:---|:---|
| Debezium en Kafka Connect | ontsluitingslaag | team integratieplatform | service `kafka-connect` in `deploy/docker/docker-compose.integration.yml` |
| Ontvangende Camel-routes | ontsluitingslaag | team integratieplatform | service `camel` in `deploy/docker/docker-compose.integration.yml` |
| Uitlezen met dlt | ontsluitingslaag, met uitvoering in Dagster | team dataplatform, volgens de regels van de laag | `make_hr_assets` in `projects/hr/src/etl/ingest.py` |
| Kafka, gateway en leverende Camel-routes | integratieplatform | team integratieplatform | broker `kafka`, gateway `gravitee-gateway` en levering `uc3-camel` in `deploy/docker/docker-compose.integration.yml` |
| Laden van Kafka naar Bronze | lakehouse | team dataplatform | asset `hr_cdc_bronze` in `src/srdp/cdc.py` |
| Replicatierol, publicatie en leesrechten in de bron | bron | eigenaar van de bron, op verzoek van het team integratieplatform | `deploy/docker/hr-cdc-source.sql` |

Het topic is de grens tussen de twee teams.
Het team integratieplatform staat in voor de berichten op het topic, en het team dataplatform voor alles wat er vanaf Bronze mee gebeurt.
Een instelling zonder integratieplatform kan beginnen met dlt in Dagster, en valt dan onder de derde rij.

De demo kent geen teams.
Alle onderdelen staan in één repo en draaien in één Compose-stack, dus de demo bewijst deze verdeling niet.
[ADR-0022](../adr/0022-integratiecluster-per-omgeving.md) noemt het integratieplatform de integratielaag.
Die ADR geeft het integratieplatform in productie een eigen cluster per omgeving, en dat past bij deze verdeling.
Waar Debezium in productie draait, blijft open in #105.

## Overzicht

```mermaid
flowchart LR
  subgraph src_bronnen["Bronnen"]
    src_db[("HR-database")]
    src_soap["SOAP-afzender"]
    src_saas["SaaS"]
    src_files["bestanden"]
  end
  subgraph con_laag["Ontsluitingslaag"]
    con_dbz["Debezium"]
    con_dlt["dlt, draait in Dagster"]
    con_camel["Camel, ontvangende routes"]
  end
  subgraph bus_servicebus["Servicebus"]
    bus_kafka[["Kafka"]]
  end
  subgraph lh_lakehouse["Lakehouse"]
    lh_bronze["Bronze"]
    lh_silver["Silver"]
    lh_gold["Gold"]
    lh_platinum["Platinum"]
  end
  ods_ods[("ODS")]
  api_oeapi["OEAPI-router"]
  gw_gravitee["gateway (Gravitee)"]
  out_camel["levering (Camel)"]
  rpt_report["HR-rapport"]
  subgraph dst_afnemers["Afnemers"]
    dst_api["API-afnemer"]
    dst_sftp["SFTP-ontvanger"]
  end
  src_db --> con_dbz
  src_db -- "pad A" --> con_dlt
  src_soap --> con_camel
  src_saas -.-> con_dlt
  src_saas -.-> con_camel
  src_files -.-> con_dlt
  src_files -.-> con_camel
  con_dbz --> bus_kafka
  con_camel --> bus_kafka
  bus_kafka -- "CDC, geladen door Dagster" --> lh_bronze
  con_dlt -- "pad A" --> lh_bronze
  con_camel -.-> gw_gravitee
  lh_bronze --> lh_silver
  lh_silver --> lh_gold
  lh_gold --> lh_platinum
  lh_gold -- "goudevent" --> bus_kafka
  lh_gold --> ods_ods
  ods_ods --> api_oeapi
  api_oeapi --> gw_gravitee
  gw_gravitee --> dst_api
  bus_kafka --> out_camel
  gw_gravitee --> out_camel
  out_camel --> dst_sftp
  lh_platinum --> rpt_report
```

- Een doorgetrokken lijn is gebouwd en staat op `main`.
- Een gestreepte lijn is niet gebouwd.
- De levering met Camel van #98 staat op `main`, en de stroom van Gold naar de API beschrijft haar.
- Pad A en pad D draaien nooit tegelijk, omdat `HR_CDC_BOOTSTRAP_SERVERS` er één kiest.
- Een pijl volgt de richting van de data, ook als de ontvanger de data ophaalt.

## Stromen

### Via het lakehouse

```mermaid
flowchart LR
  src_db[("HR-database")]
  subgraph con_laag["Ontsluitingslaag"]
    con_dbz["Debezium in Kafka Connect"]
    con_dlt["dlt met een cursor op mutatiedatum, draait in Dagster"]
  end
  bus_cdc[["CDC-topics hr-cdc.public.*"]]
  subgraph lh_lakehouse["Lakehouse"]
    lh_load["laden met dlt, asset hr_cdc_bronze"]
    lh_bronze["Bronze"]
    lh_silver["Silver"]
    lh_quarantine["quarantaine"]
    lh_gold["Gold"]
  end
  src_db -- "pad D" --> con_dbz
  src_db -- "pad A" --> con_dlt
  con_dbz --> bus_cdc
  bus_cdc --> lh_load
  lh_load --> lh_bronze
  con_dlt -- "pad A" --> lh_bronze
  lh_bronze --> lh_silver
  lh_silver --> lh_gold
  lh_silver -- "afgekeurde rijen" --> lh_quarantine
```

In pad D leest Debezium in Kafka Connect het wijzigingslog van de HR-database via het replicatieslot `hr_cdc`.
De connector `hr-source-cdc` in `deploy/docker/kafka-connect/start.sh` leest drie tabellen, en elke tabel krijgt een eigen topic `hr-cdc.public.<tabel>`.
Het asset `hr_cdc_bronze` in `src/srdp/cdc.py` laadt de topics met dlt naar Bronze, en bewaart de volgende offset per partitie in de resource-state van dlt.
De test `tests/projects/hr/etl/test_cdc_assets.py::test_run_loads_insert_update_delete` laat zien dat een INSERT, een UPDATE en een DELETE in Bronze komen.
Silver maakt van de wijzigingen versies per rij in `projects/hr/src/etl/cdc_silver.py`, en zet een rij die een regel schendt in de quarantaine.
Gold sluit een verwijderde medewerker en zijn contract af, en de ODS verliest zijn rij (`tests/projects/hr/etl/test_cdc_chain.py::test_delete_closes_employee_everywhere`).
In pad A leest `make_resource` in `projects/hr/src/etl/ingest.py` alleen rijen met een nieuwere `mutatiedatum`, en dlt bewaart de hoogste geladen waarde.
De test `tests/projects/hr/etl/test_ingest.py::test_second_run_appends_nothing` laat zien dat een tweede run zonder wijziging niets toevoegt.
Pad A ziet geen DELETE, en ook geen UPDATE die `mutatiedatum` gelijk laat.
Pad A en pad D draaien nooit tegelijk, omdat `HR_CDC_BOOTSTRAP_SERVERS` in `_build_definitions` van `projects/hr/src/etl/definitions.py` er één kiest.
In pad D bestaan de Bronze-assets van pad A daarom niet (`tests/projects/hr/etl/test_definitions.py::test_pad_d_holds_its_own_route`).
De keten draait elke tien minuten met `chain_schedule` in `src/srdp/orchestration/chain.py`.
De demobron is Postgres, en `docs/reference/hr-model.md` beschrijft HR2Day als SaaS met een REST-API en een event-API, zonder toegang tot het databaselog.
De Debezium-stroom van de demo is daarom geen bewijs voor een koppeling met HR2Day.

Status: gebouwd

### Direct

```mermaid
flowchart LR
  src_soap["SOAP-afzender"]
  src_webhook["SaaS met een webhook"]
  subgraph con_camel["Camel, ontvangende routes"]
    con_security["grootte, tijdstempel en handtekening"]
    con_xsd["controle tegen de XSD"]
    con_xslt["vertaling naar een CloudEvent"]
    con_webhook["route voor een webhook"]
  end
  subgraph bus_servicebus["Servicebus"]
    bus_changed[["srdp.hr.contract.changed"]]
    bus_dlt[["srdp.hr.contract.changed.dlt"]]
    bus_landing[["landing-topic per bron"]]
  end
  dst_consumer["afnemer"]
  lh_bronze["Bronze"]
  src_soap --> con_security
  con_security --> con_xsd
  con_xsd --> con_xslt
  con_xslt --> bus_changed
  con_security -- "afgekeurd" --> bus_dlt
  con_xsd -- "afgekeurd" --> bus_dlt
  con_xslt -- "afgekeurd" --> bus_dlt
  bus_changed -.-> dst_consumer
  src_webhook -.-> con_webhook
  con_webhook -.-> bus_landing
  con_xsd -. "ontvangen bericht" .-> bus_landing
  bus_landing -. "geladen door Dagster" .-> lh_bronze
```

De SOAP-afzender stuurt een contractmutatie naar de route `soap-contractmutatie` in `integration/camel/src/main/resources/routes/soap-contractmutatie.camel.yaml`.
Eerst controleert CXF de grootte, het tijdstempel en de handtekening, met de instellingen in `integration/camel/src/main/java/org/example/integration/soap/SoapEndpointConfiguration.java`.
Daarna controleert de route het bericht tegen de XSD en vertaalt zij het met XSLT naar een CloudEvent.
Camel schrijft het CloudEvent op `srdp.hr.contract.changed`, en bevestigt pas daarna de ontvangst aan de afzender.
Een afgekeurd bericht gaat met een reden zoals `xsd_invalid` of `signature_invalid` naar `srdp.hr.contract.changed.dlt`.
De test `integration/camel/src/test/java/org/example/integration/soap/SoapRouteTest.java::validPublishesOneCloudEvent` dekt de geslaagde stroom.
Valt Kafka uit, dan krijgt de afzender een fout en komt er niets op de dead-letter-topic (`kafkaFailureHasNoDeadLetter` in hetzelfde bestand).
Camel bewaart geen stand, dus de afzender stuurt het bericht na een fout opnieuw, en een dubbel bericht houdt dezelfde `ce_id`.
Geen dienst leest `srdp.hr.contract.changed` als afnemer, en alleen `camel-soap` en de beheerder mogen erop schrijven volgens de ACL's in `deploy/docker/kafka-init.sh`.
Een ontvangende route voor een webhook bestaat niet.
Het ontwerp voor de weg naar Bronze is een landing-topic per bron, waar Camel het ontvangen bericht op schrijft.
Dagster laadt dat topic naar Bronze en blijft zo de enige schrijver.
Het topic `srdp.hr.contract.changed` past daar niet voor, omdat het de vertaalde vorm bevat en berichten hooguit zeven dagen bewaart.
De afnemer, de webhook en het landing-topic zijn niet gebouwd.

Status: deels gebouwd

### Van Gold naar de API

```mermaid
flowchart LR
  subgraph lh_lakehouse["Lakehouse"]
    lh_gold["Gold"]
    lh_gold_ods["asset gold_ods"]
    lh_sensor["sensor gold_event_sensor"]
  end
  ods_ods[("ODS")]
  api_oeapi["OEAPI-router"]
  gw_gravitee["Gravitee"]
  bus_gold[["srdp.gold.materialized"]]
  out_camel["levering (Camel)"]
  dst_api["API-afnemer"]
  dst_listener["gold-event-listener, logt alleen"]
  dst_sftp["SFTP-ontvanger"]
  lh_gold --> lh_gold_ods
  lh_gold_ods --> ods_ods
  ods_ods --> api_oeapi
  api_oeapi --> gw_gravitee
  gw_gravitee --> dst_api
  lh_gold -- "geslaagde run" --> lh_sensor
  lh_sensor -- "goudevent" --> bus_gold
  bus_gold --> dst_listener
  bus_gold --> out_camel
  gw_gravitee --> out_camel
  out_camel --> dst_sftp
```

Het asset `gold_ods` uit `make_gold_ods_asset` in `projects/hr/src/etl/gold_ods.py` zet de actuele rijen van Gold in één transactie in de ODS.
Zijn check `ods_matches_gold` vergelijkt de ODS daarna met Gold (`tests/projects/hr/etl/test_gold_ods.py::test_gold_ods_projects_and_checks`).
De OEAPI-router uit `build_router` in `src/srdp/oeapi/router.py` geeft de routes `/persons` en `/organisations`.
De router leest de ODS via `HrOeapiSource` in `projects/hr/src/hr_model/oeapi_source.py`.
De test `tests/projects/hr/hr_model/test_oeapi_source.py::test_router_reads_with_reader_role` laat zien dat de router de ODS met de leesrol leest.
Gravitee geeft de API een JWT-plan en een limiet per minuut (`api_definition` en `jwt_plan` in `scripts/gravitee_setup.py`).
De gateway kent alleen de API-app als achterliggende dienst, en een filter in het plan laat alleen de OEAPI-paden door.
De test `tests/deploy/test_gravitee_setup.py::test_plan_passes_only_oeapi_paths` dekt dat filter.
Na een geslaagde run publiceert de sensor uit `make_gold_event_sensor` in `src/srdp/events/sensor.py` één goudevent per Gold-tabel op `srdp.gold.materialized`.
De test `tests/events/test_sensor.py::test_sensor_publishes_one_event_per_gold` dekt de sensor.
De listener `handle_message` in `src/srdp/events/listener.py` logt elk event en legt daarna de offset vast in de groep `gold-event-listener`.
De route `uc3-gold-event` in `integration/uc3/src/main/resources/routes/gold-event.camel.yaml` leest het goudevent van de Gold-tabel `hr_employee` in de groep `uc3-hr-csv-delivery`.
De route `uc3-deliver` in `integration/uc3/src/main/resources/routes/deliver.camel.yaml` haalt de gewijzigde personen via Gravitee op en zet ze als CSV op de SFTP-ontvanger.
Camel heeft daarvoor een eigen abonnement op de API (`CONSUMER_CLIENT_IDS` in `scripts/gravitee_setup.py`).
De test `integration/uc3/src/test/java/org/example/integration/uc3/Uc3RouteTest.java::deliversNewEvent` dekt de levering, en de dienst `uc3-camel` in `deploy/docker/docker-compose.integration.yml` draait haar.
`docs/demo/uc3.md` laat de levering, de dead-letter-topic en de replay op de stack zien.

Status: gebouwd

### Van Platinum naar rapportage

```mermaid
flowchart LR
  subgraph lh_lakehouse["Lakehouse"]
    lh_gold["Gold"]
    lh_platinum["platinum.fte_per_ou"]
  end
  rpt_report["HR-rapport in Streamlit"]
  dst_reader["lezer in de browser"]
  lh_gold --> lh_platinum
  lh_platinum --> rpt_report
  rpt_report --> dst_reader
```

Het asset `platinum_fte_per_ou` in `projects/hr/src/etl/platinum.py` berekent uit Gold per organisatie-eenheid het aantal medewerkers en de fte, opgeteld langs de hiërarchie.
Het HR-rapport in `projects/hr/src/report/app.py` leest die tabel met `load_report` uit `projects/hr/src/report/data.py`.
Het rapport leest DuckLake met de leesrol `ducklake_reader`.
De vorige stand komt uit DuckLake time travel, met `previous_differing` in hetzelfde bestand, en het rapport toont het verschil met die stand.
De test `tests/projects/hr/report/test_data_ducklake.py::test_report_equals_platinum` laat zien dat de kolommen van het rapport gelijk zijn aan `platinum.fte_per_ou`.
Een volgend rapport kan dezelfde tabel lezen, zodat alle rapporten één berekening delen.

Status: gebouwd

## De vijf vragen

### Welk onderdeel ontsluit welk type bron?

| Type bron | Onderdeel | Status | Bewijs of grens |
|:---|:---|:---|:---|
| Database met toegang tot het wijzigingslog | Debezium in Kafka Connect | gebouwd | De connector `hr-source-cdc` in `deploy/docker/kafka-connect/start.sh` leest drie tabellen van de HR-bron. |
| Database zonder die toegang | dlt met een cursor op een wijzigingskolom | gebouwd | `make_resource` in `projects/hr/src/etl/ingest.py` leest alleen rijen met een nieuwere `mutatiedatum`. Een DELETE blijft onzichtbaar, en een UPDATE zonder nieuwe `mutatiedatum` ook. |
| SOAP/XML dat de bron zelf stuurt | een ontvangende Camel-route | deels gebouwd | De route `soap-contractmutatie` in `integration/camel/src/main/resources/routes/soap-contractmutatie.camel.yaml` controleert en vertaalt het bericht, en Bronze krijgt het nog niet. |
| SaaS met een API om op te halen | dlt in een Dagster-asset als alleen het lakehouse de data nodig heeft, en anders een Camel-route die naar Kafka publiceert | niet gebouwd | ADR-0012 noemt dlt-connectors voor API's en SaaS (`docs/adr/0012-dlt-alongside-dagster.md`), en de repo test er geen. |
| SaaS met een webhook of event-API | een ontvangende Camel-route, met dezelfde opbouw als SOAP | niet gebouwd | Alleen de SOAP-route bestaat. |
| Bestanden | dezelfde regel als bij een SaaS-API | niet gebouwd | De landing zone van ADR-0004 (`docs/adr/0004-data-organization-and-ingestion.md`) bestaat niet. |

De demobron is Postgres, en een echt HR-systeem kan er anders uitzien.
`docs/reference/hr-model.md` beschrijft HR2Day als SaaS met een REST-API en een event-API.
Het bestand noemt geen toegang tot het databaselog, en zonder die toegang valt Debezium af.
De Debezium-stroom van de demo is daarom geen bewijs voor een koppeling met HR2Day.
Beide onderdelen voor een database zijn gebouwd.
Voor SOAP is het deel tot en met Kafka gebouwd.
Voor SaaS en bestanden is niets gebouwd.

Status: deels gebouwd

### Wie houdt de stand per bron bij, en wat gebeurt er na een storing?

| Schakel | Waar de stand staat | Na een storing | Status en bewijs |
|:---|:---|:---|:---|
| Bron naar Debezium | het replicatieslot `hr_cdc` in de bron, en het topic `hr-cdc.connect-offsets` | Debezium leest verder vanaf de laatste stand. Houdt het slot meer dan 1 GB WAL vast, dan vervalt het. De connector faalt dan, en de healthcheck van `srdp-kafka-connect` wordt `unhealthy`. Een beheerder herstelt dat met de hand. Hij verwijdert het slot en start de stack opnieuw, en daarna maakt Debezium een nieuw slot en een nieuwe snapshot. Een rij die tijdens de storing verdween, krijgt geen DELETE-event en blijft in Silver, Gold en de API actueel. | De schakel is gebouwd, met handmatig herstel en zonder test daarop. Het slot en `snapshot.mode` staan in `deploy/docker/kafka-connect/start.sh`, de grens van 1 GB bij de service `hr-source` in `deploy/docker/docker-compose.hr.yml` en de healthcheck in `deploy/docker/kafka-connect/health.sh`. Het herstel staat in `docs/demo/beelink-runbook.md` onder "Een vervallen slot". |
| Kafka naar Bronze | de volgende offset per partitie in de resource-state van dlt | De volgende run leest vanaf die offset. De consumer legt zelf geen offset vast in Kafka. Een bericht dat `parse_change` niet kan lezen, stopt de run, en elke volgende run stopt op hetzelfde bericht. De fout noemt het topic, de partitie en de offset, en geen waarde uit het bericht. | De schakel is gebouwd, met `kafka_consumer` en `_change_resource` in `src/srdp/cdc.py` en de test `tests/projects/hr/etl/test_cdc_assets.py::test_second_run_appends_nothing`. De test `tests/test_cdc.py::test_run_stops_on_a_broken_message` dekt het onleesbare bericht. |
| Bron naar Bronze met dlt | de hoogste geladen `mutatiedatum` in de state van dlt | De volgende run vraagt alleen nieuwere rijen op. | De schakel is gebouwd, met `select_newer` en `make_resource` in `projects/hr/src/etl/ingest.py` en de test `tests/projects/hr/etl/test_ingest.py::test_second_run_appends_nothing`. |
| SOAP naar Kafka | Camel bewaart geen stand. | De afzender krijgt een fout en moet het bericht opnieuw sturen. Camel bevestigt pas na de schrijfactie op Kafka. Een dubbel bericht houdt dezelfde `ce_id`. Ontdubbelen door de afnemer is niet gebouwd, want er is geen afnemer. | De schakel is gebouwd tot en met Kafka, met de route `soap-contractmutatie` in `integration/camel/src/main/resources/routes/soap-contractmutatie.camel.yaml` en de test `integration/camel/src/test/java/org/example/integration/soap/SoapRouteTest.java::kafkaFailureHasNoDeadLetter`. De tests `test_t8_resend_gives_two_events_one_id` en `test_t9_kafka_down_gives_server_fault` in `tests/integration/test_soap_contractmutatie.py` dekken het dubbele bericht en de uitval van Kafka, en draaien alleen tegen een stack. |
| Goudevent naar de listener | de offset van de consumer group `gold-event-listener` in Kafka | De listener haalt gemiste events in, zolang het topic ze bewaart. Het topic bewaart ze zeven dagen of tot 64 MiB. | De schakel is gebouwd, met `kafka_consumer` en `handle_message` in `src/srdp/events/listener.py` en het topic `srdp.gold.materialized` in `deploy/docker/kafka-init.sh`. De test `tests/events/test_listener.py::test_consumer_config_uses_listener_group` laat zien dat de listener de groep gebruikt en zelf de offset vastlegt. |
| Goudevent naar CSV | het watermerk in `uc3_watermark` en een leverrij per goudevent in `uc3_delivery`, in de database `uc3`, en de offset van de groep `uc3-hr-csv-delivery` in Kafka | Camel probeert de levering vijf keer, en zet het goudevent daarna op de dead-letter-topic `srdp.uc3.dlt`. Een fout in de configuratie gaat zonder nieuwe poging naar die topic. De route `uc3-replay` levert het goudevent later opnieuw, en slaat het over als het watermerk al verder staat. | De schakel is gebouwd, met de route `uc3-gold-event` in `integration/uc3/src/main/resources/routes/gold-event.camel.yaml`, de route `uc3-replay` in `integration/uc3/src/main/resources/routes/replay.camel.yaml` en `JdbcDeliveryStore` in `integration/uc3/src/main/java/org/example/integration/uc3/JdbcDeliveryStore.java`. De tests `integration/uc3/src/test/java/org/example/integration/uc3/Uc3RouteTest.java::sftpFailureGoesToDltAfterRetries` en `integration/uc3/src/test/java/org/example/integration/uc3/ReplayRouteTest.java::replayDeliversWithReplayFlag` dekken de pogingen en de replay. De test `test_outage_replays_once` in `tests/integration/test_uc3_replay.py` dekt de uitval van de ontvanger en de replay, en draait alleen tegen een stack. |

De CDC-topics bewaren hun berichten zonder tijdslimiet, met `cleanup.policy=delete` en `retention.ms=-1` in `deploy/docker/kafka-init.sh`.
Die bewaartijd is een voorwaarde voor het herstel, want de lezer begint bij het oudste bericht als zijn offset niet meer bestaat (`KafkaChangeReader.read` in `src/srdp/cdc.py`).
Met een kortere bewaartijd kan een lange storing dus stil berichten kosten.
Met `compact` bewaart Kafka alleen het laatste bericht per sleutel, en dan is Bronze niet meer uit de topics te herbouwen.
Elke schakel op `main` houdt haar stand bij, ook de levering naar CSV.
Het herstel na een vervallen slot is handwerk zonder test.
De schakel van SOAP stopt bij Kafka, omdat er geen afnemer is die op `ce_id` ontdubbelt.

Status: deels gebouwd

### Hoe gaat één wijziging naar Bronze en naar de servicebus?

De ontsluitingslaag leest de bron één keer en publiceert op Kafka.
Bronze en elke andere afnemer lezen daarna het topic, elk met een eigen stand.
Een extra afnemer belast de bron dus niet.
Alle afnemers krijgen hetzelfde bericht, elk in hun eigen tempo.

| Onderdeel | Status | Bewijs |
|:---|:---|:---|
| Eén lezer op de bron in pad D | gebouwd | In pad D bestaan de assets `bronze.hr_<tabel>` van dlt niet. `_build_definitions` in `projects/hr/src/etl/definitions.py` kiest het pad, en `tests/projects/hr/etl/test_definitions.py::test_pad_d_holds_its_own_route` laat de assets van pad D zien. |
| Bronze leest het topic en Dagster blijft de enige schrijver | gebouwd | Het asset `hr_cdc_bronze` uit `_make_bronze` in `src/srdp/cdc.py` laadt het topic naar Bronze en draait in Dagster. De test `tests/projects/hr/etl/test_cdc_assets.py::test_run_loads_insert_update_delete` laat zien dat het asset een INSERT, een UPDATE en een DELETE in Bronze zet. |
| Een tweede afnemer op een CDC-topic | niet gebouwd | Alleen `cdc-reader` in de groep `hr-cdc-bronze` heeft leesrecht, naast Kafka Connect en de beheerder, volgens de ACL's in `deploy/docker/kafka-init.sh`. |
| Een signaal op de servicebus na verwerking in Gold | gebouwd | Het event heeft zes velden over de tabel en de run, en bevat geen rijen (`GoldMaterializedEvent` in `src/srdp/events/model.py`). |
| Een bericht van Camel naar Bronze | niet gebouwd | Geen asset leest `srdp.hr.contract.changed`. |

De wijziging van een databasebron gaat in de demo dus één keer naar Kafka, en van daar alleen naar Bronze.
De servicebus krijgt pas na de ketenrun een signaal.

Het ontwerp voor inkomende berichten van Camel is een landing-topic per bron.
Camel schrijft daar het ontvangen bericht, en Dagster laadt het naar Bronze.
Zo blijft Dagster de enige schrijver.
De milestone verbiedt schrijfrechten op Bronze voor wat zij de integratielaag noemt, en noemt het landing-topic als nog niet vastgelegd.
Het topic `srdp.hr.contract.changed` is daar niet geschikt voor, omdat het de vertaalde vorm bevat en berichten hooguit zeven dagen bewaart (`deploy/docker/kafka-init.sh`).

Een CDC-topic bevat de tabelvorm van de bron.
Een afnemer van de servicebus hoort een canoniek bericht te krijgen, zodat een wijziging in de brontabel hem niet raakt.
Dat vraagt een vertalende Camel-route tussen het CDC-topic en een canoniek topic, en die is niet gebouwd.

Status: deels gebouwd

### Hoort batch-ingestie met dlt bij de ontsluitingslaag of bij het lakehouse?

dlt heeft in deze repo twee taken.

| Taak | Hoort bij | Code |
|:---|:---|:---|
| De bron uitlezen en de cursor bijhouden (pad A) | de ontsluitingslaag | `make_resource` in `projects/hr/src/etl/ingest.py` |
| Berichten van Kafka naar Bronze laden (pad D) | het lakehouse | `_change_resource` en het asset `hr_cdc_bronze` in `src/srdp/cdc.py` |

De rol bepaalt de plek in de plaat, en de plek waar de code draait bepaalt het beheer.
Beide taken draaien in Dagster, want ADR-0012 staat dlt alleen toe als bibliotheek in een Dagster-asset (`docs/adr/0012-dlt-alongside-dagster.md`).
De plaat tekent het uitlezen met dlt daarom in de ontsluitingslaag, met het bijschrift "draait in Dagster".

Uitlezen met dlt levert de data alleen aan het lakehouse.
Vraagt later ook een andere afnemer om dezelfde bron, dan verhuist het uitlezen naar een onderdeel dat op Kafka publiceert.
Zo blijft de regel gelden dat elke bron één lezer heeft.

Status: gebouwd

### Wanneer gaat een koppeling via het lakehouse, en wanneer direct?

Via het lakehouse is de standaard.
De afnemer krijgt dan gecontroleerde data met historie, en de koppeling verschijnt in de lineage van Dagster en Marquez.
De keten draait elke tien minuten met `chain_schedule` in `src/srdp/orchestration/chain.py`, dus een wijziging kan ruim tien minuten onderweg zijn.
Direct past alleen als aan de drie voorwaarden boven de [beslistabel](#beslistabel) is voldaan.

Een directe koppeling loopt ook via de ontsluitingslaag en de servicebus.
De SOAP-route laat het eerste deel zien, en een afnemer ontbreekt nog.
Een synchrone aanroep van een bron via de gateway is niet gebouwd.
De gateway kent alleen de API-app als achterliggende dienst (`UPSTREAM` en `api_definition` in `scripts/gravitee_setup.py`).
Een filter in het plan laat van die app alleen de OEAPI-paden door (`oeapi_whitelist` in hetzelfde bestand en `tests/deploy/test_gravitee_setup.py::test_plan_passes_only_oeapi_paths`).

Status: deels gebouwd

## Beslistabel

Een koppeling gaat via het lakehouse, tenzij aan alle drie deze voorwaarden is voldaan:

1. De afnemer heeft de wijziging sneller nodig dan de ketenrun haar levert.
2. Eén bericht uit één bron is genoeg, zonder historie of samenhang met andere tabellen.
3. De ontsluitingslaag kan het bericht zelf controleren, bijvoorbeeld tegen een XSD.

| Type koppeling | Stroom | Onderdeel van de ontsluitingslaag | Waarom | Status |
|:---|:---|:---|:---|:---|
| Database naar rapportage of analyse | via het lakehouse | Debezium | historie, controles en ook verwijderde rijen | gebouwd |
| Database zonder toegang tot het log | via het lakehouse | dlt op een wijzigingskolom | weinig onderdelen, en verwijderde rijen ontbreken | gebouwd |
| SaaS-API, alleen voor het lakehouse | via het lakehouse | dlt in Dagster | geen berichtenverkeer nodig | niet gebouwd |
| SaaS-API of bestand, met meer afnemers | landing-topic naar Bronze, en ook direct onder de drie voorwaarden | Camel | één lezer op de bron | niet gebouwd |
| Bestand, alleen voor het lakehouse | via het lakehouse | dlt in Dagster | een batch past bij de ketenrun | niet gebouwd |
| Webhook of event-API | landing-topic naar Bronze, en ook direct onder de drie voorwaarden | Camel | de bron stuurt zelf, en een ontvanger moet altijd klaarstaan | niet gebouwd |
| SOAP/XML van een ander systeem | landing-topic naar Bronze, en ook direct onder de drie voorwaarden | Camel | controle van XSD en handtekening bij ontvangst | deels gebouwd, tot en met het topic met het vertaalde bericht |
| Afnemer vraagt de actuele stand op | van Gold naar de API | die van de bron | gecontroleerde data, los van de bron en de analytische keten | gebouwd |
| Afnemer krijgt een bestand na een wijziging | goudevent, daarna de API en een levering | die van de bron | de afnemer hoeft niets op te vragen | gebouwd |
| Rapport of dashboard | van Platinum naar rapportage | die van de bron | één berekening voor alle rapporten | gebouwd |
| Combinatie van bronnen | via het lakehouse | per bron | de samenhang ontstaat pas in Silver en Gold | niet gebouwd, de demo heeft één bron |

## Wat niet gebouwd is

Deze lijst noemt wat niet of deels gebouwd is, wat geen test heeft en wat nog open is, met het issue als dat bestaat.

- Geen dienst leest `srdp.hr.contract.changed` als afnemer, en daarom ontdubbelt ook niemand op `ce_id`.
- Het landing-topic per bron, waarmee Dagster een ontvangen bericht van Camel naar Bronze laadt, bestaat niet.
- Een ontvangende Camel-route voor een webhook of event-API bestaat niet.
- Een ophaalroute voor een SaaS-API bestaat niet in dlt en niet in Camel.
- De landing zone van ADR-0004 voor bestanden bestaat niet.
- Een tweede afnemer op een CDC-topic heeft geen leesrecht.
- Een vertalende Camel-route van een CDC-topic naar een canoniek topic bestaat niet.
- Een synchrone aanroep van een bron via de gateway bestaat niet.
- Een koppeling die meer bronnen combineert, is niet gebouwd, omdat de demo één bron heeft.
- Het herstel na een vervallen replicatieslot is handwerk, en geen test dekt het.
- De plek van Debezium en het integratieplatform in productie is open in #105.
- Managed Kafka en Kafka Connect van OVHcloud zijn een spike in #165.
- Een schema registry voor de berichten op Kafka is getest in een spike (#166).
  De uitkomst staat in [de keuzes nu en later](keuzes-nu-en-later.md).
  De demo heeft er geen.

### Open vragen

Deze vragen blijven open, omdat ze geld, beveiliging of dataverlies raken.

- O1. Waar draaien Debezium en Kafka in productie?
  De keuze kost geld en hoort bij #105 en #165.
- O2. Mag een tweede afnemer de ruwe CDC-topics lezen?
  Dat verruimt de toegang tot alle kolommen van de HR-tabellen.
  Deze pagina beveelt een canoniek topic aan en kent geen rechten toe.
- O3. Hoe lang bewaren CDC-topics en landing-topics persoonsgegevens in productie?
  De demo bewaart synthetische berichten zonder tijdslimiet.
  Een kortere termijn gooit data weg en beperkt het herstel na een storing.
