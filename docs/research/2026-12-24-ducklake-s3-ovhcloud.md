# DuckLake op de S3 van OVHcloud ruimt op met CHECKPOINT, weigert botsende updates en vraagt eerst een back-up van de catalogus en daarna van de bucket

Op DuckDB 2.0.0 met een catalogus in Postgres wissen alleen `ducklake_cleanup_old_files`, `ducklake_delete_orphaned_files` en `CHECKPOINT` objecten op S3, en daarna klopt de LIST met de catalogus (`orphans=0 dangling=0`).
Twee schrijvers voegen samen 200 rijen toe zonder fout, en bij updates op dezelfde rijen weigert DuckLake 7 van de 40 commits met een `TransactionException`, waarvan 5 ook bij een tweede poging.
Een schrijver die halverwege stopt, laat 2 open multipart uploads achter, die `ListMultipartUploads` toont en die de opruimfuncties van DuckLake laten staan.
OVHcloud neemt een lifecycle-regel voor onvoltooide uploads aan, en of OVHcloud die uploads ook afbreekt, meet [#399](https://github.com/ceferonl/srdp-hhs-demo/issues/399) vanaf 27 december 2026 12:23 UTC.
Een catalogus en een bucket van verschillende momenten geven bij lezen een HTTP 404 `NoSuchKey`, behalve als de bucket nieuwer is en er tussen de twee back-ups niets is opgeruimd.
dlt met s3fs, boto3, DuckDB `httpfs` en Polars werken op de versies uit `uv.lock` en op de nieuwste versies, en boto3 werkt ook met de standaardinstelling voor checksums.

Deze notitie hoort bij #368.
Ze bouwt voort op #164, die in [een eigen notitie](2026-12-23-toegang-opslag-ovhcloud.md) staat en lezen en schrijven met DuckLake in GRA al aantoonde.
Alle runs zijn gedaan op 24 december 2026, en alle tijden in deze notitie zijn UTC.
Elke run van `spike-ducklake-run` begon met lege containers en volumes, behalve `multipart-check`, die de volumes laat staan.
De data is synthetisch, met de vier rijen van #94 en rijen die de spike zelf maakt.

Run 1 draaide alle delen op commit `6d685713`.
Drie uitkomsten van run 1 waren meetfouten in de spike zelf.
Polars kreeg een endpoint zonder de bucket, terwijl het met virtual-hosted style vraagt, en kreeg daardoor een 404 op elke PUT.
De restore telde rijen met `count(*)`, en dat antwoord komt uit de statistieken van de catalogus, zodat een ontbrekend bestand niet opviel.
De regel van twee schrijvers noemde het aantal fouten zonder de tekst van de fout.
Commit `bb700420` herstelde die drie punten, en run 2 mat daarna de delen `concurrency`, `restore` en `clients` opnieuw.
In run 2 en run 3 hergebruikten de rijen van `clients` nog de pakketten van de runner.
Run 4 draaide `clients` opnieuw op commit `17d518bb`, die dat met `uv run --isolated` verhelpt.
Deze notitie geeft de uitkomst van run 2 voor `concurrency` en `restore`, die van run 4 voor `clients`, en die van run 1 voor `maintenance` en `multipart`.

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| DuckDB | 2.0.0 uit `uv.lock`, met de extensie `ducklake` (`417a9117f5`), en daarnaast `httpfs` en `postgres`, waarvan de run de versie niet logt |
| DuckDB in de clientmatrix | 2.0.0 als lock en 2.0.1 als nieuwste |
| boto3 | 1.43.117, zoals in #164, omdat `uv.lock` geen boto3 heeft |
| psycopg2 | `psycopg2-binary` 2.9.13 |
| pyarrow | 24.0.0 in de runner |
| Catalogusdatabase | PostgreSQL 17, image `docker.io/library/postgres:17` op digest `sha256:1b1eb5b6…` in `spikes/ducklake-s3/compose.yml` |
| Runner | `ghcr.io/astral-sh/uv:0.9-python3.13-bookworm-slim` op digest, met Python 3.13, `cap_drop: [ALL]` en `no-new-privileges` |
| OpenTofu | v1.13.13 |
| Providers | `ovh/ovh` 2.27.0 en `hashicorp/random` 3.9.1 |
| OVHcloud | Object Storage, regio `GRA`, endpoint `https://s3.gra.io.cloud.ovh.net`, S3-regio `gra` |
| Bucket | `srdp-hhs-ducklake-s3-spike-437a42bc`, nieuw in het project `srdp-hhs-dev`, met één S3-gebruiker als eigenaar |
| Runtime | Docker CLI 29.10.2 naar rootless Podman 5.8.4 op Fedora via `DOCKER_HOST`, Compose-project `srdp-ducklake-s3-spike` |

De versies van DuckDB, boto3, psycopg2 en de extensie `ducklake` komen uit de regel `VERSIONS duckdb 2.0.0, boto3 1.43.117, psycopg2 2.9.13, ducklake 417a9117f5` die elke run logt.
De versies van de clientmatrix staan in de sectie over de S3-clients.
#164 draaide op DuckDB 2.0.1, en deze spike draait op 2.0.0, omdat de demo die versie in `uv.lock` heeft.

## Opzet

`spikes/ducklake-s3/spike.py` heeft een deel per kernvraag en logt één regel `RESULT` per uitkomst.
Een uitkomst is `werkt`, `werkt met omweg` of `faalt`, zoals in #164.
Elke logregel gaat eerst door `redact`, die elke sleutel en elke reeks van 32 tekens lowercase hex door `<key>` vervangt.
Een controle met `grep -E '[0-9a-f]{32}'` op alle logs van beide runs gaf 0 treffers.

DuckDB hangt een DuckLake `lake` aan met de catalogus in de Postgres van de spike en de data onder een eigen prefix per deel, met `DATA_INLINING_ROW_LIMIT 0`.
Elk deel krijgt een run-id als `20261224-121626`, zodat twee runs elkaars prefix niet raken.
De spike vergelijkt de bucket met de catalogus op twee manieren.
Een wees is een object op S3 dat de catalogus niet kent, ook niet als bestand dat op opruiming wacht.
Een dangling pad is een pad in de catalogus zonder object op S3.
Elke LIST gebruikt de paginator van boto3, zodat een listing boven 1000 objecten compleet is.

- `maintenance` maakt een tabel met update, delete, merge en 50 kleine inserts, en een tweede tabel met 1100 inserts van één rij.
  Daarna draait elke onderhoudsfunctie apart, met een LIST voor en na de aanroep.
- `concurrency` start twee processen met elk een eigen verbinding op dezelfde catalogus.
  Eerst voegt elk proces 100 rijen toe, en daarna doet elk proces 20 keer dezelfde update op de 100 rijen van schrijver 1.
  Een fout krijgt één tweede poging van de spike, naast de pogingen van DuckLake zelf.
- `multipart` zet een lifecycle-regel op de bucket en start een schrijver die een groot bestand in delen van ongeveer 5 MB uploadt.
  Zodra een upload twee delen heeft, stopt de spike de schrijver met `SIGKILL`.
- `multipart-check` kijkt na de wachttijd of OVHcloud de open uploads onder `multipart/` heeft afgebroken.
- `restore` maakt twee back-ups van de catalogus en van de data-prefix, op de momenten T1 en T2, en zet ze in vier combinaties terug.
- `clients` draait `spikes/ducklake-s3/clients.py` per rij van de matrix met `uv run --isolated`, zodat elke rij een eigen omgeving krijgt, met write, read, list en delete op een klein bestand.
- `clean` breekt elke open upload af en wist daarna elk object, alleen op een bucket waarvan de naam met `srdp-hhs-ducklake-s3-spike-` begint.

De S3-gebruiker heeft de rol `objectstore_operator` en een policy op alleen de eigen bucket.
De policy staat in `deploy/opentofu/ovhcloud/ducklake-s3-spike/main.tf` en geeft onder meer `s3:ListBucketMultipartUploads`, `s3:AbortMultipartUpload` en `s3:PutLifecycleConfiguration`.

## Uitkomst per kernvraag

| Kernvraag | Antwoord | Beslissende meting |
|---|---|---|
| Onderhoud ruimt op | werkt | `ducklake_cleanup_old_files` wiste 1155 objecten, en na `CHECKPOINT` was het `orphans=0 dangling=0` |
| Time travel naar een verlopen snapshot | werkt | `No snapshot found at version 2` |
| LIST boven 1000 objecten | werkt | 1157 keys onder één prefix |
| Twee schrijvers, inserts | werkt | `rows=200` |
| Twee schrijvers, updates op dezelfde rijen | faalt | `sum_n=3500 expected=4000`, 5 commits geweigerd na de tweede poging |
| Twee schrijvers, stand van de catalogus | werkt | `snapshots=237; orphans=0 dangling=0` |
| Afgebroken multipart upload, zichtbaar | werkt | `uploads=2 parts=[3, 0]` |
| Afgebroken multipart upload, opgeruimd door DuckLake | nee, DuckLake ruimt hem niet op | `before=2 after=2` na `ducklake_delete_orphaned_files` |
| Lifecycle-regel voor onvoltooide uploads | open | de regel staat op de bucket, en `multipart-check` volgt in #399 |
| Herstel van catalogus en bucket van hetzelfde moment | werkt | `rows_ok=True dangling=0 orphans=0` |
| Herstel met momenten die verschillen | faalt, behalve zonder opruiming ertussen | HTTP 404 `NoSuchKey` bij lezen |
| Versiematrix van de S3-clients | werkt | alle 44 stappen van de matrix `werkt` |

De kolom Antwoord geeft het antwoord op de kernvraag.
Een regel `RESULT` met `werkt` zegt alleen dat de meting liep, dus de regel `uploads na cleanup` met `werkt` hoort bij het antwoord dat DuckLake de open uploads niet opruimt.

## Onderhoud

Het deel `maintenance` (run `20261224-121626`, 12:16:15 tot 12:20:21) vulde de prefix `maintenance/20261224-121626/` met 1157 objecten.
De tabel geeft per functie wat de LIST voor en na de aanroep liet zien.

| Functie | Objecten weg | Objecten erbij | Uitkomst |
|---|---|---|---|
| `ducklake_merge_adjacent_files` | 0 | 2 | werkt, de oude bestanden blijven staan tot de opruiming |
| `ducklake_rewrite_data_files` | 0 | 0 | werkt, zonder wijziging op S3 |
| `ducklake_expire_snapshots` met `older_than => now()` | 0 | 0 | werkt, alleen de catalogus verandert |
| `ducklake_cleanup_old_files` met `cleanup_all => true` | 1155 | 0 | werkt, er blijven 4 objecten over |
| `ducklake_delete_orphaned_files` met `cleanup_all => true` | 1, het synthetische bestand `maintenance/20261224-121626/data/main/orphan-20261224-121626.parquet` | 0 | werkt |
| `CHECKPOINT lake`, na een tweede tabel en met leeftijd 0 seconden | 55 | 1 | werkt, er blijven 7 objecten over |

De regels van de eerste vier functies en van `CHECKPOINT` noemen geen voorbeeld-key.
Alle objecten die zij wisten, lagen onder `maintenance/20261224-121626/data/main/`, want alleen DuckLake schreef onder die prefix, op het synthetische weesbestand na.
Vóór `CHECKPOINT` zette de spike `expire_older_than` en `delete_older_than` op 0 seconden, zodat `CHECKPOINT` alles in één keer opruimt.
De eindcontrole vond geen wees en geen dangling pad.

```text
RESULT {"part": "maintenance", "case": "list-pagination", "outcome": "werkt", "detail": "1157 keys under maintenance/20261224-121626/"}
RESULT {"part": "maintenance", "case": "ducklake_merge_adjacent_files", "outcome": "werkt", "detail": "removed=0 added=2 kept=1157"}
RESULT {"part": "maintenance", "case": "ducklake_rewrite_data_files", "outcome": "werkt", "detail": "removed=0 added=0 kept=1159"}
RESULT {"part": "maintenance", "case": "ducklake_expire_snapshots", "outcome": "werkt", "detail": "removed=0 added=0 kept=1159"}
RESULT {"part": "maintenance", "case": "time-travel", "outcome": "werkt", "detail": "InvalidInputException: Invalid Input Error: No snapshot found at version 2"}
RESULT {"part": "maintenance", "case": "ducklake_cleanup_old_files", "outcome": "werkt", "detail": "removed=1155 added=0 kept=4"}
RESULT {"part": "maintenance", "case": "ducklake_delete_orphaned_files", "outcome": "werkt", "detail": "removed=1 added=0 kept=4; removed maintenance/20261224-121626/data/main/orphan-20261224-121626.parquet"}
RESULT {"part": "maintenance", "case": "cleanup-options", "outcome": "werkt", "detail": "expire_older_than, delete_older_than = 0 seconds"}
RESULT {"part": "maintenance", "case": "CHECKPOINT", "outcome": "werkt", "detail": "removed=55 added=1 kept=6"}
RESULT {"part": "maintenance", "case": "final-check", "outcome": "werkt", "detail": "orphans=0 dangling=0"}
```

Samenvoegen, herschrijven en snapshots laten verlopen wissen dus niets op S3.
Pas `ducklake_cleanup_old_files` of `CHECKPOINT` haalt de bestanden weg die op opruiming wachten.
`ducklake_delete_orphaned_files` vond het bestand dat de spike zelf onder de data-prefix had gezet en wiste alleen dat bestand.

De time travel liep na `ducklake_expire_snapshots` en vóór `ducklake_cleanup_old_files`.
De query naar de snapshot direct na de eerste insert gaf `InvalidInputException: Invalid Input Error: No snapshot found at version 2`.
Die fout komt uit de catalogus en noemt de snapshot, dus de gebruiker ziet direct dat de snapshot verlopen is.

De LIST onder de prefix gaf 1157 keys over meer dan één pagina, en de verschillen voor en na elke functie kloppen met die volledige listing.
`ducklake_cleanup_old_files` wiste 1155 objecten in één aanroep zonder fout.
DeleteObjects in batches van 1000 zit in `clean` en in `restore`, en die stap is in deze spike alleen op minder dan 1000 keys gemeten.

Het onderhoud is alleen op DuckDB 2.0.0 gemeten.
Het plan had een tweede run op de nieuwste DuckDB als optie, en die is overgeslagen omdat alle functies op 2.0.0 werkten.
De clientmatrix draaide `httpfs` wel op DuckDB 2.0.1.

## Twee schrijvers

Het deel `concurrency` van run 2 (run `20261224-123510`) liet twee processen van DuckDB tegelijk op dezelfde tabel `lake.events` schrijven.
DuckLake meldde `ducklake_max_retry_count = 10`.
Twee runs van Dagster zijn niet gemeten, en twee processen met elk een eigen verbinding staan daarvoor model.

```text
RESULT {"part": "concurrency", "case": "twee schrijvers insert", "outcome": "werkt", "detail": "rows=200"}
RESULT {"part": "concurrency", "case": "twee schrijvers update", "outcome": "faalt", "detail": "sum_n=3500 expected=4000 errors=7; 2 retried, 5 stayed; first: TransactionException: TransactionContext Error: Failed to commit: Failed to commit DuckLake transaction. Transaction conflict - attempting to insert into table with index \"1\" - but another transaction"}
RESULT {"part": "concurrency", "case": "catalogus", "outcome": "werkt", "detail": "snapshots=237; orphans=0 dangling=0"}
```

| Meting | Inserts | Updates |
|---|---|---|
| Rijen of som | 200 van 200 rijen | `sum_n` 3500 van 4000 |
| Fouten | 0 | 7, waarvan 2 geslaagd bij de tweede poging en 5 ook dan geweigerd |
| Wezen en dangling na `CHECKPOINT` | 0 en 0 | 0 en 0 |

Twee processen die alleen rijen toevoegen, schrijven dus naast elkaar zonder fout.
Bij updates op dezelfde rijen ziet DuckLake het conflict en weigert het de tweede commit, ook na zijn eigen pogingen, wat een afleiding is uit `ducklake_max_retry_count = 10` en niet apart gemeten.
De som van 3500 is precies 35 geslaagde updates van 100 rijen, dus van de 40 updates gingen er 5 verloren, en dat zijn de 5 geweigerde commits.
Een update raakte dus nooit stil kwijt, want elke verloren update gaf een fout aan zijn schrijver.
De catalogus had na beide stappen samen 237 snapshots, en die passen bij de beginsnapshot, `CREATE TABLE`, 200 inserts en 35 geslaagde updates, en dat is een afleiding uit de aantallen.

Na `CHECKPOINT` met leeftijd 0 seconden stond er geen wees en geen dangling pad op S3.
De spike meet niet of een geweigerde commit eerst een bestand schreef, omdat de controle pas na `CHECKPOINT` loopt.

In run 1 gaf dezelfde case `rows=3400 expected=4000 errors=8` zonder de tekst van de fout, en die regel is door run 2 vervangen.

## Afgebroken multipart upload

Het deel `multipart` (run `20261224-122201`, 12:21:50 tot 12:23:15) zette eerst een lifecycle-regel op de bucket.
De regel heeft het ID `abort-incomplete-multipart`, geldt voor de prefix `multipart/` en breekt een upload af die één dag onvoltooid is.
OVHcloud nam de regel aan en gaf hem terug bij `GetBucketLifecycleConfiguration`.

De schrijver zette `s3_uploader_max_filesize` op `50GB`, zodat een deel ongeveer 5 MB is.
De standaard in DuckDB 2.0.0 is `80GB` bij `s3_uploader_max_parts_per_file = 10000`, en het plan noemde ten onrechte `800GB`.
De schrijver schreef 20 miljoen rijen in één insert, en de spike stopte het proces met `SIGKILL` zodra een upload twee delen had.
Het issue noemt het stoppen van een container, en een `SIGKILL` op het proces van de schrijver breekt de upload op dezelfde manier af, zonder kans om op te ruimen.

```text
RESULT {"part": "multipart", "case": "lifecycle-regel", "outcome": "werkt", "detail": "abort-incomplete-multipart on multipart/, 1 day"}
RESULT {"part": "multipart", "case": "open uploads", "outcome": "werkt", "detail": "uploads=2 parts=[3, 0]"}
RESULT {"part": "multipart", "case": "catalogus", "outcome": "werkt", "detail": "rows=0 (expected 0) orphans=0"}
RESULT {"part": "multipart", "case": "ducklake_delete_orphaned_files", "outcome": "werkt", "detail": "orphans left=0"}
RESULT {"part": "multipart", "case": "uploads na cleanup", "outcome": "werkt", "detail": "before=2 after=2"}
```

Na de kill toonde `ListMultipartUploads` 2 open uploads, de eerste met 3 delen en de tweede met 0 delen.
De catalogus had 0 rijen in `lake.big` en de bucket had geen wees, omdat een onvoltooide upload geen object is.
`ducklake_delete_orphaned_files` liet beide uploads staan, want na de aanroep waren er nog steeds 2.
De opruimfuncties van DuckLake zien open uploads dus niet, en de delen blijven op OVHcloud staan.

De lifecycle-meting is nog open.
De uploads begonnen op 24 december om 12:23, en `multipart-check` mag pas 72 uur na de start van een upload een oordeel geven.
De spike kiest die ruime wachttijd, omdat een regel van één dag bij AWS S3 het tijdstip afrondt naar de volgende middernacht UTC, volgens de [documentatie van AWS over lifecycle-regels](https://docs.aws.amazon.com/AmazonS3/latest/userguide/intro-lifecycle-rules.html), en omdat regels in een dagelijks venster draaien.
Voor OVHcloud is dat gedrag en dat venster niet gemeten.
Het vroegste moment is dus 27 december 2026 12:23 UTC.
Het commando is `just spike-ducklake-run multipart-check`, en [#399](https://github.com/ceferonl/srdp-hhs-demo/issues/399) houdt die check en het opruimen van de bucket bij.
De check geeft `werkt` als er geen open upload meer onder `multipart/` staat, en `faalt` voor elke upload die na 72 uur nog bestaat.

## Herstel

Het deel `restore` van run 2 (run `20261224-123442`) maakte een tijdlijn onder `restore/20261224-123442/`.
Op T1 had `lake.people` 5 rijen, en de spike maakte een back-up van de catalogus met `CREATE DATABASE … TEMPLATE` en een kopie van de data-prefix.
Op T2 wiste de spike alle rijen, schreef 3 nieuwe rijen en draaide `CHECKPOINT` met leeftijd 0 seconden, en daarna volgde de tweede back-up.
`CHECKPOINT` wiste de 2 bestanden van T0 en T1.
Elk scenario zette een catalogus en een bucket terug en las daarna alle rijen, zodat DuckDB elk datafile opent.

| Scenario | Catalogus | Bucket | Rijen goed | Dangling | Wezen | Uitkomst |
|---|---|---|---|---|---|---|
| Zelfde moment | T1 | T1 | ja | 0 | 0 | werkt |
| Bucket nieuwer, met opruiming ertussen | T1 | T2 | nee, HTTP 404 | 2 | 1 | faalt |
| Catalogus nieuwer | T2 | T1 | nee, HTTP 404 | 1 | 2 | faalt |
| Bucket nieuwer, zonder opruiming ertussen | T1 | T1 plus één latere insert | ja | 0 | 1 | werkt met omweg |

```text
RESULT {"part": "restore", "case": "tijdlijn", "outcome": "werkt", "detail": "CHECKPOINT removed 2 of 2 files of T0 and T1"}
RESULT {"part": "restore", "case": "catalogus T1, bucket T1", "outcome": "werkt", "detail": "rows_ok=True dangling=0 orphans=0"}
RESULT {"part": "restore", "case": "catalogus T1, bucket T2", "outcome": "faalt", "detail": "rows_ok=False dangling=2 orphans=1; HTTPException: HTTP Error: HTTP GET error reading 's3://srdp-hhs-ducklake-s3-spike-437a42bc/restore/20261224-123442/data/main/people/ducklake-01a2a80c-0180-7e0c-940e-ca07e81f5652.parquet' (HTTP 404 Not Found) NoSuchKey: The specified key does not exist."}
RESULT {"part": "restore", "case": "catalogus T2, bucket T1", "outcome": "faalt", "detail": "rows_ok=False dangling=1 orphans=2; HTTPException: HTTP Error: HTTP GET error reading 's3://srdp-hhs-ducklake-s3-spike-437a42bc/restore/20261224-123442/data/main/people/ducklake-01a2a80c-09f2-715b-99f0-6c2322b7546d.parquet' (HTTP 404 Not Found) NoSuchKey: The specified key does not exist."}
RESULT {"part": "restore", "case": "catalogus T1, bucket T2 zonder cleanup tussen T1 en T2", "outcome": "werkt met omweg", "detail": "rows_ok=True dangling=0 orphans=1; delete_orphaned_files removes the orphans"}
```

Een catalogus die naar een gewist bestand wijst, faalt dus zichtbaar bij lezen, met een HTTP 404.
Een bucket die nieuwer is dan de catalogus, werkt alleen als er tussen de twee momenten niets is opgeruimd.
De wees in het vierde scenario is het bestand van de latere insert.
Het vierde scenario draaide `ducklake_delete_orphaned_files` zelf niet, en het deel `maintenance` toonde dat die functie zo'n bestand wist.

In run 1 gaven de twee scenario's met een HTTP 404 nog `rows_ok=True`, omdat `count(*)` uit de statistieken van de catalogus kwam.
Run 2 leest alle rijen, en de 404 werd daardoor zichtbaar.

Uit deze metingen volgt een volgorde voor de back-up.

1. Zet de opruiming van DuckLake stil, dus geen `CHECKPOINT`, `ducklake_cleanup_old_files` of `ducklake_delete_orphaned_files` tijdens de back-up.
2. Maak eerst de back-up van de catalogus in Postgres.
3. Maak daarna de back-up van de bucket.
4. Zet de opruiming weer aan.
5. Zet bij herstel de catalogus en de bucket van hetzelfde paar terug, en draai daarna `ducklake_delete_orphaned_files` voor de bestanden die na de back-up van de catalogus zijn geschreven.

Een bucket die nieuwer is dan de catalogus geeft dan alleen wezen, en die zijn op te ruimen.
Een catalogus die nieuwer is dan de bucket wijst altijd naar bestanden die ontbreken.
Een alternatief voor stap 1 is een `delete_older_than` die langer is dan de tijd tussen de twee back-ups, zodat een bestand dat de catalogus nog kent op het moment van de bucket-back-up nog bestaat.
Dat alternatief volgt uit de werking van de opruiming en is niet gemeten.

## S3-clients

Het deel `clients` van run 4 (run `20261224-131540`, commit `17d518bb`) draaide elke rij van de matrix met `uv run --isolated`.
In run 2 gaf de regel `VERSIONS` van de rijen met Polars en `httpfs` nog `botocore` en `pyarrow`, die geen van beide pakketten nodig heeft, en in run 3 op commit `ebf51312` losten de rijen `newest` op naar de versies van de runner.
In die runs hergebruikten de rijen dus de pakketten van de runner, en `uv run --isolated` in commit `17d518bb` verhelpt dat.
De uitkomst per stap bleef `werkt` in run 2 en in run 4.
Een rij met label `lock` gebruikt de versie uit `uv.lock`, en een rij met label `newest` de nieuwste versie op 24 december 2026.
`uv.lock` heeft geen `boto3` en geen `s3fs`.
De rij `lock` van boto3 is daarom vastgezet op 1.43.117, zoals in #164, en `s3fs` is in beide rijen van dlt de nieuwste versie.
De kolom checksum-env zegt of `AWS_REQUEST_CHECKSUM_CALCULATION` en `AWS_RESPONSE_CHECKSUM_VALIDATION` op `when_required` stonden of ontbraken (`unset`).

| Client | Label | Versie | Lock | Checksum-env | write | read | list | delete |
|---|---|---|---|---|---|---|---|---|
| dlt met s3fs | lock | dlt 1.33.0, s3fs 2026.9.0, botocore 1.43.117, pyarrow 27.0.0 | dlt uit `uv.lock`, s3fs geen lock | `when_required` | werkt | werkt | werkt | werkt |
| dlt met s3fs | lock | dlt 1.33.0, s3fs 2026.9.0, botocore 1.43.117, pyarrow 27.0.0 | dlt uit `uv.lock`, s3fs geen lock | `unset` | werkt | werkt | werkt | werkt |
| dlt met s3fs | newest | dlt 1.34.0, s3fs 2026.9.0, botocore 1.43.117, pyarrow 27.0.0 | nieuwste | `when_required` | werkt | werkt | werkt | werkt |
| dlt met s3fs | newest | dlt 1.34.0, s3fs 2026.9.0, botocore 1.43.117, pyarrow 27.0.0 | nieuwste | `unset` | werkt | werkt | werkt | werkt |
| boto3 | lock | boto3 1.43.117, botocore 1.43.127 | geen lock, vastgezet op 1.43.117 | `when_required` | werkt | werkt | werkt | werkt |
| boto3 | lock | boto3 1.43.117, botocore 1.43.127 | geen lock, vastgezet op 1.43.117 | `unset` | werkt | werkt | werkt | werkt |
| boto3 | newest | boto3 1.45.8, botocore 1.45.8 | nieuwste | `when_required` | werkt | werkt | werkt | werkt |
| boto3 | newest | boto3 1.45.8, botocore 1.45.8 | nieuwste | `unset` | werkt | werkt | werkt | werkt |
| DuckDB `httpfs` | lock | duckdb 2.0.0 | `uv.lock` | `unset` | werkt | werkt | werkt | geen stap |
| DuckDB `httpfs` | newest | duckdb 2.0.1 | nieuwste | `unset` | werkt | werkt | werkt | geen stap |
| Polars `scan_parquet` | lock | polars 2.1.0 | `uv.lock` | `unset` | werkt | werkt | werkt | geen stap |
| Polars `scan_parquet` | newest | polars 2.2.0 | nieuwste | `unset` | werkt | werkt | werkt | geen stap |

De regels van boto3 met de nieuwste versie en zonder de checksum-variabelen zijn deze:

```text
RESULT {"part": "clients", "case": "boto3 newest write", "outcome": "werkt", "detail": "checksum_env=unset; put clients/boto3/20261224-131540/rows.csv"}
RESULT {"part": "clients", "case": "boto3 newest read", "outcome": "werkt", "detail": "checksum_env=unset; rows=10"}
RESULT {"part": "clients", "case": "boto3 newest list", "outcome": "werkt", "detail": "checksum_env=unset; keys=1"}
RESULT {"part": "clients", "case": "boto3 newest delete", "outcome": "werkt", "detail": "checksum_env=unset; deleted clients/boto3/20261224-131540/rows.csv"}
```

De regels van Polars, die in run 1 faalden, zijn in run 4 deze:

```text
RESULT {"part": "clients", "case": "polars lock write", "outcome": "werkt", "detail": "checksum_env=unset; wrote s3://srdp-hhs-ducklake-s3-spike-437a42bc/clients/polars/20261224-131540/rows.parquet"}
RESULT {"part": "clients", "case": "polars lock read", "outcome": "werkt", "detail": "checksum_env=unset; rows=10"}
RESULT {"part": "clients", "case": "polars lock list", "outcome": "werkt", "detail": "checksum_env=unset; files=1"}
RESULT {"part": "clients", "case": "polars newest write", "outcome": "werkt", "detail": "checksum_env=unset; wrote s3://srdp-hhs-ducklake-s3-spike-437a42bc/clients/polars/20261224-131540/rows.parquet"}
RESULT {"part": "clients", "case": "polars newest read", "outcome": "werkt", "detail": "checksum_env=unset; rows=10"}
RESULT {"part": "clients", "case": "polars newest list", "outcome": "werkt", "detail": "checksum_env=unset; files=1"}
```

Alle 44 stappen van run 4 gaven `werkt`.
boto3 met botocore 1.43.127 en met 1.45.8 werkte ook zonder de checksum-variabelen, dus met de standaard van de AWS SDK sinds versie 1.36.
OVHcloud in GRA nam op 24 december 2026 die checksums dus aan voor PUT, GET, LIST en DELETE van een klein object.
s3fs bracht in de rijen `lock` en `newest` van dlt botocore 1.43.117 mee.

De matrix heeft vier grenzen.

- De client boto3 heeft geen Parquet-schrijver en schrijft daarom een CSV met dezelfde tien rijen.
- DuckDB `httpfs` en Polars hebben geen stap delete, en `clean` wist hun bestanden.
- dlt zet de checksum-instellingen zelf op `when_required` als er een endpoint is, dus de rij `unset` van dlt toont de standaard van de AWS SDK niet voor de stap write.
  De stappen read, list en delete van die rij gebruiken een gewone `s3fs.S3FileSystem` en draaien wel met de standaard van de SDK.
- Elke client schreef een klein bestand in één PUT, zodat de matrix geen multipart upload met de standaard-checksums meet.

DuckDB en Polars draaien alleen zonder de checksum-variabelen, omdat ze een eigen S3-client hebben.
In run 1 faalde `polars lock write` met een HTTP 404 op `PUT https://s3.gra.io.cloud.ovh.net/clients/polars/…`, omdat het endpoint zonder de bucket stond terwijl Polars virtual-hosted style gebruikt.
Commit `bb700420` zet de bucket als eerste hostlabel in het endpoint, en daarna werkte Polars.

## Herhalen

De spike draait in een eigen Compose-project `srdp-ducklake-s3-spike`, zonder netwerk, volume of projectnaam die hij deelt met `deploy/docker/`.
De bucket en de S3-gebruiker komen alleen in `srdp-hhs-dev`, met een eigen OpenTofu-state.
Het recept weigert met `refuse:` als het project gelijk is aan het demo-project.
Op een host met rootless Podman zet het recept `DOCKER_HOST` op de Podman-socket als die variabele leeg is.

`just spike-ducklake` maakt de bucket en draait daarna `maintenance`, `concurrency`, `multipart`, `restore` en `clients`, elk vanaf lege volumes.
`just spike-ducklake-run <part>` draait één deel, en `just spike-ducklake-down` stopt het Compose-project en verwijdert de volumes.
De volgorde van de runs van 24 december was deze:

1. `just spike-ducklake-bucket` maakte de bucket, de S3-gebruiker, de sleutel en de policy, en schreef de sleutel naar het secrets-bestand.
2. `just spike-ducklake-run maintenance`, `concurrency`, `multipart`, `restore` en `clients` draaiden op commit `6d685713`, tussen 12:16 en 12:25.
3. Na commit `bb700420` draaiden `just spike-ducklake-run concurrency`, `restore` en `clients` opnieuw, tussen 12:33 en 12:36.
   Run 4 draaide `clients` nog een keer op commit `17d518bb`, tussen 13:15 en 13:17.
4. Vanaf 27 december 2026 12:23 UTC draait `just spike-ducklake-run multipart-check`.
5. Daarna leegt `just spike-ducklake-destroy` de bucket, verwijdert het alles van de OpenTofu-root en controleert het dat de state leeg is.

De stappen 4 en 5 zijn nog niet gedaan.
De bucket `srdp-hhs-ducklake-s3-spike-437a42bc` en de S3-gebruiker blijven staan tot [#399](https://github.com/ceferonl/srdp-hhs-demo/issues/399) klaar is.
Pas na die twee stappen draait er van deze spike geen resource meer op OVHcloud.
`multipart-check` leest alleen S3 en laat de volumes van de eerdere run staan.

| Wat | Waar |
|---|---|
| OpenTofu voor bucket, gebruiker en policy | `deploy/opentofu/ovhcloud/ducklake-s3-spike/` |
| Compose en scripts | `spikes/ducklake-s3/compose.yml`, `spike.py`, `cases.py` en `clients.py` |
| Recepten | `spike-ducklake`, `spike-ducklake-bucket`, `spike-ducklake-run`, `spike-ducklake-destroy` en `spike-ducklake-down` in de `Justfile` |
| Tests | `tests/spikes/test_ducklake_s3.py` en `tests/deploy/test_ducklake_s3_spike.py` |
| OpenTofu-state | `~/.config/srdp-hhs/ovhcloud-ducklake-s3-spike.tfstate`, mode 600, omdat de state de S3-sleutel bevat |

De nieuwe secrets staan in `~/.config/srdp-hhs/ducklake-s3-spike.secrets`, met mode 600.

| Sleutel | Account of betekenis |
|---|---|
| `DUCKLAKE_S3_SPIKE_PG_PASSWORD` | Postgres-gebruiker `spike` van de DuckLake-catalogus |
| `DUCKLAKE_S3_SPIKE_ACCESS_KEY_ID`, `DUCKLAKE_S3_SPIKE_SECRET_ACCESS_KEY` | S3-gebruiker van de spike, eigenaar van de bucket |
| `DUCKLAKE_S3_SPIKE_S3_BUCKET`, `DUCKLAKE_S3_SPIKE_S3_ENDPOINT`, `DUCKLAKE_S3_SPIKE_S3_REGION` | bucket, endpoint en regio, geen secret |

`just spike-ducklake-destroy` haalt alle regels behalve `DUCKLAKE_S3_SPIKE_PG_PASSWORD` weer uit dat bestand.
De recepten lezen daarnaast twee bestaande bestanden zonder ze te wijzigen.

- `~/.config/srdp-hhs/ovhcloud-dev.secrets` levert `OVH_APPLY_CLIENT_ID`, `OVH_APPLY_CLIENT_SECRET` en `TF_VAR_service_name` van `srdp-hhs-dev`.
- `~/.config/srdp-hhs/ovhcloud.secrets` levert `TF_VAR_service_name` van het demo-project, zodat het recept dat project kan weigeren.

## Advies

Voor het onderhoud past in de demo en in pad C een vaste job in Dagster die `CHECKPOINT` op de lake draait, of de functies apart in de volgorde van deze spike.
Samenvoegen en snapshots laten verlopen wissen niets op S3, dus zonder `ducklake_cleanup_old_files` of `CHECKPOINT` groeit de bucket door.
De leeftijd in `expire_older_than` moet de snapshots bewaren die de vorige stand van `platinum.fte_per_ou` nodig heeft, omdat de time travel van #145 anders de fout `No snapshot found` geeft.
Een periodieke `ducklake_delete_orphaned_files` ruimt bestanden op van een write die halverwege stopte en van een herstel.
Het platform heeft zo'n job nu niet, en de demo draait geen onderhoud.

Voor twee schrijvers past één schrijver per tabel.
Inserts naast elkaar werken, en updates of merges op dezelfde tabel botsen.
Dagster kan dat afdwingen met een concurrency-pool per tabel, en een retry-policy op de asset geeft een geweigerde commit een nieuwe poging.
De spike heeft twee runs van Dagster niet zelf gemeten.

Voor afgebroken uploads hoort een lifecycle-regel `AbortIncompleteMultipartUpload` op elke bucket van pad C, in OpenTofu naast de bucket in `deploy/opentofu/ovhcloud/storage.tf`.
DuckLake ruimt open uploads niet op, en een upload die blijft staan, kost opslag.
Tot #399 laat zien dat OVHcloud de regel uitvoert, past daarnaast een job die oude open uploads afbreekt met `ListMultipartUploads` en `AbortMultipartUpload`, zoals `clean` dat doet.
Voor pad D, dat Iceberg naast DuckLake openhoudt, geldt de lifecycle-regel net zo, want de regel hangt aan de bucket, los van het tabelformaat.

Voor de back-up past de volgorde uit de sectie over herstel, met eerst de catalogus, dan de bucket, en geen opruiming ertussen.
Een herstel zet altijd een catalogus en een bucket van hetzelfde paar terug en draait daarna `ducklake_delete_orphaned_files`.
Een runbook voor pad C kan die volgorde overnemen, en een test van het herstel kan `just spike-ducklake-run restore` als model nemen.

Voor de clientversies kunnen de demo en pad C de versies uit `uv.lock` houden, en een upgrade naar de nieuwste versies van 24 december brak niets.
Houd `AWS_REQUEST_CHECKSUM_CALCULATION` en `AWS_RESPONSE_CHECKSUM_VALIDATION` op `when_required` zolang een multipart upload met de standaard-checksums niet getest is.
Als dlt in de demo naar S3 gaat schrijven, komt `s3fs` in `uv.lock`, en deze spike werkte met s3fs 2026.9.0.
Draai `just spike-ducklake-run clients` opnieuw na een upgrade van DuckDB, Polars, dlt of boto3.

De testset van #341 staat in `docs/demo/testset-cloudrun.md`, en het profiel `lakehouse` heeft de rij voor de assets op DuckLake met de Postgres-catalogus en de objectopslag.
Twee controles horen in die set, omdat ze de opslag van het platform zelf raken en weinig kosten.
De andere controles zijn eigenschappen van de opslagaanbieder, en die draaien één keer per nieuwe cloud als spike.
Geen van deze controles bestaat al in `e2e/`, dus de namen van de tests zijn voorstellen.
De controle op de lifecycle-regel wordt pas groen als de bucket van het platform die regel krijgt.

| Controle | In de testset | Commando |
|---|---|---|
| Na `CHECKPOINT` heeft de bucket van het lakehouse geen wees en geen dangling pad, vergeleken met een LIST met paginering | ja, als nieuwe test `test_lake_bucket_matches_catalog` | `just hhs-testset <domein> lakehouse`, en nu `just spike-ducklake-run maintenance` (case `final-check`) |
| De bucket van het lakehouse heeft een lifecycle-regel die onvoltooide uploads afbreekt | ja, als nieuwe test `test_bucket_aborts_incomplete_uploads` | `just hhs-testset <domein> lakehouse`, en nu `just spike-ducklake-run multipart` (case `lifecycle-regel`) |
| Onderhoud wist objecten op S3, en time travel naar een verlopen snapshot geeft een duidelijke fout | nee, één keer per cloud | `just spike-ducklake-run maintenance` |
| Twee schrijvers met inserts werken, en een botsende update geeft een fout aan de schrijver | nee, één keer per cloud | `just spike-ducklake-run concurrency` |
| Een afgebroken upload is zichtbaar en de lifecycle-regel ruimt hem op | nee, één keer per cloud, met een wachttijd van 72 uur | `just spike-ducklake-run multipart` en daarna `just spike-ducklake-run multipart-check` |
| Herstel met catalogus en bucket van hetzelfde moment werkt | nee, één keer per cloud | `just spike-ducklake-run restore` |
| dlt, boto3, DuckDB `httpfs` en Polars werken op de versies uit `uv.lock` en de nieuwste versies | nee, na elke upgrade en één keer per cloud | `just spike-ducklake-run clients` |

De recepten van de spike lezen bucket, endpoint, regio en sleutel uit het secrets-bestand.
Op een andere cloud kan een operator die regels zelf invullen, en `just spike-ducklake-bucket` werkt alleen op OVHcloud.
Een run op een andere cloud is niet getest.
