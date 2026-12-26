# Toegang tot S3 op OVHcloud

Deze pagina legt vast welke beperkte toegang tot OVHcloud Object Storage werkt en hoe snel een ingetrokken sleutel stopt.
De metingen liepen op 23 december 2026 voor spike #164, in de regio `GRA`, met synthetische data.

| Onderdeel | Versie |
|---|---|
| DuckDB | 2.0.1 |
| Lakekeeper | v0.15.3 |
| PyIceberg | 0.12.0 |
| boto3 | 1.43.117 |
| OpenTofu | 1.13.13 |
| Provider `ovh/ovh` | 2.27.0 |

## Uitkomst per route

STS (Security Token Service) is een dienst die tijdelijke S3-sleutels uitgeeft, en vended credentials zijn zulke sleutels die Lakekeeper aan een engine uitdeelt.
Bij remote signing ondertekent Lakekeeper elke S3-aanvraag, zodat de engine geen sleutel krijgt.

| Route | Uitkomst | Beslissende melding |
|---|---|---|
| STS, losse aanroep met boto3 | faalt | HTTP 400 `AuthorizationHeaderMalformed` |
| STS via Lakekeeper (vended credentials) | faalt | HTTP 412 `ShortTermCredentialError`, `STS request failed: HTTP 400` |
| Remote signing met PyIceberg | werkt | `count, sum = (4, 40), verwacht (4, 40), snapshots = 1` |
| Remote signing met DuckDB 2.0.1 | faalt | `Unrecognized access mode 'remote_signing'` |
| Prefix-policy per laag met boto3 en DuckDB | werkt | elke andere laag geeft `HTTP 403 AccessDenied: Access Denied.` |
| DuckLake met een laag-sleutel | werkt | de sleutel van bronze krijgt HTTP 403 op het datafile van silver |

De HTTP 400 komt van het S3-endpoint, met de melding `incorrect service "sts". This endpoint belongs to "s3".`.
Het endpoint accepteert alleen de dienst `s3`, en OVHcloud heeft geen STS-endpoint.
Een medewerker van OVHcloud bevestigde dit op 14 december 2026 in [ovh/public-cloud-roadmap#1328](https://github.com/ovh/public-cloud-roadmap/issues/1328), zonder planning voor STS.
Remote signing voor DuckDB wacht op [duckdb/duckdb-iceberg#670](https://github.com/duckdb/duckdb-iceberg/issues/670).
Voor Iceberg noemt de spike remote signing de veiligere route, omdat de sleutel dan bij Lakekeeper blijft.
Een S3-proxy met STS naast Lakekeeper, zoals [lakekeeper/lakekeeper#2145](https://github.com/lakekeeper/lakekeeper/issues/2145) voorstelt, is niet getest en voegt een dienst toe om te beveiligen.

## Een sleutel per laag

Elke laag kreeg een eigen S3-gebruiker met de rol `objectstore_operator` en een policy op zijn prefix.
Geen van deze gebruikers was eigenaar van de bucket.
OVHcloud handhaaft een `Condition` op `s3:prefix` voor `s3:ListBucket`, hoewel de [IAM-gids](https://docs.ovhcloud.com/en/guides/storage-and-backup/object-storage/s3-identity-and-access-management) die niet noemt.
Een laag-sleutel kreeg HTTP 403 `AccessDenied` op get, put en list van elke andere laag, en op een list zonder prefix.
Bij DuckLake bleef de data van silver dicht voor de sleutel van bronze, ook als de catalogus leesbaar was.
Volgens de IAM-gids geldt een impliciete weigering niet voor de eigenaar van de bucket.
Deze spike heeft die regel niet zelf getest.

## Een sleutel intrekken

Een nieuwe sleutel naast de oude werkte binnen ongeveer een minuut, en de controle van de prefix-policy gaf daarmee 35 keer `werkt`.
Het intrekken van alleen het credential stopte de oude sleutel niet, ook al toonde de API van OVHcloud het credential niet meer.
Daarna zijn de S3-gebruikers verwijderd.
Alle metingen hieronder lazen met een sleutel van bronze.
De eerste sleutel is de oude, waarvan het credential al was ingetrokken.
De tweede sleutel is de nieuwe, waarvan het credential nooit is ingetrokken.

| Stap | Tijd na de stap | Uitkomst |
|---|---|---|
| credential ingetrokken, eerste sleutel | ongeveer 372 s | de sleutel leest nog |
| credential ingetrokken, eerste sleutel | 1203 s | de sleutel leest nog |
| credential ingetrokken, eerste sleutel | ongeveer 1540 s | de sleutel leest nog |
| gebruiker verwijderd, eerste sleutel | 34 s | `HTTP 403 SignatureDoesNotMatch` |
| gebruiker verwijderd, tweede sleutel | 78 s en 119 s | `HTTP 404 NoSuchBucket` |
| gebruiker verwijderd, tweede sleutel | 177 s | `HTTP 403 SignatureDoesNotMatch` |

`SignatureDoesNotMatch` betekent dat S3 de sleutel weigert.
Het [runbook](../12-leaked-s3-key.md) telt ook `InvalidAccessKeyId` als weigering.
Bij `NoSuchBucket` neemt S3 de sleutel nog aan en vindt het de verwijderde bucket niet.
Na het verwijderen van de gebruiker weigerde S3 dus binnen 34 s en binnen 177 s, met één meting per sleutel.
De eerste sleutel was toen al ongeveer 25 minuten ingetrokken.
Voor die sleutel kan de run niet scheiden of het verwijderen hem weigerde, of een cache die toevallig net verliep.

De oefening op dev van 25 december 2026 duurde langer.
S3 antwoordde daar pas na 993 s met `refused key`, gerekend vanaf de start van de controle na het vervangen van de gebruiker.
Het runbook [A leaked S3 key](../12-leaked-s3-key.md#do-not-only-revoke-the-credential) beschrijft die oefening.

## Niet getest

- Een laag-gebruiker die eigenaar van de bucket is.
- Een gebruiker met de rol `objectstore_operator` en zonder policy.
- Het meten van een ingetrokken sleutel van silver of gold.

De code van de spike staat in `spikes/storage-access/` en `deploy/opentofu/ovhcloud/storage-access-spike/`.
