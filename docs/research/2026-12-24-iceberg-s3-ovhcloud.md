# Iceberg op de S3 van OVHcloud werkt met een leessleutel per tabel, vraagt alleen voor PyArrow een checksum-instelling, en verwijdert oude bestanden met onderhoud in Trino

**Indeling en policy.**
Beide indelingen van Iceberg werken met een S3-policy per tabel, dus ook `write.object-storage.enabled=true`.
De hash van die instelling staat binnen de map van de tabel, en een lezer met een policy op die map kreeg een weigering op alle 17 bestanden van een andere tabel.

**Checksums.**
DuckDB, Trino, Flink en PyIceberg met fsspec werken op OVHcloud zonder instelling voor checksums.
Alleen PyIceberg met PyArrow 27 kan zonder instelling niet lezen, en `AWS_RESPONSE_CHECKSUM_VALIDATION=when_required` lost dat op.
`AWS_REQUEST_CHECKSUM_CALCULATION=when_required`, waar het issue naar vraagt, is voor geen van de engines nodig.

**Onderhoud.**
Trino verwijdert met `expire_snapshots` en `remove_orphan_files` echt objecten van S3, en Lakekeeper doet dat met een purge van een hele tabel.
`expire_snapshots` van PyIceberg verwijdert geen enkel object.
`remove_orphan_files` met een drempel van `0s` beschadigde een tabel waar Flink op dat moment naar schreef, terwijl de job op `RUNNING` bleef staan.
Het advies is om de ondergrens van `7d` te houden die Trino standaard heeft.
Die waarde is deels redenering, want alleen `0s` en `1h` zijn gemeten.

Deze notitie hoort bij #369.
Ze bouwt voort op #94, #164, #226 en #247, en is de tegenhanger van [de notitie over DuckLake](2026-12-24-ducklake-s3-ovhcloud.md) van #368.
Alle data is synthetisch, en alle tijden zijn UTC.

## Versies en omgeving

De regels `RESULT` komen uit één volledige run van `just spike-iceberg-s3` op commit `d0799f2c`, tenzij de tekst een andere bron noemt.
De run begon met een nieuwe bucket en liep op 24 december 2026 van 20:52:14 tot 21:35:32, met exit 0.
Hij gaf 108 regels `RESULT`, waarvan 104 met `werkt` en 4 met `faalt`.

| Onderdeel | Versie of waarde |
|---|---|
| DuckDB | 2.0.1, met de extensies `httpfs` (`f71cfdb4bf`) en `iceberg` (`f979b5b28a`) |
| PyIceberg | 0.12.0, met PyArrow 27.0.0 of met s3fs 2026.9.0, aiobotocore 3.10.0 en botocore 1.43.117 |
| Trino | 484, image `dhi.io/trino:484-compat` op digest `sha256:31919c97…`, meldt zich als `484-dirty` |
| Flink | 2.3.1, eigen image op `dhi.io/flink:2.3` met digest `sha256:6db47301…`, met `iceberg-flink-runtime-2.3` 1.12.0 en `iceberg-aws-bundle` 1.12.0 |
| Catalogus | Lakekeeper v0.15.3, image `quay.io/lakekeeper/catalog` op digest `sha256:44c71546…`, met delete-profiel `hard` (een drop geldt direct, zonder bewaartijd), zonder STS (tijdelijke S3-sleutels) en zonder remote signing (de catalogus ondertekent elk S3-verzoek) |
| Catalogusdatabase | PostgreSQL 18, image `dhi.io/postgres:18-alpine` op digest `sha256:8bffc47f…` |
| Runner | `ghcr.io/astral-sh/uv:0.9-python3.13-bookworm-slim` op digest `sha256:531f855b…`, met boto3 1.43.117 |
| OpenTofu | v1.13.13, met de providers `ovh/ovh` 2.27.0 en `hashicorp/random` 3.9.1 |
| OVHcloud | Object Storage, regio `GRA`, endpoint `https://s3.gra.io.cloud.ovh.net` |
| Bucket | `srdp-iceberg-s3-spike-f1d4060b`, nieuw in het project `srdp-hhs-dev`, met één eigenaar en twee lezers |
| Runtime | Docker CLI 29.10.2 naar rootless Podman 5.8.4 via `DOCKER_HOST`, Compose-project `srdp-iceberg-s3-spike` |

De runtimeversies komen uit de regel `VERSIONS` die elk deel van de run logt.

```text
VERSIONS duckdb 2.0.1 (httpfs f71cfdb4bf, iceberg f979b5b28a), pyiceberg 0.12.0, pyarrow 27.0.0, s3fs 2026.9.0, aiobotocore 3.10.0, botocore 1.43.117, boto3 1.43.117, trino 484-dirty, flink 2.3.1, mode both, run 20261224-205343
```

De regels in de codeblokken staan letterlijk in het log van de volledige run, tenzij de tekst een andere bron noemt.
Een proef is een losse meting naast die run, met een eigen script.
De logs staan op de machine van de spike en zitten niet in git.

In een regel `RESULT` betekent `werkt` dat een stap deed wat hij op een platform moet doen.
Een geweigerde read op een andere tabel is dus `werkt`.
De run gaf nergens `werkt met omweg`, en de kolom "Vraagt een omweg" hieronder is een oordeel van deze notitie.

## Uitkomst per kernvraag

| Kernvraag | Werkt | Vraagt een omweg | Faalt |
|---|---|---|---|
| 1. Indeling en policy | Beide indelingen met een policy op de map van de tabel | Een gewijzigde policy werkt niet altijd direct, dus wacht tot de weigeringen stoppen | Een datamap buiten de tabel met `write.data.path`, want Lakekeeper weigert die |
| 2. Checksums | DuckDB, PyIceberg met fsspec, Trino en Flink in elke gemeten stand | PyIceberg met PyArrow, met `AWS_RESPONSE_CHECKSUM_VALIDATION=when_required` | PyIceberg met PyArrow zonder die variabele, bij het lezen |
| 3. Onderhoud | `optimize`, `optimize_manifests`, `expire_snapshots` en `remove_orphan_files` in Trino, en de purge van Lakekeeper | `expire_snapshots` van PyIceberg, want Trino moet daarna de bestanden opruimen | `remove_orphan_files` met `0s` terwijl Flink schrijft |

## Indeling en policy

### Waar de bestanden staan

De spike maakte per indeling twee tabellen, `own` en `other`, en liet alle vier de engines naar beide schrijven.
De indeling `default` heeft geen extra eigenschap, en `hash` heeft `write.object-storage.enabled=true`.
De tabel geeft het pad binnen de map van de tabel.

| Schrijver | `default` | `hash` |
|---|---|---|
| PyIceberg 0.12.0 | `data/<bestand>` | `data/dddd/dddd/dddd/dddddddd/<bestand>`, met een binaire hash |
| Flink 2.3.1 | `data/<bestand>` | `data/dddd/dddd/dddd/dddddddd/<bestand>`, met een binaire hash |
| Trino 484 | `data/<bestand>` | `data/<6 tekens>/<bestand>`, met een eigen vorm van de hash |
| DuckDB 2.0.1 | `data/<bestand>` | `data/<bestand>`, want DuckDB negeert de eigenschap |

