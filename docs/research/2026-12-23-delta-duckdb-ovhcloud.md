# Delta Lake met DuckDB 2.0 op OVHcloud schrijft alleen met delta-rs volledig

DuckDB 2.0.1 maakt een Delta-tabel met partitie en voegt rijen toe op OVHcloud Object Storage, maar het kan geen MERGE, UPDATE of DELETE op Delta.
Die drie operaties vragen `deltalake` (delta-rs) 1.7.0 in Python, en daar werken ze op OVHcloud zonder STS en zonder aparte lock.
DuckDB, Polars en dlt lezen daarna dezelfde stand.
OVHcloud ondersteunt de voorwaardelijke schrijfactie (`If-None-Match: *`) die delta-rs gebruikt, dus twee schrijvers overschrijven elkaars commit niet.
Het advies is dat Iceberg het tabelformaat na DuckLake blijft.
DuckDB schrijft de hele keten op Iceberg zelf, en voor Delta zou de schrijfketen een tweede engine nodig hebben.

Deze notitie hoort bij #248 en bij milestone 7 (Verkenning: keuzes naar een platform in productie).
Ze vergelijkt met de Iceberg-spike van #94, die in [een eigen notitie](2026-12-22-iceberg-duckdb-ovhcloud.md) staat.
Alle runs zijn gedaan op 23 december 2026 op de Beelink, met verse containers en per run een nieuwe prefix in de bucket.
De tabellen bevatten alleen synthetische rijen.

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| DuckDB | 2.0.1, met de extensies `delta` (build `f41762b37b`) en `httpfs` (build `f71cfdb4bf`) uit de standaard-repository |
| Community-extensie | `delta_classic`, uit de community-repository op de dag van de run, zonder vaste versie |
| delta-rs | `deltalake` 1.7.0 voor Python |
| Polars | 2.1.0, dezelfde versie als in `uv.lock` |
| dlt | 1.33.0 met de extra's `s3` en `deltalake`, dezelfde versie als in `uv.lock` |
| Overig | PyArrow 27.0.0, boto3 1.43.117, Python 3.13 in `ghcr.io/astral-sh/uv:0.9-python3.13-bookworm-slim` |
| OVHcloud | Object Storage, regio `GRA`, endpoint `https://s3.gra.io.cloud.ovh.net`, bucket `srdp-hhs-iceberg-spike-4a0b4a9c` van #94, prefix `delta-spike/` |
| Lokale baseline | S3-store `pgsty/silo` (MinIO-fork), zelfde script |
| Runtime | rootless Podman met Docker Compose, via `DOCKER_HOST` op de Podman-socket |

