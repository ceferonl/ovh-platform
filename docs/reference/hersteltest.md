# Hersteltest van het hele platform

Op OVHcloud zijn twee keer een cluster en de databucket van het platform vernietigd en vanaf een back-up buiten het cluster in een lege omgeving teruggezet.
Dit document bewaart de metingen, het dataverlies, de geheimen en de lessen van die runs.
Het [runbook](../06-deployment.md#backup-and-recovery) beschrijft de back-up, de [herstelstappen](../06-deployment.md#restore-in-an-empty-environment) en hoe een beheerder de [test herhaalt](../06-deployment.md#runbook-recovery-test).

## Uitkomst

In de eerste run ([#383](https://github.com/ceferonl/polder/issues/383)) duurde het herstel 15 min 36 s, en was het platform 18 min 12 s na de start weer bruikbaar.
In de tweede run ([#422](https://github.com/ceferonl/polder/issues/422)) was dat 14 min 31 s en 17 min 48 s.
In beide runs waren na het herstel alle 25 tabellen met 2189 rijen gelijk aan de stand op het moment van de back-up.
Inloggen met het oude wachtwoord, een nieuwe run van de HR-keten en de OEAPI werkten.
Zonder de bewaarde geheimen start de loginpagina niet, dus de geheimen horen bij de back-up.

### Wat de controle van de eerste run bewees

- Alle 8 runs van Dagster, 17 jobs van Marquez en 7 gebruikers van Zitadel uit de back-up waren terug.
- Precies de zes schedules en sensors die voor de back-up aan stonden, stonden na de controle weer aan.
- Een run van voor de back-up was zichtbaar met de status `SUCCESS`.
- Een nieuwe run van de HR-keten slaagde, en de nieuwe databucket ging van 38 naar 45 objecten.
- De OEAPI gaf 401 zonder token, 403 zonder rol en 200 met de rol, met de serviceaccounts van voor het verlies.
- De testgebruiker logde in een browser in met het oude wachtwoord en kwam op Dagster uit.
- De controle slaagde in één poging.
- Een verzoek zonder sleutel op de back-upbucket werd geweigerd.

## Omgeving

De eerste run begon op 24 december 2026 om 23:48 UTC en was op 25 december 2026 om 01:23 UTC opgeruimd.
De tweede run liep op 25 december 2026 van 09:30 tot 10:33 UTC.

| Onderdeel | Eerste run | Tweede run |
|---|---|---|
| Chart, als verse installatie | `srdp-chart` 0.1.0-rc.7 | `srdp-chart` 0.1.0-rc.10 |
| Kubernetes | v1.36.6, Managed Kubernetes Service (MKS) met het plan `free` en 2 nodes `b3-8` | v1.36.6, MKS met 2 nodes `b3-8` |
| Regio van het cluster | GRA11 | GRA11 |
| Regio van de back-upbucket | DE | DE |
| PostgreSQL, in het cluster | 18.6 | 18.6 |
| Zitadel | v4.11.1 | v4.11.1 |
| Dagster, DuckDB, dlt (image `hr`) | 1.13.20, 2.0.0 en 1.33.0 | 1.13.20, 2.0.0 en 1.33.0 |
| Back-up gemaakt door | het testrecept, met de hand gestart | de CronJob `srdp-offsite-backup`, op het testcluster elk kwartier |
| Data in de back-up | 38 objecten van samen ongeveer 0,4 MB en een dump van 4,9 MB | 10 databestanden van samen 0,1 MB en een dump van 2,1 MB, gemaakt in 12 s |

De installatie had de kern van het platform, de platformlaag en de HR-laag.
De data is synthetisch.
De back-upbucket had een eigen S3-gebruiker en een eigen OpenTofu-state, zodat een `tofu destroy` van het platform de back-up niet raakt.
Wat de tweede run over de rechten en bewaarregels van die bucket bewees, staat in het [runbook](../06-deployment.md#what-was-tested-for-the-nightly-backup).

## Tijden

De hersteltijd begint op het moment dat `just restore-test-restore` start.
De tijd om het verlies te ontdekken, een besluit te nemen en het oude cluster op te ruimen telt niet mee.
Het opruimen duurde in de eerste run 3 min 28 s.

| Stap van het herstel, eerste run | Duur |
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
De bouw van het cluster, de database en het netwerk kostte samen ruim 12 van de 15,6 minuten.
Het kopiëren van de data en het laden van de dump kostten samen 29 seconden.
Die 29 seconden gelden voor de kleine dataset van de test, dus een instelling met echte data moet deze twee stappen zelf meten.

## Dataverlies

In de eerste run zat tussen de dump en het verlies 3 min 47 s.
In die tijd wijzigde de test met opzet data in de HR-bron en draaide de keten opnieuw.
Bij het verlies stonden er 2194 rijen, dus het herstel verloor 5 rijen.
Ook verdween één run van Dagster van na de back-up.
Marquez en Zitadel verloren niets.
In de tweede run zat er 5 min 58 s tussen de dump en het verlies, en gingen ook 5 rijen verloren.

Van de 25 tabellen hadden er in de eerste run 10 een andere inhoud.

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

Vijf van deze tabellen hadden evenveel rijen en toch een andere inhoud.
Een vergelijking met alleen rijtellingen had die vijf gemist.
Een `count(*)` op DuckLake kan bovendien uit de catalogus komen en verbergt dan een ontbrekend bestand.
De test vergelijkt daarom per tabel de rijtelling en een checksum over alle kolommen, zodat elk databestand echt wordt gelezen.

Het dataverlies van een instelling hangt af van de tijd tussen twee back-ups.
Met één back-up per nacht kan dat een dag aan wijzigingen zijn.

## Geheimen

De eerste run bewaarde 21 Secrets en twee bestanden.
De lijst van wat je nu moet bewaren staat in het [runbook](../06-deployment.md#save-the-secrets) en is langer, onder meer door de Secrets van Iceberg.

### Getest door ze weg te laten

Alleen de drie Secrets die Zitadel zelf maakt, zijn in een test weggelaten.
De setup-Job van de Zitadel-chart maakt ze bij de eerste installatie, en op een herstelde database maakt hij geen van drie opnieuw.

De test herstelde eerst verkennend zonder deze Secrets, en daarna gemeten met alle geheimen vanaf dezelfde back-up.
Het verkennende herstel wachtte 10 minuten op pods die nooit klaar werden.

| Secret | Zonder dit geheim | Nodig |
|---|---|---|
| `login-client` | De loginpagina start nooit, met `secret "login-client" not found`. Niemand kan inloggen | ja |
| `iam-admin-pat` | `just prod-demo-accounts` stopt, en `just local-oidc` op kind leest hetzelfde Secret. De ConfigMap `srdp-oeapi` ontbreekt dan, en de API met de OEAPI start niet | ja |
| `iam-admin` | Geen pod of Job in de chart las dit Secret, en niets in de run had het nodig | nee, voor die run |

`iam-admin` hoort wel in de back-up, omdat het de sleutel van een beheerder van Zitadel is en niets hem opnieuw maakt.
[Troubleshooting](../07-troubleshooting.md#zitadel-login-client-missing) beschrijft wat je na een herstel doet als `login-client` ontbreekt.

### Niet getest door ze weg te laten

De kolom "Zonder dit geheim" volgt hier uit het ontwerp en de code.

| Secret of bestand | Herkomst | Zonder dit geheim |
|---|---|---|
| `srdp-zitadel` | `deploy/secrets.toml` | Met een andere `masterkey` kan Zitadel de geheimen in de herstelde database niet ontsleutelen |
| `srdp-postgres` | `deploy/secrets.toml`, en de sleutel `replication-password`, die het script voor de Secrets niet maakt | De dump zet het oude wachtwoord van de superuser terug, dus een nieuw wachtwoord past dan niet op de database |
| `srdp-oauth2-proxy` | `deploy/secrets.toml`, met de client uit Zitadel | De client past niet bij de app in de herstelde Zitadel, dus inloggen op de tools werkt niet |
| `srdp-dagster`, `srdp-marquez`, `srdp-ducklake-pg-writer`, `srdp-ducklake-pg-reader`, `srdp-ods-pg-writer`, `srdp-ods-pg-reader`, `srdp-hr-source` | `deploy/secrets.toml` | De dienst die het Secret leest, start niet. `srdp-setup` zet het wachtwoord van elke databaserol gelijk aan het Secret, dus een nieuw wachtwoord kan volgens het ontwerp ook |
| `srdp-garage`, `srdp-gravitee`, `srdp-grafana`, `srdp-kafka`, `srdp-postgres-monitoring`, `srdp-soap`, `srdp-uc3`, `srdp-uc3-sftp` | `deploy/secrets.toml` | De testinstallatie draaide de onderdelen niet die deze Secrets gebruiken |
| `zitadel-service-accounts-kind.secrets` | `just prod-demo-accounts` | Elk serviceaccount van de OEAPI krijgt een nieuw geheim, dus elke afnemer moet zijn instelling wijzigen |
| `viewer.secrets` | het testrecept | De testgebruiker kan niet inloggen, dus de controle mist het bewijs van de login |

Twee soorten geheimen komen niet uit de back-up.
De S3-sleutels van de buckets komen uit de OpenTofu-outputs, en die van de nieuwe databucket zijn nieuw.
De certificaten van PostgreSQL en van Let's Encrypt ontstaan opnieuw in het nieuwe cluster.

## Afgewezen aanpakken

| Aanpak | Reden |
|---|---|
| De test op kind | kind startte op 24 december 2026 niet op `demo-host`, en de oorzaak leek dat systemd daar `cpuset` niet delegeerde. Sinds 26 december is er [een omweg](openlakeforge.md#vooraf-toegepast) waarmee kind daar wel start. Een test op kind raakt bovendien OpenTofu en de S3 van OVHcloud niet |
| De test op een tweede Compose-stack | Compose heeft de chart en haar back-up niet, dus de test bewijst weinig over de documentatie |
| WAL-archivering als back-up | Het geeft het minste dataverlies, maar vervangt de PostgreSQL-opzet van de chart. De test zou dan niets zeggen over wat de chart levert |

## Wat een omweg vroeg

- De nieuwe databucket heeft een andere naam, en de catalogus van DuckLake noemt na het laden van de dump nog de oude.
  De platformcode zet `OVERRIDE_DATA_PATH` en draait dus ook met het oude pad.
  Een DuckLake-client zonder die optie weigert met `does not match existing data path in the catalog`.
  Pas daarom `data_path` aan, zoals de [herstelstappen](../06-deployment.md#restore-in-an-empty-environment) beschrijven.
- Het script `local_secrets.py kind` maakt elk Secret dat ontbreekt, ook een nieuwe `masterkey`.
  Zet daarom de bewaarde Secrets terug voordat je dat script draait.
- Dagster bewaart de stand van schedules en sensors in zijn database, en de dump zet die stand terug.
  De nachtelijke back-up zet ze niet stil, dus na een herstel kunnen ze meteen draaien en de data wijzigen voordat je die hebt vergeleken.
- De volle installatie draait de Job `hr-source-seed`, die een lege HR-bron vult met synthetische data uit een vaste seed.
  In de test waren dat precies de data van de back-up.
  Een mislukt herstel van `hr` valt dan niet op, dus vergelijk `hr` en `ods` met de back-up voordat je de rest installeert.
- Helm 4.3 wacht niet tot de API-server nieuwe CRD's aanbiedt, en de installatie faalde daardoor op `IngressRoute`.
  Zet de CRD's van Traefik eerst klaar en wacht erop.
- De provider van OpenTofu bewaart het ID van een cluster pas als het `READY` is.
  Mislukt het maken eerder, dan kent de state het cluster niet en kost het wel geld.
  Het testrecept zoekt zo'n cluster op, maar na `just prod-apply` controleer je dat zelf in het OVHcloud Control Panel.
  Dit punt komt uit de review van de code en is niet live gezien.
- Een nieuwe S3-sleutel van OVHcloud gaf eerst `InvalidAccessKeyId` en daarna `SignatureDoesNotMatch`.
  Na ongeveer twee minuten werkte hij.
- OVHcloud kent `s3:GetObjectVersion` en `s3:DeleteObjectVersion` niet en weigert een bucketpolicy die ze noemt.
  Tests met een nagebootste provider zagen dat niet.
  De policy noemt ze daarom niet, en de eigenaar van de bucket kan oude versies lezen en wissen.

## Advies

Voor een instelling die het platform beheert:

- Zet de dump, de databestanden en de geheimen buiten het cluster.
  Met alleen de dump op het volume van de chart is er na het verlies van het cluster geen back-up.
  De [nachtelijke back-up buiten het cluster](../06-deployment.md#nightly-backup-outside-the-cluster) staat standaard uit.
- Bewaar de geheimen apart van de dump.
  De dump bevat wachtwoord-hashes en versleutelde geheimen, en de `masterkey` opent die laatste.
- Maak eerst de back-up van de catalogus en daarna die van de databestanden, zonder opruiming van DuckLake ertussen.
  Dan bestaat elk bestand waar de dump naar wijst nog.
  De nachtelijke back-up doet dit zelf.
- Gebruik een eigen domeinnaam.
  De herstelde Zitadel kent het oude domein, en een domein met het IP-adres erin verandert mee met de load balancer.
- Vergelijk na een herstel de inhoud van de tabellen en niet alleen de rijtellingen.
- Herhaal de test elk jaar en na een grote upgrade, en meet dan met de eigen hoeveelheid data.

## Niet getest

- Een omgeving met managed PostgreSQL, zoals pad C.
- De integratielaag van pad D met Kafka, Gravitee en Camel.
- Een herstel met Lakekeeper en OpenFGA.
- Herstel naar een willekeurig tijdstip.
- Herstel vanaf een verlopen back-up of vanaf een oude versie van een object.
- Kubernetes van een andere aanbieder dan OVHcloud.
- Herstel na het verlies van het hele OVHcloud-project, want de back-upbucket stond in hetzelfde project als het cluster.
