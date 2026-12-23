# Iceberg met DuckDB 2.0 op OVHcloud werkt alleen met eigen S3-sleutels

DuckDB 2.0.1 schrijft en leest Iceberg-tabellen via Lakekeeper op OVHcloud Object Storage als DuckDB zelf een S3-sleutel krijgt.
CREATE met partitie, INSERT, MERGE INTO en DELETE werken dan, en PyIceberg leest dezelfde stand terug.
Remote signing werkt op OVHcloud wel tussen Lakekeeper en PyIceberg, maar DuckDB kan het niet gebruiken.
DuckDB stuurt elke S3-aanroep dan zonder credentials en krijgt een 403.
OVHcloud heeft een STS-endpoint, maar Lakekeeper krijgt er geen tijdelijke sleutel van (HTTP 400), dus vended credentials vallen af.
Spike #164 vond later dat OVHcloud geen STS-endpoint heeft, want het S3-endpoint weigert de STS-aanvraag (zie [de notitie van #164](2026-12-23-toegang-opslag-ovhcloud.md) en ovh/public-cloud-roadmap#1328).
Het advies is dat Iceberg een optie blijft in pad D, met eigen sleutels per rol, op dezelfde manier als DuckLake nu met een writer- en een reader-sleutel werkt.

Deze notitie hoort bij #94 en bij de open vraag "Iceberg naast DuckLake" van milestone 6 (pad D).
Alle runs zijn gedaan op 22 december 2026 op de Beelink, met verse containers en een verse bucket.
De tabel bevat alleen synthetische rijen.

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| DuckDB | 2.0.1, met de extensies `iceberg` en `httpfs` uit de standaard-repository |
| Iceberg-catalogus | Lakekeeper v0.15.3 (`quay.io/lakekeeper/catalog`, op digest in `compose.yml`) |
| Catalogusdatabase | PostgreSQL 17, lokaal in de container |
| Tweede engine | PyIceberg 0.12.0, met `s3fs` voor remote signing en PyArrow voor eigen sleutels |
| OVHcloud | Object Storage, regio `GRA`, endpoint `https://s3.gra.io.cloud.ovh.net`, bucket `srdp-hhs-iceberg-spike-4a0b4a9c` in het project van pad B |
| Lokale baseline | S3-store `pgsty/silo` (MinIO-fork met STS), zelfde script en zelfde warehouses |
| Runtime | rootless Podman 5.8.4 met Docker Compose v5.8.1 |

