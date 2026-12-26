# Beperkte toegang tot de opslag op OVHcloud werkt met een S3-gebruiker per laag, zonder STS

OVHcloud Object Storage in GRA geeft geen tijdelijke sleutels uit, want elke STS-aanroep krijgt HTTP 400 `AuthorizationHeaderMalformed`, los en via Lakekeeper.
Remote signing via Lakekeeper werkt voor PyIceberg 0.12.0, en DuckDB 2.0.1 kent de modus `remote_signing` nog niet.
Een eigen S3-gebruiker per laag met een policy op zijn prefix werkt, want de sleutel van bronze krijgt HTTP 403 `AccessDenied` op `silver/seed.txt` en op elke list buiten `bronze/`.
DuckLake werkt met de sleutel van silver op `silver/`, en een verbinding met alleen de sleutel van bronze krijgt een 403 op de data van silver, ook als de catalogus leesbaar is.
Een ingetrokken S3-credential las nog ongeveer 1540 s na het intrekken, en pas nadat de gebruikers verwijderd waren, weigerde S3 de oude sleutels binnen 34 s en 177 s.

Deze notitie hoort bij #164.
Ze bouwt voort op de Iceberg-spike van #94, waarvan de uitkomsten in [de vergelijking van tabelformaten](../reference/tabelformaten.md) staan.
Alle runs zijn gedaan op 23 december 2026, alle tijden in deze notitie zijn UTC.
Elke run van `spike-access-run` begon met lege containers en volumes.
De data is synthetisch, met de vier rijen van #94 en tekstbestanden `seed.txt`.

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| DuckDB | 2.0.1, met de extensies `iceberg` (`f979b5b28a`), `ducklake` (`08089b16dc`) en `httpfs` (`f71cfdb4bf`) |
| Iceberg-catalogus | Lakekeeper v0.15.3 (`quay.io/lakekeeper/catalog`, op digest in `spikes/storage-access/compose.yml`), dezelfde image als in #94 |
| Catalogusdatabase | PostgreSQL 17, lokaal in de container |
| PyIceberg | 0.12.0, met `s3fs` en `pyarrow` |
| boto3 | 1.43.117, met botocore 1.43.117 |
| OpenTofu | v1.13.13 |
| Providers | `ovh/ovh` 2.27.0 en `hashicorp/random` 3.9.1, uit `.terraform.lock.hcl` |
| OVHcloud | Object Storage, regio `GRA`, endpoint `https://s3.gra.io.cloud.ovh.net` |
| Bucket voor STS en remote signing | `srdp-hhs-iceberg-spike-4a0b4a9c` van #94, in het project van pad B, alleen onder de prefix `storage-access-spike/` |
| Bucket voor prefix, DuckLake en rotatie | `srdp-hhs-storage-access-spike-1845c8fd`, nieuw in het project `srdp-hhs-dev`, na de spike verwijderd |
| Runtime | Docker CLI naar rootless Podman via `DOCKER_HOST`, Compose-project `srdp-storage-access-spike` |
| duckdb/duckdb-iceberg#670 | open, zonder labels, laatste activiteit op 5 augustus 2026 |

De runtimeversies komen uit de regel `VERSIONS duckdb 2.0.1, pyiceberg 0.12.0, boto3 1.43.117, botocore 1.43.117` die elke run logt.
boto3 1.45.8 is de nieuwste versie, maar die past niet naast `pyiceberg[s3fs]` 0.12.0, omdat aiobotocore botocore vastpint.
Remote signing voor DuckDB zat in PR duckdb/duckdb-iceberg#1318, en die PR is op 9 december 2026 zonder merge gesloten.

## Opzet

`spikes/storage-access/spike.py` heeft een deel per route en logt één regel `RESULT` per uitkomst.
Elke foutmelding gaat eerst door `redact`, die elke access key id door `<key>` vervangt.
Een access key id van OVHcloud is 32 tekens lowercase hex.

- `sts` roept met boto3 `get_caller_identity`, `get_session_token` en `assume_role` aan op het S3-endpoint, met de sleutel van #94.
  `assume_role` loopt zonder en met een inline policy op `storage-access-spike/*`, voor twee vormen van `RoleArn`, namelijk `arn:aws:iam::{project}:role/{user}` en `arn:aws:iam:::role/{user}`.
