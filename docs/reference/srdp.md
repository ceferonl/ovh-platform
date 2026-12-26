# SRDP in deze demo

Dit bestand beschrijft de SRDP-basis waar deze demo een kopie van is.
Het noemt de uitbreidpunten die de demo gebruikt, de bekende valkuilen en de DuckDB-versie per omgeving.

## De basis

De demo is een kopie van `srdp-hub/srdp` op commit `5512ad0`.
De tag `srdp-base-5512ad0` staat op die commit, zodat `git diff srdp-base-5512ad0` alle demowijzigingen toont.
De kopie is geen GitHub-fork.
Er is geen upstream-sync tot de demo, omdat SRDP pre-1.0 is.
De remote `upstream` is alleen lezen.
Elke wijziging in een SRDP-bestand staat in `DEMO-CHANGES.md`.
Op 19 december 2026 is `5512ad0` vergeleken met alle branches van upstream en van drie forks, plus de open issues en PR's.
Geen branch of fork had toen iets voor HR, OEAPI, quarantaine of Entra.
De forks liepen alleen voor op CI, images, documentatie en een portaalpagina.
Vijf open punten bij SRDP raakten de demo: SRDP-issues 55, 80, 203 en 204, en SRDP-PR 208.
Schrijf in een issue, PR, comment of commitbericht "SRDP-issue 204" of "SRDP-PR 208", zonder link.
Een link of `srdp-hub/srdp#<n>` zet daar een melding in de tijdlijn bij SRDP.
Een kaal `#204` verwijst naar een issue van deze repository.

## DuckDB-versie per omgeving

| Omgeving | Versie | Bron |
|:---|:---|:---|
| Deze kopie | 2.0.0 | `uv.lock` (pakket `duckdb`, regel 716-717) |
| Ondergrens | `duckdb>=2.0.0` | `pyproject.toml:30` |
| Images | Volgt `uv.lock` via `uv sync`. Geen Dockerfile pint DuckDB. | `deploy/docker/srdp-setup.Dockerfile`, `projects/cbs-example/Dockerfile` |
| Spike | 2.0.1 | Geen code in deze repo, want de spike ging aan de kopie vooraf |
| dlt-probe | dlt 1.33.0 met DuckDB 2.0.0 | `projects/hr/probes/dlt_ducklake.py` en `uv.lock` |
| Spike #368 | 2.0.0, en 2.0.1 als nieuwste in de clientmatrix | `CLIENT_MATRIX` in `spikes/ducklake-s3/cases.py` (`duckdb` zonder pin) en het logboek van de run |

De spike draaide dus op een andere patchversie dan de kopie.
Een gedrag dat alleen in de spike is gezien, staat bij de valkuil waar het hoort.

## Uitbreidpunten

- **API-router.**
  `create_app(extra_routers=[router])` mount een router van de tenant naast de kernroutes (`src/srdp/api/main.py`).
  De SRDP-API blijft ongewijzigd.
- **Compose en workspace.**
  De compose en de Dagster-workspace staan vast op `cbs-example` (`config/dagster/workspace.yaml`).
  De demo laat die bestanden ongewijzigd.
  De demo voegt de overlays `docker-compose.platform.yml` en `docker-compose.hr.yml` en de workspace `workspace.platform.yaml` toe.
- **Traefik-router voor OEAPI.**
  De API-router van SRDP gebruikt `zitadel-errors` (`config/traefik/dynamic/srdp.yml:58-63`).
  De demo heeft een eigen router `oeapi.yml` zonder die middleware.
  De uitleg staat in `oeapi-mapping.md`.
- **IO-manager.**
  De IO-manager leidt de tabel af uit de asset key (`src/srdp/io/ducklake.py:489-510`).
  In de demo staat die regel nu in `table_ref` (`src/srdp/io/lake.py`), en de IO-manager is `LakeIOManager` (`src/srdp/io/io_manager.py`).
  Een key met één segment gaat naar het schema `main`.
  Een key met meer segmenten gebruikt het eerste segment als schema en voegt de rest samen met `_`.
  De manager schrijft alleen `CREATE OR REPLACE TABLE` (`DuckLakeIOManager.handle_output` in `src/srdp/io/ducklake.py` op `5512ad0`).
  In de demo doet `DuckLakeCatalog.replace_table` dat (`src/srdp/io/ducklake.py`).
  Append-only brons kan hij niet schrijven.
