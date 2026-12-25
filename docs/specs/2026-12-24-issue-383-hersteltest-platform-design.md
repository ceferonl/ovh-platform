# Hersteltest van het hele platform vanaf een back-up (#383)

## Doel en waarom

`docs/06-deployment.md:1220-1244` beschrijft een back-up en drie herstelscenario's, en geen daarvan is ooit uitgevoerd.
Stap 4 van de exit-test noemt de back-up daarom "beschreven, niet getest" (`docs/aanbod/exit-test.md:84`).
Een instelling die het platform beheert, heeft daar niets aan op de dag dat het cluster weg is.

Deze test bouwt het platform op OVHcloud, maakt een back-up buiten het cluster, gooit het cluster en de databucket weg, en herstelt alles in een lege omgeving.
De uitkomst is een notitie met bewijs, een runbook dat een beheerder elk jaar kan volgen, en een eerlijke regel in de exit-test.

## Doelen, niet-doelen en anti-doelen

Doelen:

- Een gemeten herstelrun op OVHcloud, met hersteltijd en dataverlies.
- Een lijst van de geheimen die het herstel nodig heeft, met per geheim de herkomst.
- Zes `just`-recepten en een runbook waarmee een beheerder de test herhaalt.
- Geteste stappen in `docs/06-deployment.md`, in plaats van de drie ongeteste scenario's.

Niet-doelen:

- Een nachtelijke kopie buiten het cluster in de chart. Dat is #422, dat op dit issue wacht.
- Herstel naar een willekeurig tijdstip met WAL-archivering.
- Herstel van een omgeving met managed PostgreSQL, zoals pad C.
- Herstel van de integratielaag van pad D (Kafka, Gravitee, Camel).
- Een wijziging aan de chart of aan `src/srdp/`. Vindt de test daar een fout, dan krijgt die een eigen issue.

Anti-doelen, die de test mislukt maken ook als alles draait:

- De controle slaagt terwijl data ontbreekt, bijvoorbeeld omdat een telling uit de statistieken van de catalogus komt.
- Het herstel gebruikt iets dat bij een echt verlies ook weg was, zoals een Secret uit het oude cluster of een object uit de oude databucket.
- De test raakt dev of het integratiecluster van dev.
- Er blijft na afloop een betaalde resource of een sleutel met rechten staan.

## Huidige toestand

### Wat de chart nu doet

- De Bitnami-subchart heeft een CronJob die elke nacht om 02:00 draait en naar een PVC van 8 GiB schrijft (`deploy/kubernetes/srdp-chart/values.yaml:122-128`).
- Het commando is `pg_dumpall --clean --if-exists --load-via-partition-root --quote-all-identifiers`, met één bestand per run (standaardwaarde `backup.cronjob.command` van `postgresql` 18.1.11).
  De dump bevat dus alle databases en alle rollen met hun wachtwoord-hashes.
- De databases zijn `zitadel`, `dagster`, `marquez`, `ducklake` en `ods` (`values.yaml:737-752`), en met de HR-laag ook `hr`.
  De documentatie noemt er vier.
- De chart maakt geen back-up van de databestanden van DuckLake.

### Waar de state staat

| State | Plek | Weg bij verlies van cluster en databucket |
|---|---|---|
| Zes databases en de rollen | PVC van PostgreSQL | ja |
| Databestanden van DuckLake | S3-bucket van de OpenTofu-root (`deploy/opentofu/ovhcloud/storage.tf`) | ja |
| Gegenereerde geheimen | Secrets in de namespace `srdp` (`deploy/secrets.toml`) | ja |
| Geheimen die Zitadel zelf maakt | Secrets `iam-admin`, `iam-admin-pat` en `login-client`, gemaakt door de setup-Job van de Zitadel-chart 9.13.0 | ja |
| Project-ID van de OEAPI | ConfigMap `srdp-oeapi` | ja, en opnieuw af te leiden uit Zitadel |
| Certificaten van PostgreSQL | Secrets uit `templates/certs-job.yaml` | ja, en de Job maakt nieuwe |
| Certificaten van Let's Encrypt | PVC van Traefik | ja, en Traefik vraagt nieuwe aan |

### Wat het ontwerp stuurt

