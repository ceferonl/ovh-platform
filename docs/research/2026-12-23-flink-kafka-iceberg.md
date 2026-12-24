# Flink houdt Silver binnen enkele seconden actueel op Iceberg, maar de demo heeft het nu niet nodig

Apache Flink 2.3.1 schrijft de CDC-events uit Kafka naar Iceberg, en DuckDB leest daar exact dezelfde versies en dezelfde quarantaine als de Polars-regels van #150 geven.
Een wijziging in de bron staat na 1,1 tot 1,3 seconde (mediaan) in Iceberg, en na hoogstens 2,2 seconden.
Een contract dat vóór de persoon binnenkomt, herstelt vanzelf zodra de persoon er is.
Het advies is om Flink nu niet in te voeren.
Flink is de kandidaat voor het stuk van Kafka tot en met Silver zodra Gold binnen seconden actueel moet zijn en het platform op Iceberg draait.

Deze notitie hoort bij #247 en milestone 7 (Verkenning: keuzes naar een platform in productie).
Alle runs zijn gedaan op 23 december 2026 op de Beelink, lokaal en met synthetische data.

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| Flink | 2.3.1, image `dhi.io/flink:2.3` op digest, met Java 17 |
| Iceberg-connector | `iceberg-flink-runtime-2.3` 1.12.0 en `iceberg-aws-bundle` 1.12.0 |
| Kafka-connector | `flink-sql-connector-kafka` 5.1.0-2.3 |
| Hadoop-klassen | `hadoop-client-api` en `hadoop-client-runtime` 3.4.3 |
| OpenLineage en Marquez | `openlineage-flink` 1.56.0 en Marquez 0.51.1 |
| Kafka en Debezium | Kafka 4.4.0 en Debezium 3.8.0.Final |
| Catalogus | Lakekeeper v0.15.3 |
| Lezer en regels | DuckDB 2.0.0, Polars 2.1.0 en Dagster 1.13.20, uit `uv.lock` |
| Opslag | lokale S3-store `pgsty/silo` |
| Runtime | rootless Podman met Docker Compose |

Flink 2.4.0 bestaat, maar er is nog geen Iceberg-connector voor.
De twee eerdere spikes bepaalden het doel.
Spike #248 houdt Iceberg aan boven Delta Lake, en spike #249 houdt Lakekeeper aan boven Unity Catalog.

## Uitkomst per vraag

| Vraag | Uitkomst |
|---|---|
| 1. Schrijft Flink SQL `debezium-json` naar Iceberg via Lakekeeper, zonder STS? | Werkt met een omweg. De bron vraagt twee andere instellingen dan de demo, en de image vraagt Hadoop-jars |
| 2. Komen UPDATE en DELETE goed over, en leest DuckDB dat? | Werkt. Flink schrijft equality deletes en position deletes, en DuckDB past beide toe |
| 3. Gaat een foute rij met de reden naar quarantaine? | Werkt voor alle zeven rijregels, gelijk aan Polars |
| 4. Wat gebeurt er als het contract vóór de persoon komt? | Werkt zonder timer of tweede job |
| 5. Vertraging en geheugen | 1,1 tot 1,3 seconde mediaan, en samen 2,3 GiB geheugen |
| 6. Dagster en lineage | Dagster werkt met een sensor. Lineage werkt met een omweg |

## 1. Schrijven naar Iceberg

Flink opent de REST-catalogus van Lakekeeper, maakt de tabellen aan en schrijft met een eigen S3-sleutel.
De sleutel komt uit de omgeving van de container.
STS is niet nodig.

De topics van de demo zijn niet bruikbaar voor `debezium-json`.
Dat blijkt uit een losse proef met de opgenomen events in `tests/projects/hhs_hr/etl/fixtures/debezium/`.

- Een UPDATE faalt met `The "before" field of UPDATE message is null, if you are using Debezium Postgres Connector, please check the Postgres table has been set REPLICA IDENTITY to FULL level.`
- Het veld `fte` faalt met `NumberFormatException: Character J is neither a decimal digit number, decimal point, nor "e" notation exponential mark.` Debezium stuurt een decimaal in de demo als base64.
- Een DELETE met alleen de sleutel in `before` werkt wel.

De bron van de spike heeft daarom `REPLICA IDENTITY FULL`, en Debezium gebruikt `decimal.handling.mode=string`.
Een overstap vraagt die twee wijzigingen ook in de demo, en de tweede raakt ook `parse_change` in `projects/hhs-hr/src/etl/cdc.py`.

