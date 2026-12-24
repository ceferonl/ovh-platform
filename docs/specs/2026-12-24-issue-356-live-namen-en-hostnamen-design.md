# Ontwerp: live namen en hostnamen zonder hhs

Issues: #356 (live namen) en #358 (hostnamen), met de domeinoverstap van #171.
Bouwt voort op `docs/specs/2026-12-24-generieke-namen-design.md`, sectie 2.2 en 9.
Status: goedgekeurd door de maintainer op 2026-12-24.
Deze spec bevat geen implementatie en geen plan.

## 1. Doel en waarom

De repo is publiek en moet laten zien dat het platform generiek is.
Sinds #355 zeggen de namen in de code wat een ding doet.
De live resources bij OVHcloud, de Flux-bron en de hostnamen dragen nog `hhs`.

Na dit werk draagt geen resource bij OVHcloud en geen hostnaam nog `hhs`, en draait dev op `platform.cefero.nl`.
Geen data gaat verloren.

## 2. Besluiten van de maintainer

De maintainer nam deze besluiten op 24 december 2026.

1. De hostnamen gaan in één keer naar `platform.cefero.nl`. #171 gaat dus mee.
2. Het werk gebeurt ter plekke en in twee rondes: eerst de namen, daarna de hostnamen (sectie 4, aanpak 1).
3. Cloudnamen krijgen het voorvoegsel `platform-`. In het cluster blijft `srdp` staan.
4. De drie overgebleven buckets van sectie 5.6 mogen weg, zodra niets ze nog leest.
5. `demo-platform.eu` wordt niet verlengd. #425 regelt dat en is geblokkeerd tot 1 oktober 2027.
6. `polder.cefero.nl` wordt later een publieke projectpagina. #426 regelt dat, en het valt buiten deze spec.

## 3. Huidige situatie

### 3.1 Wat er live staat

Gelezen uit de API van OVHcloud op 24 december 2026.

| Project | Inhoud |
|---|---|
| `srdp-hhs-dev` | MKS-cluster, managed Postgres, load balancer, gateway, netwerk, mesh-VM, bucket `srdp-hhs-dev-lakehouse-cc7760dd` (635 objecten, 6,7 MB), state-bucket `srdp-hhs-tfstate-5c67147c`, buckets `srdp-hhs-ducklake-s3-spike-437a42bc` en `srdp-iceberg-s3-spike-7ca0dffe` |
| `srdp-hhs-demo` | integratiecluster van dev, netwerk, buckets `srdp-hhs-tfstate-e8bd3948` en `srdp-hhs-iceberg-spike-4a0b4a9c` |
| `srdp-hhs-hub` | VM's `srdp-hhs-headscale` en `srdp-hhs-atlantis-nonprod` |

Het account heeft geen andere Public Cloud-projecten, dus stage en prod bestaan alleen als code.
Voor Scaleway en Azure staat geen lokale state of backend-bestand in `~/.config/platform/`.
Of er bij Scaleway of Azure zelf nog iets staat, is niet gecontroleerd.

### 3.2 Hernoemen vraagt bijna nergens een vervanging

#356 gaat uit van vernietigen en opnieuw aanmaken.
De broncode van provider `ovh/ovh` 2.27.0, de versie in de lockfiles, laat iets anders zien.

| Gedrag | Resources |
|---|---|
| Naam wijzigt ter plekke | `ovh_cloud_project_kube`, `ovh_cloud_network_private_vrack` en het subnet, `ovh_cloud_gateway`, `ovh_cloud_floating_ip`, `ovh_cloud_loadbalancer` en de listener en pool, `ovh_cloud_instance`, `ovh_cloud_project_database` (`description`), `ovh_iam_policy`, `ovh_me_api_oauth2_client`, `ovh_okms` (`display_name`) |
| Nieuwe naam vervangt de resource | `ovh_cloud_storage_object_bucket` (`name` en `owner_user_id`), `ovh_cloud_project_user` (`description`), `ovh_me_identity_user` (`login`), `ovh_me_identity_group` (`name`), `ovh_cloud_ssh_key` (`name`) |

