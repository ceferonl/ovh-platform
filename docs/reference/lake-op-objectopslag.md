# Het lake op de objectopslag van OVHcloud

DuckLake en Iceberg werken beide op de objectopslag van OVHcloud.
Beide vragen onderhoud, omdat oude bestanden anders blijven staan.
Het platform draait dat onderhoud alleen voor DuckLake.
Een back-up van DuckLake vraagt eerst de catalogus en daarna de bucket.
Iceberg werkt met een leessleutel per tabel, en alleen PyIceberg met PyArrow vraagt een instelling voor checksums.

De metingen zijn gedaan in losse spikes met synthetische data en kleine tabellen.
Ze zeggen niets over snelheid, kosten of het gedrag van het platform.
De keuze van het formaat staat in [tabelformaten en catalogi](tabelformaten.md).

## Versies en datum

Beide spikes draaiden op 24 december 2026 in regio GRA.

| Onderdeel | [#368](https://github.com/ceferonl/polder/issues/368), DuckLake | [#369](https://github.com/ceferonl/polder/issues/369), Iceberg |
|---|---|---|
| DuckDB | 2.0.0 met extensie `ducklake` `417a9117f5`, in de clientmatrix ook 2.0.1 | 2.0.1 |
| Catalogus | PostgreSQL 17 | Lakekeeper v0.15.3 zonder login, STS en remote signing, delete-profiel `hard`, PostgreSQL 18 |
| Andere engines | boto3 1.43.117 | PyIceberg 0.12.0 met PyArrow 27.0.0 of s3fs 2026.9.0, Trino 484, Flink 2.3.1 met Iceberg 1.12.0 |

`just spike-ducklake` en `just spike-iceberg-s3` draaien de spikes opnieuw, uit `spikes/ducklake-s3/` en `spikes/iceberg-s3/`.
Beide maken resources op OVHcloud, die `just spike-ducklake-destroy` en `just spike-iceberg-s3-destroy` opruimen.
Draai `just spike-ducklake-destroy` pas als [#399](https://github.com/ceferonl/polder/issues/399) klaar is, want die meting heeft de bucket nodig.

## Opruimen op DuckLake

Gemeten op 24 december 2026 met DuckDB 2.0.0, op een prefix met 1157 objecten.

| Functie | Effect op S3 |
|---|---|
| `ducklake_merge_adjacent_files` | wist niets en voegde 2 objecten toe |
| `ducklake_rewrite_data_files` | wist niets |
| `ducklake_expire_snapshots` met `older_than => now()` | wist niets, alleen de catalogus verandert |
| `ducklake_cleanup_old_files` met `cleanup_all => true` | wiste 1155 objecten |
| `ducklake_delete_orphaned_files` met `cleanup_all => true` | wiste het ene weesbestand |
| `CHECKPOINT` met leeftijd 0 seconden, na een tweede tabel | wiste 55 objecten |

Na `CHECKPOINT` kende de catalogus elk object, en elk pad in de catalogus bestond (`orphans=0 dangling=0`).
Time travel naar een verlopen snapshot geeft `No snapshot found at version 2`.
Een LIST boven 1000 objecten was met paginering compleet.
Het wissen in batches van 1000 is alleen met minder keys gemeten.

Het platform draait de losse stappen en geen `CHECKPOINT`.
De job `lake_maintenance_job` in `src/srdp/maintenance.py` draait dagelijks: samenvoegen, snapshots laten verlopen, oude bestanden wissen en wezen wissen.
Losse stappen hebben de voorkeur, omdat de code dan vóór het wissen kan controleren en de versies kan bewaren die een rapport nodig heeft.
`CHECKPOINT` wist zelf ook wezen.
De open melding [duckdb/ducklake#1105](https://github.com/duckdb/ducklake/issues/1105) beschrijft dat dit op Azure-paden actieve bestanden wiste.
Die melding is van een ander en is hier niet nagemeten.

## Opruimen op Iceberg

Gemeten op 24 december 2026 met Trino 484, PyIceberg 0.12.0 en Lakekeeper v0.15.3.
De aantallen zijn van de indeling `default`, en `hash` gaf dezelfde aantallen verwijderde objecten.

| Actie | Wie | Effect op S3 |
|---|---|---|
| `optimize` en `optimize_manifests` | Trino | wist niets en voegt 18 en 3 objecten toe |
| `expire_snapshots` met `0s` | Trino | wiste 62 objecten |
| `remove_orphan_files` met `0s` | Trino | wiste de 2 neergezette wezen |
| `expire_snapshots` | PyIceberg | wist niets |
| `remove_orphan_files` met `0s` daarna | Trino | wiste de 21 bestanden die PyIceberg achterliet |
| `purge_table` | Lakekeeper | wiste alle 21 objecten van de tabel |
| `drop_table` zonder purge | Lakekeeper | alle 41 objecten bleven na 60 seconden staan |

Geen actie liet een verwijzing naar een ontbrekend bestand achter of raakte de buurtabel.
De purge loopt op de achtergrond, en de map was na hooguit 10,2 seconden leeg.
`DROP TABLE` vanuit Trino is niet gemeten.

Deze valkuilen kwamen naar voren:

- Een expire kan de kolomstatistieken meenemen, en `ANALYZE` daarna is niet getest.
- Elke commit voegt een metadata-JSON-bestand toe, en in de spike verdwenen die alleen met een purge.
  De spike zette geen eigenschap die ze beperkt.
  `write.metadata.delete-after-commit.enabled` met `write.metadata.previous-versions-max` is daarvoor de kandidaat, en die is niet getest.
- PyArrow laat na een delete een leeg object `data/` achter.

Het advies is Trino het onderhoud per tabel te laten draaien als geplande job, in deze volgorde:

1. `optimize`
2. `optimize_manifests`
3. `expire_snapshots`
4. `remove_orphan_files`
5. `ANALYZE`, wat niet is getest

Kies een engine voor het onderhoud vóór de overstap op Iceberg.

Houd de ondergrens van `7d`, de standaard van Trino voor `expire_snapshots` en `remove_orphan_files`.
Een sessie kan die ondergrens volgens de broncode zelf verlagen, dus laat de onderhoudsjob dat niet doen.
Alleen `0s` en `1h` zijn gemeten, en `7d` is deels redenering.
De drempel moet langer zijn dan de tijd tussen het afsluiten van een bestand en de commit ervan.
Na een storing kan die tijd veel langer zijn dan normaal.

Een Flink-job schreef 5000 rijen per seconde met een checkpoint elke 30 seconden, terwijl Trino opruimde.

| Drempel | Niet-gecommitte bestanden verwijderd | Uitkomst |
|---|---|---|
| `0s` | 4 van 4 | de tabel is beschadigd en de rijen zijn weg |
| `1h` | 0 van 3 | goed |

Met `0s` bleef de job op `RUNNING` en bleef Flink commits maken.
Pas een volledige scan faalde, met `ICEBERG_CANNOT_OPEN_SPLIT` en een `FileNotFoundException`.
`count(*)` komt uit de metadata en verbergt de schade.
De cache van Trino verbergt de schade ook, dus controleer met `iceberg.metadata-cache.enabled=false`.
De stappen van Trino zijn niet gemeten met een andere schrijver, behalve `remove_orphan_files`.

Het platform heeft geen onderhoud voor Iceberg en draait geen Trino.
Zonder Trino is geen manier gemeten om oude databestanden van een levende tabel te wissen.
Zie [Limits of Iceberg](../04-architecture.md#limits-of-iceberg).

## Twee schrijvers

Gemeten op 24 december 2026 met twee processen van DuckDB 2.0.0 op dezelfde DuckLake-tabel.

- Beide processen voegden samen 200 inserts toe zonder fout.
- Van 40 updates op dezelfde rijen zijn 7 updates geweigerd met een `TransactionException`, waarvan 5 ook bij de tweede poging.
- Geen update ging stil verloren, want elke verloren update gaf een fout aan zijn schrijver.
- Na `CHECKPOINT` waren er geen wezen en geen ontbrekende bestanden.

Gebruik daarom één schrijver per tabel.
Een concurrency-pool per tabel in Dagster kan dat afdwingen, en een retry-policy geeft een geweigerde commit een nieuwe poging.
Twee runs van Dagster zijn niet gemeten.
Voor Iceberg zijn twee schrijvers in #369 niet gemeten.
De probe op Garage heeft het op 24 december 2026 wel gemeten met DuckDB 2.0.0, zie [tegelijk committen](iceberg-probe.md#vraag-4-tegelijk-committen).
Daar slaagde het toevoegen aan één tabel, en gaf het overschrijven van één tabel conflicten.

## Afgebroken uploads

Een schrijver die met `SIGKILL` stopte, liet 2 open multipart uploads achter, met 3 en 0 delen.
`ListMultipartUploads` toont ze.
`ducklake_delete_orphaned_files` ruimt ze niet op, want een open upload is geen object.
Ze blijven staan en kosten opslag.

OVHcloud neemt een lifecycle-regel `AbortIncompleteMultipartUpload` met een termijn van 1 dag aan.
Of OVHcloud de regel ook uitvoert, is nog niet gemeten, en [#399](https://github.com/ceferonl/polder/issues/399) meet dat.
Het vroegste moment voor die meting is 27 december 2026 12:23 UTC.
De OpenTofu-code van het platform zet deze regel niet.
Tot de meting klaar is, past daarnaast een job die oude uploads afbreekt met `AbortMultipartUpload`.
De regel hangt aan de bucket en geldt dus voor beide formaten.

## Herstel

Gemeten op 24 december 2026 met DuckLake, met back-ups op twee momenten.

| Catalogus | Bucket | Uitkomst |
|---|---|---|
| zelfde moment | zelfde moment | werkt |
| ouder | nieuwer, met opruiming ertussen | faalt, HTTP 404 `NoSuchKey` |
| nieuwer | ouder | faalt, HTTP 404 `NoSuchKey` |
| ouder | nieuwer, zonder opruiming ertussen | werkt, met wezen |

Maak eerst de back-up van de catalogus en daarna die van de bucket, en ruim tussen die twee niets op.
Zet bij herstel een paar van dezelfde back-up terug en draai daarna `ducklake_delete_orphaned_files`.
Een catalogus die nieuwer is dan de bucket wijst naar bestanden die ontbreken.
Test het herstel door alle rijen te lezen, want `count(*)` komt uit de statistieken van de catalogus en merkt een ontbrekend bestand niet.

In het platform nemen het wissen van bestanden en de nachtelijke back-up hetzelfde slot, zie [de nachtelijke back-up](../06-deployment.md#nightly-backup-outside-the-cluster).
Herstel van een Iceberg-warehouse is niet gemeten.
De metadata van Iceberg bevat volledige paden met de bucketnaam, dus een herstel naar een andere bucket vraagt naar verwachting herschreven paden.

## Leessleutel per tabel

Gemeten op 24 december 2026 (#369).
Elke lezer is een eigen S3-gebruiker met deze policy op de map van één tabel:

- `s3:GetObject` op `<map van de tabel>/*`
- `s3:ListBucket` met een `Condition` op `s3:prefix`

De lezer las zijn eigen tabel volledig met boto3, PyIceberg en DuckDB.
S3 weigerde alle 17 bestanden van de andere tabel, de LIST daarvan en de LIST van de bucket.
Trino en Flink lazen niet met een beperkte sleutel, en een schrijfsleutel per tabel is niet gemeten.

Beide indelingen werken.
Met `write.object-storage.enabled=true` komt de hash na de map van de tabel, dus de policy blijft passen.
DuckDB negeert die eigenschap, en Trino gebruikt een eigen vorm van de hash.
Lakekeeper weigert `write.data.path`, dus de data blijft binnen de map.
Gebruik de standaardindeling, omdat een snelheidswinst van de hash niet is gemeten.

De map is niet uit de naam van de tabel af te leiden, dus lees hem uit de catalogus.
Een opnieuw gemaakte tabel krijgt naar verwachting een nieuwe map en vraagt dan een nieuwe policy.
Voor een sleutel per laag past een warehouse per laag met een eigen `key-prefix`, wat niet is gemeten.

Een gewijzigde policy werkt niet altijd direct, en GET, HEAD en LIST veranderen niet tegelijk.

| Meting op 24 december 2026 | Laatste weigering op de eigen tabel |
|---|---|
| eerdere run | ongeveer 135 seconden na de wijziging |
| proef direct daarna | 3 weigeringen in 4560 verzoeken, ongeveer 160 seconden na de wijziging |
| tweede proef | geen in 5976 verzoeken, van ongeveer 4,5 tot 7 minuten na de wijziging |
| proef met 6 minuten rust | nog ongeveer 7 seconden na het eerste verzoek |
| laatste run vóór de volledige run | tot 73,3 seconden na het eerste verzoek, ongeveer 5 minuten na de wijziging |
| volledige run met nieuwe sleutels | geen |

Wacht na een wijziging tot GET, HEAD en LIST een tijd lukken, en de spike wachtte op 180 seconden zonder weigering.
Of een ingetrokken recht direct stopt, is niet getest.
Ga ervan uit dat een sleutel na het beperken van zijn policy nog een tijd kan lezen.
In [spike #164](https://github.com/ceferonl/polder/issues/164) las een ingetrokken credential nog ongeveer 1540 seconden.
Het verwijderen van de hele gebruiker gaf daar na 34 en 177 seconden een weigering, met één meting per sleutel.
In de oefening van [het runbook](../12-leaked-s3-key.md#do-not-only-revoke-the-credential) op 25 december 2026 kwam de eerste `refused key` pas na 993 seconden.
Verwijder bij een gelekte sleutel daarom de hele gebruiker, zoals dat runbook beschrijft.

## Checksums per client

Gemeten op 24 december 2026.
"Variabelen" zijn `AWS_REQUEST_CHECKSUM_CALCULATION` en `AWS_RESPONSE_CHECKSUM_VALIDATION` op `when_required`.

| Engine of client | Versie | Nodig | Gemeten in |
|---|---|---|---|
| DuckDB `httpfs` | 2.0.0 en 2.0.1 | niets | #368 en #369 |
| PyIceberg met PyArrow | 0.12.0 met PyArrow 27.0.0 | `AWS_RESPONSE_CHECKSUM_VALIDATION=when_required` voor het lezen | #369 |
| PyIceberg met fsspec | 0.12.0 met s3fs 2026.9.0 | niets | #369 |
| Trino | 484 | niets, `s3.checksum-algorithm=CRC32` kan ook | #369 |
| Flink | 2.3.1 | niets | #369 |
| dlt met s3fs | dlt 1.33.0 en 1.34.0 | niets | #368 |
| boto3 | 1.43.117 en 1.45.8 | niets | #368 |
| Polars `scan_parquet` | 2.1.0 en 2.2.0 | niets | #368 |

Zonder de variabele geeft PyArrow `Value for x-amz-checksum-mode header is invalid`.
De AWS SDK voor C++ stuurt `enabled`, en OVHcloud accepteert alleen `ENABLED`.
PyArrow 21 had de instelling niet nodig ([spike #249](https://github.com/ceferonl/polder/issues/249)).
De chart zet deze variabele in `values-iceberg.yaml` op de code locations, zie [dlt and dbt on Iceberg](../04-architecture.md#dlt-and-dbt-on-iceberg).
Een deploy zonder dat bestand die met PyArrow 27 van OVHcloud leest, moet haar zelf zetten.
Geef de variabelen nooit een lege waarde, want de AWS SDK voor Java weigert die.

In #368 schreef elke client een klein bestand in één PUT, dus een multipart upload met de standaardchecksums van boto3 is niet gemeten.
Houd daarom voor boto3 beide variabelen op `when_required` zolang die upload niet getest is.
Zet `AWS_REQUEST_CHECKSUM_CALCULATION` alleen als een client hem nodig heeft, want Flink en fsspec sturen dan geen CRC32 meer mee.
De chart zet alleen de response-variabele.
dlt zet bij een eigen endpoint zelf `when_required` voor het schrijven.
Polars vraagt met virtual-hosted style, dus zet de bucket als eerste hostlabel in het endpoint.