```text
RESULT {"part": "layout", "case": "hash duckdb write", "outcome": "werkt", "detail": "own: table-prefix data/01a2a9d8-636f-7911-90c0-d3b594d6540f.parquet"}
RESULT {"part": "layout", "case": "hash pyiceberg write", "outcome": "werkt", "detail": "own: table-prefix-hash data/1100/0011/0111/01101111/00000-0-0d84d2a7-966a-4b0d-9a45-c5ca60a53e7c.parquet"}
RESULT {"part": "layout", "case": "hash trino write", "outcome": "werkt", "detail": "own: table-prefix data/1StT3A/20261224_205741_00004_ggrzp-5a0bce0b-5425-43ca-a051-a94c25d21c3a.parquet"}
RESULT {"part": "layout", "case": "hash flink write", "outcome": "werkt", "detail": "own: table-prefix-hash data/0101/0110/0001/00000100/00000-0-5423168f-89d7-468f-9f7b-e0cbb7ab8389-00001.parquet"}
```

Het woord `table-prefix` betekent dat het bestand in de map van de tabel staat, en `table-prefix-hash` dat er ook een binaire hash in het pad zit.
De spike herkent alleen die binaire vorm, dus Trino staat er als `table-prefix`, terwijl het pad wel een hash heeft (`1StT3A`).
Alle bestanden van alle schrijvers stonden in beide indelingen binnen de map van de tabel.

Het issue nam aan dat een policy per prefix niet meer past zodra `write.object-storage.enabled` aan staat.
Dat klopt niet, want de hash komt na de map van de tabel.
De policy zou pas breken als de datamap buiten de tabel ligt, en dat vraagt de eigenschap `write.data.path`.
Lakekeeper weigert die eigenschap bij het maken van een tabel.

```text
RESULT {"part": "layout", "case": "write.data.path create", "outcome": "faalt", "detail": "TableAlreadyExistsError: FailedToSetProperties: Properties contain unsupported property: 'write.data.path'"}
```

De naam `TableAlreadyExistsError` komt van PyIceberg en is misleidend, want de tabel bestond nog niet.
Volgens de broncode van Lakekeeper v0.15.3 (`crates/lakekeeper/src/server/tables.rs`) geldt de weigering ook bij het wijzigen van een tabel, en ook voor `write.object-storage.path` en `write.folder-storage.path`.

### Wat een lezer met één sleutel ziet

Elke lezer is een eigen S3-gebruiker met een policy op de map van één tabel.
De policy geeft `s3:GetObject` op `<map>/*` en `s3:ListBucket` met een `Condition` op `s3:prefix`.
De spike maakte deze tabellen via PyIceberg, en dan is de map alleen een UUID die Lakekeeper kiest, zonder de naam van de tabel of de namespace.
In een eerdere proef kreeg een tabel die Trino maakte een map met een andere vorm, `<tabel>-<32 hextekens>`.
Wie een policy schrijft, kan de map dus niet uit de naam van de tabel afleiden.
De spike leest de map daarom uit de catalogus en zet hem daarna in de policy.

```text
POLICY {"default": {"objects": ["w/20261224-205343/01a2a9d7-a915-72c1-a0c3-510ad045fb3a/*"], "list_prefixes": ["w/20261224-205343/01a2a9d7-a915-72c1-a0c3-510ad045fb3a/", "w/20261224-205343/01a2a9d7-a915-72c1-a0c3-510ad045fb3a/*"]}, "hash": {"objects": ["w/20261224-205343/01a2a9d7-bab9-70b4-b501-1f63f3e3aa81/*"], "list_prefixes": ["w/20261224-205343/01a2a9d7-bab9-70b4-b501-1f63f3e3aa81/", "w/20261224-205343/01a2a9d7-bab9-70b4-b501-1f63f3e3aa81/*"]}}
```

De lezer van `own` probeerde daarna beide tabellen te lezen.
Met boto3 vroeg hij elk bestand apart op, en de 17 bestanden per tabel zijn data en metadata samen.
Met PyIceberg en DuckDB las hij de tabel als geheel, en op de andere tabel stopte die read bij de eerste weigering.
`found=17` telt de objecten in de LIST, en `found=10` telt de rijen die de engine las, wat alle rijen van de tabel zijn.

```text
RESULT {"part": "layout", "case": "default boto3 reader", "outcome": "werkt", "detail": "own allowed=17 denied=0, other allowed=0 denied=17"}
RESULT {"part": "layout", "case": "default boto3 list own", "outcome": "werkt", "detail": "found=17"}
RESULT {"part": "layout", "case": "default boto3 list other", "outcome": "werkt", "detail": "refused: HTTP 403 AccessDenied: Access Denied."}
RESULT {"part": "layout", "case": "default boto3 list bucket", "outcome": "werkt", "detail": "refused: HTTP 403 AccessDenied: Access Denied."}
RESULT {"part": "layout", "case": "default pyiceberg reader own", "outcome": "werkt", "detail": "found=10"}
RESULT {"part": "layout", "case": "default pyiceberg reader other", "outcome": "werkt", "detail": "refused: OSError: When reading information for key 'w/20261224-205343/01a2a9d7-b450-7122-bb0c-d476d035417c/metadata/snap-2867845195640012148-1-5b3d83a0-d9e8-43af-9c5b-ab9e7eb4eb7b.avro' in bucket 'srdp-iceberg-s3-spike-f1d4060b': AWS Error ACCESS_DENIED during HeadObject operation: No response body."}
RESULT {"part": "layout", "case": "default duckdb reader own", "outcome": "werkt", "detail": "found=10"}
RESULT {"part": "layout", "case": "default duckdb reader other", "outcome": "werkt", "detail": "refused: HTTPException: HTTP Error: HTTP GET error reading 's3://srdp-iceberg-s3-spike-f1d4060b/w/20261224-205343/01a2a9d7-b450-7122-bb0c-d476d035417c/metadata/snap-2867845195640012148-1-5b3d83a0-d9e8-43af-9c5b-ab9e7eb4eb7b.avro' (HTTP 403 Forbidden) AccessDenied: Access Denied. Authentication Failure - this is usually caused by invalid or missing credentials. * Credentials are provided, but they did not w"}
```

De lezer van de indeling `hash` gaf hetzelfde beeld.