- `signing` maakt in Lakekeeper vier warehouses op de bucket van #94, een met `sts-enabled: false` en drie met `sts-enabled: true` (zonder rol en met elke vorm van `RoleArn`).
  Daarin draait de DuckDB-reeks van #94, en PyIceberg leest terug.
- `prefix` legt `seed.txt` in `bronze/`, `silver/` en `gold/`, en probeert met elke laag-sleutel get, put en list op elke laag en list zonder prefix.
  Daarna doet DuckDB `glob` met de sleutel van silver op `silver/*` en `bronze/*`.
- `ducklake` schrijft met de sleutel van silver een DuckLake-tabel onder `silver/ducklake/<run-id>/` en leest die daarna met alleen de sleutel van bronze.
- `revoked-check` en `revoked` lezen `bronze/seed.txt` met een ingetrokken sleutel, een keer of herhaald tot een weigering.

Elke laag-gebruiker heeft de rol `objectstore_operator` en een eigen policy.
De policy van bronze, zoals de API van OVHcloud hem opsloeg, ziet er zo uit:

```json
{"Statement":[{"Action":["s3:GetObject","s3:PutObject","s3:DeleteObject","s3:ListMultipartUploadParts","s3:AbortMultipartUpload"],"Effect":"Allow","Resource":["arn:aws:s3:::srdp-hhs-storage-access-spike-1845c8fd/bronze/*"],"Sid":"LayerObjects"},{"Action":["s3:ListBucket"],"Condition":{"StringLike":{"s3:prefix":["bronze/","bronze/*"]}},"Effect":"Allow","Resource":["arn:aws:s3:::srdp-hhs-storage-access-spike-1845c8fd"],"Sid":"LayerList"},{"Action":["s3:GetBucketLocation"],"Effect":"Allow","Resource":["arn:aws:s3:::srdp-hhs-storage-access-spike-1845c8fd"],"Sid":"LayerLocation"}]}
```

Een aparte seed-gebruiker is eigenaar van de bucket.
De laag-gebruikers zijn dus geen eigenaar.
Volgens de IAM-gids van OVHcloud werkt een impliciete weigering niet voor de eigenaar van een bucket.
Die regel komt alleen uit de gids, want deze spike heeft geen laag-gebruiker als eigenaar getest.

## Uitkomst per route

| Route | Uitkomst | Beslissende melding |
|---|---|---|
| STS, losse aanroep met boto3 | faalt | HTTP 400 `AuthorizationHeaderMalformed`, zie de sectie over HTTP 400 |
| STS via Lakekeeper (vended credentials) | faalt | HTTP 412 `ShortTermCredentialError`, `STS request failed: HTTP 400` |
| Remote signing met PyIceberg | werkt | `count, sum = (4, 40), verwacht (4, 40), snapshots = 1` |
| Remote signing met DuckDB 2.0.1 | faalt | `Unrecognized access mode 'remote_signing'` |
| Prefix-policy per laag | werkt | elke andere laag geeft `HTTP 403 AccessDenied: Access Denied.` |
| DuckLake met een laag-sleutel | werkt | de sleutel van bronze krijgt HTTP 403 op het datafile van silver |
| Rotatie, nieuwe sleutel naast de oude | werkt | 35 keer `werkt` met de nieuwe generatie |
| Rotatie, oude credential intrekken | faalt | de oude sleutel leest nog na 1203 s en ongeveer 1540 s |
| Rotatie, gebruiker verwijderen | werkt met omweg | geweigerd binnen 34 s en 177 s met `HTTP 403 SignatureDoesNotMatch`, één meting per sleutel |

### STS

Alle zes aanroepen van `sts` gaven dezelfde fout.
De regel van `assume_role` met de policy en de eerste vorm van `RoleArn` was deze:

```text
RESULT {"part": "sts", "case": "assume_role met policy op storage-access-spike/*, project-role arn:aws:iam::{project}:role/{user}", "outcome": "faalt", "detail": "HTTP 400 :; body: <?xml version='1.0' encoding='UTF-8'?> <Error><Code>AuthorizationHeaderMalformed</Code><Message>The authorization header is malformed; incorrect service \"sts\". This endpoint belongs to \"s3\".</Message><RequestId>txac88dca7d61d484aa1b97-006b2c3778</RequestId></Error>"}
```

De fout komt vóór elke beoordeling van de `RoleArn`, dus beide vormen gaven hetzelfde antwoord.
De drie STS-warehouses in Lakekeeper faalden alle drie zo:

```text
RESULT {"part": "signing", "case": "sts warehouse", "outcome": "faalt", "detail": "HTTP 412 {\"error\":{\"message\":\"Storage validation failed [vended-credentials-issued]: Failed to create short-term credential: STS request failed: HTTP 400\",\"type\":\"ShortTermCredentialError\",\"code\":412,\"stack\":[\"STS request ID: tx162368de45ee4a6a80014-006b2c37b2\",\"Error ID: 01a2a4b9-90cf-774b-ac88-0dca94caea81\"]}}"}
```

Volgens de OpenAPI van Lakekeeper v0.15.3 moet `sts-enabled: true` een `sts-role-arn` of `assume-role-arn` hebben.
Toch weigerde Lakekeeper het warehouse zonder rol niet vooraf, en kwam ook die variant tot een STS-aanroep.

### Remote signing

Lakekeeper maakte het warehouse met `sts-enabled: false` (HTTP 201).
PyIceberg schreef de vier rijen via de signer van Lakekeeper en las ze terug, met `count, sum = (4, 40), verwacht (4, 40), snapshots = 1`.
DuckDB 2.0.1 weigerde de modus bij `ATTACH`:

```text
RESULT {"part": "signing", "case": "remote-signing duckdb remote_signing", "outcome": "faalt", "detail": "Invalid Input Error: Unrecognized access mode 'remote_signing'. Supported options are 'vended_credentials' and 'none'"}
```

Met de terugval op `vended_credentials` werkten `ATTACH`, `CREATE SCHEMA` en `CREATE TABLE`, omdat die alleen de catalogus raken.
De eerste `INSERT` faalde.
De melding is bij de lengtegrens van `spike.py` afgekapt na "No credentials are p".
De waarschijnlijke oorzaak is dat Lakekeeper zonder STS geen sleutels uitdeelt, zodat DuckDB het Parquet-bestand zonder credentials verstuurt.
De run bewijst die oorzaak niet, en de regel ziet er zo uit:

```text
RESULT {"part": "signing", "case": "remote-signing duckdb insert", "outcome": "faalt", "detail": "HTTPException: HTTP Error: HTTP PUT error uploading to 's3://srdp-hhs-iceberg-spike-4a0b4a9c/storage-access-spike/20261223-210547/remote-signing/01a2a4b9-852f-71c2-9976-dfd09336fd7a/data/org=HHS-HRM/01a2a4b9-8667-7548-bba1-5e4ba408ecc3.parquet' (HTTP 403 Forbidden) AccessDenied: Access Denied. Authentication Failure - this is usually caused by invalid or missing credentials. * No credentials are p"}
```

Dit is dezelfde uitkomst als in #94.
Remote signing werkt op OVHcloud tussen Lakekeeper en PyIceberg, en DuckDB kan er pas bij als duckdb/duckdb-iceberg#670 landt.

### DuckLake

DuckLake schreef met de sleutel van silver en `DATA_PATH 's3://<bucket>/silver/ducklake/<run-id>/'` met `DATA_INLINING_ROW_LIMIT 0`.
`CREATE TABLE`, `INSERT` van vier rijen, `DELETE` van één rij en `SELECT` werkten, met `count, sum = (3, 31), verwacht (3, 31)`.
Onder `silver/ducklake/20261223-210849/` stonden daarna 2 Parquet-bestanden, het datafile en het delete-file.
Een nieuwe verbinding met alleen de sleutel van bronze opende dezelfde catalogus en kreeg een 403 op het datafile:

```text
RESULT {"part": "ducklake", "case": "bronze leest silver (DuckLake)", "outcome": "werkt", "detail": "geweigerd: HTTPException: HTTP Error: HTTP GET error reading 's3://srdp-hhs-storage-access-spike-1845c8fd/silver/ducklake/20261223-210849/main/person/ducklake-01a2a4bc-43e4-72a6-ab30-20c23c0ddc50.parquet' (HTTP 403 Forbidden) AccessDenied: Access Denied. Authentication Failure - this is usually caused by invalid or missing credentials. * Credentials are provided, but they did not work. * See https://duckdb.o"}
```

De catalogus was in deze run een lokaal DuckDB-bestand dat iedere verbinding kon lezen.
De isolatie zit dus in de opslag, ook als iemand de catalogus kan lezen.

## Waar de HTTP 400 vandaan komt

