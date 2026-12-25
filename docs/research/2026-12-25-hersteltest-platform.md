# Het hele platform is hersteld vanaf een back-up buiten het cluster, en was na 18 min 12 s weer bruikbaar

Op OVHcloud zijn een cluster en de databucket van het platform vernietigd en vanaf een back-up in een lege omgeving teruggezet.
Het herstel zelf duurde 15 min 36 s, en na de controle was het platform 18 min 12 s na de start weer bruikbaar.
Alle 25 tabellen met 2189 rijen waren daarna gelijk aan de stand op het moment van de back-up.
Inloggen met het oude wachtwoord, een nieuwe run van de HR-keten en de OEAPI werkten.
Zonder de bewaarde geheimen start de loginpagina niet, dus de geheimen horen bij de back-up.
Een [tweede run](#tweede-run-met-de-back-up-van-de-nachtelijke-job) voor [#422](https://github.com/ceferonl/polder/issues/422) herstelde het platform vanaf de back-up die de nachtelijke Job van de chart zelf maakte.

Deze notitie hoort bij [#383](https://github.com/ceferonl/polder/issues/383), en het ontwerp staat in [de spec](../specs/2026-12-24-issue-383-hersteltest-platform-design.md).
Het [runbook](../06-deployment.md#backup-and-recovery) beschrijft hoe een beheerder de test herhaalt.
De gemeten run begon op 24 december 2026 om 23:48 UTC en was op 25 december 2026 om 01:23 UTC opgeruimd.
Alle tijden in deze notitie zijn UTC.

## Versies en omgeving

| Onderdeel | Versie of waarde |
|---|---|
| Chart | `srdp-chart` 0.1.0-rc.7, gepubliceerd op `ghcr.io/ceferonl/charts`, als verse installatie |
| Kubernetes | v1.36.6, op Managed Kubernetes Service (MKS) met het plan `free` en 2 nodes `b3-8` |
| Regio van het cluster | GRA11 |
| Regio van de back-upbucket | DE |
| PostgreSQL | 18.6, in het cluster |
| Zitadel | v4.11.1 |
| Dagster (image `hr`) | 1.13.20 |
| DuckDB (image `hr`) | 2.0.0 |
| dlt (image `hr`) | 1.33.0 |

De installatie had de kern van het platform, de platformlaag en de HR-laag.
De data is synthetisch.
Het gaat om 25 tabellen met 2189 rijen, 38 objecten in de databucket en een dump van 4,9 MB.

De back-up stond in een eigen bucket van OVHcloud Object Storage, buiten het cluster en in een andere regio.
Die bucket heeft een eigen S3-gebruiker en een eigen OpenTofu-state op de host van de beheerder.
Een `tofu destroy` van het platform raakt de back-up daardoor niet.
Een verzoek zonder sleutel op de back-upbucket werd geweigerd.
Het netwerk dat MKS voor het cluster maakte, kreeg in de proef van 24 december VLAN 1700.
Dev gebruikt VLAN 10, dus de test raakte het netwerk van dev niet.
Een tijdelijke client had alleen tijdens de proef en de run rechten in het project, zoals [ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md) vastlegt.
De geheimen stonden op de host in `~/.config/platform/restore-test/` met mode 600, en nooit in de bucket.

### Wat niet getest is

- Een omgeving met managed PostgreSQL, zoals pad C.
- De integratielaag van pad D met Kafka, Gravitee en Camel.
- Herstel naar een willekeurig tijdstip.
- Kubernetes van een andere aanbieder dan OVHcloud.
- Herstel na het verlies van het hele OVHcloud-project, want de back-upbucket stond in hetzelfde project als het cluster.

De eerste run startte de dump met de hand en gebruikte de recepten van voor #467.
De [tweede run](#tweede-run-met-de-back-up-van-de-nachtelijke-job) testte de nachtelijke Job en de recepten van `main`.

## Verloop en tijden

De test bouwde drie keer een cluster.
Het eerste cluster maakte de data en de back-up.
Het tweede was een verkennend herstel zonder de drie Secrets die Zitadel zelf maakt.
Het derde was het gemeten herstel met alle geheimen, vanaf dezelfde back-up.

| Fase | Recept | Duur |
|---|---|---|
| Opbouw, met drie pogingen | `restore-test-up` | 35 min 2 s |
| Back-up | `restore-test-backup` | 2 min 18 s |
| Eerste verlies, met 3 min 25 s opruimen | `restore-test-lose` | 6 min 1 s |
| Verkennend herstel | `restore-test-restore omit-zitadel-secrets` | 26 min 0 s |
| Tweede verlies, met 3 min 28 s opruimen | `restore-test-lose` | 3 min 33 s |
| Gemeten herstel | `restore-test-restore` | 15 min 37 s |
| Controle | `restore-test-check` | 2 min 39 s |
| Opruimen van alles | `restore-test-down` | 3 min 27 s |

De duur van een recept bevat ook het starten en stoppen van het recept zelf.
De duur van de opbouw bevat ook de pauzes tussen de drie pogingen.
De tweede en de derde poging waren nodig door een fout in de browserlogin van de test, zie [Wat een omweg vroeg](#wat-een-omweg-vroeg).
De eerste poging bereikte die login na ongeveer 18 minuten.
Het verkennende herstel wachtte 10 minuten op pods die nooit klaar werden.

### Hersteltijd

De hersteltijd begint op het moment dat `restore-test-restore` start.
De tijd om het verlies te ontdekken en een besluit te nemen telt niet mee.
Het opruimen van het oude cluster telt ook niet mee en duurde voor dit herstel 3 min 28 s.

| Stap van het herstel | Duur |
|---|---|
| Cluster en lege databucket | 6 min 58 s |
| Geheimen | 5 s |
| Databestanden | 9 s |
| Traefik, PostgreSQL, netwerkcontrole en DNS | 5 min 4 s |
| Dump laden | 20 s |
| `hr` en `ods` vergelijken met de back-up | 2 s |
| `data_path` aanpassen | 5 s |
| Rest van het platform | 2 min 49 s |
| Accounts en project-ID | 5 s |
| **Herstel, van start tot eind** | **15 min 36 s** |
| Controle tot het platform bruikbaar is | 2 min 34 s |
| **Van start tot een bruikbaar platform** | **18 min 12 s** |

De tijd tot een bruikbaar platform bevat ook de korte pauze tussen het herstel en de controle.
De controle slaagde in één poging.

De bouw van het cluster, de database en het netwerk kost samen ruim 12 van de 15,6 minuten.
Het kopiëren van de data en het laden van de dump kosten samen 29 seconden.
Die 29 seconden gelden voor 38 objecten van samen ongeveer 0,4 MB en een dump van 4,9 MB.
Een instelling met echte data moet deze twee stappen dus zelf meten.

### Wat de controle bewees

- De stand per tabel is een rijtelling plus een checksum over alle kolommen, zodat elk databestand echt wordt gelezen.
  Alle 25 tabellen waren gelijk aan de back-up.
- Alle 8 runs van Dagster, 17 jobs van Marquez en 7 gebruikers van Zitadel uit de back-up waren terug.
- Precies de zes schedules en sensors die voor de back-up aan stonden, stonden na de controle weer aan.
- Een run van voor de back-up was zichtbaar met de status `SUCCESS`.
- Een nieuwe run van de HR-keten slaagde, en de nieuwe databucket ging van 38 naar 45 objecten.
- De OEAPI gaf 401 zonder token, 403 zonder rol en 200 met de rol, met de serviceaccounts van voor het verlies.
- De testgebruiker logde in een browser in met het oude wachtwoord en kwam op Dagster uit.

Na `restore-test-down` was GRA11 leeg en had het project dezelfde clusters, netwerken, gebruikers en buckets als voor de run.

## Dataverlies

Tussen de dump en het verlies zat 3 min 47 s.
In die tijd wijzigde de test met opzet data in de HR-bron en draaide de keten opnieuw.
De stand bij het verlies was 2194 rijen, dus 5 rijen meer dan in de back-up.
Van de 25 tabellen hadden er 10 een andere inhoud.

| Tabel | Rijen bij de back-up | Rijen bij het verlies | Verschil |
|---|---|---|---|
| `hr.public.contract` | 212 | 212 | 0 |
| `lake.bronze._dlt_loads` | 1 | 2 | 1 |
| `lake.bronze._dlt_pipeline_state` | 1 | 2 | 1 |
| `lake.bronze.hr_contract` | 212 | 213 | 1 |
| `lake.gold.hr_contract` | 212 | 213 | 1 |
| `lake.gold.hr_employee` | 200 | 200 | 0 |
| `lake.platinum.fte_per_ou` | 21 | 21 | 0 |
| `lake.silver.hr_employment` | 212 | 213 | 1 |
| `ods.public.hr_contract` | 212 | 212 | 0 |
| `ods.public.hr_employee` | 200 | 200 | 0 |

Vijf van deze tabellen hebben evenveel rijen en toch een andere inhoud.
Een vergelijking met alleen rijtellingen had die vijf gemist.
Ook verdween één run van Dagster van na de back-up.
Marquez en Zitadel verloren niets.

Het dataverlies van een instelling hangt af van de tijd tussen twee back-ups.
Met één back-up per nacht kan dat een dag aan wijzigingen zijn.

## Geheimen

De back-up bewaarde 21 Secrets en twee bestanden.
Alleen de drie Secrets van Zitadel zijn in een test weggelaten.
Voor de andere geheimen volgt de kolom "Zonder dit geheim" uit het ontwerp en de code.

### Getest door ze weg te laten

De setup-Job van Zitadel maakt geen van deze drie Secrets opnieuw op een herstelde database.

| Secret | Herkomst | Zonder dit geheim | Nodig |
|---|---|---|---|
| `login-client` | Setup-Job van de Zitadel-chart, bij de eerste installatie | De loginpagina start nooit, met `secret "login-client" not found`. Niemand kan inloggen | ja |
| `iam-admin-pat` | Setup-Job van de Zitadel-chart, bij de eerste installatie | `prod-demo-accounts` stopt, en `oidc-kind` leest hetzelfde Secret. De ConfigMap `srdp-oeapi` ontbreekt dan, en de API start niet | ja |
| `iam-admin` | Setup-Job van de Zitadel-chart, bij de eerste installatie | Geen pod of Job in de chart leest dit Secret, en niets in de run had het nodig | nee, voor deze run |

`iam-admin` hoort wel in de back-up, omdat het de sleutel van een beheerder van Zitadel is en niets hem opnieuw maakt.

### Niet getest door ze weg te laten

| Secret of bestand | Herkomst | Zonder dit geheim |
|---|---|---|
| `srdp-zitadel` | `deploy/secrets.toml` | Met een andere `masterkey` kan Zitadel de geheimen in de herstelde database niet ontsleutelen |
| `srdp-postgres` | `deploy/secrets.toml`, en `replication-password` uit het recept | De dump zet het oude wachtwoord van de superuser terug, dus een nieuw wachtwoord past dan niet op de database |
| `srdp-oauth2-proxy` | `deploy/secrets.toml`, met de client uit Zitadel | De client past niet bij de app in de herstelde Zitadel, dus inloggen op de tools werkt niet |
| `srdp-dagster`, `srdp-marquez`, `srdp-ducklake-pg-writer`, `srdp-ducklake-pg-reader`, `srdp-ods-pg-writer`, `srdp-ods-pg-reader`, `srdp-hr-source` | `deploy/secrets.toml` | De dienst die het Secret leest, start niet. `srdp-setup` zet het wachtwoord van elke rol gelijk aan het Secret, dus een nieuw wachtwoord kan hier volgens het ontwerp ook |
| `srdp-garage`, `srdp-gravitee`, `srdp-grafana`, `srdp-kafka`, `srdp-postgres-monitoring`, `srdp-soap`, `srdp-uc3`, `srdp-uc3-sftp` | `deploy/secrets.toml` | Deze installatie draait de onderdelen niet die deze Secrets gebruiken |
| `zitadel-service-accounts-kind.secrets` | `prod-demo-accounts` | Elk serviceaccount van de OEAPI krijgt een nieuw geheim, dus elke afnemer moet zijn instelling wijzigen |
| `viewer.secrets` | `restore-test-up` | De testgebruiker kan niet inloggen, dus de controle mist het bewijs van de login |

Twee soorten geheimen komen niet uit de back-up.
De S3-sleutels van DuckLake (`srdp-ducklake-s3-writer` en `srdp-ducklake-s3-reader`) zijn nieuw en komen uit de OpenTofu-outputs van de nieuwe databucket.
De certificaten van PostgreSQL en van Let's Encrypt ontstaan opnieuw in het nieuwe cluster.

## Wat een omweg vroeg

Deze punten kwamen naar voren bij de bouw en bij de uitvoering van de test.

1. De tijdelijke client miste de actie `role/get`.
   De provider leest de rollen als hij een gebruiker maakt.
   De policy heeft de actie nu.
2. Helm 4.3 wacht niet tot de API-server nieuwe CRD's aanbiedt, en de installatie faalde op `IngressRoute`.
   Het recept zet de CRD's nu eerst klaar en wacht erop.
3. Eén aanroep van `kubectl` kreeg een time-out op de API-server.
   Het recept probeert een mislukte verbinding nu opnieuw.
4. De test typte de naam in de browser voordat de loginpagina geladen was.
   Dat is hersteld in `e2e/record.py`, en het lag niet aan het platform.
5. De nieuwe databucket heeft een andere naam, en in 0.1.0-rc.7 weigerde dlt het oude `data_path` in de catalogus.
   Het herstel past daarom één rij in `ducklake_metadata` aan voordat een app start.
   Sinds #455 koppelt dlt met de `ATTACH` van SRDP, die `OVERRIDE_DATA_PATH` zet, dus op `main` draait de keten ook met het oude pad.
   De stap blijft nodig voor een DuckLake-client zonder die optie, want die weigert met `does not match existing data path in the catalog`.
   Zonder de stap noemt de catalogus ook een bucket die weg is.
   De lokale repetitie (`tests/spikes/test_restore_rehearsal.py`) test nu die weigering, en dat dezelfde client na de aanpassing wel koppelt.
6. De volle installatie draait de Job `hr-source-seed`, die een lege HR-bron vult met precies de data van de back-up.
   Een mislukt herstel van `hr` zou dan niet opvallen.
   Het recept vergelijkt `hr` en `ods` daarom met de back-up voordat het de rest installeert.

Twee punten kwamen uit de review van de code en zijn niet live gezien.

1. De CronJob van de chart geeft het bestand een naam met de minuut erin en staat twee Jobs naast elkaar toe.
   Een eigen Job in dezelfde minuut kan dan in hetzelfde bestand schrijven.
   Het recept zet de CronJob stil tijdens de back-up.
2. De provider bewaart het ID van een cluster pas als het `READY` is.
   Mislukt het maken eerder, dan kent OpenTofu het cluster niet en kost het wel geld.
   Het recept zoekt zo'n cluster op en verwijdert het.

## Advies

Voor een instelling die het platform beheert:

- Zet de dump, de databestanden en de geheimen buiten het cluster.
  Met alleen de dump van de chart is er na het verlies van het cluster geen back-up.
- Bewaar de geheimen apart van de dump.
  De dump bevat wachtwoord-hashes en versleutelde geheimen, en de `masterkey` opent die laatste.
- Maak eerst de dump en kopieer daarna de databestanden, zonder opruiming van DuckLake ertussen.
  De reden staat in [de notitie van #368](2026-12-24-ducklake-s3-ovhcloud.md).
- Gebruik een eigen domeinnaam.
  De herstelde Zitadel kent het oude domein, en een domein met het IP-adres erin verandert mee met de load balancer.
- Vergelijk na een herstel de inhoud van de tabellen.
  Een rijtelling op DuckLake kan uit de catalogus komen en verbergt dan een ontbrekend bestand.
- Herhaal de test elk jaar en na een grote upgrade, en meet dan met de eigen hoeveelheid data.

Voor #422:

- Neem de volgorde van deze test over, met de dump, dan de databestanden, en één paar per nacht.
- Laat de CronJob geen twee Jobs naast elkaar draaien.
- Neem de drie Secrets van Zitadel mee in de beschrijving van wat een instelling zelf moet bewaren.

## Tweede run, met de back-up van de nachtelijke Job

Op 25 december 2026 van 09:30 tot 10:33 UTC draaide de test opnieuw, voor [#422](https://github.com/ceferonl/polder/issues/422).
De back-up kwam nu van de CronJob `srdp-offsite-backup` van de chart, die zijn Job zelf startte.
Op het testcluster staat die CronJob op elk kwartier in plaats van elke nacht.

| Onderdeel | Versie of waarde |
|---|---|
| Chart | `srdp-chart` 0.1.0-rc.10, als verse installatie |
| Kubernetes | v1.36.6, op MKS in GRA11 met 2 nodes `b3-8` |
| PostgreSQL, Zitadel | 18.6 en v4.11.1 |
| Dagster, DuckDB, dlt (image `hr`) | 1.13.20, 2.0.0 en 1.33.0 |
| Back-up | 10 databestanden van samen 0,1 MB en een dump van 2,1 MB, gemaakt in 12 s |
| Herstel, van start tot eind | 14 min 31 s |
| Van start tot een bruikbaar platform | 17 min 48 s |
| Tijd tussen de dump en het verlies | 5 min 58 s |

Alle 25 tabellen met 2189 rijen waren na het herstel gelijk aan de back-up.
Inloggen met het oude wachtwoord, een nieuwe run van de HR-keten en de OEAPI werkten.
De 5 rijen van na de back-up waren weg, net als in de eerste run.
De video `hersteltest-platform.webm` van 99,0 seconden toont het platform vóór het verlies en na het herstel.

### Wat de run over de back-upbucket bewees

- OVHcloud weigerde lezen en wissen met de schrijfsleutel van het cluster, ook voor een oude versie.
- De schrijfsleutel kan een object opnieuw schrijven.
  De eigenaar las daarna de oude versie nog.
- OVHcloud gaf de bewaarregels terug, met 14 dagen voor een back-up en 14 dagen voor een oude versie.
  Het wissen zelf is niet gezien, want dat duurt minstens 14 dagen.

### Wat een omweg vroeg in de tweede run

1. OVHcloud weigerde de policy van de eigenaar van de bucket, want het kent `s3:GetObjectVersion` en `s3:DeleteObjectVersion` niet.
   De tests met een nagebootste provider zagen dat niet.
   Zonder deze twee acties kan de eigenaar oude versies gewoon lezen en wissen, dus ze zijn uit de policy gehaald.
2. De state-bucket van het demoproject bestond niet meer.
   De tijdelijke client van de test maakte een nieuwe, en na de run zijn de bucket en de client verwijderd.
3. Een nieuwe S3-sleutel gaf eerst `InvalidAccessKeyId` en daarna `SignatureDoesNotMatch`.
   Na ongeveer twee minuten werkte hij.

Na de run had het project dezelfde clusters, netwerken, gebruikers en buckets als ervoor.