Dit is gelezen in de broncode en niet live getest.
Elke ronde begint daarom met een `tofu plan` die dit bevestigt.
`tofu state mv` en `moved`-blokken wijzigen alleen het adres in de state, dus ze hernoemen geen resource bij OVHcloud.

### 3.3 Feiten die het ontwerp bepalen

- Twee plekken koppelen de DuckLake-catalogus. `src/srdp/io/ducklake.py:484` doet dat met `OVERRIDE_DATA_PATH TRUE`. De HR-ingest koppelt via dlt, met een eigen pad en zonder die override (`projects/hr/src/etl/ingest.py:65-76`; dlt zet `override_data_path` standaard op `False`).
- DuckLake slaat paden volgens zijn documentatie standaard relatief op, en bewaart het basispad in de catalogus. Na een kopie van de bucket moet dat bewaarde basispad mee, anders faalt de ingest via dlt.
- De chart van `platform-v*` hernoemt ook namen met staat. De dlt-pipelines `hhs_hr_ingest` en `hhs_hr_cdc` heten er `hr_ingest` en `hr_cdc` (`projects/hr/src/seed/lakehouse.py:13-14`). dlt bewaart zijn cursor per pipelinenaam en de ingest voegt rijen toe (`projects/hr/src/etl/ingest.py:125-128`), dus zonder maatregel laadt de eerste run alles dubbel.
- De nieuwe chart leest het project-ID uit ConfigMap `srdp-oeapi` (`deploy/kubernetes/srdp-chart/templates/api.yaml:47-51`). `just padc-oidc` maakt die ConfigMap. De HelmRelease wacht niet op pods (`disableWait: true`, `deploy/gitops/srdp/base/helmrelease.yaml:18,22`), dus Ready bewijst niet dat de API draait.
- De bestanden van de bootstrap-state heten naar het project (`Justfile:1271`). Een nieuwe projectnaam geeft een lege state, en dan ontstaat de nieuwe state-bucket naast de oude.
- De guard beschermt opslag alleen onder het adres `module.storage.`, op twee plekken: in `Justfile:1364` en in het script op de Atlantis-VM (`deploy/opentofu/ovhcloud/pad-c/hub/templates/padc-tofu.sh.tftpl:123`). Het script op de VM wijzigt alleen met een hub-apply. `prod-bootstrap` geeft een lege prefix mee (`Justfile:1274`), dus daar houdt niets een delete van de state-bucket tegen.
- De Headscale-VM heeft `prevent_destroy` en negeert `user_data`, `image_id` en `ssh_key_name` (`deploy/opentofu/ovhcloud/pad-c/hub/mesh.tf:176-177`).
- De naam van de mesh-router staat in zijn cloud-init (`deploy/opentofu/ovhcloud/pad-c/modules/mesh-router/main.tf:18`). Een nieuwe naam of een nieuwe login-server vervangt daarom de router-VM.
- Atlantis accepteert alleen `github.com/ceferonl/srdp-hhs-demo` (`deploy/opentofu/ovhcloud/pad-c/hub/atlantis.tf:108`). Sinds de rename van de repo plant hij geen PR's.
- Flux pint chart `0.1.0-rc.5` met `values-hhs.yaml` en een cosign-regex op de oude repo (`deploy/gitops/srdp/base/helmchart.yaml:12-26`).
- De naam van een omgeving en het voorvoegsel van de lakehouse-bucket komen uit dezelfde `local.name` (`deploy/opentofu/ovhcloud/pad-c/envs/dev/main.tf:4,84-90`).
- De Atlantis-VM krijgt `ovhcloud-dev.secrets` alleen via een hub-apply (`docs/06-deployment.md:389`).
- Een Atlantis-VM die al op de mesh zit, meldt zich bij een apply niet opnieuw aan (`deploy/opentofu/ovhcloud/pad-c/hub/atlantis.tf:310`).
- De omgevingszones zijn in de console besteld, en de hub leest ze alleen (`deploy/opentofu/ovhcloud/pad-c/hub/dns.tf:19-28`).
- Zitadel past een nieuw `ExternalDomain` toe als de setup-fase opnieuw draait, volgens de documentatie van Zitadel. De bestaande gebruikers blijven.