De losse aanroep en Lakekeeper krijgen hetzelfde antwoord van OVHcloud.
Lakekeeper geeft in zijn API-antwoord alleen `STS request failed: HTTP 400` terug.
In zijn eigen log staat de volledige body, met dezelfde code en dezelfde tekst als bij de losse aanroep:

```text
"message":"Failed to assume role via STS with partition `aws`: ... body: SdkBody { inner: Once(Some(b\"<?xml version='1.0' encoding='UTF-8'?>\\n<Error><Code>AuthorizationHeaderMalformed</Code><Message>The authorization header is malformed; incorrect service \\\"sts\\\". This endpoint belongs to \\\"s3\\\".</Message><RequestId>tx162368de45ee4a6a80014-006b2c37b2</RequestId></Error>\")) ..."
```

Het S3-endpoint van GRA neemt dus de STS-aanvraag aan en weigert hem omdat de handtekening voor de dienst `sts` is gemaakt.
De request-ID van de vorm `tx...` komt van dat S3-endpoint.
De notitie van #94 schreef dat OVHcloud een STS-endpoint heeft, en deze run laat zien dat die zin niet klopt.
Lakekeeper zet zonder `sts-endpoint` het S3-endpoint als STS-endpoint, en een ander endpoint is er niet.

botocore laat `Code` en `Message` leeg (`HTTP 400 :`), en de body die OVHcloud stuurt is S3-achtig, met de root `<Error>`.
De waarschijnlijke verklaring is dat de STS-parser van botocore die root niet leest.
De runs hebben dat niet apart aangetoond.
`spike.py` vangt daarom de ruwe body op en logt die achter de status.

De documentatie van OVHcloud zegt hetzelfde.

- De [pagina over S3-compatibiliteit](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-s3-compliancy) (bijgewerkt op 1 december 2026) noemt geen enkele STS- of IAM-operatie.
- De [IAM-gids](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-identity-and-access-management) toont een policy per prefix via de object-ARN en een `Condition` alleen met `aws:SourceIp`.
  Een `Condition` op `s3:prefix` staat er niet in, en deze run laat zien dat OVHcloud die wel handhaaft.
