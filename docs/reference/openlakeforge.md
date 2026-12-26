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
Dat gold voor de set `olf` met de versies van OpenLakeForge en voor de set `polder` met de directe pakketten uit onze `uv.lock`.
De transactie met `DELETE` en `INSERT` die polder al heeft, gaf bij een kill dezelfde uitkomst.
Atomair vervangen is dus geen reden om over te stappen.

### Opstelling

De meting liep op 26 december 2026 op de Beelink, als verse installatie met `just spike-openlakeforge-run lakekeeper`.
Lakekeeper is v0.15.3 zonder login, met Postgres 17 als catalogus.
De opslag is een lokale S3-server, `pgsty/silo` met release 2026-09-03.
De hele run duurde 4 minuten en 9 seconden, inclusief het downloaden van de pakketten.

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

De set `polder` zet negen pakketten vast op de versies uit `uv.lock`, en de overige pakketten kunnen afwijken.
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
| Commits op de tabel per vervanging | 1 | 1 |
| Snapshots per vervanging van 5 miljoen rijen | 15, bij blokken van 16 MiB | 2 |
| Tussenstanden in de historie | een lege tabel en 13 deels gevulde tabellen | een lege tabel |
| Oude rijen | de oude databestanden vervallen uit het nieuwe snapshot | de oude databestanden blijven met deletebestanden in de tabel, zie [de probe](iceberg-probe.md#vraag-2-snapshots-per-overschrijving) |

`replace_table` doet daarna nog een tweede commit, voor het versieregister (gelezen, niet gedraaid).
Een kill tussen die twee commits is niet gemeten.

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

Alleen de set `olf` draaide dit scenario, op tabellen van 1.000 rijen en met één blok per build.
`conflicting-commit` liet een andere PyIceberg-client committen nadat de plugin zijn blokken had geschreven en voordat hij committe.

| Commit van de ander | Uitkomst van de build | Werk van de ander |
|---|---|---|
| `append` van één rij | `ValidationException: Added data files were found matching the filter` | bewaard |
| `overwrite` met één rij | `ValidationException: Added data files were found matching the filter` | bewaard |
| een tabeleigenschap | geslaagd, met de 2.000 nieuwe rijen | bewaard |

Bij die ene `append` en die ene `overwrite` overschreef de build de rijen van de ander niet.
De controle op nieuwe databestanden geldt alleen bij isolatieniveau `serializable`, de standaard van PyIceberg (gelezen, niet gedraaid).
Het niveau `snapshot` en grotere tabellen zijn niet gemeten.
De fout is een `ValidationException`, terwijl het plan een `CommitFailedException` verwachtte.
PyIceberg 0.12.0 vangt de eerste `CommitFailedException` zelf op en probeert de commit opnieuw.
Bij die herhaling controleert het of er intussen databestanden bij kwamen, en dan stopt het.
Na de fout blijft één databestand als wees achter, want PyIceberg ruimt alleen de manifesten op.

### Toegang tot de opslag

Alleen de set `olf` draaide deze scenario's, dus het lezen met DuckDB geldt hier voor versie 1.5.6.
Lakekeeper stuurt per tabel instellingen mee, en die gaan in PyIceberg voor op het profiel.
De header `X-Iceberg-Access-Delegation` veranderde de namen van die instellingen in geen van de drie warehouses.
De instellingen van het warehouse bepalen dus wat er gebeurt.

| Warehouse | Profiel | Schrijven met PyIceberg | Lezen met DuckDB | Wat Lakekeeper meestuurt |
|---|---|---|---|---|
| zonder STS en remote signing, zoals bij polder | `keyed` | werkt | werkt | adres en regio, zonder sleutel |
| zonder STS en remote signing | `vended` | `ACCESS_DENIED` | niet bereikt | adres en regio, zonder sleutel |
| met STS | `vended` | werkt | werkt | een tijdelijke sleutel met `s3.session-token` |
| zonder STS, met remote signing | `vended` | werkt | HTTP 403 op de manifestlijst | `s3.signer` en `py-io-impl` |

- Het profiel `keyed` geeft PyIceberg een eigen S3-sleutel en zet de header op null.
  Op het warehouse zonder STS en remote signing slaagde een `append` ook met de standaardheader, dus daar is null niet nodig.
- DuckDB krijgt in dat profiel een S3-secret en `access_delegation_mode: none`.
  Zonder die modus gebruikt DuckDB 2.0.0 het secret niet, zoals [de probe](iceberg-probe.md#duckdb-logt-in) mat.
- De HTTP 403 komt doordat DuckDB 1.5.6 zonder sleutel leest.
  De melding is `No credentials are provided`, want Lakekeeper stuurt bij remote signing alleen het adres van de ondertekenaar mee.
- Zet remote signing uit in een warehouse dat met eigen sleutels werkt, zoals polder al doet.
  Met remote signing aan kiest Lakekeeper via `py-io-impl` de ondertekende route, ook als het profiel een sleutel noemt.
  PyIceberg opende de tabel toen met `FsspecFileIO`, en zonder remote signing met `PyArrowFileIO`.
- Met remote signing kan PyIceberg geen objecten verwijderen.
  Lakekeeper antwoordt met `Delete requests require a body`, omdat PyIceberg de inhoud van het verzoek niet meestuurt.
- Onderhoud met Floe verwijdert via PyIceberg en heeft dus een eigen of een tijdelijke sleutel nodig.

### Onderhoud met Floe

`maintenance` draaide met de set `olf` op de tabel met 41 snapshots en 16 wezen.

| Stap | Uitkomst |
|---|---|
| `maintain_table` met 0 dagen en 1 snapshot | geweigerd met `snapshot expiry below the retention floor`, minimaal 7 dagen en 10 snapshots |
| `maintain_table` met de standaardwaarden | 0 snapshots verlopen, want alle waren jonger dan 7 dagen, en 0 objecten verwijderd, want de 16 wezen waren jonger dan de wachttijd van 3 dagen |
| `expire_snapshots` met 0 dagen | 40 snapshots verlopen en 0 objecten verwijderd |
| `remove_orphans` met 0 dagen | 114 objecten verwijderd, en alle 114 zijn uit de opslag weg |

Het aantal objecten ging van 140 naar 27, en de tabel gaf daarna nog steeds 4.000.000 rijen.
De ruimte komt dus pas vrij bij `remove_orphans`.
De functies `expire_snapshots` en `remove_orphans` hebben zelf geen ondergrens.
`remove_orphans` zonder wachttijd kan de bestanden van een lopende build verwijderen (gelezen, niet gedraaid).

### Overige bevindingen

- `CREATE TABLE ... AS` op Lakekeeper faalt in DuckDB 1.5.6 met `Failed to create directory "data"`, en werkt in 2.0.0.
  Dat laatste mat ook [de probe](iceberg-probe.md#vraag-2-snapshots-per-overschrijving).
  In een losse controle, bewaard als `probe-create-table-as.log`, stuurde DuckDB 1.5.6 geen verzoek om de tabel te maken voordat het ging schrijven.
  De oorzaak in de extensie is niet uitgezocht.
  `killed-delete-insert` gebruikt daarom `CREATE TABLE` en `INSERT`.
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

## Omwegen op deze host

OpenLakeForge met preset `slim` en alleen stage `dev` draaide op 26 december 2026 op de Beelink in een eigen kind-cluster.
De host heeft Fedora 44 met rootless Podman 5.8.4, en `docker` praat via `DOCKER_HOST` met Podman.
`olf` koos zelf kind v0.32.0, Kubernetes v1.36.1, Terraform 1.16.4, Helm 3.18.6 en kubectl 1.31.4.
Beide pogingen waren een verse installatie, en in beide slaagde `order_revenue_pipeline`.
In poging 1 waren twee ingrepen met de hand nodig, die daarna in de spikecode zijn gezet.
Poging 2 liep zonder ingreep.

### Tijd per fase

De tijden zijn seconden, gemeten terwijl andere sessies de host ook belastten.

| Fase | Poging 1 | Poging 2 |
|---|---|---|
| `up-toolchain` | 41 | 14 |
| `up-cluster` | 77 | 31 |
| `up-foundation` | 134 | 121 |
| `up-prefetch` | 303 | 281 |
| `up-platform` | 563, afgebroken op de limiet, daarna 93 | 230 |
| `up-artifacts` | 135, mislukt, daarna 52 | 189 |
| `sales_core_pipeline` | 86 | 85 |
| `order_revenue_pipeline` | 59 | 47 |
| Van start tot groen, met wachttijd | 29 minuten en 7 seconden | 16 minuten en 47 seconden |

De 93 en 52 seconden van poging 1 zijn geen zuivere fasetijden.
De 93 seconden kwamen na een reparatie met de hand in de nodes, en een deel van het platform stond er toen al.
De 52 seconden kwamen nadat de image al met de hand was gebouwd.
Gebruik voor de tijd per fase daarom poging 2.

`sales_core_pipeline` gaat voor, omdat `order_revenue_pipeline` de tabellen van dat product leest.

### Vooraf toegepast

Deze twee omwegen zaten vanaf de eerste poging in de spike.
De fouten zijn in deze runs dus niet opgetreden en ook niet nagebootst.

- **Fase `up-cluster`: kind op rootless Podman.**
  De [Stackable-spike](../research/2026-12-24-stackable-platform.md) kreeg op deze host `running kind with rootless provider requires setting systemd property "Delegate=yes"`.
  `docker info` meldt via Podman `CPUShares=false`, terwijl de controller `cpu` wel gedelegeerd is.
  Een klein script `docker` vooraan op `PATH` zet dat veld op `true`.
- **Fase `up-foundation`: poort 80 en 443 zijn bezet door de demo.**
  Volgens `tools/olf/olf/infra/deployment/local/foundation.py` stopt `olf` dan met `already in use; the local ingress publishes host ports 80 and 443 through kind` (gelezen, niet gedraaid).
  Die controle geldt niet als het cluster al bestaat.
  De spike maakt het cluster daarom zelf met `127.0.0.1:18480` en `127.0.0.1:18481`, en Terraform neemt het over.
  `OLF_PORT_FORWARD=1` laat `olf` om de ingress heen werken.

### Wat er misging en wat hielp

Alle tijden in deze lijst zijn lokale tijd.

- **Fase `up-platform`, poging 1: de sleutelringen van de kernel raakten op.**
  Pods startten niet, met de fout `unable to join session keyring: unable to create session key: disk quota exceeded`.
  Elke container maakt een sleutelring, en `kernel.keys.maxkeys` staat op 200 per gebruiker voor alle rootless containers samen.
  Andere containers op de host stonden al op ongeveer 170.
  Van 12:36 tot 12:45 startten ook containers van andere sessies niet, met de fout ``crun: join keyctl `<container-id>`: Disk quota exceeded``.
  De eerste van die fouten viel al in de fase `up-prefetch`.
  De instelling `NoNewKeyring = true` voor containerd in `kind-config.yaml` laat de pods geen eigen sleutelring meer maken.
  In poging 2 was 112 van de 200 de hoogste stand bij losse metingen, zonder wijziging aan de host.
- **Fase `up-artifacts`, poging 1: de image van de projectcode ontbrak na een geslaagde build.**
  De fout was `failed to find image ghcr.io/openlakeforge/openlakeforge/project-code:local`.
  `olf` zet zelf `DOCKER_BUILDKIT=1`, en op deze host bouwt BuildKit in een aparte buildx-container die de image niet teruggeeft.
  Het script `docker` zet `DOCKER_BUILDKIT=0`, zodat Podman bouwt.
- **Fase `down`, na poging 1: `olf` legt niet al zijn images vast.**
  Er was geen foutmelding, maar een image met de naam `olf.local/project-code` bleef achter.
  Die naam staat niet in de lijst van `olf` met images op de host.
  `spike.sh down` verwijdert die naam nu zelf, en dat is alleen met een nagebootste `docker` getest.

### Wat `NoNewKeyring` verzwakt

Dit punt is gelezen in runc v1.4.2 en containerd v2.3.1, niet apart getest.
containerd geeft de instelling door als `--no-new-keyring` van runc.
runc maakt dan geen nieuwe sessiesleutelring, en de container erft de ring van het proces dat hem start.
Containers op dezelfde node verliezen zo hun eigen sessiesleutelring.
Die scheiding is zwakker dan met de configuratie van OpenLakeForge zelf.
De broncode van runc noemt de bescherming van een eigen ring zelf "marginal", omdat de rechten van de gebruiker de echte grens zijn.
De instelling is een omweg voor deze gedeelde host en geen instelling voor productie.
In productie past een hogere `kernel.keys.maxkeys` op de node beter.

### Controle met de suite van OpenLakeForge

`olf infra e2e run --env local --suite full --checks core --group data` is niet afgerond.
De spike brak de suite na 9 minuten af, tijdens het onderhoud op Silver en Gold.
Tot dat punt meldde de suite geen fout: pods, namespaces, alle productpijplijnen en de tabellen in Silver en Gold waren gecontroleerd.
De drills en de overige groepen zijn niet gedraaid.

### Herkomst van de binaries

De eerste twee punten zijn gelezen in de broncode en niet apart getest.

- Terraform komt van `releases.hashicorp.com`, Helm van `get.helm.sh`, kubectl van `dl.k8s.io` en kind van `github.com`.
- `olf` vergelijkt elke download met een sha256 uit `release/component-catalog.yaml` en stopt bij een verschil.
  Bij later gebruik controleert `olf` alleen of het bestand bestaat en uitvoerbaar is.
- De providers van Terraform voor het platform staan vast in `.terraform.lock.hcl`, en Terraform meldde ze als `signed by HashiCorp`.