```text
RESULT {"part": "layout", "case": "hash boto3 reader", "outcome": "werkt", "detail": "own allowed=17 denied=0, other allowed=0 denied=17"}
RESULT {"part": "layout", "case": "hash boto3 list own", "outcome": "werkt", "detail": "found=17"}
RESULT {"part": "layout", "case": "hash boto3 list other", "outcome": "werkt", "detail": "refused: HTTP 403 AccessDenied: Access Denied."}
RESULT {"part": "layout", "case": "hash boto3 list bucket", "outcome": "werkt", "detail": "refused: HTTP 403 AccessDenied: Access Denied."}
RESULT {"part": "layout", "case": "hash pyiceberg reader own", "outcome": "werkt", "detail": "found=10"}
RESULT {"part": "layout", "case": "hash pyiceberg reader other", "outcome": "werkt", "detail": "refused: OSError: When reading information for key 'w/20261224-205343/01a2a9d7-c4a8-7688-a1b3-b47f72337232/metadata/snap-849180664336711560-1-2da977cc-b563-4bf3-9d3a-8084c1e60dac.avro' in bucket 'srdp-iceberg-s3-spike-f1d4060b': AWS Error ACCESS_DENIED during HeadObject operation: No response body."}
RESULT {"part": "layout", "case": "hash duckdb reader own", "outcome": "werkt", "detail": "found=10"}
RESULT {"part": "layout", "case": "hash duckdb reader other", "outcome": "werkt", "detail": "refused: HTTPException: HTTP Error: HTTP GET error reading 's3://srdp-iceberg-s3-spike-f1d4060b/w/20261224-205343/01a2a9d7-c4a8-7688-a1b3-b47f72337232/metadata/snap-849180664336711560-1-2da977cc-b563-4bf3-9d3a-8084c1e60dac.avro' (HTTP 403 Forbidden) AccessDenied: Access Denied. Authentication Failure - this is usually caused by invalid or missing credentials. * Credentials are provided, but they did not wo"}
```

Beide indelingen werken dus met een leessleutel per tabel.
De lezer leest zijn eigen tabel volledig, en S3 weigert elk bestand van de andere tabel, de LIST daarvan en de LIST van de hele bucket.
De weigering komt van S3 zelf, want Lakekeeper draaide in de spike zonder authenticatie.

Trino en Flink lazen niet met een beperkte sleutel.
Alle schrijvers gebruikten de sleutel van de eigenaar, dus een schrijfsleutel per tabel is niet gemeten.

### Een gewijzigde policy werkt niet altijd direct

Tijdens de bouw van de spike kreeg een sleutel na een wijziging van zijn policy eerst weigeringen op zijn eigen tabel, en daarna afwisselend toestemming en weigering.
GET, HEAD en LIST veranderden niet tegelijk.

| Meting | Waarneming |
|---|---|
| Eerdere run | De lezer kreeg op `hash` ongeveer 135 s na de wijziging nog een weigering, na 30 goede rondes op rij |
| Proef direct daarna | 3 weigeringen in 4560 verzoeken, ongeveer 160 s na de wijziging |
| Tweede proef | 0 weigeringen in 5976 verzoeken, van ongeveer 4,5 tot 7 minuten na de wijziging |
| Proef met 6 minuten rust na de wijziging | De eerste verzoeken kregen nog ongeveer 7 s lang af en toe een weigering |
| Laatste run vóór de volledige run | HEAD en LIST op `hash` geweigerd tot 73,3 s na het eerste verzoek, en dat was ongeveer 5 minuten na de wijziging |
| Volledige run | 0 weigeringen in 436 en 396 rondes |

In de volledige run waren de sleutels nieuw, en ze hadden nog geen verzoek gedaan toen de policy veranderde.
In de eerdere metingen waren de sleutels al in gebruik.
Dat past bij servers die elk een kopie van de policy per sleutel bewaren en die pas na een verzoek vernieuwen.
Die verklaring is een afleiding, en één run bewijst haar niet.