- **kind valt af.** kind weigert op de Beelink een cluster zonder delegatie van `cpuset` (`docs/research/2026-12-24-stackable-platform.md:112`).
- **De pad B-stack heeft al gedraaid.** Op 2026-12-23 draaide de HR-keten op deze stack in GRA11, met `401`, `403` en `200` van de OEAPI (`docs/adr/0020-ovhcloud-reference-deployment.md:124-150`).
- **Het project is niet meer leeg.** Het integratiecluster van dev draait in `srdp-hhs-demo`, op het vRack van dev (`docs/adr/0023-dev-integration-cluster-in-demo-project.md`).
  De ADR zegt dat een pad B-cluster daar niet meer past.
  Dat geldt voor RBX-A.
  De quota geldt per regio, en GRA11 was op 2026-12-24 in `srdp-hhs-demo` leeg: 0 van 3 VM's, 0 van 6 cores, 0 van 1 load balancer en 0 van 1 gateway.
- **De rechten zijn weg.** Het account van pad B mag in `srdp-hhs-demo` geen cluster en geen gebruiker meer maken (dezelfde ADR, tabel onder *Access to demo*).
- **Rechten in demo tellen als rechten op het netwerk van dev** (dezelfde ADR).
- **Het domein hangt nu aan het IP.** De pad B-documentatie gebruikt `<LB_IP>.nip.io` (`docs/06-deployment.md:232`).
  Een nieuw cluster krijgt een nieuw IP, terwijl de herstelde Zitadel het oude domein kent.
- **Een lege omgeving krijgt nieuwe geheimen.** `local_secrets.py kind` maakt elk Secret dat ontbreekt (`src/srdp/setup/local_secrets.py`, `ensure_kind_secrets`), ook een nieuwe `masterkey`.
  Met een andere `masterkey` kan Zitadel de geheimen in de herstelde database niet ontsleutelen.
- **De bucket krijgt een nieuwe naam.** De naam heeft een willekeurig achtervoegsel (`storage.tf`).
  De platformcode hangt de catalogus aan met `OVERRIDE_DATA_PATH TRUE` (`src/srdp/io/ducklake.py:484`), dus zij leest het nieuwe pad.
  dlt doet dat niet: `ducklake_destination` geeft geen override mee (`projects/hr/src/etl/ingest.py:65-80`), en dlt 1.33.0 zet hem standaard uit.
  DuckLake weigert dan het nieuwe pad met `DATA_PATH parameter ... does not match existing data path in the catalog`.
  Een proef op DuckDB 2.0.0 met een lokale catalogus gaf die fout, en na een `UPDATE` van `data_path` in `ducklake_metadata` werkten lezen en schrijven weer.
- **Zitadel maakt `login-client` niet opnieuw.** De troubleshooting-pagina zegt dat al over een database met bestaande data (`docs/07-troubleshooting.md`, *Zitadel login-client missing*) en raadt een lege database aan.
  Bij een herstel is dat advies geen optie.
- **Dagster bewaart de stand van schedules en sensors in zijn database.** Een dump van na het stilzetten bevat ze dus als gestopt.
- **De volgorde ligt vast.** Eerst de catalogus, dan de bestanden, zonder opruiming ertussen (`docs/research/2026-12-24-ducklake-s3-ovhcloud.md:233-244`).
  De platformcode draait nu nergens zelf een opruiming.

## Aanpakken

### Omgeving

| Optie | Afweging |
|---|---|
| **Tijdelijk cluster op OVHcloud (gekozen)** | Het echte scenario met OpenTofu, S3 en Helm. Het kost geld per run en vraagt een sluitende opruiming |
| kind op een andere machine | Gratis. Het test OpenTofu en de S3 van OVHcloud niet, en de Beelink vraagt een aanpassing van de host |
| Tweede Compose-stack | Gratis. Compose heeft de chart en de CronJob niet, dus het bewijst weinig over de documentatie |

### Kopie buiten het cluster

| Optie | Afweging |
|---|---|
| **A. De CronJob van de chart, en een recept kopieert naar buiten (gekozen)** | Test wat de chart levert, zonder de chart te wijzigen. De nachtelijke back-up blijft in het cluster tot #422 klaar is |
| B. Een kopie naar buiten in de chart | Dicht het gat meteen. Het is meer werk en raakt de no-go "geen productie-inrichting" van de milestone |
| C. WAL-archivering | Het minste dataverlies. Het vervangt de PostgreSQL-opzet van de chart, dus de test zegt dan niets over wat er nu staat |