De Iceberg-catalogus in Flink heeft Hadoop-klassen nodig, ook voor een REST-catalogus.
De jars van Iceberg bevatten die niet.
De image is met alle jars 1,07 GB.

## 2. UPDATE, DELETE en versies

De job leest dezelfde contracttopic twee keer.

- Met `debezium-json` ontstaat `contract_current`, een kopie van de actuele bronstand. Een DELETE verwijdert daar de rij.
- Met gewone `json` blijft elk event een rij. Daaruit ontstaat `contract_version`, met `valid_from`, `valid_to` en `deleted_at`. Een UPDATE sluit de vorige versie en een DELETE sluit de laatste.

De tweede manier is nodig voor de historie, omdat `debezium-json` de losse gebeurtenis niet doorgeeft.

De runner haalt dezelfde Kafka-berichten door de functies in `projects/hhs-hr/src/etl/cdc_silver.py` en vergelijkt per offset.

| Moment | `contract_current` en bron | `contract_version` en Polars | `contract_rejected` en Polars |
|---|---|---|---|
| Na de scenario's | gelijk, 11 rijen | gelijk, 9 versies | gelijk, 10 rijen |
| Na het volume | gelijk, 2.012 rijen | gelijk, 10.060 versies | gelijk, 10 rijen |

De vergelijking rondt tijden af op milliseconden, omdat #150 een microseconde optelt bij gelijke brontijden.
De scenario's bevatten ook een afgekeurde wijziging tussen twee geldige, en een contract dat na een DELETE terugkomt.

Flink schrijft op tabelversie 2 per commit een databestand en een equality-delete-bestand.
Position deletes ontstaan als dezelfde sleutel twee keer in één commit wijzigt.
DuckDB 2.0.0 paste beide soorten goed toe.

Flink 2.3 weigert de query eerst, omdat het de sleutel van `contract_version` niet zelf kan afleiden.
`ON CONFLICT DO DEDUPLICATE` lost dat op, en houdt per sleutel extra state bij.

## 3. Regels en quarantaine

Eén `CASE`-expressie geeft de eerste overtreden regel, in de volgorde van `silver.py`.
Elke regel is getest met één fout contract, plus een contract dat twee regels overtreedt.
De bronrij staat met `rejection_rule` en `superseded` in `contract_rejected`.

De regels staan nu op twee plekken, in Polars en in SQL.
Flink SQL kan de Polars-expressies niet aanroepen.
Alleen de vergelijking in de runner bewaakt dat ze gelijk blijven.

De spike bevat de zeven rijregels en `person_unknown`.
De organisatieregels, `person_deleted` en `cost_centre_unknown` zijn niet nagebouwd.

## 4. Een contract vóór de persoon

Een gewone `LEFT JOIN` op de bekende personen is genoeg.
Het contract staat eerst in quarantaine met `person_unknown`.
Een persoon met een onbekende status verandert daar niets aan.
Komt er een geldige versie van de persoon, dan trekt Flink de uitkomst in.
Beide versies van het contract verdwijnen uit quarantaine en staan in `contract_version`.

De buffer is de state van de join.
De job heeft geen `table.exec.state.ttl`, dus Flink bewaart elk event en elke persoon.
Met een TTL zou een persoon die later komt dan die termijn het contract niet meer herstellen.

## 5. Vertraging, geheugen en bestanden

De vertraging loopt van de commit in de bron tot DuckDB de nieuwe waarde leest.
De meting telt 50 losse updates per run, met een checkpoint elke seconde.
Het recept is twee keer volledig gedraaid, en beide runs staan in de tabel.
De runner kijkt elke 0,2 seconde, en dat is ook de meetfout.

| Run | Tabel | Mediaan | 95e percentiel | Maximum |
|---|---|---|---|---|
| 1 | `contract_current` | 1,11 s | 1,93 s | 1,95 s |
| 1 | `contract_version` | 1,11 s | 1,86 s | 1,94 s |
| 2 | `contract_current` | 1,32 s | 2,04 s | 2,16 s |
| 2 | `contract_version` | 1,33 s | 2,00 s | 2,17 s |

De batch van de demo draait elke tien minuten (`projects/hhs-hr/src/etl/orchestration.py`).

De geheugencijfers en de aantallen hieronder komen uit run 1, en run 2 wijkt daar weinig van af.

| Geheugen | In rust | Hoogste waarde | Ingestelde limiet |
|---|---|---|---|
| Jobmanager | 766 MiB | 771 MiB | 1.024 MiB |
| Taskmanager | 1,27 GiB | 1,52 GiB | 2.048 MiB |

Kafka, Debezium en Lakekeeper komen daar nog bij.
Een lagere limiet is niet geprobeerd.