**Niet getest is of een ingetrokken recht direct stopt.**
Ga er voor de beveiliging van uit dat een sleutel na het beperken van zijn policy nog een tijd kan lezen.
[Spike #164](2026-12-23-toegang-opslag-ovhcloud.md) mat iets verwants, want een ingetrokken credential las daar nog ongeveer 1540 s.
Het verwijderen van de hele gebruiker leidde in die spike binnen 34 s en 177 s tot een weigering.

## Checksums

De AWS SDK's rekenen sinds enige tijd standaard checksums mee, en twee variabelen zetten dat terug.
`AWS_REQUEST_CHECKSUM_CALCULATION` gaat over wat de client meestuurt, en `AWS_RESPONSE_CHECKSUM_VALIDATION` over wat hij bij het lezen opvraagt.
De spike draaide elke client zonder de variabelen (`default`), met alleen de eerste op `when_required` (`request`), en met beide op `when_required` (`both`).
Trino draaide daarnaast met `s3.checksum-algorithm=CRC32` (`crc32`).

| Engine | S3-client | Versie van de client | Instelling voor checksums | Uitkomst op OVHcloud |
|---|---|---|---|---|
| DuckDB 2.0.1 | eigen client in de extensie `httpfs` | `f71cfdb4bf` | geen, de variabelen hebben geen effect | werkt in `default`, `request` en `both` |
| PyIceberg 0.12.0 met PyArrow 27.0.0 | AWS SDK voor C++ | 1.11.920 | `AWS_RESPONSE_CHECKSUM_VALIDATION=when_required` is nodig | leest niet in `default` en `request`, werkt in `both` en met alleen de response-variabele |
| PyIceberg 0.12.0 met s3fs 2026.9.0 (fsspec) | aiobotocore met botocore | 3.10.0 en 1.43.117 | geen nodig, beide variabelen hebben effect | werkt in `default`, `request` en `both` |
| Trino 484 | eigen S3-bestandssysteem op de AWS SDK voor Java v2 | 2.55.12 | `s3.checksum-algorithm`, standaard `DEFAULT` | werkt in `default`, `request`, `both` en `crc32` |
| Flink 2.3.1 | `S3FileIO` van Iceberg op de AWS SDK voor Java v2 | 2.54.17 | geen nodig, de request-variabele heeft effect | werkt in `default`, `request` en `both` |

Wat DuckDB, PyArrow en s3fs per stand aan headers sturen, en de versie van de AWS SDK voor C++, komt uit een proef tegen een lokale HTTP-server.

"Werkt" betekent hier een kleine write, een multipart upload en een volledige read.
Bij PyIceberg en Trino hoort daar ook het verwijderen van objecten bij.
De spike stuurt vanuit DuckDB en Flink geen delete, dus daarover zegt deze meting niets.

In `default` waren dit de regels, met de multipart uploads van elke client.
Bij `delete` is `planted` het aantal objecten dat de spike neerzette om te verwijderen, en `left` het aantal daarvan dat bleef staan.

```text
RESULT {"part": "checksums", "case": "duckdb small mode=default", "outcome": "werkt", "detail": "data files=1"}
RESULT {"part": "checksums", "case": "duckdb multipart mode=default", "outcome": "werkt", "detail": "79369025 bytes in 3 parts"}
RESULT {"part": "checksums", "case": "duckdb read mode=default", "outcome": "werkt", "detail": "count=2000002 scanned characters=72000072"}
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow small mode=default", "outcome": "werkt", "detail": "data files=1"}
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow multipart mode=default", "outcome": "faalt", "detail": "OSError: AWS Error [code 138] during GetObject operation: Value for x-amz-checksum-mode header is invalid. (Request ID: tx28cda22b44444773a0f08-006b2d895c); data files stored before the error: 82267136 bytes in 8 parts"}
RESULT {"part": "checksums", "case": "pyiceberg-fsspec small mode=default", "outcome": "werkt", "detail": "data files=1"}
RESULT {"part": "checksums", "case": "pyiceberg-fsspec multipart mode=default", "outcome": "werkt", "detail": "82266445 bytes in 2 parts"}
RESULT {"part": "checksums", "case": "pyiceberg-fsspec read mode=default", "outcome": "werkt", "detail": "count=2000002 scanned characters=144000144"}
RESULT {"part": "checksums", "case": "pyiceberg-fsspec delete mode=default", "outcome": "werkt", "detail": "planted=1 left=0 other removed=0 added=0"}
RESULT {"part": "checksums", "case": "trino small mode=default", "outcome": "werkt", "detail": "data files=1"}
RESULT {"part": "checksums", "case": "trino multipart mode=default", "outcome": "werkt", "detail": "20142110 bytes in 4 parts"}
RESULT {"part": "checksums", "case": "trino read mode=default", "outcome": "werkt", "detail": "count=1000002 scanned characters=36000072"}
RESULT {"part": "checksums", "case": "trino delete mode=default", "outcome": "werkt", "detail": "planted=2 left=0 other removed=0 added=0"}
RESULT {"part": "checksums", "case": "flink small mode=default", "outcome": "werkt", "detail": "data files=1"}
RESULT {"part": "checksums", "case": "flink multipart mode=default", "outcome": "werkt", "detail": "22718 bytes in a single PUT, 26769960 bytes in 6 parts"}
RESULT {"part": "checksums", "case": "flink read mode=default", "outcome": "werkt", "detail": "count=400002 scanned characters=40000200"}
```

### PyArrow leest niet zonder de response-variabele

De regel `pyiceberg-pyarrow multipart` met `faalt` is een fout bij het lezen.
De upload in 8 delen was gelukt.
Voor de commit las PyIceberg daarna de manifest list van de vorige snapshot, en die GetObject weigerde OVHcloud.
Een manifest list is het bestand dat de manifests van één snapshot opsomt, en een manifest somt databestanden op.
De stappen `read` en `delete` draaiden daarna niet meer.
Met alleen de request-variabele bleef de fout gelijk.

```text
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow multipart mode=request", "outcome": "faalt", "detail": "OSError: AWS Error [code 138] during GetObject operation: Value for x-amz-checksum-mode header is invalid. (Request ID: tx6c2e2c47190542eeb5218-006b2d8ab0); data files stored before the error: 82256796 bytes in 8 parts"}
```

Met beide variabelen werkte elke stap.

```text
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow small mode=both", "outcome": "werkt", "detail": "data files=1"}
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow multipart mode=both", "outcome": "werkt", "detail": "82247283 bytes in 8 parts"}
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow read mode=both", "outcome": "werkt", "detail": "count=2000002 scanned characters=144000144"}
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow delete mode=both", "outcome": "werkt", "detail": "planted=1 left=0 other removed=0 added=1"}
```

Een proef met alleen `AWS_RESPONSE_CHECKSUM_VALIDATION=when_required` werkte ook, dus die ene variabele is genoeg.
De volgende regels komen uit het log van die proef, `iceberg-s3-probe-pyarrow-response-only.log`.

```text
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow small mode=response", "outcome": "werkt", "detail": "data files=1"}
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow multipart mode=response", "outcome": "werkt", "detail": "82275094 bytes in 8 parts"}
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow read mode=response", "outcome": "werkt", "detail": "count=2000002 scanned characters=144000144"}
RESULT {"part": "checksums", "case": "pyiceberg-pyarrow delete mode=response", "outcome": "werkt", "detail": "planted=1 left=0 other removed=0 added=1"}
```

De oorzaak is de spelling van één header.
De AWS SDK voor C++ stuurt bij het lezen `x-amz-checksum-mode: enabled`, en OVHcloud accepteert alleen `ENABLED`.
Een proef met boto3 op hetzelfde object, waarin alleen die header verschilde, gaf HTTP 200 met `ENABLED`, HTTP 200 zonder de header en HTTP 400 met `enabled`.

### Trino en Flink hebben de request-variabele niet nodig

Trino gebruikt een eigen S3-bestandssysteem en geen `S3FileIO`, anders dan het issue aannam.
In de broncode van Trino 484 staan beide checksum-instellingen vast op `WHEN_REQUIRED`.
Gelijke uitkomsten bewijzen niet dat Trino de variabele negeert, want ook Flink en s3fs werken met en zonder.
De checksum die OVHcloud bij een object bewaart, laat het verschil wel zien.
Een proef las die waarde uit bij alle objecten van vier eerdere runs, met dezelfde versies.

| Client | `default` | `request` | `both` | `crc32` |
|---|---|---|---|---|
| DuckDB | CRC64NVME | CRC64NVME | CRC64NVME | niet gedraaid |
| PyIceberg met fsspec | CRC32 | CRC64NVME | CRC64NVME | niet gedraaid |
| Flink | CRC32 | CRC64NVME | CRC64NVME | niet gedraaid |
| Trino | CRC64NVME | CRC64NVME | CRC64NVME | CRC32 |

De tabel geldt voor databestanden en Avro-bestanden die in één PUT zijn geschreven.
PyArrow ontbreekt, omdat het elk bestand als multipart upload schrijft en OVHcloud voor die objecten geen checksum toont.
DuckDB stuurt geen checksum mee en heeft toch CRC64NVME, dus die waarde voegt OVHcloud waarschijnlijk zelf toe.
CRC32 komt dan van de client.
Flink reageert dus op de request-variabele, en Trino niet.
Bij multipart uploads van Trino is dat alleen uit de broncode af te leiden.
Het effect van de response-variabele op Trino en Flink is niet gemeten.

`s3.checksum-algorithm=CRC32` laat Trino zelf een checksum meesturen, en OVHcloud accepteert die ook bij een multipart upload.

```text
RESULT {"part": "checksums", "case": "trino small mode=crc32", "outcome": "werkt", "detail": "data files=1"}
RESULT {"part": "checksums", "case": "trino multipart mode=crc32", "outcome": "werkt", "detail": "20128395 bytes in 4 parts"}
RESULT {"part": "checksums", "case": "trino read mode=crc32", "outcome": "werkt", "detail": "count=1000002 scanned characters=36000072"}
RESULT {"part": "checksums", "case": "trino delete mode=crc32", "outcome": "werkt", "detail": "planted=2 left=0 other removed=0 added=0"}
```

## Onderhoud

De spike vulde per indeling drie tabellen met Trino.
`by_trino` en `by_pyiceberg` kregen elk 10 inserts, een update en een delete, en `neighbour` kreeg 2 inserts en geen onderhoud.
De vier acties van Trino en de purge draaiden op `by_trino`.
De expire van PyIceberg, de opruiming daarna en de drop zonder purge draaiden op `by_pyiceberg`.
Voor en na elke actie maakte de spike een LIST van alle objecten van de run.
Na elke actie las Trino de eigen tabel, als die nog bestond, en `neighbour` volledig terug.
Geen enkele actie liet een verwijzing naar een ontbrekend bestand achter (`dangling=0`), en geen enkele raakte de buurtabel (`neighbour_dangling=0`).

De tabel geeft per actie wie hem draait en wat er op S3 verandert.
De aantallen per soort waren in beide indelingen gelijk.

| Actie | Wie draait hem | Verdwenen objecten | Nieuwe objecten | Objecten voor en na, `default` | Objecten voor en na, `hash` |
|---|---|---|---|---|---|
| `rewrite_data_files` (`optimize`) | Trino | geen | 18 | 133 → 151 | 185 → 203 |
| `rewrite_manifests` (`optimize_manifests`) | Trino | geen | 3 | 151 → 154 | 203 → 206 |
| `expire_snapshots`, `0s` | Trino | 62, namelijk 11 data, 2 delete, 25 manifest, 13 manifest list en 11 statistiek | 1 | 154 → 93 | 206 → 145 |
| `remove_orphan_files`, `0s` | Trino | 2, de twee wezen die de spike had neergezet | geen | 95 → 93 | 147 → 145 |
| `expire_snapshots` | PyIceberg | geen | 1 | 93 → 94 | 145 → 146 |
| `remove_orphan_files` daarna, `0s` | Trino | 21, namelijk 11 manifest list en 10 statistiek | geen | 94 → 73 | 146 → 125 |
| `purge_table` | Lakekeeper | alle 21 van de tabel, namelijk 1 data, 3 manifest, 1 manifest list en 16 metadata-JSON | geen | 73 → 52 | 125 → 104 |
| `drop_table` zonder purge | Lakekeeper | geen, alle 41 van de tabel blijven staan | geen | 52 → 52 | 104 → 104 |

De aantallen voor en na volgen uit `removed`, `added` en `kept` in de regels hieronder.
`kept` is het aantal objecten dat er zowel voor als na de actie was.
`leftover` telt de objecten die de actie had moeten verwijderen en die er nog staan.
`unreferenced` telt de objecten in de map van de tabel waar de metadata na de actie niet naar verwijst.
Een wees is zo'n object zonder verwijzing.

```text
RESULT {"part": "maintenance", "case": "default trino rewrite_data_files", "outcome": "werkt", "detail": "removed=0 added=18 kept=133 leftover=0 dangling=0 neighbour_dangling=0"}
OBJECTS default trino rewrite_data_files {"removed": {}, "added": {"data": 1, "manifest": 14, "manifest-list": 1, "metadata-json": 1, "statistics": 1}, "leftover": {}, "unreferenced": {}, "dangling": {}, "neighbour_dangling": {}, "other": []}
RESULT {"part": "maintenance", "case": "default trino rewrite_manifests", "outcome": "werkt", "detail": "removed=0 added=3 kept=151 leftover=0 dangling=0 neighbour_dangling=0"}
OBJECTS default trino rewrite_manifests {"removed": {}, "added": {"manifest": 1, "manifest-list": 1, "metadata-json": 1}, "leftover": {}, "unreferenced": {}, "dangling": {}, "neighbour_dangling": {}, "other": []}
RESULT {"part": "maintenance", "case": "default trino expire_snapshots", "outcome": "werkt", "detail": "removed=62 added=1 kept=92 leftover=0 dangling=0 neighbour_dangling=0"}
OBJECTS default trino expire_snapshots {"removed": {"data": 11, "delete": 2, "manifest": 25, "manifest-list": 13, "statistics": 11}, "added": {"metadata-json": 1}, "leftover": {}, "unreferenced": {}, "dangling": {}, "neighbour_dangling": {}, "other": []}
RESULT {"part": "maintenance", "case": "default trino remove_orphan_files", "outcome": "werkt", "detail": "removed=2 added=0 kept=93 leftover=0 dangling=0 neighbour_dangling=0"}
OBJECTS default trino remove_orphan_files {"removed": {"data": 2}, "added": {}, "leftover": {}, "unreferenced": {}, "dangling": {}, "neighbour_dangling": {}, "other": []}
ORPHANS default trino remove_orphan_files {"data/0000/0000/0000/00000000/orphan.parquet": "gone", "data/orphan.parquet": "gone"}
RESULT {"part": "maintenance", "case": "default pyiceberg expire_snapshots", "outcome": "werkt", "detail": "removed=0 added=1 kept=93 leftover=0 dangling=0 neighbour_dangling=0"}
OBJECTS default pyiceberg expire_snapshots {"removed": {}, "added": {"metadata-json": 1}, "leftover": {}, "unreferenced": {"manifest-list": 11, "statistics": 10}, "dangling": {}, "neighbour_dangling": {}, "other": []}
RESULT {"part": "maintenance", "case": "default trino remove_orphan_files after pyiceberg", "outcome": "werkt", "detail": "removed=21 added=0 kept=73 leftover=0 dangling=0 neighbour_dangling=0"}
OBJECTS default trino remove_orphan_files after pyiceberg {"removed": {"manifest-list": 11, "statistics": 10}, "added": {}, "leftover": {}, "unreferenced": {}, "dangling": {}, "neighbour_dangling": {}, "other": []}
RESULT {"part": "maintenance", "case": "default lakekeeper purge_table", "outcome": "werkt", "detail": "removed=21 added=0 kept=52 leftover=0 dangling=0 neighbour_dangling=0"}
OBJECTS default lakekeeper purge_table {"removed": {"data": 1, "manifest": 3, "manifest-list": 1, "metadata-json": 16}, "added": {}, "leftover": {}, "unreferenced": {}, "dangling": {}, "neighbour_dangling": {}, "other": []}
RESULT {"part": "maintenance", "case": "default lakekeeper drop_table", "outcome": "werkt", "detail": "removed=0 added=0 kept=52 leftover=0 dangling=0 neighbour_dangling=0"}
OBJECTS default lakekeeper drop_table {"removed": {}, "added": {}, "leftover": {}, "unreferenced": {"data": 11, "delete": 2, "manifest": 13, "manifest-list": 1, "metadata-json": 14}, "dangling": {}, "neighbour_dangling": {}, "other": []}
```

De regels van `hash` verschillen alleen in `kept`.

```text
RESULT {"part": "maintenance", "case": "hash trino rewrite_data_files", "outcome": "werkt", "detail": "removed=0 added=18 kept=185 leftover=0 dangling=0 neighbour_dangling=0"}
RESULT {"part": "maintenance", "case": "hash trino rewrite_manifests", "outcome": "werkt", "detail": "removed=0 added=3 kept=203 leftover=0 dangling=0 neighbour_dangling=0"}
RESULT {"part": "maintenance", "case": "hash trino expire_snapshots", "outcome": "werkt", "detail": "removed=62 added=1 kept=144 leftover=0 dangling=0 neighbour_dangling=0"}
RESULT {"part": "maintenance", "case": "hash trino remove_orphan_files", "outcome": "werkt", "detail": "removed=2 added=0 kept=145 leftover=0 dangling=0 neighbour_dangling=0"}
RESULT {"part": "maintenance", "case": "hash pyiceberg expire_snapshots", "outcome": "werkt", "detail": "removed=0 added=1 kept=145 leftover=0 dangling=0 neighbour_dangling=0"}
RESULT {"part": "maintenance", "case": "hash trino remove_orphan_files after pyiceberg", "outcome": "werkt", "detail": "removed=21 added=0 kept=125 leftover=0 dangling=0 neighbour_dangling=0"}
RESULT {"part": "maintenance", "case": "hash lakekeeper purge_table", "outcome": "werkt", "detail": "removed=21 added=0 kept=104 leftover=0 dangling=0 neighbour_dangling=0"}
RESULT {"part": "maintenance", "case": "hash lakekeeper drop_table", "outcome": "werkt", "detail": "removed=0 added=0 kept=104 leftover=0 dangling=0 neighbour_dangling=0"}
```

### Wat elke actie wel en niet doet

- Herschrijven maakt eerst meer objecten.
  De oude bestanden horen nog bij oude snapshots, en pas `expire_snapshots` van Trino verwijdert ze.
- PyIceberg verwijdert niets van S3.
  `expire_snapshots` haalt de snapshots alleen uit de metadata, en `remove_orphan_files` van Trino ruimt daarna de bestanden op.
  In een proef met `optimize` vooraf bleven zo 48 objecten zonder verwijzing achter, waaronder 11 databestanden en 2 delete-bestanden, en Trino verwijderde ze alle 48.
- Een drop zonder purge laat alles staan.
  De spike keek 60 s, en alle 41 objecten bleven.
  De tabel is dan uit de catalogus, dus `remove_orphan_files` kan er naar verwachting niet meer bij, wat niet gemeten is.
- Een expire kan de kolomstatistieken meenemen.
  Een statistiekbestand hoort bij één snapshot, en in de run had de overgebleven snapshot er geen.
  Een proef met `SHOW STATS` gaf daarna `NULL` voor het aantal verschillende waarden.
  `ANALYZE` na het onderhoud ligt voor de hand en is niet getest.
- De metadata-JSON-bestanden verdwenen alleen met de purge.
  `by_trino` eindigde met 1 databestand en 16 metadata-JSON-bestanden.
  De spike zette geen eigenschap die ze beperkt, zoals `write.metadata.delete-after-commit.enabled`, en met zo'n eigenschap kan de uitkomst anders zijn.
- PyArrow laat na een delete een leeg object `data/` achter.
  Dat is de `added=1` in de regel `pyiceberg-pyarrow delete`.
  In een proef liet `remove_orphan_files` zo'n object staan, en de purge van Lakekeeper verwijderde het.

### De purge loopt op de achtergrond

De aanroep van de purge is een verzoek aan Lakekeeper, en de bucket is nog vol als het antwoord komt.
De spike maakte elke 5 s een LIST tot de map leeg was, dus de tijden zijn bovengrenzen.

```text
WATCH default lakekeeper purge_table waited=5.1 s left=0
WATCH hash lakekeeper purge_table waited=10.2 s left=0
WATCH default lakekeeper drop_table waited=61.2 s left=41
WATCH hash lakekeeper drop_table waited=61.4 s left=41
```

In een proef met een LIST elke 0,1 s kwam het antwoord na 0,01 s, was het eerste object weg na 6,11 s en het laatste van de 33 na 6,55 s.
De spike riep de purge aan met `purge_table` van PyIceberg, en `DROP TABLE` vanuit Trino is niet gemeten.
De warehouse had het delete-profiel `hard`, en met een ander profiel is de wachttijd niet gemeten.

### Trino weigert standaard een korte drempel

Trino 484 accepteert standaard geen `retention_threshold` onder `7d` voor `expire_snapshots` en `remove_orphan_files`.
Een proef met die ondergrens gaf bij `expire_snapshots` deze fout, en bij `remove_orphan_files` dezelfde met zijn eigen namen.

```text
Retention specified (0.00s) is shorter than the minimum retention configured in the system (7.00d). Minimum retention can be changed with iceberg.expire-snapshots.min-retention configuration property or iceberg.expire_snapshots_min_retention session property
```

De tekst komt uit het log van die proef, `iceberg-s3-probe-maintenance.log`.
Volgens die tekst en de broncode van Trino 484 kan een sessie de ondergrens dus zelf verlagen, met `iceberg.expire_snapshots_min_retention` en `iceberg.remove_orphan_files_min_retention`.
Dat verlagen is niet gemeten.
De spike zet `iceberg.expire-snapshots.min-retention=0s` en `iceberg.remove-orphan-files.min-retention=0s`, omdat zijn bestanden pas seconden oud zijn.
Die twee regels horen niet op een platform, zoals de volgende sectie laat zien.

## Opruimen terwijl Flink schrijft

Een Flink-job schreef 5000 rijen per seconde naar een tabel, met een checkpoint elke 30 s.
Tussen twee checkpoints staan er databestanden op S3 die Flink al afgesloten heeft en nog niet gecommit heeft.
Voor `remove_orphan_files` zien die bestanden eruit als wezen.
Zodra er minstens drie van zulke bestanden stonden, draaide de spike `remove_orphan_files` in Trino, één keer met `0s` en één keer met `1h`, elk op een eigen tabel.

| `retention_threshold` | Niet-gecommitte bestanden gezien | Daarvan verwijderd | Verwijzingen naar ontbrekende bestanden | Volledige scan door Trino |
|---|---|---|---|---|
| `0s` | 4 | 4 | 4 | faalt |
| `1h` | 3 | 0 | 0 | goed |

```text
OBJECTS remove_orphan_files retention=0s at the cleanup {"removed": {"data": 3}, "added": {"data": 1}, "leftover": {}, "unreferenced": {"data": 1}, "dangling": {}, "neighbour_dangling": {}, "other": []}
COMMIT remove_orphan_files retention=0s new_snapshots=1 dangling=4 job=RUNNING
COMMIT remove_orphan_files retention=0s new_snapshots=2 dangling=4 job=RUNNING
RESULT {"part": "race", "case": "remove_orphan_files retention=0s", "outcome": "faalt", "detail": "uncommitted=4 removed_uncommitted=4 dangling=4 scan=fout job=CANCELED; scan: RuntimeError: ICEBERG_CANNOT_OPEN_SPLIT; java.io.FileNotFoundException: s3://srdp-iceberg-s3-spike-f1d4060b/w/20261224-213238/01a2a9f8-796b-764e-bb2b-602dc4479c7e/data/00000-0-49544f6b-c59a-4e25-9912-9d73d0a8d13b-00003.parquet; Error opening Iceberg split s3://srdp-iceberg-s3-spike-f1d4060b/w/20261224-213238/01a2a9f8-796b-764e-bb2b-602dc4479c7e/data/00000-0-49544f6b-c59a-4e25-9912-9d73d0a8d13b-000"}
OBJECTS remove_orphan_files retention=1h at the cleanup {"removed": {}, "added": {"data": 1}, "leftover": {}, "unreferenced": {"data": 4}, "dangling": {}, "neighbour_dangling": {}, "other": []}
COMMIT remove_orphan_files retention=1h new_snapshots=1 dangling=0 job=RUNNING
COMMIT remove_orphan_files retention=1h new_snapshots=2 dangling=0 job=RUNNING
RESULT {"part": "race", "case": "remove_orphan_files retention=1h", "outcome": "werkt", "detail": "uncommitted=3 removed_uncommitted=0 dangling=0 scan=ok job=CANCELED"}
```

De aantallen in `uncommitted` zijn een ondergrens, omdat Flink tijdens de meting doorschreef.
Bij `0s` telt de regel `OBJECTS` 3 verwijderde bestanden, en het vierde bestand kwam pas na de eerste LIST en was bij de volgende LIST al weg.

Met `0s` ging het zo:

1. Trino verwijderde 4 bestanden die Flink nog niet had gecommit, zonder foutmelding.
2. De eerstvolgende commit van Flink verwees naar die 4 bestanden, en de job bleef `RUNNING`.
3. Ook de checkpoint daarna gaf een gewone commit, met de job nog steeds op `RUNNING`.
4. Pas een volledige scan van de tabel faalde, met `ICEBERG_CANNOT_OPEN_SPLIT` en een `FileNotFoundException`.

De rijen in die 4 bestanden zijn weg.
`job=CANCELED` in de regel `RESULT` is het stoppen door de spike zelf aan het einde, en geen reactie van Flink.
De spike volgde de job tot één checkpoint na de commit met de schade, en wat er later gebeurt, is niet gemeten.
Vier eerdere runs gaven dezelfde uitkomst voor `0s` en voor `1h`, met 3 of 4 verwijderde bestanden bij `0s`.

De status van de job is dus geen controle op deze schade.
Een `count(*)` in Trino is dat ook niet, want dat antwoord komt uit de metadata.
Een read uit de cache van Trino verbergt de schade ook.
Trino houdt standaard bestanden tot 8 MB een uur in het geheugen, ook databestanden, en gaf in een proef na het verwijderen van een databestand nog de juiste som.
De spike zet die cache daarom uit met `iceberg.metadata-cache.enabled=false`.
Met de standaardinstelling van Trino kan een beschadigde tabel dus een tijd gezond lijken.

`1h` was veilig voor een gezonde job met checkpoints van 30 s, en meer bewijst de meting niet.
De rest is redenering.
De drempel moet langer zijn dan de langste tijd tussen het afsluiten van een bestand en de commit ervan.
Normaal is dat ongeveer één checkpoint, maar na een storing kan het veel langer zijn, omdat Flink de bestanden van de laatste checkpoint pas bij het herstel commit.
Een lange write van een andere engine heeft hetzelfde risico.

## Niet getest

De vier vervolgvragen uit het issue zijn niet getest.

- **Herstel naar een andere bucket of regio.**
  De metadata van Iceberg bevat volledige `s3://`-paden met de bucketnaam, dus een kopie onder een andere naam vraagt naar verwachting dat die paden herschreven worden.
- **Twee schrijvers tegelijk.**
  De spike had één schrijver per tabel, en meet dus niet hoe de catalogus een botsende commit afhandelt.
  Een gestopte Flink-job liet wel 2 en 3 databestanden zonder commit achter, en die blijven staan tot `remove_orphan_files` ze na de drempel opruimt.
- **Groei van de metadata bij veel kleine commits.**
  Elke commit gaf in de spike een nieuw metadata-JSON-bestand.
  Het effect van `write.metadata.delete-after-commit.enabled` en `write.metadata.previous-versions-max`, en de leestijd daarna, zijn niet gemeten.
- **Remote signing onder belasting.**
  De spike zet remote signing uit, en #164 toonde alleen dat het met PyIceberg werkt.

De metingen hebben daarnaast deze grenzen.

- De tabellen zijn klein, met hoogstens 10 rijen bij het onderhoud en bestanden tot ongeveer 82 MB bij de checksums.
  Over snelheid, kosten en de duur van onderhoud zegt de spike niets.
- Alles draaide in één regio, GRA.
- De regels `RESULT` komen uit één volledige run van 43 minuten, op de vier regels van de proef met PyArrow na.
  De andere proeven en de eerdere runs vullen die run aan, en elke proef liep één of enkele keren.
- De meting van het onderhoud draaide steeds met `0s`, en alleen de meting met Flink ook met `1h`.
  Een run met `7d` op bestanden die ouder zijn dan 7 dagen is niet gedaan.
- `optimize` en `expire_snapshots` zijn niet gemeten terwijl een andere engine schrijft.
- De checksums en het opruimen terwijl Flink schrijft, zijn alleen op de indeling `default` gemeten.

## Herhalen

De spike draait in een eigen Compose-project zonder poorten op de host, en deelt niets met `deploy/docker/`.
De recepten weigeren het demo-project en werken alleen in `srdp-hhs-dev`.

De recepten hebben `docker`, `tofu`, `jq` en `openssl` nodig.
Ze lezen `ovhcloud-dev.secrets` en `ovhcloud.secrets` in `~/.config/platform/`, zonder ze te wijzigen.
Het eerste bestand geeft de toegang tot `srdp-hhs-dev`, en het tweede het demo-project dat de recepten weigeren.

`just spike-iceberg-s3` draait alles in de goede volgorde.
Draai voor een los deel eerst `just spike-iceberg-s3-bucket`.
Alleen `just spike-iceberg-s3-layout` wacht tot de policy van de eigenaar actief is, dus draai dat deel op een nieuwe bucket als eerste.

| Recept | Wat het doet |
|---|---|
| `just spike-iceberg-s3` | maakt de bucket, draait alle delen en stopt de stack, in ongeveer 45 minuten |
| `just spike-iceberg-s3-bucket` | maakt de bucket, de eigenaar en de twee lezers, en schrijft de sleutels weg |
| `just spike-iceberg-s3-layout` | meet de indeling en de policy per tabel |
| `just spike-iceberg-s3-run checksums <stand>` | meet de checksums, met `default`, `request`, `both` of `crc32` als stand |
| `just spike-iceberg-s3-run maintenance` | meet het onderhoud |
| `just spike-iceberg-s3-run race` | meet het opruimen terwijl Flink schrijft |
| `just spike-iceberg-s3-run clean` | leegt de bucket en laat hem staan |
| `just spike-iceberg-s3-down` | stopt de stack en verwijdert de volumes, en laat de bucket staan |
| `just spike-iceberg-s3-destroy` | leegt de bucket, verwijdert alles van de spike op OVHcloud en controleert dat de state leeg is |

Draai na een volledige run altijd `just spike-iceberg-s3-destroy`, want `just spike-iceberg-s3` laat de bucket staan.

`just spike-iceberg-s3-destroy` draaide twee keer, en beide keren eindigde het met `destroyed, state is empty`.
De eerste keer was vóór de volledige run, op de eerste bucket van de spike, en verwijderde 1894 objecten en 11 resources.
De tweede keer ruimde de bucket `srdp-iceberg-s3-spike-f1d4060b` op, op 24 december 2026 van 21:50:57 tot 21:52:02 UTC, met `CLEAN aborted=0 deleted=426`, 11 resources en de regel `destroyed, state is empty`.
Daarna had het secrets-bestand alleen de twee secrets van het Compose-project, en had dat project geen containers, volumes of netwerken meer.
De destroy verwijderde alleen de 11 resources van deze spike.
De state van #94, `ovhcloud-iceberg-spike.tfstate`, had voor en na de opruiming 5 resources en dezelfde wijzigingstijd.
De bucket van #94 zelf is niet opgevraagd.

Een herhaalde destroy kan in `clean` stoppen als een eerdere poging halverwege brak en de sleutel van de eigenaar al weg is.
Verwijder dan de regel `ICEBERG_S3_SPIKE_BUCKET` uit `~/.config/platform/iceberg-s3-spike.secrets` en draai `just spike-iceberg-s3-destroy` opnieuw.
Het recept slaat `clean` dan over.

| Wat | Waar |
|---|---|
| OpenTofu voor bucket, gebruikers en policies | `deploy/opentofu/ovhcloud/iceberg-s3-spike/` |
| Compose, configuratie en scripts | `spikes/iceberg-s3/` |
| Tests | `tests/spikes/test_iceberg_s3.py` en `tests/deploy/test_iceberg_s3_spike.py` |
| OpenTofu-state | `~/.config/platform/ovhcloud-iceberg-s3-spike.tfstate`, mode 600, omdat de state S3-sleutels bevat |
| Secrets | `~/.config/platform/iceberg-s3-spike.secrets`, mode 600 |

Het secrets-bestand heeft deze sleutels.

| Sleutel | Account of betekenis |
|---|---|
| `ICEBERG_S3_SPIKE_PG_PASSWORD` | Postgres-gebruiker `spike` van de Lakekeeper-database |
| `ICEBERG_S3_SPIKE_LAKEKEEPER_ENCRYPTION_KEY` | sleutel waarmee Lakekeeper zijn secrets in de database versleutelt |
| `ICEBERG_S3_SPIKE_OWNER_ACCESS_KEY_ID`, `ICEBERG_S3_SPIKE_OWNER_SECRET_ACCESS_KEY` | S3-gebruiker die eigenaar van de bucket is |
| `ICEBERG_S3_SPIKE_READER_DEFAULT_ACCESS_KEY_ID`, `ICEBERG_S3_SPIKE_READER_DEFAULT_SECRET_ACCESS_KEY` | lezer van één tabel in de indeling `default` |
| `ICEBERG_S3_SPIKE_READER_HASH_ACCESS_KEY_ID`, `ICEBERG_S3_SPIKE_READER_HASH_SECRET_ACCESS_KEY` | lezer van één tabel in de indeling `hash` |
| `ICEBERG_S3_SPIKE_BUCKET`, `ICEBERG_S3_SPIKE_ENDPOINT`, `ICEBERG_S3_SPIKE_REGION` | bucket, endpoint en regio, geen secret |

`just spike-iceberg-s3-destroy` laat alleen de eerste twee regels staan.

## Advies

### Indeling

Gebruik de standaardindeling en laat `write.object-storage.enabled` uit.
Voor de policy maakt de keuze geen verschil.
De hash geeft wel drie vormen van paden in één tabel, omdat DuckDB de eigenschap negeert en Trino een eigen vorm heeft.
Een voordeel in snelheid is niet gemeten, dus zet de eigenschap pas aan als een meting op grote tabellen dat voordeel laat zien.

### Sleutels

- Geef elke lezer een eigen S3-gebruiker met `s3:GetObject` op `<map van de tabel>/*` en `s3:ListBucket` met een `Condition` op `s3:prefix`.
- Lees de map uit de catalogus.
  Een tabel die opnieuw gemaakt wordt, krijgt naar verwachting een nieuwe map en vraagt dan een nieuwe policy.
- Voor een sleutel per laag past een warehouse per laag met een eigen `key-prefix`, omdat de map van een tabel de namespace niet noemt.
  Dit volgt uit de paden van de spike en is niet gemeten.
- Wacht na een wijziging van een policy tot GET, HEAD en LIST een tijd zonder weigering lukken.
  De spike wacht op 180 s zonder weigering.
- Verwijder bij een gelekte sleutel de hele gebruiker, zoals #164 adviseert, en vertrouw niet op een strengere policy.

### Checksum-instelling per engine

| Engine | Instelling |
|---|---|
| DuckDB | geen |
| PyIceberg met PyArrow | `AWS_RESPONSE_CHECKSUM_VALIDATION=when_required` in de omgeving van het proces |
| PyIceberg met fsspec | geen |
| Trino | geen, dus `s3.checksum-algorithm` blijft `DEFAULT`; `CRC32` kan als Trino zelf een checksum moet meesturen |
| Flink | geen |

Beide variabelen op `when_required` zetten werkt ook bij elke engine.
Flink en fsspec sturen dan geen CRC32 meer mee, dus zet de request-variabele alleen als een andere client hem nodig heeft.
Geef de variabelen nooit een lege waarde, want de AWS SDK voor Java weigert die.

### Onderhoud

Laat Trino het onderhoud per tabel draaien als een geplande job, in de volgorde van het overzicht hieronder.

| Volgorde | Actie | Wie | Aanroep en drempel |
|---|---|---|---|
| 1 | Kleine bestanden samenvoegen | Trino | `ALTER TABLE <tabel> EXECUTE optimize`, zonder tijdsdrempel |
| 2 | Manifests samenvoegen | Trino | `ALTER TABLE <tabel> EXECUTE optimize_manifests`, zonder tijdsdrempel |
| 3 | Oude snapshots verwijderen | Trino | `ALTER TABLE <tabel> EXECUTE expire_snapshots(retention_threshold => '7d')`, of langer als time travel verder terug moet |
| 4 | Wezen verwijderen | Trino | `ALTER TABLE <tabel> EXECUTE remove_orphan_files(retention_threshold => '7d')` |
| 5 | Kolomstatistieken opnieuw maken | Trino | `ANALYZE <tabel>`, niet getest |
| Bij het verwijderen van een tabel | Alle objecten van de tabel verwijderen | Lakekeeper, na een aanroep van `purge_table` in PyIceberg | geen drempel, met daarna een LIST op de map als controle |

De stappen 1 tot en met 3 zijn alleen gemeten op tabellen zonder andere schrijver.
Test ze eerst op een tabel waar Flink naar schrijft, of plan ze buiten de tijden waarop er geschreven wordt.
Stap 5 is een advies omdat een expire de kolomstatistieken kan meenemen.

- Laat `iceberg.expire-snapshots.min-retention` en `iceberg.remove-orphan-files.min-retention` op hun standaard van `7d`.
  Trino weigert dan een kortere drempel, zolang een sessie de ondergrens niet verlaagt.
  Laat daarom een vaste job het onderhoud draaien, die de twee sessie-instellingen voor de ondergrens niet zet.
  Gemeten is dat `0s` schade geeft en `1h` bij korte checkpoints niet, en de keuze voor `7d` is deels redenering.
- Verhoog de drempel als een schrijver na een storing langer dan 7 dagen stil kan staan en daarna oude bestanden alsnog commit.
  Ook dit is redenering.
- Gebruik `expire_snapshots` van PyIceberg alleen als Trino daarna `remove_orphan_files` draait.
- Beslis apart over de metadata-JSON-bestanden, want geen van de stappen 1 tot en met 4 verwijdert ze en elke commit voegt er een toe.
  `write.metadata.delete-after-commit.enabled` met `write.metadata.previous-versions-max` is daarvoor de kandidaat, en dat is een open punt.
- Controleer een tabel met een scan van een kolom, zoals `SELECT sum(length(<kolom>)) FROM <tabel>`, in een Trino-catalogus met `iceberg.metadata-cache.enabled=false`.

Een platform met Iceberg en Lakekeeper maar zonder Trino heeft nu geen gemeten manier om oude databestanden van een levende tabel te verwijderen.
Kies dus een engine voor het onderhoud vóór de overstap op Iceberg.
Deze spike bewees dat alleen voor Trino.
Hoe vaak het onderhoud moet draaien, volgt uit het aantal commits per tabel en is hier niet gemeten.
