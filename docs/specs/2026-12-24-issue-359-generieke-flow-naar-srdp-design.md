# Ontwerp: generieke flow uit projects/hr naar src/srdp (#359)

Status: goedgekeurd door de maintainer op 2026-12-24.
Issue: #359, milestone "Generiek platform: namen en structuur zonder hhs".
Bouwt voort op sectie 4.3 van [het ontwerp van de generieke namen](2026-12-24-generieke-namen-design.md).
Regelnummers gelden voor commit `f072255b`.
Bestandsnamen zonder map staan in `projects/hr/src/etl/`.
Deze spec bevat geen implementatie en geen plan.

## 1. Doel en waarom

`projects/hr` bevat naast HR-logica ook de generieke flow van het platform.
Wie een tweede domein wil toevoegen, zoals onderwijsdata, moet die flow nu kopiëren.
Na dit werk krijgt dat domein een eigen map `projects/education` naast `projects/hr`, en gebruiken beide dezelfde code in `src/srdp/`.

De toets van de maintainer geldt per bestand.
Als een tweede domein in hetzelfde bestand zou komen, is het bestand generiek en hoort het in `src/srdp/`.
Als het domein er een eigen versie naast zet, hoort het bestand in `projects/hr`.

## 2. Afbakening

### 2.1 Doelen

- `src/srdp/` bevat CDC, events, lineage, OpenMetadata, orchestration, freshness, de ODS, de leveringsketen van UC3 en de OEAPI-laag.
- `projects/hr` bevat HR-assets, HR-regels, HR-contracten, de seed, het HR-dashboard, de HR-mapping naar OEAPI en de aanroepen die de generieke code met HR-waarden vullen.
- De OEAPI-app en haar image staan in `projects/oeapi`.
- Geen generieke sensor, job of schedule draagt nog een `hr_`-naam.

### 2.2 Buiten deze spec