## 4. Aanpakken

| Aanpak | Voordeel | Nadeel |
|---|---|---|
| **1. Ter plekke, in twee rondes (gekozen)** | De namen wachten niet op Antagonist. Een fout is makkelijker te herleiden. | Twee onderhoudsmomenten, en de hub wijzigt twee keer. |
| 2. Ter plekke, in één venster | Eén onderhoudsmoment en één keer testen. | Alles wacht op Antagonist. Een mislukte login kan aan de release, de bucket of het domein liggen. |
| 3. Dev afbreken en opnieuw opbouwen | Geen migratiestappen, en meteen een test van een verse installatie. | Pad D moet eerst weg, de volumes van het cluster gaan verloren, en de hub moet toch ter plekke om. |

## 5. Ronde 1: namen

### 5.1 Voorwaarden

- #357 is klaar. De tofu-code noemt `srdp-hhs-agent` en de sleutelbestanden van de Atlantis-Apps (`deploy/opentofu/ovhcloud/pad-c/hub/atlantis.tf:53,100`), dus zonder #357 blijven er treffers.
- #105 en #236 zijn gemerged of gepauzeerd. Beide werken live op dev, en hun branches raken dezelfde mappen.
- De controller start geen nieuw werk op dev, demo of de hub zolang de ronde loopt.
- De maintainer heeft twee tijdelijke accounts goedgekeurd: de hub-sleutel uit `deploy/opentofu/ovhcloud/pad-c/hub/secrets.sh.example` en het beheeraccount voor `just padc-access`. Beide blijven geldig tot het einde van de ronde.
- De break-glass-toegang tot de Kubernetes-API van dev is open en werkt. De ronde vervangt de mesh-router, en dat is anders het enige pad naar de API.

### 5.2 Naamregels

- `srdp-hhs-<rest>` wordt `platform-<rest>` voor elke naam bij OVHcloud. Voorbeelden zijn `platform-dev`, `platform-headscale` en `platform-dev-lakehouse-<suffix>`.
- De projecten heten `platform-dev`, `platform-demo` en `platform-hub`.
- Namespace, Helm-release, services en secrets in het cluster houden `srdp`, omdat ze uit de SRDP-chart komen. Alleen de HelmRepository `srdp-hhs` wordt `platform`.
- `~/.local/share/srdp-hhs` wordt `~/.local/share/platform`, met de bestaande kopieën erin.
- Defaults die `~/.config/srdp-hhs` noemen, wijzen naar `~/.config/platform`. Daarna gaat de symlink weg.
- Lokale state-bestanden krijgen elk hun eigen behandeling:

| State-bestand in `~/.config/platform/` | Behandeling |
|---|---|
| `ovhcloud-access-srdp-hhs-dev.tfstate` | hernoemen naar `ovhcloud-access-platform-dev.tfstate`, tegelijk met het recept. Met een leeg bestand maakt `padc-access` een tweede set accounts en OKMS-domeinen. |
| `ovhcloud-bootstrap-srdp-hhs-dev.tfstate` | **blijft zo heten** tot de oude state-bucket weg is. Het nieuwe `ovhcloud-bootstrap-platform-dev.tfstate` begint leeg. Hernoemen zou een vervanging van de live state-bucket plannen. |
| `ovhcloud-padc-hub.tfstate` | blijft, want de naam bevat geen `hhs` |

### 5.3 Per resource

