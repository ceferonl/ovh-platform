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
| Pad A en pad D | Pad A leest de bron met dlt. Pad D leest haar met Debezium en Kafka. De variabele `HR_CDC_BOOTSTRAP_SERVERS` kiest het pad in `_build_definitions` van `projects/hhs-hr/src/etl/definitions.py`. |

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
| Debezium en Kafka Connect | ontsluitingslaag | team integratieplatform | service `kafka-connect` in `deploy/docker/docker-compose.pad-d.yml` |
| Ontvangende Camel-routes | ontsluitingslaag | team integratieplatform | service `camel` in `deploy/docker/docker-compose.pad-d.yml` |
| Uitlezen met dlt | ontsluitingslaag, met uitvoering in Dagster | team dataplatform, volgens de regels van de laag | `make_hr_assets` in `projects/hhs-hr/src/etl/ingest.py` |
| Kafka, gateway en leverende Camel-routes | integratieplatform | team integratieplatform | broker `kafka` in `deploy/docker/docker-compose.hhs.yml`, gateway `gravitee-gateway` in `deploy/docker/docker-compose.pad-d.yml`, levering in PR #216 |
| Laden van Kafka naar Bronze | lakehouse | team dataplatform | asset `hr_cdc_bronze` in `projects/hhs-hr/src/etl/cdc.py` |
| Replicatierol, publicatie en leesrechten in de bron | bron | eigenaar van de bron, op verzoek van het team integratieplatform | `deploy/docker/hhs-cdc-source.sql` |

Het topic is de grens tussen de twee teams.
Het team integratieplatform staat in voor de berichten op het topic, en het team dataplatform voor alles wat er vanaf Bronze mee gebeurt.
Een instelling zonder integratieplatform kan beginnen met dlt in Dagster, en valt dan onder de derde rij.

De demo kent geen teams.
Alle onderdelen staan in één repo en draaien in één Compose-stack, dus de demo bewijst deze verdeling niet.
Het ontwerp van #104 geeft de integratielaag in productie een eigen cluster per omgeving, en dat past bij deze verdeling.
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
  bus_kafka -.-> out_camel
  gw_gravitee -.-> out_camel
  out_camel -.-> dst_sftp
  lh_platinum --> rpt_report
```

- Een doorgetrokken lijn is gebouwd en staat op `main`.
- Een gestreepte lijn is niet gebouwd. De levering met Camel staat in PR #216 van #98, en haar lijnen blijven gestreept tot die pull request op `main` staat.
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
De connector `hr-source-cdc` in `deploy/docker/hhs-kafka-connect/start.sh` leest drie tabellen, en elke tabel krijgt een eigen topic `hr-cdc.public.<tabel>`.
Het asset `hr_cdc_bronze` in `projects/hhs-hr/src/etl/cdc.py` laadt de topics met dlt naar Bronze, en bewaart de volgende offset per partitie in de resource-state van dlt.
De test `tests/projects/hhs_hr/etl/test_cdc_assets.py::test_run_loads_insert_update_delete` laat zien dat een INSERT, een UPDATE en een DELETE in Bronze komen.
Silver maakt van de wijzigingen versies per rij in `projects/hhs-hr/src/etl/cdc_silver.py`, en zet een rij die een regel schendt in de quarantaine.
Gold sluit een verwijderde medewerker en zijn contract af, en de ODS verliest zijn rij (`tests/projects/hhs_hr/etl/test_cdc_chain.py::test_delete_closes_employee_everywhere`).
In pad A leest `make_resource` in `projects/hhs-hr/src/etl/ingest.py` alleen rijen met een nieuwere `mutatiedatum`, en dlt bewaart de hoogste geladen waarde.
De test `tests/projects/hhs_hr/etl/test_ingest.py::test_second_run_appends_nothing` laat zien dat een tweede run zonder wijziging niets toevoegt.
Pad A ziet geen DELETE, en ook geen UPDATE die `mutatiedatum` gelijk laat.
Pad A en pad D draaien nooit tegelijk, omdat `HR_CDC_BOOTSTRAP_SERVERS` in `_build_definitions` van `projects/hhs-hr/src/etl/definitions.py` er één kiest.
In pad D bestaan de Bronze-assets van pad A daarom niet (`tests/projects/hhs_hr/etl/test_definitions.py::test_pad_d_holds_its_own_route`).
De keten draait elke tien minuten met `hhs_hr_chain_schedule` in `projects/hhs-hr/src/etl/orchestration.py`.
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
Eerst controleert CXF de grootte, het tijdstempel en de handtekening, met de instellingen in `integration/camel/src/main/java/nl/hhs/integration/soap/SoapEndpointConfiguration.java`.
Daarna controleert de route het bericht tegen de XSD en vertaalt zij het met XSLT naar een CloudEvent.
Camel schrijft het CloudEvent op `srdp.hr.contract.changed`, en bevestigt pas daarna de ontvangst aan de afzender.
Een afgekeurd bericht gaat met een reden zoals `xsd_invalid` of `signature_invalid` naar `srdp.hr.contract.changed.dlt`.
De test `integration/camel/src/test/java/nl/hhs/integration/soap/SoapRouteTest.java::validPublishesOneCloudEvent` dekt de geslaagde stroom.
Valt Kafka uit, dan krijgt de afzender een fout en komt er niets op de dead-letter-topic (`kafkaFailureHasNoDeadLetter` in hetzelfde bestand).
Camel bewaart geen stand, dus de afzender stuurt het bericht na een fout opnieuw, en een dubbel bericht houdt dezelfde `ce_id`.
Geen dienst leest `srdp.hr.contract.changed` als afnemer, en alleen `camel-soap` mag erop schrijven volgens de ACL's in `deploy/docker/hhs-kafka-init.sh`.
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
    lh_sensor["sensor hhs_hr_gold_event_sensor"]
  end
  ods_ods[("ODS")]
  api_oeapi["OEAPI-router"]
  gw_gravitee["Gravitee"]
  bus_gold[["srdp.gold.materialized"]]
  out_camel["levering (Camel), PR #216"]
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
  bus_gold -.-> out_camel
  gw_gravitee -.-> out_camel
  out_camel -.-> dst_sftp
```