- **Database zonder catalogus.**
  `DatabaseTarget` in `src/srdp/setup/` heeft het veld `ducklake_catalog`, standaard `true`.
  Bij `false` maakt `srdp-setup` de database, de rollen en de rechten aan en slaat het de catalogustabellen over.
  De demo gebruikt dat voor de database `ods` in `srdp.toml` (#96).
- **dlt-destination.**
  Brons gebruikt de `ducklake`-destination van dlt met de catalogusinstellingen van SRDP.
  De functie `dlt_destination` (`src/srdp/io/lake_dlt.py`) bouwt die destination uit een `LakeCatalog`.
  Op Iceberg geeft dezelfde functie een eigen destination, die op `filesystem` van dlt voortbouwt (#382).
- **Tabelformaat.**
  Projecten en apps vragen de catalogus aan `get_lake_catalog` (`src/srdp/io/lake.py`).
  De demo voegde deze interface toe (#382).
  De [architectuurpagina](../04-architecture.md#lake-catalog-and-table-format) beschrijft de varianten en wat nog niet werkt.
- **Lineage.**
  De run-status-sensor van `cbs-example` (`projects/cbs-example/src/etl/sensors.py`) stuurt de OpenLineage-events naar Marquez.
  De code location `hr` heeft de sensor `openlineage_sensor` (`src/srdp/lineage/sensor.py`).
  De sensor reageert op elke geslaagde run van de code location `hr`.
  De sensor leest de Marquez-URL uit `MARQUEZ_URL`.
  De assets `silver.hr_person`, `silver.hr_person_rejected`, `quarantine.hr_person`, `quarantine.hr_organisation`, `quarantine.hr_employment` en `gold.hr_organisation` hebben kolomlineage.
  Marquez bewaart kolomlineage alleen als de invoerdataset kolommen heeft, dus bronze meldt zijn kolomschema.
  `just check-lineage` meldt elke asset die niet als job en dataset in Marquez staat.
- **Orchestration.**
  De code location `hr` heeft de job `chain_job`, de schedule `chain_schedule` en de sensor `run_success_sensor` (`src/srdp/orchestration/chain.py`).
  De schedule draait elke tien minuten en staat standaard aan.
  De schedule slaat een tick over zolang een ketenrun van de code location `hr` loopt.
  `just check-orchestration` bewijst de run en de tick via de daemon.

## OpenMetadata (opt-in)

OpenMetadata is een opt-in catalogus naast Marquez.
Het Compose-profiel `openmetadata` in `docker-compose.platform.yml` start vier diensten: `openmetadata-db`, `openmetadata-search`, `openmetadata-migrate` en `openmetadata`.
Geen dienst publiceert een hostpoort.
De UI staat op `https://openmetadata.<domein>`, achter de SRDP-login.
Traefik leest de routes uit `config/traefik/dynamic/openmetadata.yml`.
Je logt twee keer in, eerst bij Zitadel en daarna bij OpenMetadata met het admin-account.
Het e-mailadres en het wachtwoord van dat account staan in `~/.config/platform/openmetadata.secrets`.
De sensor `openmetadata_sensor` stuurt de lineage naar OpenMetadata als `OPENMETADATA_ENABLED` op `true` staat.
Het image ondertekent zijn tokens met een publiek bekende sleutel, wat de demo alleen accepteert omdat de route achter de SRDP-login zit en de data synthetisch is.

### Aanzetten

Begin met een draaiende platformstack.
Zorg dat Docker minstens 3 GB vrij geheugen heeft naast die stack.

1. Zet het profiel en de secrets in `deploy/docker/.env` met `just openmetadata-env`.
   Het recept laat `OPENMETADATA_ENABLED` op `false` staan.
2. Registreer de callback van `openmetadata.<domein>` in Zitadel met `just docker-oidc`.
   Doe dit één keer.
   Het recept leest de host uit `openmetadata.yml` en maakt oauth2-proxy zonder de platform-overlay opnieuw aan.
3. Start de stack opnieuw met `just platform-up -d`.
   oauth2-proxy krijgt daarmee de platform-overlay terug.
   Wacht tot de keten minstens één keer gedraaid heeft, zodat de tabellen bestaan.
4. Vervang het admin-wachtwoord en vul de catalogus met `just openmetadata-setup`.
5. Zet de sensor aan met `just openmetadata-env sensor=on`.
6. Start de stack opnieuw met `just platform-up -d`, zodat `dagster-code-hr` de sensor laadt.
7. Controleer de catalogus en de lineage met `just check-openmetadata`.

`just openmetadata-stop` en `just openmetadata-start` stoppen en starten alleen de dienst `openmetadata`.
Daarmee controleer je dat de keten ook zonder OpenMetadata slaagt.

### Uitzetten

1. Haal het profiel en de sensor uit `.env` met `just openmetadata-env off`.
2. Stop en verwijder de vier OpenMetadata-containers met `just openmetadata-remove`.
   Het recept zet het profiel zelf aan, want Compose slaat een inactief profiel over.
   De volumes met de catalogus blijven staan.
3. Start de stack opnieuw met `just platform-up -d`, zodat `dagster-code-hr` de sensor niet meer laadt.

## Bekende valkuilen

### Verbindingspool vol

**Oorzaak.**
Zonder fix zakt de API in vanaf ongeveer 16 gelijktijdige aanroepen.
In de compose delen Zitadel, Dagster, Marquez en de catalogus één Postgres met de standaard `max_connections = 100` (upstream #204).

**Oplossing.**
Voer `SET pg_pool_max_connections = 64` uit vóór de `ATTACH`.
De pool-fix staat in `src/srdp/io/ducklake.py`.
De demo legt hem vast in `DEMO-CHANGES.md` als SRDP-wijziging.
De compose-override zet `max_connections = 200` (`deploy/docker/docker-compose.platform.yml`).

### Wachtwoord in de ATTACH-string

**Oorzaak.**
Op `5512ad0` staat het Postgres-wachtwoord van de catalogus in de `ATTACH`.
DuckDB toont het in `duckdb_databases()` en in catalogusfouten.

**Oplossing.**
Zet geen exceptiontekst in een API-response.
Was SRDP-PR 208 vóór de OEAPI-API gemerged, dan had de demo commit `8f928a0` overgenomen met een cherry-pick.
Die voorwaarde is niet uitgekomen.
Op 22 december 2026 is SRDP-PR 208 nog open en niet gemerged, en de OEAPI-API is diezelfde dag gemerged.
Commit `8f928a0` staat alleen op de upstream-branch `fix/ducklake-catalog-secret` en is niet toegepast in deze kopie.
Een proef-cherry-pick op de OEAPI-API botst alleen tekstueel met de constante van de pool-fix, en een 3-way-apply lost dat op.
Daarop zijn de tests onder `tests/io`, `tests/setup`, `tests/api` en `tests/projects/hr` groen.

Sinds #427 lost de demo dit zelf op in `src/srdp/io/ducklake.py`.
De connectiestring bevat geen wachtwoord meer.
Een tijdelijk DuckDB-secret `ducklake_catalog` levert het wachtwoord, en de `ATTACH` verwijst ernaar met `META_SECRET`.
De load van dlt naar brons opent een eigen verbinding en gebruikt sinds #434 hetzelfde secret, via `attach_statements` in `DltDuckLakeTarget`.
Issue #34 houdt de status en de mogelijke feedback bij.

### Databestanden weg na een verloren antwoord op `COMMIT`

**Oorzaak.**
De verbinding met de catalogus valt weg nadat Postgres de `COMMIT` uitvoerde en voordat DuckDB het antwoord kreeg.
DuckLake ziet dat als een mislukte commit en wist de Parquet-bestanden van die transactie.
De catalogus verwijst nog naar die bestanden, dus lezen van de tabel faalt.
De fout staat in [duckdb/ducklake#1985](https://github.com/duckdb/ducklake/issues/1985).

**Versies.**
De fout is hier nagespeeld met een Postgres-catalogus en bestanden op lokale schijf (#449).

| DuckDB | DuckLake-extensie | Uitkomst |
|:---|:---|:---|
| 2.0.0, de versie in `uv.lock` | `417a9117f5` | wist de bestanden |
| 2.0.1, de nieuwste release op 24 december 2026 | `08089b16dc` | wist de bestanden |

De oplossing ([PR 2139](https://github.com/duckdb/ducklake/pull/2139)) staat sinds 24 december 2026 op `main` van DuckLake en zit nog in geen release.
De test `tests/io/test_commit_reply_lost.py` speelt de fout na en staat op `xfail`.
Met een versie die de fout oplost, wordt die test rood tot iemand de markering weghaalt.

**Herkennen.**

- De schrijver meldt `Failed to commit DuckLake transaction` met `server closed the connection unexpectedly`.
- De load van dlt naar brons probeert het na die fout opnieuw en meldt daarna `loaded`.
  De run in Dagster slaagt dan, terwijl de tabel in brons onleesbaar is.
  Zoek daarom ook in de log van een geslaagde run naar deze melding.
- Lezen faalt met `IO Error: Cannot open file "….parquet": No such file or directory`.
  Op S3 is dat volgens het upstream-issue een HTTP 404.
- `count(*)` en `min()` slagen op een getroffen tabel, want DuckLake opent daarvoor het bestand niet.
  Gebruik ze dus niet als controle.

Deze query noemt elke tabel met een ontbrekend bestand, en de snapshot die het bestand toevoegde.
Vervang `<datapad>` door `DUCKLAKE_DATA_PATH`, of door `s3://<bucket>/<prefix>` bij opslag op S3.
Draai de query als er geen schrijver actief is.

```sql
WITH stored AS (
  SELECT parse_filename(file) AS name FROM glob('<datapad>/**/*.parquet')
),
live AS (
  SELECT table_id, begin_snapshot, path
  FROM __ducklake_metadata_ducklake.public.ducklake_data_file WHERE end_snapshot IS NULL
  UNION ALL
  SELECT table_id, begin_snapshot, path
  FROM __ducklake_metadata_ducklake.public.ducklake_delete_file WHERE end_snapshot IS NULL
)
SELECT s.schema_name, t.table_name, live.begin_snapshot, live.path
FROM live
JOIN __ducklake_metadata_ducklake.public.ducklake_table t
  ON t.table_id = live.table_id AND t.end_snapshot IS NULL
JOIN __ducklake_metadata_ducklake.public.ducklake_schema s
  ON s.schema_id = t.schema_id AND s.end_snapshot IS NULL
WHERE parse_filename(live.path) NOT IN (SELECT name FROM stored)
ORDER BY ALL;
```

**Oplossing.**
Zet eerst de schedule uit, zodat er tijdens het herstel niets schrijft.

1. Draai de asset opnieuw als de IO-manager de tabel schrijft.
   De IO-manager vervangt de hele tabel, dus meer is niet nodig.
2. Herstel een tabel in brons met de query hieronder, want dlt voegt daar alleen rijen toe.
   Vul voor `<fout>` de `begin_snapshot` uit de vorige query in.
   Vul voor `<laatste>` de uitkomst van `SELECT max(snapshot_id) FROM ducklake_snapshots('ducklake')` in.
3. Draai de controlequery opnieuw.
   Een lege uitkomst betekent dat elk bestand er weer is.
4. Controleer of de rijen van de getroffen load in de tabel staan, en draai die load anders opnieuw.

```sql
CREATE OR REPLACE TABLE ducklake.bronze.<tabel> AS
SELECT * FROM ducklake.bronze.<tabel> AT (VERSION => <fout> - 1)
UNION ALL BY NAME
SELECT * FROM ducklake_table_insertions('ducklake', 'bronze', '<tabel>', <fout> + 1, <laatste>);
```

De query neemt de tabel van vóór de fout, plus alle rijen die daarna zijn toegevoegd.
Bij meer dan één foute snapshot in dezelfde tabel is een apart bereik per tussenliggend stuk nodig.
Dit werkt zolang niemand de oude snapshots heeft opgeruimd.
Herkennen en herstellen zijn getest op DuckDB 2.0.0 met lokale schijf, en niet op S3.

Een zeer kleine schrijfactie (getest met vijf rijen) blijft in de catalogus staan en verliest geen data.
De schrijver krijgt dan wel dezelfde foutmelding, dus een nieuwe poging voegt de rijen dubbel toe.

### LazyFrame-crash

**Oorzaak.**
Een LazyFrame dat is afgeleid van een input van de IO-manager crasht met "connection is busy with another call".
Dit is gezien met DuckDB 2.0.1 in de spike.

**Oplossing.**
Roep altijd eerst `.collect()` aan op de inputs van de IO-manager.
De kopie pint DuckDB 2.0.0, dus controleer dit gedrag opnieuw in de kopie.

### Verbinding zonder contextmanager

**Oorzaak.**
Een tenant-router die `get_connection()` zonder `with` aanroept, lekt per request een DuckDB-verbinding (upstream #203).

**Oplossing.**
Elke handler gebruikt `with get_connection() as cur:`.
De functie `get_connection` staat in `src/srdp/api/main.py:40`.

### Bouwen vraagt een login

**Oorzaak.**
Elk Dockerfile gebruikt een basisimage van `dhi.io`.

**Oplossing.**
Voer `docker login dhi.io` uit voordat je uit broncode bouwt.
Vrijgegeven images van ghcr.io vragen geen login (`CHANGELOG.md:51`).

### JWKS over TLS

**Oorzaak.**
Het self-signed certificaat van de lokale Zitadel-URL breekt het ophalen van de sleutels.

**Oplossing.**
De API haalt de sleutels op via `https://auth.<domein>/oauth/v2/keys`.
Dat adres loopt via de Traefik-alias in het netwerk `app`.
De API controleert het certificaat tegen `deploy/docker/certs/mkcert-root-ca.pem`.
`just docker-tls` kopieert dat bestand.
Het certificaat `selfsigned.crt` is door de mkcert-CA getekend.
Het interne Zitadel-adres werkt niet.
Het spreekt alleen TLS, `zitadel` staat niet in de SAN's en de instance kiest op de Host-header.

### Entra groups-claim

**Oorzaak.**
Zonder groups-claim in de app-registratie draagt het token geen groepen.

**Oplossing.**
Zet de groups-claim aan in de app-registratie.
De demo kent rollen met de hand toe, dus dit raakt alleen een latere automatische omzetting.

### Forbidden en unauthorized via Traefik

**Oorzaak.**
De API-router van SRDP gebruikt `zitadel-errors`.
Die middleware zet 401 om in een 302 en vervangt de body van een 403 (router `api` en middleware `zitadel-errors` in `config/traefik/dynamic/srdp.yml`).

**Oplossing.**
De OEAPI-paden krijgen een eigen router zonder `zitadel-errors` en zonder forwardAuth.
De router valideert het token zelf.

### Rolclaim ontbreekt in het token

**Oorzaak.**
`_ensure_app` in `src/srdp/setup/local_secrets.py` zet geen role assertion.
De functie `_sync_app_config` laat de bestaande instelling staan en zet de role assertion ook niet aan.

**Oplossing.**
Draai `just demo-accounts` na `just docker-oidc`.
Het recept zet met `_ensure_role_assertion` de instelling `projectRoleAssertion` op het project aan.
Met `_ensure_roles_in_token` zet het `accessTokenRoleAssertion` op de app `oauth2-proxy` aan.
[Automatisch instellen](zitadel-entra.md#automatisch-instellen) beschrijft het recept en de variant voor de Beelink.