| Resource | Nu | Manier | Data |
|---|---|---|---|
| Cluster, netwerk, subnet, gateway, floating IP, load balancer | `srdp-hhs-dev`, `srdp-hhs-dev-integration`, `srdp-hhs-dev-public` | ter plekke | cluster en volumes blijven |
| Managed Postgres | beschrijving `srdp-hhs-dev` | ter plekke | blijft |
| VM Headscale | `srdp-hhs-headscale` | ter plekke | SQLite met alle nodes blijft |
| VM Atlantis | `srdp-hhs-atlantis-nonprod` | ter plekke | geen |
| VM mesh-router | `srdp-hhs-dev-mesh` | vervangen, door de nieuwe cloud-init. Volg `docs/11-operator-mesh.md` voor de untaint en het verwijderen van de oude node | geen |
| OAuth2-clients, IAM-policies, OKMS-domeinen | `srdp-hhs-*` | ter plekke | sleutels en secrets blijven |
| SSH-sleutel van de hub | `srdp-hhs-hub-operator` | vervangen, met dezelfde publieke sleutel | geen |
| ESO-gebruikers, -groepen en -tokens | `srdp-hhs-dev-eso`, `srdp-hhs-dev-eso-integration` | vervangen, daarna het nieuwe token uitrollen | geen |
| S3-gebruiker voor de plan-state | `srdp-hhs-dev plan state reader` | vervangen, daarna de nieuwe sleutel uitrollen | geen |
| Lakehouse-bucket en zijn S3-gebruikers | `srdp-hhs-dev-lakehouse-cc7760dd` | nieuwe bucket ernaast (5.4) | **ja** |
| State-bucket van dev en zijn S3-gebruiker | `srdp-hhs-tfstate-5c67147c` | nieuwe bucket ernaast (5.5) | **ja** |
| Public Cloud-projecten | `srdp-hhs-dev`, `-demo`, `-hub` | beschrijving wijzigen via de API of de console, want de projecten staan buiten tofu | geen |
| Stage, prod, Scaleway, Azure, afgeronde spikes | alleen code | hernoemen in de code | geen |

### 5.4 Lakehouse-bucket

1. Een PR zet een tweede storage-module naast `module.storage`, met de nieuwe naam. De guard in de `Justfile` en die op de Atlantis-VM beschermen voortaan beide adressen, en een hub-apply zet het script op de VM. Een test dekt beide adressen.
2. De apply maakt de nieuwe bucket en zijn gebruikers. Het platform schrijft nog naar de oude bucket.
3. Alles wat schrijft, staat stil. De bouwer legt het aantal rijen per tabel vast.
4. De bouwer kopieert alle objecten en vergelijkt aantal, grootte en checksum.
5. De bouwer controleert in de catalogus dat elk bestandspad relatief is. Bij een absoluut pad stopt de ronde.
6. Een tweede PR laat de outputs naar de nieuwe module wijzen. De oude module blijft in de code en in de state staan.
7. De bouwer zet het bewaarde basispad in de catalogus op de nieuwe bucket en bewaart de oude waarde. Zo werkt ook de koppeling van dlt, zonder codewijziging. *(eigen keuze na spec-review, r1-f1)*
8. De nieuwe bucketnaam en sleutels gaan via Secret Manager naar het cluster.
9. Het aantal rijen per tabel is gelijk aan stap 3, terwijl de schrijvers nog stilstaan.
10. De schrijvers starten. Eén load via dlt en één run van de asset-keten slagen op de nieuwe bucket.
11. Pas daarna haalt een derde PR de oude module uit de state met `removed` en `destroy = false`. Dat patroon staat al in `deploy/opentofu/ovhcloud/pad-c/envs/dev/main.tf:108-122`.

Tot stap 10 is de terugweg eenvoudig: outputs en basispad terugzetten, want de oude bucket is niet gewijzigd.
Vanaf stap 10 staan er nieuwe bestanden in de nieuwe bucket. Terug vraagt dan eerst een kopie van die bestanden naar de oude bucket, met de schrijvers weer stil.

### 5.5 State-bucket en mappen