- Op [ovh/public-cloud-roadmap#1328](https://github.com/ovh/public-cloud-roadmap/issues/1328), dat open staat, schreef een medewerker van OVHcloud op 14 december 2026 "our Object Storage doesn't support STS operations today … the S3 endpoint only accepts the `s3` service, and we don't expose an STS endpoint."
  STS is daar "part of what we're considering" voor de komende IAM-integratie, zonder scope of planning.
- Een [verzoek op het forum van OVHcloud](https://community.ovhcloud.com/t/feature-request-sts-support-assumerole-temporary-credentials-for-object-storage/54491) vraagt om dezelfde functie.
- In [lakekeeper/lakekeeper#2145](https://github.com/lakekeeper/lakekeeper/issues/2145), gesloten op 8 december 2026, beschrijft een gebruiker dezelfde opzet op OVHcloud.
  De beheerders bouwen geen objectproxy in Lakekeeper en raden een S3-proxy met STS ernaast aan, of STS vragen aan OVHcloud.

## Een sleutel per laag

De API van OVHcloud nam de policy met `Condition` aan, dus een tweede run met `-var list_prefix_condition=false` was niet nodig.
Alle 35 regels van `prefix` waren `werkt`, wat betekent dat elk antwoord gelijk was aan de verwachting.

| Sleutel | `bronze/` | `silver/` | `gold/` | list zonder prefix |
|---|---|---|---|---|
| bronze | get, put en list toegestaan | get, put en list 403 | get, put en list 403 | 403 |
| silver | get, put en list 403 | get, put en list toegestaan | get, put en list 403 | 403 |
| gold | get, put en list 403 | get, put en list 403 | get, put en list toegestaan | 403 |

Elke weigering had de melding `HTTP 403 AccessDenied: Access Denied.`.
De sleutel van bronze kan `silver/seed.txt` dus niet lezen:

```text
RESULT {"part": "prefix", "case": "bronze get silver", "outcome": "werkt", "detail": "geweigerd met AccessDenied, verwacht geweigerd; HTTP 403 AccessDenied: Access Denied."}
```

Ook list op een andere prefix werd geweigerd, hoewel `s3:ListBucket` op de ARN van de hele bucket staat.
OVHcloud handhaaft dus de `Condition` op `s3:prefix`.
Elke laag-gebruiker had de rol `objectstore_operator` en een eigen policy, en kreeg toch een 403 buiten zijn prefix.
Met die combinatie begrenst de policy de toegang dus.
De spike heeft geen gebruiker met alleen de rol en zonder policy gemeten.

DuckDB gedraagt zich net zo als boto3.
`glob` met de sleutel van silver vond 1 bestand onder `silver/*`.
Op `bronze/` gaf DuckDB de 403 van OVHcloud door als fout, zoals deze regel laat zien:

```text
RESULT {"part": "prefix", "case": "duckdb glob bronze/* met silver-sleutel", "outcome": "werkt", "detail": "geweigerd met AccessDenied, verwacht geweigerd; HTTP Error: HTTP GET error listing 's3://srdp-hhs-storage-access-spike-1845c8fd/bronze/' (HTTP 403 Forbidden) AccessDenied: Access Denied. Authentication Failure - this is usually caused by invalid or missing credentials. * Credentials are provided, but they did not work. * See https://duckdb.org/docs/stable/extensions/httpfs/s3api.html LINE 1: SELECT file FROM glob(?) ^^^^^^^"}
```

## Rotatie

`just spike-access-rotate` maakt een tweede generatie sleutels naast de eerste, schakelt over, trekt de eerste in en meet hoe lang de oude sleutel van bronze nog leest.
Het recept meldde `ROTATION steps=8 seconds=193`, dus acht stappen in 193 s, inclusief de grens van 120 s na het intrekken.
Het recept meldt een vaste waarde van acht stappen.
De acht stappen waren:

1. `tofu apply` met `key_generations=["1","2"]` maakte `bronze_2`, `silver_2` en `gold_2`.
2. Het recept las de oude sleutel van bronze uit de uitvoer van OpenTofu.
3. Het recept schreef de sleutels van generatie 2 in het secrets-bestand.
4. Het recept schreef het generatienummer 2 in het secrets-bestand.
5. `prefix` met generatie 2 gaf 35 keer `werkt`, net als met generatie 1.
6. `revoked-check` met de oude sleutel van bronze gaf `werkt`.
7. `tofu apply` met `key_generations=["2"]` verwijderde `bronze_1`, `silver_1` en `gold_1`, met "Destruction complete after 0s".
8. `revoked` las daarna elke 5 s met de oude sleutel.

Nieuwe sleutels werkten binnen ongeveer een minuut na het aanmaken, dus aanmaken en overschakelen kan zonder onderbreking.
De ingetrokken sleutel werd binnen de grens van 120 s niet geweigerd:

```text
RESULT {"part": "revoked", "case": "ingetrokken sleutel", "outcome": "faalt", "detail": "leest nog na 120 s sinds intrekken en 78 s sinds de start van het script, 16 pogingen, grens 120 s"}
```

Daarom volgden metingen buiten het recept, alle met de oude sleutel van bronze.
Het tijdstip van intrekken is 21:10:11, teruggerekend uit de run-id en het detail hierboven, met een marge van ongeveer 2 s.

| Moment | Meting | Uitkomst |
|---|---|---|
| 21:16 | `GET /cloud/project/<project>/user/<user>/s3Credentials` op de API van OVHcloud | 1 credential, die van generatie 2; generatie 1 staat er niet meer in |
| ongeveer 372 s na intrekken | `revoked-check` | `werkt`, de sleutel leest nog |
| 21:17:34 tot 21:30:14 | `revoked` met een grens van 1200 s | `leest nog na 1203 s sinds intrekken en 759 s sinds de start van het script, 148 pogingen, grens 1200 s` |
| 21:35:26 tot 21:35:54, ongeveer 1540 s na intrekken | `revoked-check` | `werkt`, de sleutel leest nog |
| 21:36:31 tot 21:37:00 | `just spike-access-destroy` | 14 resources verwijderd, de gebruikers waren rond 21:36:50 tot 21:37:00 weg |
| 34 s na de destroy | `revoked-check` met generatie 1 | `HTTP 403 SignatureDoesNotMatch`, geweigerd |
| 78 s en 119 s na de destroy | `revoked-check` met generatie 2 | `HTTP 404 NoSuchBucket`, de sleutel wordt nog aangenomen |
| 177 s na de destroy | `revoked-check` met generatie 2 | `HTTP 403 SignatureDoesNotMatch`, geweigerd |

Een 404 `NoSuchBucket` betekent dat S3 de sleutel nog aanneemt en de verwijderde bucket niet vindt.
Een 403 `SignatureDoesNotMatch` betekent dat S3 de sleutel weigert.
Een negatieve controle met een verzonnen sleutel gaf ook die 403, dus de meting kan een weigering zien:

```text
RESULT {"part": "revoked-check", "case": "oude sleutel leest bronze/seed.txt", "outcome": "faalt", "detail": "HTTP 403 SignatureDoesNotMatch: The request signature we calculated does not match the signature you provided. Check your key and signing method."}
```

Alleen een S3-credential intrekken is op OVHcloud dus geen snelle noodrem.
De API toont de sleutel niet meer, en toch las hij ruim 25 minuten later nog `bronze/seed.txt`.
Na het verwijderen van de gebruikers weigerde S3 generatie 1 uiterlijk 34 s en generatie 2 tussen 119 s en 177 s na de destroy.
Deze run kan niet scheiden of het verwijderen van de gebruiker generatie 1 weigerde, of dat een cache van ongeveer 25 minuten toevallig net verliep.
Generatie 2 wijst erop dat het verwijderen van een gebruiker binnen ongeveer 3 minuten werkt, en dat berust op één meting.
Alleen de sleutel van bronze is gemeten, en silver en gold zijn op dezelfde manier ingetrokken.

## Herhalen

De spike draait in een eigen Compose-project `srdp-storage-access-spike`, zonder netwerk, volume of projectnaam die hij deelt met `deploy/docker/`.
De bucket en de gebruikers komen alleen in `srdp-hhs-dev`, met een eigen OpenTofu-state.
Het recept weigert met `refuse:` als het project gelijk is aan het demo-project.
Op een host met rootless Podman zet het recept `DOCKER_HOST` op de Podman-socket als die variabele leeg is.
De volgorde van de runs van 23 december was deze:

1. `just spike-access-run sts` en `just spike-access-run signing` op de bucket van #94.
2. `just spike-access-bucket` maakt de spike-bucket, de seed-gebruiker en een gebruiker per laag, en schrijft hun sleutels naar het secrets-bestand.
   Extra argumenten gaan naar `tofu apply`, zoals `-var list_prefix_condition=false`.
3. `just spike-access-run prefix` en `just spike-access-run ducklake`.
4. `just spike-access-rotate`.
5. `just spike-access-run revoked-check` en `just spike-access-run revoked` voor de metingen buiten het recept, met de oude sleutel in `STORAGE_ACCESS_SPIKE_REVOKED_ACCESS_KEY_ID` en `STORAGE_ACCESS_SPIKE_REVOKED_SECRET_ACCESS_KEY`, en met `STORAGE_ACCESS_SPIKE_REVOKE_TIMEOUT` en `STORAGE_ACCESS_SPIKE_REVOKED_AT` voor de grens en de klok.
6. `just spike-access-run clean` leegt `storage-access-spike/` op de bucket van #94 en de hele spike-bucket.
7. `just spike-access-destroy` verwijdert alles van de OpenTofu-root en controleert dat de state leeg is.
8. `just spike-access-down` stopt het Compose-project en verwijdert de volumes.

| Wat | Waar |
|---|---|
| OpenTofu voor bucket en gebruikers | `deploy/opentofu/ovhcloud/storage-access-spike/` |
| Compose en script | `spikes/storage-access/compose.yml`, `spike.py` en `cases.py` |
| Tests | `tests/deploy/test_storage_access_spike.py` en `tests/spikes/test_storage_access.py` |
| OpenTofu-state | `~/.config/srdp-hhs/ovhcloud-storage-access-spike.tfstate`, mode 600, omdat de state de S3-sleutels bevat |

De nieuwe secrets staan in `~/.config/srdp-hhs/storage-access-spike.secrets`, met mode 600.

| Sleutel | Account of betekenis |
|---|---|
| `STORAGE_ACCESS_SPIKE_PG_PASSWORD` | Postgres-gebruiker van de Lakekeeper-catalogus |
| `STORAGE_ACCESS_SPIKE_LAKEKEEPER_ENCRYPTION_KEY` | sleutel waarmee Lakekeeper de opslagsleutels in Postgres versleutelt |
| `STORAGE_ACCESS_SPIKE_SEED_ACCESS_KEY_ID`, `STORAGE_ACCESS_SPIKE_SEED_SECRET_ACCESS_KEY` | seed-gebruiker, eigenaar van de spike-bucket |
| `STORAGE_ACCESS_SPIKE_BRONZE_ACCESS_KEY_ID`, `STORAGE_ACCESS_SPIKE_BRONZE_SECRET_ACCESS_KEY` | gebruiker van bronze, actieve generatie |
| `STORAGE_ACCESS_SPIKE_SILVER_ACCESS_KEY_ID`, `STORAGE_ACCESS_SPIKE_SILVER_SECRET_ACCESS_KEY` | gebruiker van silver, actieve generatie |
| `STORAGE_ACCESS_SPIKE_GOLD_ACCESS_KEY_ID`, `STORAGE_ACCESS_SPIKE_GOLD_SECRET_ACCESS_KEY` | gebruiker van gold, actieve generatie |
| `STORAGE_ACCESS_SPIKE_S3_BUCKET`, `STORAGE_ACCESS_SPIKE_S3_ENDPOINT`, `STORAGE_ACCESS_SPIKE_S3_REGION` | bucket, endpoint en regio, geen secret |
| `STORAGE_ACCESS_SPIKE_GENERATION`, `STORAGE_ACCESS_SPIKE_LIST_CONDITION` | actieve generatie en de keuze voor de `Condition`, geen secret |

`just spike-access-destroy` haalt alle regels behalve de eerste twee weer uit dat bestand.
De recepten lezen daarnaast drie bestaande bestanden zonder ze te wijzigen.

- `~/.config/srdp-hhs/ovhcloud-dev.secrets` levert `OVH_APPLY_CLIENT_ID`, `OVH_APPLY_CLIENT_SECRET` en `TF_VAR_service_name` van `srdp-hhs-dev`.
- `~/.config/srdp-hhs/ovhcloud.secrets` levert `TF_VAR_service_name` van het demo-project, zodat het recept dat project kan weigeren.
- `~/.config/srdp-hhs/iceberg-spike.secrets` levert `ICEBERG_SPIKE_S3_ACCESS_KEY_ID`, `ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY`, `ICEBERG_SPIKE_S3_BUCKET`, `ICEBERG_SPIKE_S3_ENDPOINT` en `ICEBERG_SPIKE_S3_REGION` van #94, alleen voor `sts`, `signing` en `clean`.

Na de spike staat niets van de nieuwe OpenTofu-root meer op OVHcloud.
De bucket van #94 blijft staan voor #163, met een lege prefix `storage-access-spike/`.

## Advies

Voor DuckLake nu past een S3-gebruiker per laag met een eigen policy op zijn prefix, met de `Condition` op `s3:prefix` voor `s3:ListBucket`.
Dat is getest met boto3 en met DuckDB 2.0.1, en DuckLake schermt de data van een laag dan af in de opslag, ook als de catalogus leesbaar is.
Maak een aparte gebruiker eigenaar van de bucket, omdat OVHcloud volgens de IAM-gids een impliciete weigering niet toepast op de eigenaar, wat deze spike niet getest heeft.
Rotatie werkt door een nieuwe sleutel naast de oude te maken en daarna over te schakelen.
Het intrekken van een credential mag in een runbook niet als noodrem gelden, omdat de oude sleutel daarna nog minstens 25 minuten werkte.
Een gelekte sleutel vraagt daarom het verwijderen van de hele gebruiker en het opnieuw aanmaken met een nieuwe sleutel, wat in deze run binnen ongeveer 3 minuten tot een weigering leidde, op basis van één meting per sleutel.

Voor Iceberg later geldt hetzelfde model van eigen sleutels per laag of per rol, zoals de notitie van #94 al adviseerde.
Vended credentials vallen af zolang OVHcloud geen STS heeft, en ovh/public-cloud-roadmap#1328 noemt daarvoor geen planning.
Remote signing is de veiligere route, omdat de sleutel dan bij Lakekeeper blijft, en die werkt al voor PyIceberg.
Voor DuckDB wacht die route op duckdb/duckdb-iceberg#670, en zodra een release van DuckDB de modus `remote_signing` kent, kan `just spike-access-run signing` opnieuw draaien nadat de pin `duckdb==2.0.1` in `spikes/storage-access/compose.yml` omhoog gaat.
Een S3-proxy met STS naast Lakekeeper, zoals de beheerders in lakekeeper/lakekeeper#2145 voorstellen, is niet getest en voegt een component toe die beveiligd en beheerd moet worden.