Delta heeft geen catalogus nodig.
De commitlog staat als `_delta_log/` naast de data in de bucket.
Een catalogus voor Delta is het onderwerp van de spike over Unity Catalog (#249).

## Opzet

`spike.py` voert per opslagdoel dezelfde reeks uit en logt één JSON-regel per uitkomst.
Elke tabel heeft de kolommen `person_id`, `org`, `name` en `scale`, met dezelfde rijen als in #94.

1. Tabel `person`: DuckDB maakt hem met `PARTITIONED BY (org)` en voegt vier rijen toe.
   Daarna probeert DuckDB `MERGE INTO`, `DELETE` en `UPDATE`.
   Waar DuckDB faalt, doet delta-rs de operatie.
2. Tabel `person_rs`: delta-rs doet alles zelf, met `write_deltalake(partition_by=["org"])`, `DeltaTable.merge` en `DeltaTable.delete`.
3. Tabel `person` van dlt: dlt laadt de rijen met `table_format="delta"` en `upsert`, en verwijdert persoon 2 met de hint `hard_delete`.
4. Na elke reeks lezen DuckDB (`delta_scan`), Polars (`scan_delta`) en bij dlt ook `pipeline.dataset()` de tabel.
   Elke lezer moet vier rijen en een som van 40 op de kolom `scale` geven.
5. Testen voor gelijktijdige schrijvers, beschreven onder [vraag 3](#twee-schrijvers-tegelijk).

DuckDB krijgt een `s3`-secret met de sleutel van de spike-gebruiker van #94.
delta-rs, Polars en dlt krijgen dezelfde sleutel.
Er is geen STS en geen remote signing in het spel.

## Uitkomsten per operatie

De uitkomsten op OVHcloud en op de lokale baseline zijn gelijk, regel voor regel.
De kolom Iceberg komt uit #94, variant eigen-sleutels, ook op OVHcloud.

| Operatie | Delta met DuckDB | Delta met delta-rs | Iceberg met DuckDB (#94) |
|---|---|---|---|
| CREATE met partitie | werkt (1) | werkt | werkt |
| INSERT | werkt | werkt | werkt |
| MERGE | faalt (2), werkt met omweg via delta-rs | werkt, 1 update en 1 insert | werkt |
| DELETE | faalt (3), werkt met omweg via delta-rs | werkt, 1 rij | werkt |
| UPDATE | faalt (4) | niet getest, wel in de API | niet getest |
| Lezen na de omweg | werkt, 4 rijen en som 40, versie 3 | werkt, 4 rijen en som 40, versie 3 | werkt, 4 rijen en som 40 |

Bij elkaar opgeteld werkt Delta op OVHcloud met een omweg.
De omweg is dat elke wijziging van bestaande rijen via delta-rs loopt.
Iceberg had die omweg in #94 niet nodig.

De foutmeldingen en de details, ingekort tot de beslissende regel:

1. Het werkt alleen als de tabel de naam van de `ATTACH` krijgt, zoals `ATTACH '<pad>' AS person (TYPE delta)` en dan `CREATE TABLE person.person (...) PARTITIONED BY (org)`.
   Een andere naam geeft `Not implemented Error: Delta CREATE TABLE must use the attached name ('p'), found 'person'`.
   delta-rs leest daarna `partition_columns = ['org']`, dus de partitie staat echt in de metadata.
2. `Binder Error: Can only merge into base tables!`
3. `Binder Error: Can only delete from base table`
4. `Binder Error: Can only update base table`

De blogpost van DuckDB over de Delta-extensie zegt hetzelfde: "`UPDATE`, `MERGE`, and `DELETE` are not yet supported, but on our future work list" ([DuckDB, 7 mei 2026](https://duckdb.org/2026/05/07/delta-uc-updates)).

### Valkuil: URL_STYLE

Een `s3`-secret met `URL_STYLE 'vhost'` faalt bij elke Delta-operatie, op OVHcloud en lokaal.
CREATE schrijft dan wel het Parquet-bestand, maar geen `_delta_log/00000000000000000000.json`, en geeft `IO Error: DeltaKernel FileNotFoundError (11)`.
Lezen geeft `IO Error: DeltaKernel EmptyLogError (49): No table version found.`
Met `URL_STYLE 'path'` werkt alles.
De commitlog loopt via delta-kernel-rs, dat de stijl van de URL anders opvat dan `httpfs`.
Een `read_parquet` op dezelfde bestanden werkt met beide stijlen.

### De community-extensie delta_classic

`delta_classic` kan op OVHcloud een schema en een tabel maken en rijen toevoegen.
`DELETE` faalt ook daar, met `Binder Error: Can only delete from base table`.
De extensie lost de omweg dus niet op.

## Lezen DuckDB, Polars en dlt dezelfde stand?

Ja.
Voor alle drie de tabellen geven DuckDB `delta_scan` en Polars `scan_delta` vier rijen en een som van 40.
Dat geldt voor de tabel die DuckDB maakte en delta-rs wijzigde, voor de tabel van alleen delta-rs, en voor de tabel van dlt.

dlt leest alleen de tabellen die het zelf geladen heeft.
`pipeline.dataset()` gaf voor de dlt-tabel ook vier rijen en een som van 40, op versie 2.
Een tabel die een andere engine maakte, kan dlt niet als dataset lezen.
Het upsert van dlt met `hard_delete` werkt op OVHcloud, dus dlt kan ook de keten tot Silver op Delta schrijven.

## Twee schrijvers tegelijk

Delta heeft geen catalogus die commits regelt.
Elke commit is een nieuw bestand `_delta_log/<versie>.json`, en twee schrijvers mogen niet hetzelfde versienummer wegschrijven.
delta-rs 1.7.0 doet dat met een voorwaardelijke PUT (`PutMode::Create`, op S3 de header `If-None-Match: *`).
De DynamoDB-lock van eerdere versies is verwijderd voor delta-rs 1.0.0 ([PR #4483](https://github.com/delta-io/delta-rs/pull/4483), "remove S3DynamoDbLogStore", gemerged op 29 mei 2026).
De documentatie van delta-rs over S3 noemt nog wel DynamoDB en `AWS_S3_ALLOW_UNSAFE_RENAME`.

De spike toont met vier testen dat dit op OVHcloud werkt, zonder aparte lock.

| Test | OVHcloud en lokaal |
|---|---|
| Ruwe PUT met `If-None-Match: *` op een nieuwe key, dan op dezelfde key | 200, dan `HTTP 412 PreconditionFailed` |
| Ruwe PUT met `If-Match` en een verkeerde ETag, dan met de juiste | `HTTP 412 PreconditionFailed`, dan 200 |
| Zes delta-rs-appends tegelijk, gestart op één barrière | alle zes slagen, versie 6 en 7 rijen, geen commit kwijt |
| delta-rs met `aws_conditional_put: disabled` | weigert de eerste commit: `Operation put_opts with mode PutMode::Create when conditional put is disabled not yet implemented` |
| Twee delta-rs-schrijvers verwijderen dezelfde rij vanaf versie 0 | A slaagt, B faalt met `CommitFailedError: ... a concurrent transaction deleted data this operation read`, de log heeft één DELETE |
| Twee DuckDB-verbindingen voegen in één transactie toe op dezelfde versie | A slaagt, B faalt met `Failed to commit: DeltaKernel GenericError (5): ... commit conflict at version 1`, de tabel heeft alleen de rij van A |

Het antwoord op vraag 3 is dus dat OVHcloud Object Storage de voorwaardelijke schrijfactie ondersteunt.
delta-rs gebruikt die standaard, en zonder die schrijfactie weigert delta-rs te schrijven in plaats van onveilig te schrijven.
DuckDB detecteert het conflict ook, en de tweede commit faalt zonder de eerste te overschrijven.
Een aparte lock is niet nodig.
Een schrijver die een conflict krijgt, moet zijn operatie zelf opnieuw doen.
Bij appends doet delta-rs dat zelf, bij een DELETE of MERGE op dezelfde data niet.

## Delta en Iceberg in engines en bestuur

Deze paragraaf komt uit bronnen, behalve de regels die naar deze spike of #94 verwijzen.
Van de engines buiten Python en DuckDB is niets getest.

| Engine of aspect | Delta Lake | Apache Iceberg |
|---|---|---|
| DuckDB | Lezen en INSERT, geen MERGE, UPDATE of DELETE (deze spike) | Lezen en de volledige schrijfketen via een REST-catalogus (#94) |
| Python zonder JVM | delta-rs, Polars en dlt schrijven alles (deze spike) | PyIceberg schreef in #94 alleen een append, de rest is niet getest |
| Trino | Delta Lake-connector met CREATE TABLE, INSERT, UPDATE, DELETE en MERGE, en standaard voorwaardelijke schrijfacties op S3 ([Trino](https://trino.io/docs/current/connector/delta-lake.html)) | Iceberg-connector, lezen en schrijven, niet nagekeken in deze spike |
| Flink | Een nieuwe connector op Delta Kernel sinds Delta 4.2, de oude is sinds Delta 4.0 niet meer onderhouden ([Delta 4.2](https://delta.io/blog/2026-04-17-delta-4-2-released)) | De connector hoort bij het Iceberg-project zelf |
| Spark | De referentie-implementatie van Delta | Een connector van het Iceberg-project zelf |
| Catalogus | Niet nodig, de log staat in de bucket. Unity Catalog is optioneel (#249) | Verplicht, zoals Lakekeeper of Polaris |
| Bestuur | Linux Foundation, Apache-2.0. Databricks bepaalt in de praktijk de koers, zoals het issue al zegt | Apache Software Foundation, Apache-2.0. Het project is niet aan één leverancier gebonden |

UniForm laat Iceberg-clients een Delta-tabel lezen.
Delta schrijft daarvoor na elke commit ook Iceberg-metadata.
Iceberg-clients kunnen zo'n tabel alleen lezen, en een tabel met deletion vectors werkt niet met UniForm ([Delta-documentatie](https://docs.delta.io/latest/delta-uniform.html)).
Buiten Databricks vraagt UniForm Delta Lake 3.1 of nieuwer op Spark, met het pakket `delta-iceberg` en een Hive Metastore.
delta-rs 1.7.0 kan geen UniForm-tabel maken.
De spike probeert dat op beide opslagdoelen, en delta-rs weigert met `Error parsing property 'delta.enableIcebergCompatV2':'true'` en `Error parsing property 'delta.universalFormat.enabledFormats':'iceberg'`.
UniForm werkt dus buiten Databricks, maar alleen met Spark als schrijver.

## Advies

Iceberg blijft het tabelformaat na DuckLake.
De reden is dat DuckDB, de engine van SRDP, op Iceberg de hele schrijfketen zelf doet, en op Delta alleen CREATE en INSERT.
Met Delta zou elke MERGE en DELETE van Silver naar Gold via delta-rs lopen, dus via een tweede engine met eigen gedrag.
Iceberg heeft daarnaast een breder bestuur en een volwassen Flink-connector, en dat telt voor #247.

Delta heeft twee echte voordelen die de keuze niet omdraaien.
Het heeft geen catalogus nodig, en de commits zijn veilig op OVHcloud met alleen de bucket.
De schrijvers zonder JVM (delta-rs, Polars en dlt) zijn er verder dan PyIceberg.
Als DuckDB MERGE en DELETE op Delta krijgt, kan `just delta-spike-run ovh` de vergelijking opnieuw doen zonder andere wijzigingen.

UniForm is geen route om beide te krijgen, omdat het Spark als schrijver vraagt en Iceberg-clients alleen laat lezen.
Het doel van de Flink-spike (#247) blijft dus Iceberg.

## Bestanden en secrets

| Wat | Waar |
|---|---|
| Compose en script | `docs/research/2026-12-23-delta-duckdb-ovhcloud/compose.yml` en `spike.py` |
| Recepten | `just delta-spike-run <local\|ovh>`, `just delta-spike-clean`, `just delta-spike-down` |
| Bucket en S3-gebruiker | Die van #94, in `deploy/opentofu/ovhcloud/iceberg-spike/`. Deze spike maakt geen eigen bucket |

De spike maakt geen nieuwe secrets.
Hij leest de sleutels van #94 uit `~/.config/srdp-hhs/iceberg-spike.secrets` (mode 600).

| Sleutel | Account |
|---|---|
| `ICEBERG_SPIKE_S3_ACCESS_KEY_ID`, `ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY` | S3-gebruiker van #94 op OVHcloud, met een policy op alleen de spike-bucket |
| `ICEBERG_SPIKE_S3_BUCKET`, `ICEBERG_SPIKE_S3_ENDPOINT`, `ICEBERG_SPIKE_S3_REGION` | bucket, endpoint en regio, geen secret |
| `ICEBERG_SPIKE_LOCAL_S3_ACCESS_KEY_ID`, `ICEBERG_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY` | root-gebruiker van de lokale S3-store |

## Reproduceren

Zet op de Beelink `DOCKER_HOST` op `unix:///run/user/$(id -u)/podman/podman.sock`.
`just delta-spike-run local` en `just delta-spike-run ovh` draaien de spike en loggen een regel `RESULT` per uitkomst.
Elke run schrijft onder een nieuwe prefix `delta-spike/<doel>-<tijd>/`.
`just delta-spike-clean` verwijdert alles onder `delta-spike/` in de bucket van #94, en laat de bucket en de andere prefixen staan.
`just delta-spike-down` stopt de containers en verwijdert hun volumes.
Draai `just iceberg-spike-destroy` niet voor deze spike, want #163 en #164 gebruiken de bucket nog.