De state verhuist, en daarom gaan de mappen en de state-keys in dezelfde stap mee.

| Nu | Straks |
|---|---|
| `deploy/opentofu/ovhcloud/pad-c/` | `deploy/opentofu/ovhcloud/lakehouse/` |
| `deploy/opentofu/ovhcloud/pad-d/` | `deploy/opentofu/ovhcloud/integration/` |
| key `pad-c/<env>.tfstate` | `lakehouse/<env>.tfstate` |
| key `pad-d/<env>.tfstate` | `integration/<env>.tfstate` |

- `padc-bootstrap` maakt met projectnaam `platform-<env>` een nieuwe state en een nieuwe bucket. De oude bucket en zijn state-bestand blijven ongemoeid.
- `padc-bootstrap` overschrijft ook het backend-bestand en de S3-sleutel van dev (`Justfile:1284-1288`). De bouwer bewaart de oude versies tot de verhuizing klaar is.
- De oude en de nieuwe bucket hebben elk een eigen S3-gebruiker. Eén `tofu init -migrate-state` kent maar één set sleutels, dus de bouwer haalt elke state op met de oude sleutel en schrijft hem weg met de nieuwe.
- Tijdens de verhuizing draait er geen andere tofu-run, ook niet in Atlantis.
- Direct daarna toont een plan voor `lakehouse` en `integration` geen wijziging door de verhuizing zelf.
- De remote state van `integration`, de S3-policy in `access` en de projectpaden van Atlantis noemen de oude keys en mappen. Ze gaan in dezelfde PR mee.
- Na de verhuizing draaien `just padc-access dev` en een hub-apply, zodat het plan-account rechten heeft op de nieuwe bucket en keys, en Atlantis het nieuwe backend-bestand krijgt.
- De recepten `padc-*` en `padd-*` houden hun naam. `integration-up` bestaat al voor Compose (`Justfile:217`), en een nieuwe naam voor de recepten vraagt een eigen keuze.

### 5.6 Opruimen

Deze resources verdwijnen in plaats van een nieuwe naam te krijgen.

| Resource | Voorwaarde |
|---|---|
| Oude lakehouse-bucket en zijn gebruikers | 5.4 stap 11 is klaar |
| Oude state-bucket `srdp-hhs-tfstate-5c67147c` | een plan en een apply op de nieuwe bucket zijn geslaagd, en de hub heeft het nieuwe backend-bestand |
| `srdp-hhs-tfstate-e8bd3948` in demo | de inhoud is bekeken, en geen state erin beschrijft een resource die nog bestaat |
| `srdp-hhs-iceberg-spike-4a0b4a9c` | het issue van de spike is dicht; verwijderen met het eigen destroy-recept |
| `srdp-hhs-ducklake-s3-spike-437a42bc` | het issue van de spike is dicht; verwijderen met het eigen destroy-recept |

De destroy-recepten van de spikes weigeren een bucket met een onbekend voorvoegsel (`spikes/ducklake-s3/cases.py:19`).
Verwijder daarom eerst de spike-bucket en hernoem daarna pas de code van die spike.

Voor elke verwijdering noemt de PR of een comment de bucket, de inhoud en het bewijs dat de voorwaarde klopt.

### 5.7 Atlantis en Flux

- `atlantis_repo` wordt `github.com/ceferonl/polder`. De defaults die naar `~/.config/srdp-hhs` wijzen, worden `~/.config/platform`.
- De Flux-URL in de tofu-variabelen wordt `https://github.com/ceferonl/polder.git`.
- Eén gitops-PR wijzigt tegelijk de chartversie, `valuesFiles`, de naam van de HelmRepository en de cosign-regex. Een deel ervan los wijzigen breekt de uitrol.
- De chart is `0.1.0-rc.7`, of een nieuwere `platform-v*` als die er dan is.
- De volgorde van `valuesFiles` is `values.yaml`, `values-prod.example.yaml`, `values-platform.yaml`, `values-hr.yaml` en `values-padc.yaml`.
- De cosign-regex accepteert alleen `ceferonl/polder/.github/workflows/platform-release.yml@refs/tags/platform-v*`.