De maintainer koos op 2026-12-24 voor OVHcloud en voor A, en vroeg om het vervolgissue #422.
De maintainer vond één commando voor de hele test te veel van het goede.
De test heeft daarom een recept per fase en een runbook dat ze verbindt.

## Ontwerp

### Omgeving en isolatie

De test gebruikt de bestaande root `deploy/opentofu/ovhcloud` in het project `srdp-hhs-demo`, regio GRA11.
Die root krijgt voor de test een eigen state-key `srdp-hhs/restore-test.tfstate` en een eigen `TF_DATA_DIR`, zodat de state van pad B onaangeraakt blijft.
Het cluster zit niet op een privénetwerk van dev.
MKS maakt voor de load balancer zelf een privénetwerk, en het project hangt aan het vRack van dev.
Het integratienetwerk van dev gebruikt VLAN 10 (`deploy/opentofu/ovhcloud/pad-d/envs/dev/main.tf:39-44`).
Elk cluster krijgt zo'n eigen netwerk, dus `restore-test-up` en `restore-test-restore` controleren het VLAN allebei, direct nadat de load balancer van Traefik er is.
De controle kan pas kijken als MKS het netwerk heeft gemaakt.
Heeft het netwerk een VLAN van dev, dan verwijdert het recept de Service, de gateway en het netwerk meteen, en stopt het.

Een tijdelijke OAuth2-client krijgt een policy op alleen `srdp-hhs-demo`, zonder rechten op een DNS-zone.
De opzet volgt `deploy/opentofu/ovhcloud/kafka-spike/access`.
Anders dan daar noemt de policy losse acties en geen wildcard, en geen enkele vRack-actie.
ADR 0023 krijgt een rij voor deze client, met de datum waarop hij weer weg is.
De ADR vraagt bij een nieuwe identiteit ook een wijziging in `pad-c/access`.
De rij zegt waarom dat hier niet gebeurt: de client is tijdelijk en heeft een eigen root met een eigen opruiming. *(eigen keuze na spec-review, r1-f9)*

Voor en na de test leest een recept de status van het integratiecluster van dev en de lijst met privénetwerken van het project.
Die twee moeten gelijk zijn.

### Domein

De test gebruikt een vast subdomein onder `stage.hhs.demo-platform.eu`, met een run-id in de naam, zoals `rt-<run-id>.stage.hhs.demo-platform.eu`. *(eigen keuze na spec-review, r1-f6)*
Die zone is gedelegeerd, en stage bestaat nog niet.
De bestaande sleutel `DNS_STAGE_*` in `~/.config/platform/ovhcloud-padc-dns.secrets` mag alleen records in die zone wijzigen (`deploy/opentofu/ovhcloud/pad-c/hub/keys.tf`).
De bovenste zone `demo-platform.eu` bevat de delegaties van dev, stage en prod, en de test krijgt daar geen rechten op.
`restore-test-up` weigert als er al records van stage zelf in de zone staan.

Binnen één run blijft het domein voor en na het verlies gelijk.
Het run-id voorkomt dat herhaalde runs tegen de limiet van Let's Encrypt op gelijke certificaten lopen.
Elk nieuw run-id vraagt wel ongeveer acht nieuwe certificaten onder `demo-platform.eu`, en Let's Encrypt geeft er 50 per week voor alle omgevingen samen.
Het runbook staat daarom ten hoogste twee nieuwe run-id's per week toe. *(eigen keuze na spec-review, r1-f7)*
Een A-record en een wildcard met een TTL van 60 seconden wijzen naar de load balancer, zoals in `deploy/opentofu/azure/ingress.tf`.

### Back-upbucket

Een eigen root `deploy/opentofu/ovhcloud/restore-test/` maakt de back-upbucket met een eigen S3-gebruiker en een eigen state in `~/.config/platform/`.
De bucket staat in een andere regio dan het cluster.
`tofu destroy` van het platform kan er dus niet bij.
De bucket is privé, want de dump bevat wachtwoord-hashes en de versleutelde geheimen van Zitadel.

### Installatie

De test installeert de gepubliceerde chart met dezelfde lagen als `prod-full-platform` (`Justfile:2995`), dus met de versie van een platform-release.
De versie is een parameter van het recept, met `0.1.0-rc.7` als eerste waarde.
De test schrijft een eigen values-bestand buiten de repository en raakt `values-prod.yaml` niet aan.