Het volume van 10.000 contractwijzigingen en 1.000 personen was 2,6 seconden na de start volledig verwerkt.
De state in de checkpoint groeide daarbij van 0,66 MB naar 3,57 MB, en in run 2 naar 4,23 MB.
Dat is ongeveer 0,3 tot 0,4 kB per wijziging.
Die state krimpt niet vanzelf.

Na de hele run had `contract_version` 57 databestanden en 57 equality-delete-bestanden, in 59 snapshots.
Bijna elke losse wijziging geeft dus een eigen paar bestanden.
Een tabel in productie vraagt daarom een vaste taak die bestanden samenvoegt en oude snapshots opruimt.

## 6. Dagster en lineage

Dagster kent `contract_version` als extern asset.
Een sensor leest de snapshots uit Lakekeeper en meldt per ronde één materialisatie, met het snapshot-ID en het aantal rijen.
Flink schrijft ook lege snapshots, standaard na tien checkpoints zonder data.
De sensor slaat die over.
De sensor is in de runner getest en niet in een draaiende Dagster.

De OpenLineage-listener van Flink stuurt één START-event met de twee Kafka-topics als invoer en de drie Iceberg-tabellen als uitvoer.
De Iceberg-tabellen krijgen alleen een lege namespace.
Marquez 0.51.1 slaat dat event op, en geeft daarna HTTP 500 op `GET /api/v1/namespaces` en `GET /api/v1/jobs`.
De log meldt `IllegalArgumentException: namespace '' must contain only letters (a-z, A-Z), numbers (0-9), ...`.
Eén zo'n event maakt dus de lijst van alle jobs onbruikbaar, ook die van andere tools.

Een namespace-resolver in de Flink-configuratie lost dit op.

```yaml
openlineage.dataset.namespaceResolvers.lakekeeper.type: pattern
openlineage.dataset.namespaceResolvers.lakekeeper.regex: ^$
```

Daarna staan de tabellen onder de namespace `lakekeeper` en werkt Marquez weer.
Koppel Flink nooit zonder deze resolver aan een gedeelde Marquez.

## Advies

Voer Flink nu niet in, en houd de Dagster-keten van #150.
Flink kan het deel van Kafka tot en met Silver technisch vervangen, want de uitkomst is gelijk.
De winst is de vertraging, van hoogstens tien minuten plus een run naar ongeveer twee seconden.
Die winst bereikt de API pas als ook Gold en de ODS als stream lopen, en dat is niet getest.

Daar staan deze kosten tegenover.

- Flink houdt ongeveer 2,3 GiB geheugen vast, ook als er niets gebeurt.
- De kwaliteitsregels staan in twee talen, of verhuizen helemaal naar SQL.
- De bron en Debezium vragen andere instellingen.
- Silver moet van DuckLake naar Iceberg.
- De tabellen vragen onderhoud op kleine bestanden, en de state vraagt een grens.

Is tien minuten te lang maar zijn seconden niet nodig, kijk dan eerst of de batch vaker kan draaien.
Dat is niet gemeten.

Kies Flink wel als een afnemer Gold binnen seconden nodig heeft en het platform al op Iceberg draait.
Zet het dan naast Dagster.
Flink doet het deel tot en met Silver, en Dagster houdt Platinum, de rapporten en het onderhoud.
Flink vervangt de integratie-engine niet, dus SFTP (#98) en SOAP (#103) blijven daar.

## Niet getest

- Een run op OVHcloud. Spike #94 testte die opslag alleen met DuckDB en PyIceberg, en daar is meer vertraging te verwachten.
- Remote signing vanuit Flink.
- Herstel na uitval van Flink, en meer dan één taskmanager.
- Een topic met meer dan één partitie. De SQL vergelijkt offsets en gaat uit van één partitie.
- Tabelversie 3 met deletion vectors, en PyIceberg als tweede lezer.
- Het samenvoegen van bestanden.

## Bestanden en secrets

| Wat | Waar |
|---|---|
| Compose, image, SQL en runner | `spikes/flink-iceberg/` |
| Recepten | `just spike-flink-run` en `just spike-flink-down` |
| Secrets | `~/.config/srdp-hhs/flink-spike.secrets` (mode 600). Het recept maakt het bestand aan |

`just spike-flink-run` begint met lege volumes, duurt ongeveer vier minuten en logt een `RESULT`-regel per uitkomst.
De proef met de events van de demo en de proef zonder resolver zitten niet in het recept.
Het Compose-project `srdp-flink-spike` heeft geen poort op de host en raakt de demo-stack niet.