- Een tweede domein. De structuur maakt het mogelijk, en de bouw valt buiten de milestone.
- Personen of organisaties uit meer dan één domein samen op `/persons` of `/organisations`. Dat vraagt sortering en paginering over bronnen heen, en dat is nieuw gedrag.
- Een rol per domein in de OEAPI-API. Elke route vraagt nu `hr-reader` (`projects/hr/src/api/auth.py:15`), en dat blijft zo.
- De splitsing van lakehouse en integratielaag in Compose (#360).
- Het image van de dienst `gold-event-listener`. Die dienst draait nu op het HR-image (`deploy/docker/docker-compose.platform.yml:125-130`), en dat blijft zo tot #360 de dienst verplaatst.
- Een hernoeming van omgevingsvariabelen, Kafka-topics, consumer groups, dlt-pipelines, asset keys en de `uc3_*`-sensoren (sectie 6.2).
- Historische specs, onderzoeksverslagen en ADR's. Die worden niet herschreven.

### 2.3 Wat dit werk mislukt maakt

- De keten gedraagt zich na de verhuizing anders, bijvoorbeeld met andere rijen, assets, checks of API-antwoorden.
- `src/srdp/` importeert iets uit `projects/`, of kent nog een HR-tabel.
- UC3-leveringen verschijnen dubbel in Dagster, omdat een sensorcursor verloren ging.
- De generieke laag groeit uit tot een framework met functies die HR niet gebruikt.

## 3. Huidige situatie

De generieke code zit op deze plekken vast aan HR.

| Plek | Vaste HR-waarde |
|---|---|
| `cdc.py:19-31` | imports uit `etl.ingest`, `etl.silver` en `seed`, de topic-prefix `hr-cdc.public`, de consumer group en de sleutels per tabel |
| `freshness.py:10-11` | de lijst van gold- en platinum-assets |
| `events.py:26` | `EVENT_SOURCE = "/srdp/hr"` |
| `orchestration_check.py:20` | `CODE_LOCATION_NAME = "hr"` |
| `lineage_check.py`, `openmetadata_check.py` | `main()` laadt `etl.definitions` op naam |
| `openmetadata_setup.py:24-34` | de service `hr_source`, de database `hr` en de tabellen van `seed.source` |
| `openmetadata_check.py` | `PLATINUM_FQN`, de tabel `platinum.fte_per_ou` |
| `uc3.py:18-23` | het topic, het onderwerp van het event, de asset keys, `/persons` en `/upload/hr` |
| `uc3_check.py:25` | het beginpunt `gold.hr_employee` |
| `projects/hr/src/api/oeapi.py:38-64` | SQL op `hr_employee`, `hr_contract` en `hr_organisation`, in hetzelfde bestand als de routes |

Vijf feiten bepalen het ontwerp.

- `definitions.py` gebruikt al factory-functies met settings als argument, zoals `make_cdc_assets`, `make_lineage_sensor` en `make_gold_event_sensor`.
- Een run-status-sensor volgt standaard alleen de runs van zijn eigen codelocatie (`monitor_all_code_locations=False` in de geïnstalleerde Dagster). Twee codelocaties kunnen dus dezelfde sensornaam gebruiken.
- De schedule zoekt een actieve run alleen op jobnaam (`orchestration.py:44-45`), en `orchestration_check.py:27-32` zoekt een geslaagde run alleen op de naam van de schedule. Zonder `hr_` in de naam ziet elk domein daar ook de runs van een ander domein. Sectie 6.1 lost dat op.
- `hr_chain_job` selecteert alle assets van de codelocatie behalve de freshness checks (`orchestration.py:23-25`). De job kent dus geen HR.
- `ty` slaat `projects/` over (`pyproject.toml`, `[tool.ty.src]`). Verhuisde code wordt daarom voor het eerst op types gecontroleerd.

## 4. Indeling per module

### 4.1 Uit `projects/hr/src/etl/`

| Module | Bestemming | Wat bij HR blijft |
|---|---|---|
| `cdc.py` | `srdp/cdc.py` | tabellen met hun sleutels, topic-prefix, consumer group, pipelinenaam, tabelprefix `hr_cdc` en de prefix `HR_CDC_` van de settings |
| `events.py` | `srdp/events/model.py` | de waarde `/srdp/hr` voor `ce_source` |
| `event_sensor.py` | `srdp/events/sensor.py` | niets |
| `event_listener.py` | `srdp/events/listener.py` | niets |
| `event_access_check.py` | `srdp/events/access_check.py` | niets |
| `freshness.py` | `srdp/orchestration/freshness.py` | de lijst van te bewaken assets |
| `orchestration.py` | `srdp/orchestration/chain.py` | de naam van de codelocatie |
| `orchestration_check.py` | `srdp/orchestration/check.py` | de naam van de codelocatie |
| `uc3_stack.py` | `srdp/orchestration/control.py` | de naam van de codelocatie |
| `lineage.py` | `srdp/lineage/sensor.py`, en `passthrough_lineage` naar `srdp/lineage/columns.py` | niets |
| `lineage_check.py` | `srdp/lineage/check.py` | de definitions |
| `openmetadata.py` | `srdp/openmetadata/client.py` en `srdp/openmetadata/sensor.py` | niets |
| `openmetadata_setup.py` | `srdp/openmetadata/setup.py` | de beschrijving van de bron: service, database, schema, tabellen, DSN en de bronze-tabel per brontabel |
| `openmetadata_check.py` | `srdp/openmetadata/check.py` | de definitions, dezelfde bronbeschrijving en de tabel waarvan de lineage gecontroleerd wordt |
| `ods.py` | `srdp/ods/tables.py` | niets |
| `gold_ods.py` | `OdsIOManager`, `ODS_IO_MANAGER_KEY` en `ods_check` naar `srdp/ods/assets.py` | het asset `gold_ods`, de drie tabellen en hun kolommen |
| `uc3.py` | `srdp/delivery/model.py` | de asset keys, dataset-namen, sensornamen, het topic, het onderwerp van het event, de consumer group en het metadata-voorvoegsel `uc3` |
| `uc3_delivery_sensor.py` | `srdp/delivery/delivery_sensor.py` | niets, de waarden komen uit de rij van `uc3.py` |
| `uc3_lineage_sensor.py` | `srdp/delivery/lineage_sensor.py` | niets, de waarden komen uit de rij van `uc3.py` |
| `uc3_check.py` | `srdp/delivery/check.py` | de gold-node en de SFTP-dataset |
| `quarantine.py` | `quarantine_rows`, `rejected_check` en `make_quarantine_asset` naar `srdp/quarantine.py` | de drie HR-entiteiten en hun tabelnamen |
| `ingest.py` | `ducklake_destination`, `DltBronzeIOManager`, `BRONZE_DATASET` en `BRONZE_IO_MANAGER_KEY` naar `srdp/io/dlt_ducklake.py` | de extractie uit de HR-bron |
| `silver.py` | de laagnamen, `DELETED_AT_COLUMN`, `DUCKLAKE_IO_MANAGER_KEY`, `first_failed_rule` en `latest_versions` naar `srdp/layers.py`, `SUPERSEDED_COLUMN` en `REJECTED_COUNT_KEY` naar `srdp/quarantine.py` | alle HR-regels en HR-assets |
| `gold.py` | `GOLD_SCHEMA` en `current_rows` naar `srdp/layers.py`, `watermark_metadata` naar `srdp/events/watermark.py` | alle HR-assets |
| `rules.py` | `stable_uuid` naar `srdp/oeapi/identifiers.py` | de rest, in `projects/hr/src/hr_model/rules.py` (sectie 4.3) |
| `definitions.py`, `cdc_silver.py`, `platinum.py`, `platinum_columns.py` | blijven | alles |

De laatste vijf rijen met een gesplitst bestand staan hier om twee redenen.
De generieke CDC-code importeert `ducklake_destination`, `latest_versions` en de laagnamen, en `src/srdp/` mag niet uit `projects/` importeren.
De quarantaine en het watermerk horen bij het contract van de flow, en een tweede domein zou ze anders kopiëren.
`watermark_metadata` staat in een eigen module, zodat de gold-assets geen Kafka-client importeren.

### 4.2 `seed/`, `report/` en `contracts/`

Deze mappen blijven in hun geheel bij HR.
`seed/lakehouse.py` lijkt generiek, omdat `drop_schemas` de vijf lakehouse-schema's verwijdert.
Met een tweede domein mag `hr-seed reset` juist niet de schema's van dat andere domein wissen.
De functie hoort dan alleen de `hr_`-tabellen te verwijderen, en dat is HR-logica.
Die wijziging is nieuw gedrag en komt in een eigen issue, dat de bouwer aanmaakt.

### 4.3 De OEAPI-API

| Module in `projects/hr/src/api/` | Bestemming |
|---|---|
| `auth.py` | `srdp/oeapi/auth.py`, met de vereiste rol als argument van `TokenValidator` |
| `models.py` | `srdp/oeapi/models.py`, behalve `HrContract`, `CedaHr` en `PersonExt` |
| `oeapi.py` | routes, paginering en foutafhandeling naar `srdp/oeapi/router.py`, de SQL naar HR |
| `ods.py` | `srdp/ods/reader.py` |
| `mapping.py` | `projects/hr/src/hr_model/` |
| `app.py` | `projects/oeapi/src/api/app.py` |

De router vraagt zijn gegevens aan een bron.
Een bron is een `Protocol` in `srdp/oeapi/source.py`, met per resource een pagina en één item op uuid.
HR levert de implementatie, met de SQL, de contracten per medewerker en het zoeken van de sleutel bij een uuid.

```text
projects/oeapi/src/api/app.py
  |- srdp.api.main.create_app          core app, unchanged
  |- srdp.oeapi.router.build_router    routes, paging, problem responses
  |- srdp.oeapi.auth.TokenValidator    required role "hr-reader"
  `- hr_model.oeapi_source             SQL and mapping on the ODS
```

- De bron zegt zelf welke `affiliations` zij kent. Een onbekende waarde geeft nog steeds een lege pagina.
- De datum waarop een contract actief is, gaat als argument mee. De test kan die dan nog steeds vastzetten.
- Het profiel `x-ceda-hr` is van HR. Het generieke model `Person` kent alleen een veld `ext`, en HR vult het type in.
- De API-antwoorden blijven op elk veld gelijk, ook `ext`. Hoe het type van `ext` door Pydantic en FastAPI gaat, kiest de bouwer.
- FastAPI schrijft een antwoord volgens het gedeclareerde type. Met een basistype voor `ext` en een HR-subklasse als waarde wordt `ext` in het antwoord leeg, zonder fout. UC3 leest `ext["x-ceda-hr"].fte` en levert dan een CSV zonder fte.

`projects/hr/src/hr_model/` bevat wat zowel de HR-keten als de API nodig heeft: `rules.py`, de HR-modellen, de mapping en de bron.
De map importeert niets uit `etl` en geen Dagster.
De naam is uniek, omdat het API-image later de bronnen van meer dan één domein bevat.
Een pakket met de naam `etl` of `api` zou dan botsen.

Het image `srdp-oeapi-api` houdt zijn naam en zijn commando `uvicorn api.app:app`.
De Dockerfile verhuist naar `projects/oeapi/Dockerfile` en kopieert `projects/oeapi/src/api/` en `projects/hr/src/hr_model/`.

### 4.4 Commando's

De checks en de besturing hebben HR-waarden nodig, zoals de codelocatie en de definitions.
De functies in `src/srdp/` krijgen die als argument en laden zelf geen module op naam.
`projects/hr/src/etl/cli.py` wordt het ene beginpunt met die waarden.

| Nu | Nieuw |
|---|---|
| `-m etl.orchestration_check` | `-m etl.cli check-orchestration` |
| `-m etl.lineage_check` | `-m etl.cli check-lineage` |
| `-m etl.openmetadata_setup` | `-m etl.cli openmetadata-setup` |
| `-m etl.openmetadata_check` | `-m etl.cli check-openmetadata` |
| `-m etl.uc3_check [deliveries <ce_id>]` | `-m etl.cli check-uc3 [deliveries <ce_id>]` |
| `-m etl.uc3_stack schedule on\|off`, `chain` | `-m etl.cli schedule on\|off`, `chain` |
| `-m etl.event_listener` | `-m srdp.events.listener` |
| `-m etl.event_access_check` | `-m srdp.events.access_check` |
| `-m seed`, `-m etl.definitions` | ongewijzigd |

De Justfile-recepten houden hun naam, hun argumenten, hun uitvoer en hun exitcodes.

## 5. Aanpakken

Er waren drie manieren om de generieke code haar HR-waarden te geven.

1. **Factory-functies.** Elke generieke module krijgt haar waarden als argument, en `projects/hr` roept haar aan. Dit patroon bestaat al. Elk domein schrijft daardoor zelf een `definitions.py` van enige lengte.
2. **Eén domeinobject.** `projects/hr` vult een `Domain(...)`, en `src/srdp/` bouwt daar alle definitions uit. Een tweede domein is dan kort. Het object wordt wel ontworpen op één gebruiker, en elke afwijking van een domein vraagt een nieuwe optie.
3. **Alleen modules zonder HR-imports verhuizen.** Dat is de kleinste wijziging. CDC en freshness blijven dan in `projects/hr`, en het tweede acceptatiecriterium wordt niet gehaald.

De maintainer koos op 2026-12-24 voor aanpak 1, "voor nu".
Aanpak 2 blijft mogelijk als een tweede domein laat zien welke waarden echt verschillen.
Deze spec bouwt er niets voor.

## 6. Namen

### 6.1 Wat verandert

| Nu | Nieuw |
|---|---|
| `hr_chain_job` | `chain_job` |
| `hr_chain_schedule` | `chain_schedule` |
| `hr_run_success_sensor` | `run_success_sensor` |
| `hr_run_failure_sensor` | `run_failure_sensor` |
| `hr_freshness_sensor` | `freshness_sensor` |
| `hr_openlineage_sensor` | `openlineage_sensor` |
| `hr_openmetadata_sensor` | `openmetadata_sensor` |
| `hr_gold_event_sensor` | `gold_event_sensor` |
| Kafka `client.id` `hr-gold-event-sensor` | `gold-event-sensor` |

Dagster toont de codelocatie `hr` bij elke job en sensor, dus het domein blijft zichtbaar.
Het veld `job_name` in een gold-event wordt `chain_job`.

De schedule en `check-orchestration` filteren vanaf PR 3 ook op de codelocatie, met de run-tag `.dagster/repository`.
`e2e/stack.py` gebruikt dat filter al (`_location_filter`).
Een lopende ketenrun van onderwijsdata houdt de HR-schedule dan niet tegen.
Met één domein verandert er niets.

### 6.2 Wat blijft

| Naam | Reden |
|---|---|
| `uc3_delivery_sensor` | De cursor is een Kafka-offset. Zonder cursor leest de sensor het topic vanaf het begin (`uc3_delivery_sensor.py`, `OFFSET_BEGINNING`) en meldt hij elke levering opnieuw. |
| `uc3_lineage_sensor` | De cursor is het laatste `storage_id`. Zonder cursor stuurt de sensor alle lineage opnieuw. |
| metadata `uc3/*`, topic `srdp.uc3.delivered`, onderwerp `uc3/hr_csv_delivery` | De Java-route schrijft het onderwerp (`integration/uc3/.../DeliveryEvent.java:17`), en de historie bevat de metadata. |
| `hr_bronze`, `hr_cdc_bronze`, `hr_cdc_<tabel>`, pipelines `hr_ingest` en `hr_cdc` | HR-data, met de dlt-cursor als staat. |
| topics `hr-cdc.*`, group `hr-cdc-bronze` | HR-data, met een ACL in `deploy/docker/kafka-init.sh:55`. |
| `HR_CDC_*`, `HR_SOURCE_*`, `UC3_*`, `GOLD_EVENTS_*`, `ODS_PG_*`, `OEAPI_*` | Bestaande configuratie van Compose en de chart. |
| asset keys `gold_ods` en `oeapi/oeapi_persons` | De materialisatiegeschiedenis hangt eraan. Een tweede domein kiest eigen keys. |

## 7. Uitvoering in drie PR's

| PR | Inhoud | Bewijs |
|---|---|---|
| 1 | De ETL-modules, UC3 en de commando's naar `src/srdp/`. De oude job- en sensornamen gaan nog mee. | De definitions zijn voor en na gelijk (sectie 8.1) |
| 2 | De OEAPI-laag naar `src/srdp/oeapi/`, de app naar `projects/oeapi` en de HR-kant naar `hr_model/`. | De antwoorden van de API zijn voor en na gelijk (sectie 8.2) |
| 3 | De namen van sectie 6.1, met de docs, de tests en de spike die ze noemen. | Alleen de namen en het filter van sectie 6.1 verschillen |

De namen gaan als laatste, omdat alleen die PR staat in Dagster raakt.
PR 1 en 2 krijgen `Refs #359`.

Bij elke PR gaan de verwijzingen mee: Compose, de Justfile, de Dockerfiles, `platform-release.yml`, `ci.yml`, `pyproject.toml`, `e2e/`, `docs/security.md`, `docs/reference/`, `docs/demo/`, `docs/06-deployment.md` en `DEMO-CHANGES.md`.
De spikes in `spikes/` en hun tests in `tests/spikes/` importeren ook verhuisde modules, zoals `etl.cdc`, `etl.ods` en `etl.openmetadata`.
Elke PR past die imports aan, zodat de spikes blijven draaien.
Twee plekken vallen buiten elke test: `projects/hr/probes/dlt_ducklake.py` importeert `ducklake_destination` (PR 1), en `spikes/entra-groepen/run.py:32` heeft na PR 2 ook `projects/oeapi/src` op zijn `PYTHON_PATH` nodig.
De regels van `.gitleaksignore` over `uc3_lineage_sensor.py` blijven staan, omdat ze naar oude commits wijzen.
Een verhuisde importregel kan een nieuwe melding geven. De bouwer beoordeelt die en voegt alleen een regel toe als het vals alarm is.

### 7.1 Uitrol van PR 3 op de Beelink

Een nieuwe naam is voor Dagster een nieuwe sensor of schedule.
`chain_schedule` kijkt bovendien alleen naar actieve runs van `chain_job`, en ziet een lopende run van `hr_chain_job` niet.
Twee ketenruns tegelijk schrijven via dezelfde dlt-pipeline.

`beelink-run` weigert zonder een geslaagde `beelink-up` vanuit dezelfde worktree (`scripts/beelink_stack.py`, `_require_deployed`).
De hele uitrol gebeurt daarom vanuit één worktree.

1. Zet de worktree op de commit vlak voor PR 3, en rol die uit met `just beelink-up`.
2. Zet `hr_chain_schedule` uit met `just beelink-run uc3-schedule off`.
3. Wacht tot geen run meer actief is.
4. Wacht tot `hr_gold_event_sensor` en `hr_openlineage_sensor` een tick hebben na het einde van de laatste run. Een nieuwe run-status-sensor begint bij het laatste event en slaat alles daarvoor over.
5. Zet de worktree op de commit met PR 3, en rol uit met `just beelink-up`.
6. Controleer dat `chain_schedule` aan staat, want de standaardstatus is `RUNNING`.
7. Controleer met `just beelink-run check-orchestration` dat de nieuwe schedule en sensoren ticks hebben.

Na een rollback naar de oude namen staat `hr_chain_schedule` nog uit, omdat stap 2 die stand in Dagster bewaart.
Zet hem dan weer aan met `just beelink-run uc3-schedule on`.

De run-geschiedenis onder de oude jobnaam blijft in Dagster staan.
De assets houden hun geschiedenis, omdat de asset keys niet veranderen.

### 7.2 Clusters op OVHcloud

De clusters draaien gepinde images en merken niets van een merge.
De eerste release met PR 3 brengt de nieuwe namen wel naar het cluster.
Een run heeft daar een eigen pod (`K8sRunLauncher`), los van de codelocatie.
Een lopende `hr_chain_job` kan dan doorlopen na de upgrade, terwijl `chain_schedule` een tweede keten start.
Beide pods laden dan dezelfde bronrijen in bronze.
Voor die release gelden daarom dezelfde stappen als in sectie 7.1: schedule uit, wachten tot geen run actief is en de sensoren bij zijn, upgraden en controleren.
Het uitzetten gebeurt in de Dagster-UI, omdat `beelink-run` alleen op de Beelink werkt.
`docs/06-deployment.md` krijgt deze stappen in PR 3.

Het recept `prod-hr-chain` voert in de pod `from etl.uc3_stack import main` uit (`Justfile:3024`).
`just testset <domain> <profile> kubernetes` roept vanuit de repo ook `etl.lineage_check` en `etl.cdc` in de pod aan, en start de ketenjob op naam.
Beide recepten werken na PR 1 pas weer met een image uit een nieuwe `platform-v*`-release, en na PR 3 opnieuw.
Eén release na PR 3 is genoeg, als niemand de recepten tussendoor nodig heeft.
De PR-bodies van PR 1 en PR 3 noemen dat.

## 8. Bewijs

### 8.1 De keten

- Een vergelijking van de definitions voor en na, voor pad A, pad D en pad D met UC3 en OpenMetadata. Zij bevat de asset keys, hun afhankelijkheden, groepen, metadata en IO managers, de checks, de jobs met hun selectie, de schedules en de sensoren met hun standaardstatus.
- De bestaande tests blijven groen. In PR 1 en 2 veranderen alleen hun plek, hun imports en de manier waarop ze een factory aanroepen. Een gewijzigde verwachte waarde wordt in de PR-body verklaard.
- `just platform-demo` slaagt op de Beelink-stack na elke PR die daar wordt uitgerold.

### 8.2 De API

- De tests van de router, de mapping en de tokencontrole slagen met dezelfde verwachte antwoorden.
- De JSON-antwoorden van de vier routes op de seed zijn voor en na PR 2 gelijk, byte voor byte.
- Een nieuwe routertest controleert `ext["x-ceda-hr"]` in het HTTP-antwoord. Nu controleert alleen `test_mapping.py` dat veld, en die test ziet het antwoord niet.
- De lijst van paden, parameters en statuscodes in het OpenAPI-document van de app is voor en na gelijk.
- De controle tegen de vastgepinde OEAPI-specificatie in `e2e/oeapi.py` slaagt.

### 8.3 De grens

- Een test controleert dat geen module in `src/srdp/` iets importeert uit `etl`, `seed`, `hr_model`, `report` of `api`.
- Een test bouwt met de factories de CDC-assets, de freshness checks, de quarantaine en de sensoren van een verzonnen domein zonder HR-tabellen. De leveringssensor verwerkt daarin één event van dat domein. Dat bewijst dat de waarden echt argumenten zijn.
- Een test controleert dat de schedule een actieve `chain_job` van een andere codelocatie negeert, en die van de eigen codelocatie niet.
- Een test controleert dat geen job, schedule of sensor in de definitions met `hr_` begint.

### 8.4 Acceptatiecriteria

| Criterium van #359 | Waar |
|---|---|
| Een spec legt per module vast waar hij komt | Sectie 4 |
| `projects/hr` bevat alleen HR | PR 1 en 2, sectie 8.3 |
| De OEAPI-API staat buiten `projects/hr` | PR 2, sectie 4.3 |
| Geen generieke sensor of job met `hr_` | PR 3, sectie 8.3 |

## 9. Risico's

- **Lopende branches.** Een branch die een verhuisde module wijzigt, krijgt conflicten. Git volgt een verhuizing alleen als de inhoud grotendeels gelijk blijft. De bouwer verplaatst daarom eerst en parametriseert daarna, in aparte commits.
- **Typecontrole.** `ty` kan fouten vinden in code die al draaide. De bouwer lost een typefout op zonder het gedrag te veranderen.
- **Extras.** De generieke modules gebruiken Kafka, dlt en OpenLineage, en die zitten in de extras `platform` en `openlineage`. `import srdp` en de images zonder die extras moeten blijven werken. Een `__init__.py` importeert daarom geen module met een extra.
- **CI-verdeling.** De tests van de verhuisde modules komen in het deel `rest` van de matrix. Elke test draait nog steeds in precies één deel, wat `tests/deploy/test_ci_matrix.py` controleert. De bouwer past de verdeling aan als één deel veel langer duurt.

## 10. Aan de bouwer

- De namen en vormen van de argumenten, binnen de regel van maximaal vier parameters. Een settingsgroep wordt een model.
- De verdeling van een verhuisd bestand over kleinere modules, als sectie 4 dat niet vastlegt.
- Hoe `CdcSettings` zijn prefix `HR_CDC_` krijgt.
- Het hulpmiddel voor de vergelijking van de definitions. Het hoeft niet in de repo te blijven.
- De plek van de tests onder `tests/`, zolang die de broncode volgt.