### Verloop

| Recept | Wat het doet |
|---|---|
| `restore-test-up <version>` | Maakt de toegang, de back-upbucket, het cluster, het DNS-record en de installatie. Vult de HR-bron en draait de keten |
| `restore-test-backup` | Legt de stand T1 vast en maakt de back-up |
| `restore-test-lose` | Wijzigt data na de back-up, legt T2 vast en vernietigt het cluster en de databucket |
| `restore-test-restore` | Bouwt een lege omgeving en zet de back-up terug |
| `restore-test-check` | Vergelijkt met T1, controleert login, Dagster en API, en schrijft het rapport |
| `restore-test-down` | Ruimt alles op en faalt als er iets blijft staan |

Elk recept weigert te starten als de vorige fase niet klaar is.
Er is één uitzondering: `restore-test-lose` mag ook na een herstel draaien, ook als dat herstel is mislukt.
Het gebruikt dan dezelfde back-up en de stand T2 van het eerste verlies, en wijzigt geen data. *(eigen keuze na spec-review, r1-f8)*
Een statusbestand in `~/.config/platform/restore-test/` houdt de fase, het run-id en de tijdstippen bij.
`restore-test-down` werkt vanuit elke fase, ook na een half mislukte `up`.

### Back-up

1. Leg vast welke schedules en sensors aan staan, zet ze stil, en wacht daarna tot geen Dagster-run meer loopt.
2. Schrijf de stand T1 weg, zie *Bewijs dat de data terug is*.
3. Start de CronJob van de chart met `kubectl create job --from=cronjob/...` en wacht op succes.
4. Haal de dump van de PVC, zet hem in de back-upbucket en vergelijk de checksum.
5. Kopieer daarna alle objecten uit de databucket naar de back-upbucket en vergelijk aantal en grootte.
6. Schrijf de geheimen naar `~/.config/platform/restore-test/` met mode 600, nooit naar de back-upbucket.
7. Zet de schedules en sensors van stap 1 weer aan.

Stap 4 komt voor stap 5, zodat de catalogus nooit nieuwer is dan de bestanden.

### Verlies

Na de back-up draait `restore-test-lose` de seed `mutate-fte` en de keten, zodat er data is die de back-up niet heeft.
Het recept legt dan T2 vast.
Daarna vernietigt het het cluster, de PVC's en de databucket, ook de PVC met de back-up van de CronJob.
Het recept controleert eerst dat het cluster in de state het testcluster is.

GRA11 heeft plaats voor één gateway en één load balancer, en het herstel heeft die nodig voor het nieuwe cluster.
`restore-test-lose` ruimt daarom ook op wat MKS achterlaat, zoals *Opruimen* beschrijft: de load balancer, de volumes, de gateway en het privénetwerk van het verloren cluster.
De fase is pas klaar als de quota van GRA11 weer leeg is.
Bij een echt verlies ligt die rest er ook, dus het runbook in `docs/06-deployment.md` noemt deze stap als voorwaarde voor het herstel.

De hersteltijd begint op het moment dat `restore-test-restore` start.
Tijd om het verlies te ontdekken, een besluit te nemen of resten op te ruimen telt niet mee, en de notitie zegt dat.
De notitie noemt de tijd van het opruimen apart.

### Herstel

1. Bouw het cluster en een lege databucket met OpenTofu.
2. Zet de bewaarde geheimen terug, voordat Helm draait.
   De S3-sleutels van DuckLake komen uit de nieuwe OpenTofu-outputs en niet uit de back-up.
3. Zet de databestanden vanuit de back-upbucket in de nieuwe databucket.
4. Installeer alleen Traefik en PostgreSQL, zonder `srdp-setup`, Zitadel en de apps.
5. Zet het DNS-record op het nieuwe IP.
6. Laad de dump met `psql` als superuser.
   Een vaste lijst in de code noemt de fouten die mogen, zoals het verwijderen van de rol waarmee `psql` zelf is ingelogd.
   Elke andere fout stopt het herstel.
7. Zet `data_path` in `ducklake_metadata` op het pad in de nieuwe databucket, voordat een app of Dagster start.
   Het recept wijzigt precies één rij en controleert de oude waarde eerst.
8. Installeer de rest van het platform.
   `srdp-setup` zet dan de wachtwoorden van de rollen gelijk aan de teruggezette geheimen.
