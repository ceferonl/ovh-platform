# OpenLakeForge: wat past bij dit platform

Deze pagina legt vast wat spike [#602](https://github.com/ceferonl/polder/issues/602) mat aan OpenLakeForge.
De broncode staat vast op commit `6f96d68a3e0afe935805f47f24fb13b6bc18748f` van 24 december 2026.
Alle data is synthetisch.
Een bewering met "gelezen, niet gedraaid" komt uit broncode of documentatie en is niet gemeten.

## Vraag 2

De vraag is of een Gold-build van OpenLakeForge met DuckDB en PyIceberg één atomaire commit is, en of dat met Lakekeeper werkt.

**Beide antwoorden zijn ja.**
Een build van 5 miljoen rijen gaf precies één nieuw metadatabestand.
Een build die halverwege een `SIGKILL` kreeg, liet het snapshot en de rijen van de tabel ongewijzigd.
Dat gold voor de versies van OpenLakeForge en voor de versies uit onze `uv.lock`.
De transactie met `DELETE` en `INSERT` die polder al heeft, gaf bij een kill dezelfde uitkomst.
Atomair vervangen is dus geen reden om over te stappen.

### Opstelling

De meting liep op 26 december 2026 op de Beelink, als verse installatie met `just spike-openlakeforge-run lakekeeper`.
Lakekeeper is v0.15.3 zonder login, met Postgres 17 als catalogus.
De opslag is een lokale S3-server, `pgsty/silo` met release 2026-09-03.
De hele run duurde 4 minuten en 33 seconden, inclusief het downloaden van de pakketten.

| Onderdeel | Set `olf` | Set `polder` |
|---|---|---|
| Python | 3.12.12 | 3.13.11 |
| DuckDB | 1.5.6 | 2.0.0 |
| Extensie `iceberg` van DuckDB | `890b78a9c` | `4c0c0874c4` |
| dbt-core | 1.11.17 | 1.11.14 |
| dbt-duckdb | 1.12.0 | 1.11.1 |
| PyIceberg | 0.12.0 | 0.12.0 |
| PyArrow | 27.0.0 | 24.0.0 |
| Floe | 1.7.0 | niet gebruikt |

De regels `VERSIONS` in de uitvoer noemen elk geïnstalleerd pakket.
De plugin `duckdb_iceberg` en de macro's komen ongewijzigd uit OpenLakeForge.
De plugin schrijft in de spike blokken van 16 MiB, en de standaard is 128 MiB.
Het warehouse heeft dezelfde instellingen als dat van polder, dus zonder STS en zonder remote signing.

### Uitkomst per scenario

Een metadatabestand is één commit in de catalogus.
Een wees is een object in de map van de tabel waar geen enkel bewaard snapshot naar verwijst.

| Scenario | Set | Uitkomst van de build | Rijen voor en na | Nieuwe metadatabestanden | Nieuwe snapshots | Nieuwe databestanden | Nieuwe wezen |
|---|---|---|---|---|---|---|---|
| `first-build` | beide | geslaagd | geen tabel, 5.000.000 | 1 | 14 | 14 | 0 |
| `rebuild` | beide | geslaagd | 5.000.000, 5.000.000 | 1 | 15 | 14 | 0 |
| `sql-error` | `olf` | `Binder Error` | 5.000.000, 5.000.000 | 0 | 0 | 0 | 0 |
| `error-while-writing` | `olf` | `Invalid Input Error: late row` | 5.000.000, 5.000.000 | 0 | 0 | 2 | 8 |
| `killed-while-writing` | beide | exit -9 | 5.000.000, 5.000.000 | 0 | 0 | 2 | 8 |
| `rebuild-after-kill` | beide | geslaagd | 5.000.000, 4.000.000 | 1 | 12 | 11 | 0 |
| `killed-delete-insert`, met kill | `olf` | exit -9 | 5.000.000, 5.000.000 | 0 | 0 | 11 | 22 |
| `killed-delete-insert`, met kill | `polder` | exit -9 | 5.000.000, 5.000.000 | 0 | 0 | 1 | 2 |
| `killed-delete-insert`, daarna zonder kill | `olf` | geslaagd | 5.000.000, 5.000.000 | 1 | 2 | 11 | 0 |
| `killed-delete-insert`, daarna zonder kill | `polder` | geslaagd | 5.000.000, 5.000.000 | 1 | 2 | 1 | 0 |

Waar "beide" staat, gaven de twee sets dezelfde getallen.
Na `rebuild-after-kill` klopten alle 4 miljoen waarden van `order_id`.

### Stand na een afgebroken build

- Bij een bestaande tabel blijft het oude snapshot het huidige, en alle oude rijen zijn leesbaar.
- Bij een eerste build ontstaat geen tabel, want `load_table` geeft `NoSuchTableError`.
- De kill viel nadat twee van de 14 blokken geschreven waren, en andere momenten zijn niet gemeten.
- Een afgebroken build ruimt niets op.
  Van een bestaande tabel blijven 8 objecten achter, waarvan 2 databestanden.
- Van een eerste build blijven 6 objecten achter, waarvan 2 databestanden.
  De volgende build van dezelfde tabel krijgt een andere map, dus die 6 liggen buiten elke tabel.
  Floe zoekt alleen in de map van een bestaande tabel en vindt ze dus niet (gelezen, niet gedraaid).

### Vergelijking met `DELETE` plus `INSERT`

`killed-delete-insert` volgt `IcebergCatalog.replace_table` van polder, met de kill na de `INSERT` en vóór de `COMMIT`.
Het scenario voert dezelfde SQL uit, zonder de code van polder zelf aan te roepen.

| Punt | Plugin van OpenLakeForge | `DELETE` plus `INSERT` van polder |
|---|---|---|
| Tabel na een kill | ongewijzigd | ongewijzigd |
| Commits per vervanging | 1 | 1 |
| Snapshots per vervanging van 5 miljoen rijen | 15, bij blokken van 16 MiB | 2 |
| Tussenstanden in de historie | een lege tabel en 13 deels gevulde tabellen | een lege tabel |
| Oude rijen | de oude databestanden vervallen uit het nieuwe snapshot | de oude databestanden blijven met deletebestanden in de tabel, zie [de probe](iceberg-probe.md#vraag-2-snapshots-per-overschrijving) |

Een lezer van de huidige tabel ziet de tussenstanden nooit.
Wie een ouder snapshot kiest, kan wel een deels gevulde tabel krijgen (gelezen, niet gedraaid).
Een regel die de laatste 10 snapshots bewaart, bewaart bij 15 snapshots per build dus nog geen volledige vorige versie.

### Andere kolommen

`schema-change` draaide met de set `olf`, met elke wijziging op het resultaat van de vorige.

| Wijziging | Uitkomst | Nieuwe metadatabestanden |
|---|---|---|
| Kolom weg | werkt | 1 |
| Kolom erbij | werkt | 1 |
| `INTEGER` naar `BIGINT` | werkt | 1 |
| `DECIMAL(18,2)` naar `VARCHAR` | `Cannot change column type: amount: decimal(18, 2) -> string` | 0 |

`plan_alterations` van polder vervangt in het laatste geval de kolom door een nieuwe (gelezen, niet gedraaid).

### Een tweede schrijver

`conflicting-commit` liet een andere PyIceberg-client committen nadat de plugin zijn blokken had geschreven en voordat hij committe.

| Commit van de ander | Uitkomst van de build | Werk van de ander |
|---|---|---|
| `append` van één rij | `ValidationException: Added data files were found matching the filter` | bewaard |
| `overwrite` met één rij | `ValidationException: Added data files were found matching the filter` | bewaard |
| een tabeleigenschap | geslaagd, met de 2.000 nieuwe rijen | bewaard |

De build overschrijft dus nooit stil de rijen van een ander.
De fout is een `ValidationException`, terwijl het plan een `CommitFailedException` verwachtte.
PyIceberg 0.12.0 vangt de eerste `CommitFailedException` zelf op en probeert de commit opnieuw.
Bij die herhaling controleert het of er intussen databestanden bij kwamen, en dan stopt het.
Na de fout blijft één databestand als wees achter, want PyIceberg ruimt alleen de manifesten op.

### Toegang tot de opslag

Lakekeeper stuurt per tabel instellingen mee, en die gaan in PyIceberg voor op het profiel.
De header `X-Iceberg-Access-Delegation` veranderde de namen van die instellingen in geen van de drie warehouses.
De instellingen van het warehouse bepalen dus wat er gebeurt.

| Warehouse | Profiel | Schrijven met PyIceberg | Lezen met DuckDB | Wat Lakekeeper meestuurt |
|---|---|---|---|---|
| zonder STS en remote signing, zoals bij polder | `keyed` | werkt | werkt | adres en regio, zonder sleutel |
| zonder STS en remote signing | `vended` | `ACCESS_DENIED` | niet bereikt | adres en regio, zonder sleutel |
| met STS | `vended` | werkt | werkt | een tijdelijke sleutel met `s3.session-token` |
| zonder STS, met remote signing | `vended` | werkt | HTTP-fout op de manifestlijst | `s3.signer` en `py-io-impl` |

- Het profiel `keyed` heeft bij PyIceberg een lege header en een eigen S3-sleutel nodig.
  Bij DuckDB zijn dat `access_delegation_mode: none` en een S3-secret.
- Zet remote signing uit in een warehouse dat met eigen sleutels werkt, zoals polder al doet.
  Met remote signing aan kiest Lakekeeper via `py-io-impl` de ondertekende route, ook als het profiel een sleutel noemt.
  Dat bleek in een losse controle buiten de laatste run.
- Met remote signing kan PyIceberg geen objecten verwijderen.
  Lakekeeper antwoordt met `Delete requests require a body`, omdat PyIceberg de inhoud van het verzoek niet meestuurt.
- Onderhoud met Floe verwijdert via PyIceberg en heeft dus een eigen of een tijdelijke sleutel nodig.

### Onderhoud met Floe

`maintenance` draaide met de set `olf` op de tabel met 41 snapshots en 16 wezen.

| Stap | Uitkomst |
|---|---|
| `maintain_table` met 0 dagen en 1 snapshot | geweigerd met `snapshot expiry below the retention floor`, minimaal 7 dagen en 10 snapshots |
| `maintain_table` met de standaardwaarden | 0 snapshots verlopen en 0 objecten verwijderd, want alles was jonger dan 7 dagen |
| `expire_snapshots` met 0 dagen | 40 snapshots verlopen en 0 objecten verwijderd |
| `remove_orphans` met 0 dagen | 114 objecten verwijderd, en alle 114 zijn uit de opslag weg |

Het aantal objecten ging van 140 naar 27, en de tabel gaf daarna nog steeds 4.000.000 rijen.
De ruimte komt dus pas vrij bij `remove_orphans`.
De functies `expire_snapshots` en `remove_orphans` hebben zelf geen ondergrens.
`remove_orphans` zonder wachttijd kan de bestanden van een lopende build verwijderen (gelezen, niet gedraaid).

### Overige bevindingen

- `CREATE TABLE ... AS` op Lakekeeper faalt in DuckDB 1.5.6 met `Failed to create directory "data"`, en werkt in 2.0.0.
  DuckDB 1.5.6 stuurde in een losse controle geen verzoek om de tabel te maken voordat het ging schrijven.
  De oorzaak in de extensie is niet uitgezocht.
  Het scenario gebruikt daarom `CREATE TABLE` en `INSERT`.
- De macro van OpenLakeForge eist een map per product, zodat het schema hier `spike_gold` heet.

### Login

Deze paragraaf is gelezen, niet gedraaid.
De spike draaide zonder login.

OpenLakeForge haalt vóór elke dbt-run zelf een token op bij Polaris en zet dat als `token` in het profiel.
Lakekeeper vraagt in polder een OAuth2-login met een client bij Zitadel.
De plugin geeft al zijn instellingen behalve `chunk_bytes` door aan PyIceberg, dus andere sleutels vragen geen andere code.

| Plaats in het profiel | Bij Polaris | Bij Lakekeeper |
|---|---|---|
| Plugin, voor PyIceberg | `token` | `credential` met `<client-id>:<client-secret>`, `oauth2-server-uri` en `scope` |
| `secrets`, voor DuckDB | `token` | `client_id`, `client_secret`, `oauth2_server_uri` en `oauth2_scope` |
| Eigen CA, voor PyIceberg | geen sleutel in het profiel | `ssl.cabundle` of `REQUESTS_CA_BUNDLE` |
| Eigen CA, voor DuckDB | geen sleutel in het profiel | `SET ca_cert_file` en `SET enable_server_cert_verification = true` |

- Zonder `scope` geeft Lakekeeper HTTP 401, zoals [de probe](iceberg-probe.md#vraag-5-login-en-weigeringen) voor DuckDB en voor PyIceberg via dlt mat.
- `src/srdp/io/lake_dlt.py` bouwt dezelfde sleutels voor PyIceberg al op.
- Met `credential` haalt PyIceberg zelf een nieuw token na een weigering, en met alleen `token` kan dat niet.

### Versieregister

Dit punt is gelezen, niet gedraaid.
`IcebergCatalog.replace_table` schrijft na elke vervanging het laatste snapshot in een registertabel, met `_register_version`.
De plugin roept die functie niet aan, dus een tabel van dbt krijgt geen versie in het register.
`table_versions` geeft voor zo'n tabel een lege lijst.
Een overstap vraagt daarom een extra stap na de commit van de plugin, die alleen het laatste snapshot registreert.