### 5.8 De upgrade van de chart

De nieuwe chart hernoemt namen met staat, zie 3.3.

Ze hernoemt ook de codelocatie en `hhs_hr_chain_schedule`, dat `hr_chain_schedule` wordt.
Dat schedule heeft `default_status` RUNNING en loopt elke tien minuten (`projects/hr/src/etl/orchestration.py:28-34`).
Dagster kent geen opgeslagen status voor de nieuwe naam, dus het start vanzelf zodra de nieuwe codelocatie laadt.
De staat moet daarom goed staan **voordat** de gitops-PR wordt gemerged.

1. De bouwer zet de oude schedules en sensoren stil en wacht tot geen run meer loopt.
2. De bouwer legt het aantal rijen per tabel vast. Dit is de nulmeting voor stap 7.
3. De bouwer zet de dlt-staat over op de nieuwe pipelinenamen, of leegt de HR-schema's zodat de nieuwe ingest ze opnieuw vult. Voor de Beelink koos de maintainer op 24 december 2026 al voor opnieuw vullen (`docs/specs/2026-12-24-generieke-namen-design.md`, sectie 4.4). *(eigen keuze na spec-review, r1-f2)*
4. Als de bouwer niet kan aantonen dat stap 3 klopt, wordt de gitops-PR niet gemerged.
5. De gitops-PR wordt gemerged. De nieuwe schedules en sensoren starten vanzelf.
6. `just padc-oidc dev` maakt ConfigMap `srdp-oeapi`. Daarna draaien de pods van de API, Dagster en de HR-codelocatie, en de API antwoordt.
7. Na twee runs van de ingest vergelijkt de bouwer het aantal rijen met stap 2. Het verschil is gelijk aan het aantal nieuwe rijen in de bron sinds stap 2, en geen rij in bronze staat er dubbel in.

### 5.9 Volgorde

1. State-bucket, mappen en de S3-policy in `access` (5.5).
2. Namen in de hub, de allowlist en de guard op de VM, met één hub-apply. Daarna plant Atlantis weer.
3. Namen in `access`, met de nieuwe ESO-tokens en de nieuwe S3-sleutel. Direct daarna volgen `lakehouse` en `integration`, zodat het cluster de nieuwe tokens krijgt.
4. Namen in `lakehouse` en `integration`. `module.storage` houdt hierbij zijn oude voorvoegsel als vaste waarde, zodat de bucket niet meegaat.
5. Lakehouse-bucket (5.4).
6. De upgrade van de chart (5.7 en 5.8).
7. Controle en opruimen (5.6).
8. De break-glass-toegang dicht.

Na elke stap die `ovhcloud-dev.secrets` wijzigt, volgt een hub-apply.
Zonder die apply werkt Atlantis met een sleutel die niet meer bestaat.

## 6. Ronde 2: hostnamen

### 6.1 Namen

| Nu | Straks |
|---|---|
| `<env>.hhs.demo-platform.eu` | `<env>.platform.cefero.nl` |
| `auth.`, `api.` en `dagster.ops.` daarvoor | zelfde voorvoegsels |
| `mesh.hhs.demo-platform.eu` | `mesh.platform.cefero.nl` |
| `atlantis.dev.hhs.demo-platform.eu` | `atlantis.dev.platform.cefero.nl` |

Voorbeeldnamen in tests en docs verliezen het label `hhs` ook.
Dat geldt ook voor `nl.hhs.kafka-spike.check` (`tests/spikes/test_managed_kafka.py:194`) en `gateway.hhs.example` (`tests/deploy/test_gravitee_setup.py:283`), omdat het criterium van #358 ze meetelt.

### 6.2 Stappen van de maintainer vooraf