9. Maak de ConfigMap `srdp-oeapi` opnieuw met het project-ID uit de herstelde Zitadel, met `prod-demo-accounts` en het bewaarde bestand met serviceaccounts.
   Zonder dat bestand krijgt elk account een nieuw geheim (`src/srdp/setup/local_secrets.py`, `_ensure_account`).
10. Draai `restore-test-check`.

De schedules en sensors staan na het herstel uit, omdat de dump ze zo bevat.
`restore-test-check` zet ze pas aan na de vergelijking met T1, zodat geen run de data eerder wijzigt.

### Geheimen

De set bestaat uit:

- de Secrets uit `deploy/secrets.toml` die de installatie gebruikt;
- `replication-password` in `srdp-postgres`;
- de drie Secrets die Zitadel zelf maakt;
- het bestand met de serviceaccounts van de OEAPI;
- het wachtwoord van de testgebruiker.

Voor `login-client` zegt de documentatie al dat de setup-Job hem niet opnieuw maakt op een bestaande database.
De verwachting is dat dit voor `iam-admin` en `iam-admin-pat` ook geldt.

De test toetst die verwachting in een verkennende run.
Die run laat de drie Secrets weg met `restore-test-restore omit-zitadel-secrets` en legt vast wat er misgaat.
Daarna draait `restore-test-lose` opnieuw, en de gemeten run zet vanaf dezelfde back-up alle geheimen terug.
De hele test bouwt dus drie keer een cluster, en de kostenschatting rekent daarmee.
Zo zegt de notitie per geheim of het nodig is, en waarom.

De notitie noemt per geheim de naam, de herkomst en wat zonder dat geheim faalt, en nooit een waarde.

### Bewijs dat de data terug is

`count(*)` op DuckLake kan uit de statistieken van de catalogus komen en verbergt dan ontbrekende bestanden (`docs/research/2026-12-24-ducklake-s3-ovhcloud.md`, sectie *Herstel*).
De stand per tabel is daarom een rijtelling plus een checksum over alle kolommen, zodat elk databestand echt wordt gelezen.

- Dit geldt voor elke tabel in Bronze, Silver, Gold en Platinum, voor de ODS en voor de bron `hr`.
- Na herstel moet de stand gelijk zijn aan T1.
- Het dataverlies is het verschil tussen T2 en T1 in rijen per tabel, plus de tijd tussen de back-up en het verlies.
- Voor Zitadel, Dagster en Marquez vergelijkt de test het aantal gebruikers, runs en lineage-jobs.
  Die databases veranderen door gebruik, dus daar volstaat dat niets van T1 ontbreekt.

Het acceptatiecriterium in #383 vraagt dezelfde tellingen "als vóór het verlies".
Met data van na de back-up kan dat niet, dus het criterium wordt "als op het moment van de back-up".

### Controle na herstel

- **Login.** Een browser logt in bij Zitadel met een gebruiker en een wachtwoord van vóór het verlies, en komt op Dagster uit.
  De testgebruiker ontstaat in `restore-test-up`.
- **Oude run.** Dagster toont de run van vóór de back-up.
- **Schedules en sensors.** Precies de schedules en sensors die voor de back-up aan stonden, staan weer aan.
- **Nieuwe run.** De keten draait opnieuw en slaagt, zoals `prod-hr-chain` (`Justfile:3019`). dlt schrijft daarbij naar de nieuwe databucket.
- **API.** De OEAPI geeft `401` zonder token, `403` zonder rol en `200` met de rol, met de serviceaccounts van vóór het verlies, zoals `prod-oeapi-check` (`Justfile:3027`).

De vergelijking met T1 draait voor de nieuwe run, want die run verandert de data.
De recepten draaien `just testset` niet, omdat die de demodata wist.

### Opruimen

`restore-test-down` verwijdert het cluster, beide buckets, het DNS-record, de S3-gebruikers en de geheimen op de host, en als laatste de tijdelijke client.
MKS laat een gateway en een privénetwerk achter met de naam `k8s-cluster-<cluster ID>` (`docs/06-deployment.md`, sectie *Clean up*).
Het recept verwijdert alleen die twee, op cluster-ID, en nooit een netwerk dat het niet zelf herkent.
Daarna telt het wat er in GRA11 en in de regio van de back-up over is, en het faalt bij elke rest.

### Kosten