Apache Polaris is in deze spike niet getest.
[Spike #163](2026-12-23-polaris-duckdb-ovhcloud.md) test Polaris met dezelfde versies van DuckDB en PyIceberg naast Lakekeeper.
Lakekeeper faalde niet, dus de terugvaloptie uit het issue was niet nodig.

## Opzet

Elke variant krijgt een eigen Lakekeeper-warehouse op dezelfde bucket, met `flavor: s3-compat`, `remote-signing-enabled: true` en `allow-object-tagging: true`.
`spike.py` voert per variant dezelfde reeks uit en logt één JSON-regel per uitkomst.

1. Warehouse aanmaken via de management-API van Lakekeeper.
2. In DuckDB `ATTACH` op de REST-catalogus, `CREATE SCHEMA` en `CREATE TABLE ... PARTITIONED BY (org)`.
3. `INSERT` van vier rijen, `MERGE INTO` met één update en één nieuwe rij, en `DELETE` van één rij.
4. Lezen in DuckDB, en daarna lezen in PyIceberg als tweede engine.
   Beide moeten vier rijen en een som van 40 op de kolom `scale` geven.

De drie varianten verschillen in hoe de engines bij de data komen.

| Variant | Warehouse | DuckDB | PyIceberg |
|---|---|---|---|
| remote-signing | `sts-enabled: false` | `ACCESS_DELEGATION_MODE 'vended_credentials'`, de standaard | fsspec-FileIO, die elke aanroep door Lakekeeper laat tekenen |
| eigen-sleutels | `sts-enabled: false` | `ACCESS_DELEGATION_MODE 'none'` plus een `s3`-secret met de sleutel van de spike-gebruiker | PyArrow-FileIO met dezelfde sleutel |
| sts | `sts-enabled: true` | vended credentials | vended credentials |

In de variant remote-signing schrijft PyIceberg de eindstand zelf weg nadat DuckDB faalt.
Zo blijkt of remote signing op OVHcloud werkt, los van DuckDB.

## Uitkomsten op OVHcloud

| Operatie | remote-signing | eigen-sleutels | sts |
|---|---|---|---|
| Warehouse aanmaken | werkt | werkt | faalt (1) |
| `ATTACH`, `CREATE SCHEMA` | werkt | werkt | niet bereikt |
| CREATE TABLE met `PARTITIONED BY` | werkt | werkt | niet bereikt |
| INSERT | faalt (2) | werkt | niet bereikt |
| MERGE INTO | niet bereikt | werkt | niet bereikt |
| DELETE | niet bereikt | werkt | niet bereikt |
| Lezen in DuckDB | faalt (3) | werkt, 4 rijen en som 40 | niet bereikt |
| Schrijven in PyIceberg | werkt, append van de eindstand | niet getest | niet bereikt |
| Lezen in PyIceberg | werkt, 4 rijen en som 40, 1 snapshot | werkt, 4 rijen en som 40, 3 snapshots | niet bereikt |

Bij elkaar opgeteld werkt de variant eigen-sleutels met een omweg.
De omweg is dat DuckDB een eigen S3-sleutel krijgt, zodat de catalogus de toegang tot de data niet per tabel afschermt.
De variant remote-signing faalt voor DuckDB en werkt voor PyIceberg.
De variant sts faalt bij het aanmaken van het warehouse.

De foutmeldingen, ingekort tot de beslissende regel:

1. Lakekeeper weigert het warehouse met HTTP 412: `Storage validation failed [vended-credentials-issued]: Failed to create short-term credential: STS request failed: HTTP 400`.
   OVHcloud beantwoordt de STS-aanroep op het S3-endpoint wel, met een request-ID van de vorm `tx...`, maar geeft geen tijdelijke sleutel uit.
2. `HTTP PUT error uploading to 's3://srdp-hhs-iceberg-spike-4a0b4a9c/.../data/org=HHS-ICT/....parquet' (HTTP 403 Forbidden) AccessDenied: Access Denied. Authentication Failure - this is usually caused by invalid or missing credentials. * No credentials are provided.`
   De metadata-operaties lopen via Lakekeeper en slagen, maar het eerste Parquet-bestand stuurt DuckDB ongetekend naar OVHcloud.
3. `HTTP GET error reading 's3://srdp-hhs-iceberg-spike-4a0b4a9c/.../metadata/snap-....avro' (HTTP 403 Forbidden) AccessDenied ... No credentials are provided.`
   Ook lezen faalt, zelfs als PyIceberg de tabel al gevuld heeft.

MERGE INTO en DELETE schrijven in DuckDB 2.0 merge-on-read.
PyIceberg past die delete-bestanden correct toe, want het telt na de DELETE vier rijen en geen vijf.

## Uitkomsten van de lokale baseline

Op de lokale S3-store met STS werken alle operaties in de varianten eigen-sleutels en sts, inclusief het lezen door PyIceberg.
De variant remote-signing faalt lokaal op exact dezelfde plek en met dezelfde melding als op OVHcloud.
Het gedrag van DuckDB hangt dus niet af van OVHcloud.
Alleen de variant sts verschilt, en die verschilt omdat OVHcloud geen tijdelijke sleutels uitgeeft.

## Waarom DuckDB geen remote signing doet

De `iceberg`-extensie kent in DuckDB 2.0.1 alleen de delegatiemodi `vended_credentials` en `none`.
Ondersteuning voor remote signing zat in PR duckdb/duckdb-iceberg#1318, met een bijbehorende wijziging in duckdb/duckdb-httpfs#523.
Die PR is op 9 december 2026 als stale gesloten zonder merge.
Het verzoek staat nog open als duckdb/duckdb-iceberg#670.
Zodra een DuckDB-release remote signing ondersteunt, kan de variant remote-signing opnieuw draaien met `just iceberg-spike-run ovh`, zonder andere wijzigingen.

## Wat de omweg kost

Met eigen sleutels houdt DuckDB een sleutel voor de hele bucket of de hele prefix van het warehouse.
De rechten van Lakekeeper per tabel gelden dan alleen voor de metadata.
Voor de data in de bucket telt de policy van de sleutel.
Dat is hetzelfde model als DuckLake nu in pad B heeft.
Dagster schrijft met `srdp-ducklake-s3-writer` en de apps lezen met `srdp-ducklake-s3-reader`, op de policies in `deploy/opentofu/ovhcloud/storage.tf`.
Iceberg met eigen sleutels schermt de data daarmee even goed af als DuckLake.

Object tagging is niet geraakt.
De spike-gebruiker heeft `s3:GetObjectTagging` en `s3:PutObjectTagging` in zijn policy en het warehouse zet `allow-object-tagging`, maar geen engine schreef tags.

## Advies

Iceberg blijft een optie in pad D.
De reden is dat de volledige schrijfketen van DuckDB 2.0 (CREATE met partitie, INSERT, MERGE INTO en DELETE) op OVHcloud werkt en dat een tweede engine de commits ziet.
De voorwaarde is dat DuckDB eigen S3-sleutels per rol krijgt, met een writer en een reader zoals bij DuckLake.
Remote signing als veiligere route blijft open, omdat Lakekeeper en OVHcloud het al ondersteunen en alleen DuckDB nog ontbreekt.
De bestaande OVHcloud-opslag volstaat voor Iceberg naast DuckLake.
Die keuze vraagt nog een migratiepad en een beslissing over wie de catalogus beheert.

## Bestanden en secrets

| Wat | Waar |
|---|---|
| OpenTofu voor bucket en S3-gebruiker | `deploy/opentofu/ovhcloud/iceberg-spike/` |
| Compose en script | `docs/research/2026-12-22-iceberg-duckdb-ovhcloud/compose.yml` en `spike.py` |
| Recepten | `just iceberg-spike-bucket`, `just iceberg-spike-run <local\|ovh>`, `just iceberg-spike-down`, `just iceberg-spike-destroy` |
| Ontwerp | `docs/specs/2026-12-22-issue-94-iceberg-spike-design.md` |

Alle nieuwe secrets staan in `~/.config/srdp-hhs/iceberg-spike.secrets`, met mode 600.

| Sleutel | Account |
|---|---|
| `ICEBERG_SPIKE_PG_USER`, `ICEBERG_SPIKE_PG_PASSWORD` | Postgres-gebruiker van de Lakekeeper-catalogus |
| `ICEBERG_SPIKE_LAKEKEEPER_ENCRYPTION_KEY` | sleutel waarmee Lakekeeper de opslagsleutels in Postgres versleutelt |
| `ICEBERG_SPIKE_LOCAL_S3_ACCESS_KEY_ID`, `ICEBERG_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY` | root-gebruiker van de lokale S3-store |
| `ICEBERG_SPIKE_S3_ACCESS_KEY_ID`, `ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY` | S3-gebruiker van de spike op OVHcloud, met een policy op alleen de spike-bucket |
| `ICEBERG_SPIKE_S3_BUCKET`, `ICEBERG_SPIKE_S3_ENDPOINT`, `ICEBERG_SPIKE_S3_REGION` | bucket, endpoint en regio, geen secret |

De OpenTofu-state staat in `~/.config/srdp-hhs/ovhcloud-iceberg-spike.tfstate` (mode 600), omdat de state de S3-sleutel bevat.
De OVHcloud-API-sleutels komen uit het bestaande `~/.config/srdp-hhs/ovhcloud.secrets` van pad B.

De bucket en de gebruiker blijven staan tot pad D over Iceberg beslist.
`just iceberg-spike-destroy` ruimt ze op.

## Reproduceren

`just iceberg-spike-bucket` maakt de bucket en de gebruiker en schrijft de sleutels naar het secrets-bestand.
`just iceberg-spike-run local` en `just iceberg-spike-run ovh` draaien de spike en loggen een regel `RESULT` per uitkomst.
Op de Beelink loopt `docker` via de Podman-socket, dus zet `DOCKER_HOST` op `unix:///run/user/$(id -u)/podman/podman.sock`.
`tofu` staat niet op de Beelink.
De OVHcloud-run van 22 december gebruikte daarom dezelfde stappen als het recept in de container `ghcr.io/opentofu/opentofu:1.10.7`.