1. Zet bij Antagonist in `cefero.nl` twee NS-records met naam `platform`, naar `dns17.ovh.net` en `ns17.ovh.net`. Volgens #171 kan dat vanaf 26 december 2026.
2. Bestel in de console van OVHcloud de zones `dev.platform.cefero.nl`, `stage.platform.cefero.nl` en `prod.platform.cefero.nl`. Stop en overleg als de bestelling geld kost.
3. Keur een tijdelijke hub-sleutel goed. Hij heeft rechten nodig op `platform.cefero.nl` en de drie nieuwe zones, op `demo-platform.eu` en de drie oude omgevingszones, en op het wijzigen van IAM-policies. Zonder rechten op `dev.hhs.demo-platform.eu` leest de provider het oude Atlantis-record als verdwenen, en dan weigert de guard het plan.
4. Voeg in Entra als beheerder deze twee redirect-URI's toe: `https://auth.dev.platform.cefero.nl/idps/callback` en `https://auth.dev.platform.cefero.nl/ui/login/login/externalidp/callback`.

De ronde start als ronde 1 klaar is en `dig NS platform.cefero.nl` beide nameservers geeft.

### 6.3 Omschakeling van dev

Dev is tijdens deze stappen onbereikbaar voor gebruikers.

1. Open de break-glass-toegang tot de Kubernetes-API, want de mesh valt tijdens de verhuizing weg.
2. Zet de hub om: delegaties, rechten van de DNS-sleutels, Headscale en Atlantis. De apply verwijdert de zes oude delegaties uit `demo-platform.eu`. Dit plan draait **zonder** `-exclude=ovh_iam_policy.dns`, anders dan `docs/06-deployment.md:388` voorschrijft, omdat juist die policy moet wijzigen.
3. Meld de Atlantis-VM met een nieuwe sleutel opnieuw aan op de nieuwe login-server. Een apply doet dat niet vanzelf.
4. Zet de login-server van de mesh in de secrets van dev en pas `lakehouse` toe. De router-VM wordt vervangen en meldt zich op de nieuwe naam aan.
5. Draai de hub-apply nog een keer, zodat Atlantis de nieuwe secrets van dev heeft.
6. Merge de gitops-PR met het nieuwe domein voor dev, stage en prod.
7. Laat de setup-fase van Zitadel opnieuw draaien, en draai daarna `just padc-oidc dev`.
8. Zet de webhook-URL van de GitHub App van Atlantis nonprod om.
9. Controleer de login, de API en een Atlantis-plan volgens 7.2.
10. Sluit de break-glass-toegang en draai `just padc-mesh-probe dev`.
11. Meld de laptops van operators opnieuw aan op de mesh.

De Atlantis-server voor prod bestaat nog niet, dus zijn webhook volgt in #279.

### 6.4 Terugweg

De oude zones en de oude redirect-URI's blijven staan tot elke controle van 7.2 slaagt.
De terugweg begint met het openen van de break-glass-toegang.
Daarna draait de bouwer elke uitgevoerde stap van 6.3 terug naar de oude waarde, in deze volgorde:

1. de hub-configuratie;
2. de aanmelding van de Atlantis-VM op de oude login-server;
3. de login-server in de secrets van dev, met een apply van `lakehouse` en daarna de hub;
4. een revert van de gitops-PR;
5. de setup-fase van Zitadel en `just padc-oidc dev`;
6. de webhook-URL;
7. de laptops die al om waren.

Oude links krijgen na de omschakeling geen redirect.

### 6.5 Opruimen

Na de controle verwijdert de maintainer de oude redirect-URI's in Entra en de zes zones met `hhs` in de naam.
`demo-platform.eu` blijft tot #425 staan.

## 7. Bewijs

### 7.1 Ronde 1 (#356)