Het asset `gold_ods` uit `make_gold_ods_asset` in `projects/hhs-hr/src/etl/gold_ods.py` zet de actuele rijen van Gold in één transactie in de ODS.
Zijn check `ods_matches_gold` vergelijkt de ODS daarna met Gold (`tests/projects/hhs_hr/etl/test_gold_ods.py::test_gold_ods_projects_and_checks`).
De OEAPI-router uit `build_router` in `projects/hhs-hr/src/api/oeapi.py` leest de ODS en geeft de routes `/persons` en `/organisations`.
De test `tests/projects/hhs_hr/api/test_ods.py::test_router_reads_with_reader_role` laat zien dat de router de ODS met de leesrol leest.
Gravitee geeft de router een JWT-plan en een limiet per minuut, en kent alleen de router als achterliggende dienst (`api_definition` en `jwt_plan` in `scripts/gravitee_setup.py`).
De test `tests/deploy/test_gravitee_setup.py::test_plan_passes_only_oeapi_paths` laat zien dat het plan alleen de OEAPI-paden doorlaat.
Gravitee draait in de overlay `deploy/docker/docker-compose.pad-d.yml`.
Na een geslaagde run publiceert de sensor uit `make_gold_event_sensor` in `projects/hhs-hr/src/etl/event_sensor.py` één goudevent per Gold-tabel op `srdp.gold.materialized`.
Het event heeft zes velden over de tabel en de run, en bevat geen rijen (`GoldMaterializedEvent` in `projects/hhs-hr/src/etl/events.py`).
De test `tests/projects/hhs_hr/etl/test_event_sensor.py::test_sensor_publishes_one_event_per_gold` dekt de sensor.
De listener `handle_message` in `projects/hhs-hr/src/etl/event_listener.py` logt elk event en legt daarna de offset vast in de groep `gold-event-listener`.
De levering die na een goudevent de API leest en een CSV op SFTP zet, staat alleen in PR #216 van #98.

Status: deels gebouwd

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

Het asset `platinum_fte_per_ou` in `projects/hhs-hr/src/etl/platinum.py` berekent uit Gold per organisatie-eenheid het aantal medewerkers en de fte, opgeteld langs de hiërarchie.
Het HR-rapport in `projects/hhs-hr/src/report/app.py` leest die tabel met `load_report` uit `projects/hhs-hr/src/report/data.py`.
Het rapport leest DuckLake met de leesrol `ducklake_reader`.
De vorige stand komt uit DuckLake time travel, met `previous_differing` in hetzelfde bestand, en het rapport toont het verschil met die stand.
De test `tests/projects/hhs_hr/report/test_data_ducklake.py::test_report_equals_platinum` laat zien dat de kolommen van het rapport gelijk zijn aan `platinum.fte_per_ou`.
Een volgend rapport kan dezelfde tabel lezen, zodat alle rapporten één berekening delen.

Status: gebouwd

## De vijf vragen

Volgt.

## Beslistabel

Volgt.

## Wat niet gebouwd is

Volgt.