Op het project staat een budgetalert van € 175 per maand (`docs/research/2026-12-23-managed-kafka-ovhcloud.md:126`).
Voor de eerste betaalde resource komt een kostenschatting per run als comment op #383.
Een run stopt niet vanzelf, dus het runbook begint met de regel dat `restore-test-down` op dezelfde dag draait.

### Code en tests

De logica staat in `spikes/restore-test/`, in Python en in het Engels.
De recepten in de `Justfile` roepen die code aan.
Pure functies vergelijken standen, filteren de `psql`-fouten, bewaken de fasevolgorde en schrijven het rapport, zodat tests ze zonder cloud kunnen draaien.

Tests staan in `tests/deploy/test_restore_test.py` en volgen `tests/deploy/test_ducklake_s3_spike.py`.
Ze dekken ten minste:

- een ontbrekende rij, een gewijzigde waarde en een ontbrekende tabel geven elk een fout;
- een onbekende `psql`-fout stopt het herstel;
- `lose` en `down` weigeren een cluster dat niet van de test is, en verwijderen alleen een gateway en netwerk met een bekend cluster-ID;
- `lose` meldt de fase niet klaar zolang de quota van GRA11 niet leeg is;
- een netwerk op een VLAN van dev stopt `up` en `restore`;
- een fase start niet voor de vorige klaar is;
- de policy bevat geen wildcard en geen vRack-actie;
- geen uitvoer bevat de waarde van een geheim.

### Documentatie

- `docs/research/<datum>-hersteltest-platform.md` met omgeving, versies, datum, tijden, dataverlies, geheimen en advies.
- `docs/06-deployment.md` krijgt onder *Backup and recovery* de geteste stappen en het runbook. `docs/07-troubleshooting.md` verwijst bij `login-client` naar het herstel met bewaarde geheimen. De kop blijft, want de exit-test linkt ernaar. "All four databases" wordt gecorrigeerd.
- `docs/aanbod/exit-test.md` noemt bij stap 4 de uitkomst en wat nog ontbreekt.
- `tests/docs/test_aanbod.py:104` eist nu de tekst "beschreven, niet getest" in die rij, en verandert mee.
- `docs/reference/keuzes-nu-en-later.md` krijgt een rij over back-up en herstel.
- #422 krijgt een comment met de geteste stappen.

Mislukt het herstel, dan zegt de documentatie dat ook.
Dan blijft de exit-test eerlijk over wat niet werkt, en krijgt elke oorzaak een issue.

## Risico's

| Risico | Maatregel |
|---|---|
| De test raakt het netwerk van dev | Eigen regio, geen privénetwerk van dev, geen vRack-rechten en een vergelijking voor en na |
| De proef met `data_path` geldt niet voor een catalogus in PostgreSQL met S3 | De nieuwe run van de keten toont het. Dan krijgt een override in `ducklake_destination` een eigen issue |
| Let's Encrypt weigert een certificaat | Een run-id in het domein, en ten hoogste twee nieuwe run-id's per week |
| De maintainer bouwt stage tijdens de test | `restore-test-up` weigert bij records van stage, en `restore-test-down` wist alleen de twee eigen records |
| De maintainer of dev heeft GRA11 nodig | `restore-test-up` leest eerst de quota en weigert als GRA11 niet leeg is |
| Een run blijft staan | `restore-test-down` vanuit elke fase, de budgetalert en de regel in het runbook |

## Overgelaten aan de bouwer

- De regio van de back-upbucket, zolang die binnen de EU ligt en niet GRA is.
- De exacte lijst met IAM-acties, vast te stellen tegen de API van OVHcloud.
- Hoe de kopie tussen buckets loopt. `src/srdp/setup/padc_lake.py` heeft al lezen, controleren en legen met boto3.
- Hoe de browserlogin draait. `e2e/record_session.py` en `e2e/record_viewer.py` hebben al een kijkgebruiker en een login met Playwright.
- De vorm van de checksum, zolang die alle rijen en kolommen leest.

## Wijziging aan #383

Twee acceptatiecriteria veranderen na goedkeuring van deze spec:

- De tellingen zijn gelijk aan die "op het moment van de back-up", in plaats van "vóór het verlies".
- "Vastgelegde `just`-recepten per fase herhalen de test volgens een runbook, en één recept ruimt alles op", in plaats van "een vastgelegd commando".
