# Ontwerp: spike Apache Flink van Kafka naar Iceberg (#247)

Issue: #247.
Basis: `origin/main` op `51f9c7b`.

"Code" verwijst naar een bestand in deze repo, "docs" naar een link en "gemeten" naar een controle op 2026-12-23.
"Niet geverifieerd" markeert een aanname die de spike zelf moet toetsen.

## 1. Doel

In pad D loopt CDC sinds #150 tot en met Gold als batch in Dagster, dus Gold en de API lopen een run achter de bron.
De spike meet of Flink het stuk van Kafka tot en met Silver als stream kan overnemen, met Iceberg als doel.
De uitkomst is een notitie in `docs/research/` met een advies: Flink naast de keten van #150, in plaats van die keten, of niet.

De spike slaagt ook als het antwoord "niet" is.
De spike mislukt als de notitie een advies geeft dat niet op een meting rust.

## 2. Scope

Doelen:

- Een los Compose-project met een eigen Postgres-bron, Debezium, Kafka, Flink, Lakekeeper, een lokale S3-store en Marquez.
- De actuele stand én de versies van contracten in Iceberg, met een quarantainetabel voor afgekeurde versies.
- Een automatische vergelijking van de Flink-uitkomst met de bestaande Polars-regels op dezelfde events.
- Metingen van vertraging, geheugen, state en aantal bestanden.
- Een antwoord op de zes vragen van #247, met de foutmelding waar iets faalt.

Niet-doelen:

- Geen Gold-ODS, Platinum of API, en geen overzetting van de HR-keten.
- Geen regels voor organisaties, en ook niet `person_deleted`, `organisation_not_department`, `organisation_deleted` en `cost_centre_unknown`.
- Geen Delta Lake en geen Unity Catalog (§3.1).
- Geen high availability, Kubernetes of Flink-operator.
- Geen wijziging aan `deploy/docker/`, `src/`, `projects/` of de Beelink-stack.

## 3. Feiten vooraf

### 3.1 Doelformaat en catalogus

- Spike #248 houdt Iceberg aan als doel van #247 (code, `docs/research/2026-12-23-delta-duckdb-ovhcloud.md:168`).
- Spike #249 geeft geen reden om van Lakekeeper af te wijken (code, `docs/research/2026-12-23-unity-catalog-duckdb-ovhcloud.md`, sectie "Advies").
- OVHcloud geeft Lakekeeper geen tijdelijke sleutels via STS, en DuckDB kan geen remote signing. DuckDB heeft dus een eigen S3-sleutel nodig (code, `docs/research/2026-12-22-iceberg-duckdb-ovhcloud.md`, sectie "Uitkomsten op OVHcloud").

### 3.2 Versies

| Onderdeel | Versie | Bron |
|---|---|---|
| Flink | 2.3.1 | gemeten op Maven Central en Docker Hub |
| Iceberg-connector | `iceberg-flink-runtime-2.3` 1.12.0, met `iceberg-aws-bundle` 1.12.0 | gemeten op Maven Central |
| Kafka-connector | `flink-sql-connector-kafka` 5.1.0-2.3 | gemeten op Maven Central |
| Hadoop-klassen | `hadoop-client-api` en `hadoop-client-runtime` 3.4.3 | gemeten op Maven Central; Iceberg 1.12.0 bouwt met Hadoop 3.4.3 *(eigen keuze na spec-review, r1-f4)* |
| OpenLineage | `openlineage-flink` 1.56.0 | gemeten op Maven Central |
| Kafka | 4.4.0 | code, `spikes/camel-kafka/compose.yml` |
| Debezium | 3.8.0.Final | code, `deploy/docker/hhs-kafka-connect/Dockerfile` |
| Lakekeeper | v0.15.3 | code, `docs/research/2026-12-22-iceberg-duckdb-ovhcloud/compose.yml` |
| Marquez | 0.51.1 | code, `deploy/docker/docker-compose.yml` |
| DuckDB en Polars | 2.0.0 en 2.1.0 | code, `uv.lock` |
| PyIceberg | 0.12.0 | code, `docs/research/2026-12-22-iceberg-duckdb-ovhcloud/compose.yml`. Het staat niet in `uv.lock`, dus de runner krijgt het als extra vastgepind pakket |