- `git grep -i hhs -- deploy/opentofu deploy/gitops` geeft alleen treffers van het hostnaamlabel `hhs`. Dat zijn namen met `.hhs.` en de subdomeinen `<env>.hhs` en `mesh.hhs` in `hub/dns.tf`, `hub/mesh.tf` en hun tests. Die gaan in ronde 2 weg.
- Het plan van elke root toont voor de apply geen delete of replace van een cluster, Postgres, de Headscale-VM of een bucket met data. De PR toont de samenvatting per root.
- De API van OVHcloud toont geen resource met `hhs` meer, op de resources van 5.6 na die nog op hun voorwaarde wachten.
- Het aantal rijen per tabel is gelijk voor en na de bucketwissel, en een load via dlt slaagt op de nieuwe bucket.
- Na de upgrade van de chart klopt het aantal rijen met de nulmeting van vóór de merge (5.8 stap 2 en 7), zonder dubbele rijen in bronze.
- Flux op dev staat op Ready met een `platform-v*`-chart, en de cosign-verificatie slaagt.
- De pods van de API en de HR-codelocatie draaien, en de API antwoordt met een geldig token.
- Atlantis plant een proef-PR op `ceferonl/polder`.

### 7.2 Ronde 2 (#358 en #171)

- `git grep -E '\.hhs\.' -- . ':!docs/specs' ':!docs/research' ':!docs/adr'` geeft geen treffer.
- `git grep -i hhs -- deploy/opentofu deploy/gitops` geeft geen treffer.
- `just padc-dns-key-check` geeft exitcode 0 voor de nieuwe zones.
- `just entra-check dev` slaagt op `auth.dev.platform.cefero.nl`.
- `just padc-mesh-probe dev` slaagt met de break-glass gesloten.
- Atlantis plant een proef-PR via de webhook op de nieuwe hostnaam, en `just padc-atlantis-probe nonprod` slaagt over de mesh.
- `docs/reference/keuzes-nu-en-later.md` noemt de uitkomst van de delegatie vanuit Antagonist.

Elke PR noemt het doel, de versie, en dat het een upgrade van een bestaande omgeving is.

## 8. Buiten deze spec

- De namen van de GitHub Apps en de Entra-app (#357).
- De Zitadel-accounts en `hhs-padc-<env>-accounts` (#361).
- Namen in het cluster die uit de SRDP-chart komen.
- De recepten `padc-*` en `padd-*`.
- De uitrol van stage en prod.
- Oude tags `hhs-v*` en gepubliceerde images.
- Historische specs, onderzoeksverslagen en ADR's.

## 9. Wat dit werk mislukt maakt

- Een bucket verdwijnt voordat zijn kopie is gecontroleerd.
- Een plan vervangt het cluster, Postgres of de Headscale-VM, en iemand past het toch toe.
- Een andere sessie wijzigt dev of de hub tijdens een ronde.
- De repo houdt twee namen voor één ding, omdat een ronde half klaar blijft.

## 10. Gevolgen voor de issues

- #356 krijgt een aangepast tweede criterium: het hostnaamlabel `hhs` telt pas in #358 mee.
- #356 noemt `ceferonl/ovh-platform` in zijn vierde criterium. Dat wordt `ceferonl/polder`.
- #356 wacht op #357, #105 en #236.
- #358 wacht op #356. De stappen van #171 gaan op in ronde 2, en de hostnamen in #171 verliezen `hhs`.
- De milestone krijgt voor beide open vragen een verwijzing naar het issue.

## 11. Aan de bouwer

Dit zijn keuzes van de schrijver of open details. Een bouwer mag ervan afwijken als de reden in de PR staat.

- De mapnamen `lakehouse/` en `integration/` volgen regel 9 van het naamontwerp. `hub/`, `access/` en `modules/` blijven onder `lakehouse/`, zodat het bij een verplaatsing blijft.
- De naam van de tweede storage-module, en of hij na het opruimen met `moved` weer `module.storage` wordt.
- Het gereedschap voor de kopie van de buckets en de manier waarop de schrijvers stilstaan.
- Hoe de setup-fase van Zitadel opnieuw start: door de Helm-upgrade zelf of met een losse Job.
- De verdeling over PR's, zolang de volgorde van 5.9 en 6.3 klopt.
