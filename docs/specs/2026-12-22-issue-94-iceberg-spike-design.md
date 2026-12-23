# Spike: Iceberg-catalogus met DuckDB 2.0 op OVHcloud Object Storage zonder STS (#94)

## Doel en waarom

Pad D houdt Iceberg open als optie naast DuckLake ("Nog niet vastgelegd" in milestone 6).
De spike beantwoordt één vraag: kan DuckDB 2.0 via een Iceberg-REST-catalogus schrijven en lezen op OVHcloud Object Storage, dat geen STS documenteert?
Het antwoord bepaalt of Iceberg in pad D een optie blijft.

## Doelen en niet-doelen

Doelen:

- Per operatie (CREATE, INSERT, MERGE INTO, DELETE, lezen door een tweede engine) en per variant een uitkomst: werkt, werkt met omweg, of faalt met de foutmelding.
- Een bucket en S3-gebruiker op OVHcloud via OpenTofu, met een policy op alleen die bucket.
- Een notitie in `docs/research/` met versies, regio, uitkomsten en advies.

Niet-doelen:

- Geen integratie in de SRDP-stack, de Dagster-assets of de Compose-stack van pad A (no-go van de milestone).
- Geen productie-inrichting, geen authenticatie op de catalogus, geen prestatiemeting.
- Geen echte data: de spike schrijft vier synthetische rijen.

## Aanpak

Overwogen:

1. Lakekeeper eerst, Polaris alleen als Lakekeeper faalt.
   Lakekeeper documenteert remote signing zonder STS en `s3-compat`, precies de situatie van OVHcloud.
2. Lakekeeper en Polaris allebei volledig.
   Dubbel werk voor een spike van één dag; de vraag gaat over DuckDB en de opslag, niet over de catalogus.
3. Alleen Lakekeeper.
   Laat geen terugvaloptie als Lakekeeper zelf faalt.

Gekozen: 1 (triage-aanbeveling op #94, mijn call).
De tweede engine is PyIceberg, omdat die geen extra server vraagt en remote signing ondersteunt via de fsspec-FileIO.
Catalogus en engines draaien lokaal in containers op de Beelink, tegen de OVHcloud-bucket.
De OpenTofu-code is een losse module `deploy/opentofu/ovhcloud/iceberg-spike/`, naar het patroon van `deploy/opentofu/ovhcloud/bootstrap/main.tf:1-54`, met lokale state in `~/.config/srdp-hhs/` (`Justfile:254` doet dat voor de bootstrap).

## Varianten

Elke variant krijgt een eigen Lakekeeper-warehouse met `flavor: s3-compat` en `remote-signing-enabled: true`.

| Variant | `sts-enabled` | DuckDB `ACCESS_DELEGATION_MODE` | PyIceberg |
|---|---|---|---|
| remote-signing | `false` | `vended_credentials` (standaard) | fsspec-FileIO met de signer van Lakekeeper |
| eigen-sleutels | `false` | `none`, plus een eigen `s3`-secret | PyArrow-FileIO met eigen sleutels |
| sts | `true` | `vended_credentials` | vended credentials |

De STS-variant is een controle: faalt hij op OVHcloud, dan bevestigt dat het ontbreken van STS.
Elk doel draait eerst lokaal tegen een S3-store met STS (baseline), daarna tegen OVHcloud.

## Onderdelen

- `deploy/opentofu/ovhcloud/iceberg-spike/`: bucket, gebruiker met rol `objectstore_operator`, S3-credential, policy met lees-, schrijf- en tagging-acties op alleen de bucket.
- `docs/research/2026-12-22-iceberg-duckdb-ovhcloud/compose.yml`: Postgres, Lakekeeper (migrate en serve), een lokale S3-store (profiel `local`) en een runner (profiel `run`), images op digest.
- `docs/research/2026-12-22-iceberg-duckdb-ovhcloud/spike.py`: maakt de warehouses en voert per variant de operaties uit; één JSON-regel per uitkomst.
- `Justfile`: `iceberg-spike-bucket`, `iceberg-spike-destroy`, `iceberg-spike-run <target>`, `iceberg-spike-down`.
- `tests/deploy/test_ovhcloud.py`: gevoelige outputs, policy op alleen de bucket, state en sleutels buiten de repo.

## Secrets

Alles in `~/.config/srdp-hhs/iceberg-spike.secrets` (mode 600).
Sleutels: `ICEBERG_SPIKE_PG_USER` met `ICEBERG_SPIKE_PG_PASSWORD`, `ICEBERG_SPIKE_LAKEKEEPER_ENCRYPTION_KEY`, `ICEBERG_SPIKE_LOCAL_S3_ACCESS_KEY_ID` met `ICEBERG_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY`, en na `just iceberg-spike-bucket` `ICEBERG_SPIKE_S3_ACCESS_KEY_ID` met `ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY` plus bucket, endpoint en regio.
De OpenTofu-state staat in `~/.config/srdp-hhs/ovhcloud-iceberg-spike.tfstate`.

## Aan de bouwer

- De exacte foutmeldingen komen uit de run; de notitie citeert ze.
- De bucket blijft staan tot pad D over Iceberg beslist; `just iceberg-spike-destroy` ruimt hem op.