Flink 2.4.0 bestaat, maar Maven Central heeft er op 2026-12-23 geen `iceberg-flink-runtime` voor (gemeten).

De Iceberg-catalogus in Flink heeft Hadoop-klassen nodig, ook voor een REST-catalogus (docs, [`FlinkCatalogFactory.java`](https://github.com/apache/iceberg/blob/apache-iceberg-1.12.0/flink/v2.3/flink/src/main/java/org/apache/iceberg/flink/FlinkCatalogFactory.java)).
De jars van Iceberg bevatten die klassen niet (gemeten).
De notitie noemt deze extra afhankelijkheid als kosten.

### 3.3 Berichten uit Debezium

- Flink leest events van de Postgres-connector alleen goed met `REPLICA IDENTITY FULL`. Zonder die instelling bevat `before` geen volledige rij, en faalt `debezium-json` (docs, [Debezium-format](https://nightlies.apache.org/flink/flink-docs-master/docs/connectors/table/formats/debezium/)).
- De demo zet `REPLICA IDENTITY` nergens in `deploy/docker/hhs-cdc-source.sql`.
- De demo stuurt `numeric` als base64, met `decimal.handling.mode=precise` (code, `deploy/docker/hhs-kafka-connect/start.sh`).
- De demo stuurt een datum als aantal dagen sinds 1970 (code, `_convert` in `projects/hhs-hr/src/etl/cdc.py`).
- De demo stuurt het schema in elk bericht mee. Flink leest dat met `debezium-json.schema-include=true` (docs, zelfde pagina).
- De Kafka-connector geeft `partition` en `offset` als metadatakolommen (docs, [Kafka-connector](https://nightlies.apache.org/flink/flink-docs-master/docs/connectors/table/kafka/)).

De topics van de demo zijn dus niet zonder meer leesbaar voor `debezium-json`.
De notitie noemt de nodige wijzigingen aan de bron als kosten van een overstap.

### 3.4 Delete-bestanden

- Een upsert vanuit Flink schrijft equality deletes. Vanaf tabelversie 3 kan de sink ze na de commit omzetten naar deletion vectors (docs, [Iceberg-blog](https://iceberg.apache.org/blog/flink-convert-equality-deletes-to-deletion-vectors/)).
- DuckDB 2.0 heeft de instelling `iceberg_equality_delete_fast_filter` voor het toepassen van equality deletes (docs, [Iceberg-opties](https://duckdb.org/docs/2.0/core_extensions/iceberg/iceberg_options)). Of de uitkomst klopt op tabellen van Flink is niet geverifieerd.

- De sink schrijft in upsert-modus niets bij een `UPDATE_BEFORE`. Alleen een `DELETE` of een nieuwe waarde verwijdert de oude rij (docs, [`BaseDeltaTaskWriter.java`](https://github.com/apache/iceberg/blob/apache-iceberg-1.12.0/flink/v2.3/flink/src/main/java/org/apache/iceberg/flink/sink/BaseDeltaTaskWriter.java)).
- De sink commit na tien lege checkpoints achter elkaar toch een lege snapshot. De tabelinstelling `flink.max-continuous-empty-commits` bepaalt dat aantal (docs, [`IcebergCommitter.java`](https://github.com/apache/iceberg/blob/apache-iceberg-1.12.0/flink/v2.3/flink/src/main/java/org/apache/iceberg/flink/sink/IcebergCommitter.java)).

### 3.5 De regels van #150

- `EMPLOYMENT_ROW_RULES` bevat zeven regels op de eigen kolommen van een contract (code, `projects/hhs-hr/src/etl/silver.py:320`). De eerste overtreden regel in `EMPLOYMENT_RULE_ORDER` wint.
- De regels zijn Polars-expressies over een heel frame, dus Flink SQL kan ze niet aanroepen.
- Een contract met een onbekende persoon herstelt in de batch doordat elke run alles opnieuw uit Bronze berekent (code, `link_employments` in `projects/hhs-hr/src/etl/cdc_silver.py`, met test `test_late_person_links_contract`).
- Een verwijderde persoon blijft bekend. Die geeft `person_deleted` en geen `person_unknown` (code, `LINK_RULE_ORDER` en `with_reference_columns`).
- Silver heeft geen `valid_to`. Gold berekent die met `add_validity`, alleen over geldige versies. Een versie eindigt bij de volgende geldige versie of bij de DELETE, wat het eerst komt (code, `projects/hhs-hr/src/etl/silver.py:92` en `projects/hhs-hr/src/etl/gold.py:226`). Een afgekeurde wijziging sluit de vorige versie dus niet.
- De batch zet de wijzigingstijd op de brontijd, en minstens één microseconde na de vorige wijziging van dezelfde sleutel (code, `change_versions`).

### 3.6 Lineage

OpenLineage gebruikt bij Flink 2 een listener via `execution.job-status-changed-listeners`.
De connector moet zelf lineage aanleveren, en de documentatie noemt daarvoor alleen Kafka (docs, [OpenLineage voor Flink 2](https://openlineage.io/docs/integrations/flink/flink2)).
Of de Iceberg-sink in Marquez verschijnt, is niet geverifieerd.

## 4. Aanpakken

| Aanpak | Voordeel | Nadeel |
|---|---|---|
| 1. Flink SQL met actuele stand en versies | Toetst alles wat #150 levert, zonder eigen Java- of Python-code in Flink | De regels staan op twee plekken |
| 2. Flink SQL met alleen de actuele stand | Kleinste bouw | Zegt niets over historie, dus een advies "in plaats van" is niet te onderbouwen |
| 3. PyFlink met de Polars-regels | Eén bron voor de regels | Elke batch gaat heen en weer naar Polars, met extra geheugen voor Python-workers |

De maintainer koos aanpak 1 op 2026-12-23.
De vergelijking met Polars (§7) vangt het risico van dubbele regels in de spike op.
De notitie weegt het onderhoud van dubbele regels mee in het advies.

## 5. Opzet

De spike staat in `spikes/flink-iceberg/`, met Compose-project `srdp-flink-spike`.
Op die plek controleert `tests/deploy/test_pinning.py` elke image op een digest.

```text
hr-source (Postgres) -> Debezium -> Kafka -> Flink SQL -> Iceberg (Lakekeeper + S3)
                                                |                  |
                                                v                  v
                                             Marquez      runner (DuckDB, Dagster)
```

| Dienst | Inrichting |
|---|---|
| `hr-source` | Postgres met `wal_level=logical`, tabellen `employee` en `contract`, beide met `REPLICA IDENTITY FULL` |
| `connect` | Debezium met `decimal.handling.mode=string`, `tombstones.on.delete=false` en het schema in het bericht |
| `kafka` | Opzet van `spikes/camel-kafka/compose.yml`, met één partitie per topic |
| `jobmanager`, `taskmanager` | Een session cluster op één eigen image, `srdp-flink-spike/flink:dev`, met alle Flink-, Iceberg-, Kafka-, OpenLineage- en Hadoop-jars van §3.2, elk met een checksum. State in RocksDB, checkpoints op een gedeeld volume *(eigen keuze na spec-review, r1-f5)* |
| `lakekeeper`, `db`, `silo` | Opzet van #94. `db` bevat ook de database van Marquez |
| `marquez` | Een eigen instantie, zonder koppeling met de demo-stack |
| `runner` | Python-container met de repo alleen-lezen gemount en de versies uit `uv.lock` |

De tabellen van de bron volgen de DDL in `projects/hhs-hr/src/seed/source.py`.
Ze laten `NOT NULL` weg op de kolommen die een regel leeg moet kunnen testen, zoals `startdatum`.

Geen dienst publiceert een poort op de host.
De runner maakt alle data zelf, en die data is synthetisch.

Het `just`-recept op de host stuurt de volgorde aan.
De runner heeft losse fasen, en het recept stopt tussen of tijdens die fasen de taskmanager en leest `docker stats`.
Geen container krijgt toegang tot de socket van Podman of Docker, want die geeft ook macht over de demo-stack.

### 5.1 Toegang tot de opslag

De spike test twee varianten voor Flink, elk zonder STS.

1. **Eigen sleutel.** Flink schrijft met `S3FileIO` en een vaste sleutel uit de omgeving van de container.
2. **Remote signing.** Flink laat Lakekeeper elke aanroep tekenen en heeft geen eigen sleutel.

De rest van de spike draait op variant 1.
Variant 2 is één schrijftest, want een geslaagde test betekent dat alleen DuckDB nog een eigen sleutel nodig heeft.
De sleutel staat nooit in een SQL-bestand.

## 6. De Flink-job

De SQL-bestanden staan in `spikes/flink-iceberg/sql/`.
Alle Iceberg-tabellen staan in de namespace `hr_flink`.

### 6.1 Twee manieren van lezen

Dezelfde contracttopic krijgt twee Kafka-tabellen.

- `contract_changelog` leest met `debezium-json`. Flink ziet dan inserts, updates en deletes op de sleutel.
- `contract_event` leest met gewone `json`. Elk bericht blijft een rij, met `op`, brontijd, partitie en offset.

De eerste levert de actuele stand.
De tweede is nodig voor versies, omdat `debezium-json` een event omzet in wijzigingen en de losse gebeurtenis verdwijnt.
Personen worden als `employee_event` gelezen, ook met `json`.

### 6.2 Tabellen in Iceberg

| Tabel | Sleutel | Inhoud |
|---|---|---|
| `contract_current` | `contract_id` | Kopie van de actuele bronstand, zonder regels. Een DELETE verwijdert de rij |
| `contract_current_v3` | `contract_id` | Hetzelfde op tabelversie 3, met omzetting naar deletion vectors |
| `contract_version` | `kafka_partition`, `kafka_offset` | Elke geldige versie, met `valid_from`, `valid_to` en `deleted_at` |
| `contract_rejected` | `kafka_partition`, `kafka_offset` | Elke afgekeurde versie als bronrij, met `rejection_rule` en `superseded` |

Alle vier zijn upsert-tabellen zonder partities.

### 6.3 Versies

Een DELETE krijgt geen eigen rij en sluit de eerdere versies van dezelfde sleutel.

- `valid_from` is de brontijd van het event.
- `valid_to` is de tijd van de eerstvolgende geldige versie of van de eerstvolgende DELETE met dezelfde sleutel, wat het eerst komt, of leeg. Een afgekeurde versie telt niet mee, net als in #150.
- `deleted_at` is de tijd van de eerstvolgende DELETE met dezelfde sleutel, of leeg.
- `superseded` is waar als dezelfde sleutel een later event heeft.

De sleutel is `contract_id` zonder spaties aan het begin en eind.
Een lege sleutel heeft nooit een later event, net als in `split_latest`.

De job berekent dit met een join van de events op zichzelf, op sleutel en hogere offset, en een `MIN` per versie.
Een nieuw event werkt de vorige versie dus bij.
Ook een versie die later alsnog geldig wordt, werkt de versie ervoor bij.
De correctie van één microseconde uit #150 valt weg, en de vergelijking in §7 rondt daarom af op milliseconden.

### 6.4 Regels en quarantaine

Eén `CASE`-expressie geeft de eerste overtreden regel, in de volgorde van `EMPLOYMENT_RULE_ORDER`.
De namen van de regels zijn gelijk aan die in `silver.py`.
Daarna volgt `person_unknown`, alleen voor een versie die de zeven rijregels haalt.
Personen krijgen de drie regels van `clean_persons`: `employee_id_missing`, `surname_missing` en `status_unknown`.
Een afgekeurde persoonsversie maakt een persoon niet bekend.
De spike schrijft personen niet naar Iceberg.
Een versie zonder regel gaat naar `contract_version`, en een versie met een regel naar `contract_rejected`.

### 6.5 Een contract vóór de persoon

De job doet een gewone `LEFT JOIN` van de contractversies op de bekende personen.
Een persoon is bekend zodra er één geldige versie van is geweest, ook als de bron de persoon later verwijdert.

Komt het contract eerst, dan staat het in `contract_rejected` met `person_unknown`.
Komt de persoon daarna binnen, dan trekt Flink die uitkomst in, verwijdert de rij uit quarantaine en schrijft de versie naar `contract_version`.
Er is geen timer en geen tweede job nodig, als deze verwachting klopt.

De intrekking moet als `DELETE` bij de Iceberg-sink aankomen, want een losse `UPDATE_BEFORE` heeft daar geen effect (§3.4).
Blijft een contract in beide tabellen staan, zet dan eerst `table.exec.sink.upsert-materialize` op `FORCE` en meet de extra state *(eigen keuze na spec-review, r1-f6)*.
Pas als het dan nog misgaat, is de uitkomst "faalt".
Hetzelfde geldt voor een versie die `contract_version` moet verlaten.

De prijs is state die alle events en personen vasthoudt.
De spike zet daarom geen `table.exec.state.ttl`, meet de groei van de state en benoemt wat een TTL zou breken.

## 7. Bewijs per vraag

| Vraag | Test | Geslaagd als |
|---|---|---|
| 1. Schrijven zonder STS | Beide varianten van §5.1, lokaal en op OVHcloud | Flink commit een snapshot en DuckDB leest de rijen |
| 2. UPDATE en DELETE | Insert, update en delete op contracten, daarna lezen met DuckDB. De runner leest uit de metadata welke soort delete-bestanden er zijn | DuckDB geeft op beide tabelversies exact de bronstand, en `contract_version` is gelijk aan de uitkomst van Polars, ook na de reeks geldig, afgekeurd, geldig |
| 3. Quarantaine | Voor elk van de zeven regels één fout contract, plus één contract dat twee regels overtreedt | Regel, `superseded` en bronrij zijn gelijk aan de uitkomst van Polars |
| 4. Late persoon | Contract eerst, de quarantaine controleren, dan een persoon met een onbekende status, dan een geldige persoon | De rij blijft in quarantaine na de foute persoon, en staat na de geldige persoon alleen nog in `contract_version` |
| 5. Vertraging en geheugen | §8 | De notitie heeft gemeten waarden |
| 6. Dagster en lineage | §9 | Per onderdeel werkt, werkt met omweg of faalt |

De vergelijking met Polars gebruikt de echte functies uit `cdc_silver.py`.
De runner leest dezelfde Kafka-berichten, zet ze met `parse_change` om naar bronzen rijen en roept `cdc_persons`, `cdc_employments` en `link_employments` aan.
Daarna berekent hij `valid_to` met `add_validity` op de geldige rijen.
`parse_change` geeft geen laadkolommen, dus de runner voegt per bericht een unieke `_dlt_id` toe en één `_dlt_load_id`.
De runner zet `fte` van tekst om naar decimaal, omdat de spike een ander decimaalformaat gebruikt dan de demo.
De runner levert vaste, geldige organisaties, zodat de organisatieregels nooit afgaan.
De vergeleken data verwijdert geen persoon, omdat Polars dan `person_deleted` toepast en die regel buiten de scope valt.
Een verschil is een bevinding die in de notitie komt.

Het recept stopt daarnaast één keer de taskmanager terwijl de runner een reeks wijzigingen schrijft, en start hem weer.
Na het herstel moet de uitkomst nog gelijk zijn aan Polars, zonder dubbele of verloren versies.

PyIceberg leest de tabellen ook één keer.
Zo blijkt of een tweede lezer de delete-bestanden van Flink aankan.

## 8. Metingen

**Vertraging.** De runner schrijft vijftig losse updates, met een willekeurige pauze ertussen.
Per update meet hij de tijd van de commit in de bron tot DuckDB de nieuwe waarde leest in `contract_version`.
Die tabel is het hoofdcijfer, omdat die de weg door alle regels en joins aflegt.
De runner meet `contract_current` ernaast.
Hij vraagt DuckDB elke 200 milliseconden, en de notitie noemt dat interval als meetfout.
De notitie geeft de mediaan, het 95e percentiel en het maximum.
Flink maakt gegevens pas zichtbaar bij een checkpoint, dus de meting draait met een interval van 1 en van 10 seconden.
Ze draait lokaal en op OVHcloud.

**Volume.** De runner laadt 1.000 personen en 10.000 contractwijzigingen.
Hij meet de tijd tot de job bij is.
Hij noteert de grootte van de state in de laatste checkpoint na 2.500, 5.000 en 10.000 wijzigingen, zodat de groei zichtbaar is.

**Geheugen.** Het recept leest `docker stats` van de jobmanager en de taskmanager in rust, en elke twee seconden tijdens het volume.
De notitie geeft de waarde in rust en de hoogste waarde.
De notitie zet daar de ingestelde limieten naast.

**Bestanden.** De runner telt snapshots, databestanden en delete-bestanden na elke meting, en telt lege snapshots apart.
Een kort interval maakt veel kleine bestanden, en dat onderhoud telt mee in het advies.

## 9. Dagster en lineage

**Dagster.** De runner definieert `contract_version` als extern asset, met een sensor die de snapshots sinds de vorige keer uit Iceberg leest.
De sensor slaat een snapshot zonder toegevoegde of verwijderde bestanden over, omdat Flink ook lege snapshots schrijft (§3.4).
De sensor draait in het geheugen van de runner, met de Dagster-versie uit `uv.lock`.
De test slaagt als een nieuwe commit van Flink één gebeurtenis met snapshot-ID en rijental geeft, en een tabel met alleen lege snapshots geen gebeurtenis.

**Lineage.** De job stuurt events naar de Marquez van de spike.
De runner vraagt via de API van Marquez op welke job, invoer en uitvoer er staan.
Ontbreekt de Iceberg-uitvoer, dan beschrijft de notitie de omweg waarbij een sensor zelf een `RunEvent` maakt, zoals `projects/hhs-hr/src/etl/uc3_lineage_sensor.py` doet.
De spike bouwt die omweg niet.

## 10. Recepten, secrets en opruimen

| Recept | Werking |
|---|---|
| `just spike-flink-run local` | Begint met lege volumes, start de stack, draait alle tests en metingen en logt een `RESULT`-regel per uitkomst |
| `just spike-flink-run ovh` | Draait vraag 1, vraag 2 en de vertraging tegen OVHcloud |
| `just spike-flink-clean` | Verwijdert alleen de prefix `flink-spike/` uit de bucket van #94 |
| `just spike-flink-down` | Stopt het project en verwijdert de volumes en het secretbestand van de spike |

- Een hulprecept maakt `~/.config/srdp-hhs/flink-spike.secrets` met mode 600.
- De sleutels van de bucket komen uit `~/.config/srdp-hhs/iceberg-spike.secrets`.
- Geen recept roept `iceberg-spike-destroy` aan. De bucket blijft staan voor #163 en #164.
- Na de laatste run op OVHcloud draait `just spike-flink-clean`, en de notitie noemt de uitkomst.
- De recepten gebruiken de rootless Podman-socket, zoals `_spike_cube_docker` in de `Justfile`.

## 11. Oplevering

- `spikes/flink-iceberg/` met Compose, image, SQL en runner.
- `tests/spikes/test_flink_iceberg.py`, offline. De tests bewaken dat de regelnamen en hun volgorde in SQL gelijk zijn aan `silver.py`, en dat geen SQL-bestand een sleutel bevat.
- De prefix `srdp-flink-spike/` in `OWN_IMAGE` van `tests/deploy/test_pinning.py`, omdat die test alleen `srdp-camel-spike/` als eigen spike-image kent.
- Een notitie `docs/research/<datum>-flink-kafka-iceberg.md` met de versies, de uitkomst per vraag, de metingen en het advies.
- Een rij "Streamverwerking" in de tabel "Integratie" van `docs/reference/keuzes-nu-en-later.md`.
- Regels in `DEMO-CHANGES.md`.
- Raakt het advies een issue in pad C of pad D, dan krijgt dat issue een comment met een verwijzing.

De notitie zet in het advies deze punten tegenover elkaar:

- de gemeten vertraging tegenover een run van de batch;
- het vaste geheugen van Flink;
- het onderhoud van regels op twee plekken;
- de wijzigingen aan de bron en de overstap van DuckLake naar Iceberg;
- het opruimen van kleine bestanden en de groei van de state.

## 12. Risico's

| Risico | Gevolg voor de spike |
|---|---|
| Een SQL-constructie werkt niet als stream | Noteer de fout en probeer één alternatief in SQL. Lukt dat niet, dan is de uitkomst "faalt" |
| DuckDB leest equality deletes verkeerd | Noteer het verschil. De tabel op versie 3 is het alternatief |
| Lakekeeper dwingt remote signing af, ook bij een eigen sleutel | Maak een warehouse met `remote-signing-enabled: false` |
| De spike wordt groter dan 3 tot 4 dagen | Schrap eerst de test met PyIceberg, dan `contract_current_v3` en dan de lineage-test. Elk geschrapt punt staat als niet getest in de notitie |

## 13. Keuzes voor de bouwer

- De exacte SQL, zolang de tabellen en kolommen van §6 blijven.
- De image voor Flink. Kies een geharde image van `dhi.io` als die Flink 2.3 heeft, en anders de officiële image. Beide krijgen een digest.
- De geheugenlimieten van Flink. Begin klein en noteer de laagste waarde waarop het volume draait.
- De indeling van de runner in modules.
