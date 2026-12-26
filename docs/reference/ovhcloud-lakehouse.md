# Lakehouse op OVHcloud: redenen, valkuilen en metingen

Dit document bewaart waarom de productieopzet op OVHcloud (pad C) zo in elkaar zit, en wat er op dev is gemeten.
De besluiten staan in [ADR 0021](../adr/0021-ovhcloud-production-deployment.md), [ADR 0022](../adr/0022-integratiecluster-per-omgeving.md) en [ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md).
De stappen staan in [Deployment](../06-deployment.md) en in het [runbook van de operator-mesh](../11-operator-mesh.md).
De code staat in `deploy/opentofu/ovhcloud`, `deploy/gitops` en `src/srdp/setup`.

## Projecten en netwerk

Elke omgeving heeft een eigen project, en een apart hubproject bevat Headscale, Atlantis en de DNS-zones.
Het netwerk van de hub is niet gekoppeld aan dat van een omgeving, want een gekoppelde hub is een netwerkpad naar elke omgeving.
Een omgeving bereikt Headscale en Atlantis daarom op hun publieke adres, via haar eigen gateway.

- De clusters van de omgevingen staan in regio `RBX-A`, omdat het plan `standard` van MKS bij het ontwerp niet in `GRA11` bestond.
- De subnetten van de omgevingen mogen elkaar niet overlappen, zodat een latere koppeling mogelijk blijft.
- `modules/network` weigert ook een overlap met de twee reeksen die MKS zelf intern gebruikt.
- De gateway heeft het eerste hostadres van het subnet en doet de NAT, zodat een omgeving één vast uitgaand adres heeft.
- Dev en demo delen één subnet met gescheiden adrespools.
  De [netwerkproeven](ovhcloud-netwerkproeven.md) leggen uit waarom.

### Publieke load balancer

Met `disable_public_networking` maakt het cluster alleen interne load balancers, dus OpenTofu beheert de publieke.
[Public load balancer](../06-deployment.md#pad-c-public-load-balancer) beschrijft de werking.
Drie instellingen in `modules/public-lb` hebben een reden die je aan de code niet afleest:

- Het Floating IP is een eigen resource, zodat het adres en de DNS-records een nieuwe load balancer overleven.
- `max_retries_down` staat expliciet op 3, omdat de API die waarde invult en het plan anders elk lid vervangt.
- `tls_versions` staat ook op een TCP-listener, omdat de API het veld zelf vult en een update anders faalt met een inconsistent resultaat.

Bij een destroy gaan eerst de leden, listeners en pools weg, en de load balancer gaat voor het subnet en de gateway.

### Losse roots

De integratielaag heeft een eigen root, zodat een apply daar de state van het datacluster niet raakt.
`ops-lb` heeft ook een eigen root.
Die root heeft het subnet uit de integratieroot nodig, en die leest weer de state van het lakehouse.
In de integratieroot zou een nodewissel van dev bovendien de state van het integratiecluster raken.
Het API-adres van het integratiecluster gaat via Secret Manager naar de mesh-routes, zodat geen root de state van een latere root leest.
De volgorde staat in [Order after path D](../11-operator-mesh.md#order-after-path-d).

## Kubernetes-API

De Kubernetes-API houdt een publiek adres, en de IP-restrictie is de netwerkgrens.
[ADR 0021](../adr/0021-ovhcloud-production-deployment.md#kubernetes-api-exposure) bevat het besluit.

- Het adres van de gateway staat in de restrictie, want daarlangs komen de nodes en ook de operators achter de mesh-router.
- Atlantis staat er met zijn eigen adres in, zodat de eerste apply werkt voordat er een mesh-router is.
- Een break-glass-adres is optioneel.
  Je opent en sluit het met het [runbook](../11-operator-mesh.md#break-glass).
- `modules/cluster` weigert een lege lijst, `0.0.0.0/0` en elke prefix korter dan `/24`.
- `disable_public_networking` en `use_user_gateway` bestaan alleen op het plan `standard` en gelden alleen bij het aanmaken.
- Het integratiecluster heeft een eigen gateway, zodat zijn uitgaande adres niet in de restrictie van het datacluster staat.

## Secrets

OpenTofu berekent de gegevens van de secrets, en `just padc-secrets <omgeving>` schrijft ze naar Secret Manager.
Het recept leest daarvoor de outputs `okms_secrets` en `lake_service_secrets`.
De resource `ovh_okms_secret` past hier niet, want die heeft geen import en weigert een pad dat al bestaat.

- Het recept vervangt een gegenereerde waarde nooit.
  Een herbouwde omgeving houdt zo de Zitadel-masterkey en de wachtwoorden van de databaserollen.
- Gelijke gegevens geven geen nieuwe versie.
- Het token van External Secrets is het enige Secret dat OpenTofu zelf in het cluster zet.
- De OIDC-client van oauth2-proxy komt uit `just padc-oidc <omgeving>`, omdat een herbouwde Zitadel de oude client niet kent.
- De DNS-sleutel in een omgeving wordt steeds overschreven, omdat de hub de bron is.
- De integratielaag heeft een eigen OKMS-domein, zoals [ADR 0022](../adr/0022-integratiecluster-per-omgeving.md) besluit.

### Valkuilen van Secret Manager

- De KMS-API en de OVHcloud-API gebruiken elk een eigen set IAM-acties.
  `just padc-secrets` en External Secrets vragen `okms:apikms:secret/...`, en de provider vraagt `okms:apiovh:secret/...`.
- De KMS-API wil een schuine streep in een pad als `%2F`.
  Anders antwoordt zij `404 page not found`.
- Een punt in `property` van een ExternalSecret is een stap in een pad.
  Schrijf `ca\.crt`, of gebruik een sleutel zonder punt.
  De manifesten in deze repository doen het laatste, en `tests/deploy/test_gitops.py:test_no_remote_property_holds_a_dot` bewaakt dat.

### Netwerkwaarden voor de NetworkPolicies

De lijst met toegestaan uitgaand verkeer op het integratiecluster is de netwerkgrens.
Een bronfilter op de load balancer van het datacluster is daarvoor niet genoeg, omdat een Service van het type LoadBalancer ook NodePorts op elke node opent.

De NetworkPolicies van het integratiecluster hebben adresreeksen en poorten nodig.
Die staan niet in git, omdat de regels van deze repository adressen verbieden, en een NetworkPolicy kan geen Secret lezen.
De ExternalSecret `integration-network` haalt ze daarom uit Secret Manager, en Flux vult ze in met `postBuild.substituteFrom`.

- De vervanging staat alleen aan op de Kustomizations die haar nodig hebben, omdat `${...}` elders letterlijk moet blijven staan.
- Een ontbrekende adresreeks geeft een ongeldige policy, en de API weigert die.
- Een ontbrekende poort wordt met `${POSTGRES_PORT:=0}` poort 0.
  Die is ongeldig, dus de Kustomization stopt.
  Een lege poort zou elke poort openen.

## Hub en firewall

Een operator past de hub lokaal toe, buiten Atlantis om.
Zitadel speelt geen rol bij het toetreden tot de mesh, zodat het beheer ook werkt als het cluster plat ligt ([ADR 0015](../adr/0015-operator-access.md)).

### Firewall op de VM

Elke VM filtert zelf met nftables, omdat het account een eigen security group weigert.
De schakelaar `security_groups_enabled` wacht op [#281](https://github.com/ceferonl/polder/issues/281).
Staat zij uit, dan is `security_group_ids` van de VM `null`, en dat geeft de standaardgroep.
Een lege lijst `[]` betekent geen groep, waardoor de VM geen inkomend verkeer aanneemt.
De code gebruikt die waarde daarom niet.

- De ruleset gebruikt geen `flush ruleset`, want dat wist ook de tabellen van `tailscaled`.
- De regels laten geen dienst op IPv6 toe, omdat alle toegestane bronnen IPv4 zijn.
- Er is geen `forward`-chain, omdat een `drop` daar de routes van de mesh-router breekt.
- Cloud-init schrijft de ruleset met `defer: true`, dus na de installatie van het pakket.
  Anders overschrijft het bestand van Debian haar.
- Een drop-in laat `ExecStop` alleen de eigen tabel verwijderen, omdat een upgrade van het pakket de dienst herstart.
- De KVM-console helpt niet bij een fout in de regels, want geen gebruiker heeft een lokaal wachtwoord.
  Gebruik de rescue-modus.

Controleren en wijzigen staat in [Check the firewall on a VM](../11-operator-mesh.md#check-the-firewall-on-a-vm).

### Headscale

- De policy bevat altijd `acls`, omdat Headscale zonder dat veld alles toestaat.
- Een reload leest alleen de policy opnieuw.
  Een wijziging van de configuratie vraagt een herstart.
- Headscale volgt het bestand van `extra_records_path` zelf en heeft voor een nieuw record geen herstart nodig.
- `extra_records` kent alleen volledige namen en geen wildcards.

### DNS

Elke omgeving heeft een eigen zone, omdat IAM bij OVHcloud alleen aan een hele zone kan binden en geen voorwaarde op een subdomein kent.
De bovenliggende zone delegeert rechtstreeks naar elke omgeving.
De hub leest de zones alleen, zodat hij geen bestel- of betaalrechten nodig heeft en geen apply een zone kan opzeggen.
OVHcloud antwoordt 404, en geen 403, op een zone waar de sleutel geen recht op heeft.

## Atlantis

[When the plan runs](../06-deployment.md#when-the-plan-runs) beschrijft wanneer Atlantis een plan maakt.

### Gebruikers per omgeving

Een plan voert code uit de pull request uit, zoals een provider, een module of een `data "external"`.
Een aparte sleutel voor plan en apply werkt daarom alleen als het plan de andere sleutel niet kan lezen.

- Elke omgeving heeft de systeemgebruikers `padc-<omgeving>-plan` en `padc-<omgeving>-apply`.
  Met één paar per server kan code uit een apply op dev de apply-sleutels van stage lezen.
- `/etc/padc/<omgeving>/plan.secrets` en `apply.secrets` hebben modus 600.
  De gebruiker `atlantis` leest geen van beide.
- `padc-run` draait als `atlantis` en stuurt de map `lakehouse/` zonder `.git` als tar via een pipe naar `padc-tofu`.
  In een gedeelde checkout kan code uit een plan een git-hook neerzetten die daarna als `atlantis` draait.
- Terug komen alleen de bytes van het plan, met een maximum, en vaste regels met een samenvatting.
  `padc-run` pakt niets uit wat terugkomt.
- `padc-tofu` maakt per run een eigen werkmap met een eigen plugincache, zodat de plangebruiker geen provider van de applygebruiker kan vervangen.
  Na de run stopt het achtergebleven processen en verwijdert het de map.
- Bij de installatie splitst een script de secrets van een omgeving per account.
  Het stopt bij een regel die het niet kent, zodat een nieuwe sleutel niet ongemerkt bij het verkeerde account komt.
- De systeemgebruikers staan in `cron.deny` en `at.deny`, zodat code uit een pull request geen taak voor later achterlaat.
- De planbewaking komt van de VM, zodat een pull request haar niet kan aanpassen.
- `padc-tofu` krijgt via `sudo` vaste argumenten en een schone omgeving, zodat geen variabele van Atlantis of de pull request de grens over gaat.
  De dienst van Atlantis heeft daarom geen `NoNewPrivileges`, want dan weigert `sudo`.
- Een pull request toont alleen de samenvatting van het plan, omdat de repository publiek is.
  Op je eigen machine toont `just _padc-tofu <env> PLAN plan -input=false` de adressen, vanaf de branch van de pull request.

### Servers en toegang

Er zijn twee servers, een voor dev en stage en een voor prod.
Elke server heeft een eigen GitHub App.
Bij een gedeelde App staat op de server van dev en stage de sleutel van een App die ook bij de server van prod commando's mag geven.
Code uit een plan die deze sleutel leest, kan dan prod aansturen.
De scheiding van de gebruikers en de eigen App dichten elk een ander gat, dus beide zijn nodig.
De Apps van Atlantis staan op geen enkele lijst met gebruikers, zodat zij geen server een commando kunnen geven.
De sleutel van de App waarmee de agent werkt, blijft op de machine van de operator.

- De hostnaam van een server ligt in de zone van een van zijn eigen omgevingen.
  De DNS-sleutel van de server geldt dan alleen voor die zone.
  Een sleutel op de bovenste zone kan de NS-delegaties wijzigen, en daarmee de namen van elke omgeving omleiden.
  De server heeft de apply-sleutels van die omgeving al, dus de DNS-sleutel geeft hem geen extra macht.
- Het certificaat komt via DNS-01, omdat de firewall poort 443 alleen opent voor de webhook-reeksen van GitHub.
  Let's Encrypt bereikt de server daardoor niet.
- Een script toetst de gebruiker van elk commando aan een lijst, omdat een App geen lid van een GitHub-team kan zijn.
- Atlantis negeert een pull request uit een fork.
- Een status van Atlantis is geen verplichte check op `main`.
  Wordt hij dat ooit, zet hem dan vast op de App van zijn server, want anders kan de ene App de status van de andere zetten.

### Workflows

Elke workflow definieert ook `import` en `state_rm`, en die falen altijd.
Atlantis vult een ontbrekende fase namelijk aan met ingebouwde stappen, en die zouden als `atlantis` in de checkout draaien.

Elke server heeft een eigen commando en een eigen configuratiebestand.
Een pull request die `modules/` raakt, start zo geen dubbel plan.
De serverconfiguratie van Atlantis kent geen `projects`, dus elke server wijst met `repo_config_file` naar zijn eigen bestand.
Een pull request kan de workflow van een omgeving niet wisselen, door `allowed_workflows` en de controle van de map in `padc-run`.

### Afbreken met een markeerbestand

Het bestand `DESTROY` in de map van een omgeving maakt van het plan een destroy-plan.
[Destroy through Atlantis](../06-deployment.md#destroy-through-atlantis) beschrijft de stappen.

Het markeerbestand moet een gewoon bestand zijn.
Tar bewaart een symlink als link, en die kan in de checkout naar niets wijzen en in de werkmap wel.
`padc-run` en `padc-tofu` zouden dan een ander antwoord geven op de vraag of dit een destroy is.

De planbewaking `src/srdp/setup/plan_guard.py` draait alleen bij de apply, vlak voor `tofu apply`.
Het plan in de pull request is dus nog niet gecontroleerd.
Zonder `DESTROY` stopt zij een plan dat iets onder `module.storage` verwijdert of vervangt.
Zij stopt ook een plan dat een van deze resources verwijdert of vervangt:

- het cluster
- de load balancer
- het privénetwerk en zijn subnet
- de managed Postgres en zijn databases
- een bucket

`tests/setup/test_plan_guard.py:test_protected_type_delete_stops` toetst dit.

Bij een destroy keurt zij het opgeslagen plan aan twee regels:

1. Het plan bevat alleen delete, forget, no-op en het lezen van een databron.
   Forget mag, omdat een `removed`-blok met `destroy = false` dat geeft.
2. Het plan verwijdert geen beheerde `ovh_okms_secret`, zodat de waarden in Secret Manager blijven staan.

De controle van de goedkeurder voor prod zit in `padc-run`, omdat `sudo` de naam van de gebruiker wist voordat `padc-tofu` start.
Zij geldt alleen voor de apply van een destroy.
De eis `approved` van Atlantis past hier niet, want die geldt per repository en vraagt dan bij elke apply van prod een review.

Het recept toont het apply-commando en zet het in de beschrijving van de pull request.
Het plaatst dat commando niet als comment, zodat iemand eerst het plan leest.
De pull request toont van het plan alleen de samenvatting.
Op je eigen machine toont `just _padc-tofu <env> PLAN plan -destroy -input=false` de adressen.
Zolang `DESTROY` op `main` staat, bouwt `just padc-up` niet op, want een later plan zou de nieuwe omgeving weer willen afbreken.
Het plan van de tweede pull request, die `DESTROY` verwijdert, kan falen omdat er geen cluster is.
Die pull request heeft geen apply nodig.

Een aparte workflow voor het afbreken is afgewezen.
Een project heeft één vaste workflow, en Atlantis kan niet op een bestand schakelen.
De pull request zou dan ook `atlantis-nonprod.yaml` moeten wijzigen, en dat zijn twee signalen voor één bedoeling.

## Opbouwen en afbreken

[Build and remove an environment](../06-deployment.md#pad-c-build-and-remove-an-environment) beschrijft de recepten.
Dit deel geeft de reden per stap.

### Opbouwen

1. De apply gaat in twee passen, omdat de nodes pas bekend zijn als het cluster bestaat.
2. Het recept schrijft daarna de kubeconfig opnieuw, want een herbouwd cluster heeft een nieuw adres en nieuwe certificaten.
3. De secrets gaan naar Secret Manager voordat External Secrets ververst.
4. Het hubplan volgt op de secrets, omdat de hub de mesh-routes uit Secret Manager leest.
5. De synchronisatie hervat ook elke HelmRelease, omdat een drain ze gepauzeerd achterlaat.
   Daarna laat zij Flux ze opnieuw verwerken, want een release kan nog het oude Postgres-adres hebben gelezen.
6. Zij vergelijkt `lastHandledReconcileAt` met haar eigen verzoek, want de status Ready kan ouder zijn dan dat verzoek.

### Afbreken

`src/srdp/setup/padc_env.py` ruimt eerst het cluster leeg, in deze volgorde:

1. Het leest de DNS-zone met de sleutel van de omgeving.
   Een kapotte sleutel stopt het recept zo voor de eerste wijziging.
2. Het pauzeert de Kustomizations `apps` en `infra`, zodat Flux niets terugzet.
3. Het hervat de HelmReleases en verwijdert ze dan.
   Van een gepauzeerde HelmRelease verwijdert Flux het object zonder `helm uninstall`.
4. Het wacht tot er geen Service van het type LoadBalancer meer is.
   Kubernetes houdt zo'n Service vast tot de cloud de load balancer heeft verwijderd.
5. Het wacht tot de DNS-records weg zijn, en verwijdert external-dns daarom pas daarna.
6. Het verwijdert de volumes, want een volume dat overblijft, kost geld.
7. Het pauzeert de HelmReleases die overblijven, zodat geen release haar eigen chart opnieuw verwijdert.
8. Het verwijdert de objecten HelmChart en HelmRepository terwijl de source-controller nog draait.
   Hun finalizers houden anders de verwijdering van Flux tegen.

Daarna kopieert en leegt het recept de bucket van het lake en opent het de pull request voor het afbreken.
Een live run van deze weg via Atlantis op dev staat open in [#387](https://github.com/ceferonl/polder/issues/387).
Stage en prod staan open in [#134](https://github.com/ceferonl/polder/issues/134).

## GitOps en ingang

### Flux

- Het datacluster heeft twee Kustomizations, `infra` en `apps`, omdat één Kustomization geen ClusterSecretStore kan toepassen in de run die de CRD's van External Secrets installeert.
- Het integratiecluster heeft daarnaast `config` en `network`, en in dev `monitoring`.
  `config` haalt de netwerkwaarden op voordat `network` ze invult, en `apps` volgt op `network`.
- De HelmRelease gebruikt `chartRef` naar een HelmChart, omdat Flux de identiteit van de cosign-handtekening niet uit de HelmRelease overneemt.
- `disableWait` staat aan, omdat de setup-Job na de installatie draait en de pods van Dagster op die Job wachten.
- Flux zelf komt als Helm-release uit OpenTofu, zodat een plan geen Kubernetes-API nodig heeft voordat het cluster bestaat.
- De namespace `external-secrets` hangt af van de release van Flux, zodat een destroy hem verwijdert terwijl de controllers nog draaien.
- Helm vervangt een lijst in zijn geheel.
  Een `valuesFrom` op `additionalArguments` wist dus de andere argumenten van Traefik.
- De source-controller krijgt `TUF_ROOT` onder `/tmp`, omdat cosign daar moet schrijven en de rest van het bestandssysteem alleen-lezen is.
- Het ACME-volume van Traefik kan maar aan één pod hangen, dus `maxSurge` staat op 0.

### DNS en certificaten

- Traefik schrijft het Floating IP in de status van de Ingress, omdat een NodePort-Service geen adres van een load balancer heeft.
- Er zijn twee instanties van external-dns.
  De optie `--ingress-class` filtert alleen de bron `ingress`, en de bron `traefik-proxy` filtert alleen op een annotatie.
- Elke instantie heeft een eigen `txtOwnerId` en een `domainFilter`, als tweede grens naast de DNS-sleutel van de omgeving.
- `policy: sync` haalt een record weg als zijn bron verdwijnt, zodat geen record naar een vrijgegeven adres wijst.
- Beide instanties lezen alleen routes van de publieke Traefik, zodat een privéroute nooit een publiek record krijgt.
- De private Traefik gebruikt DNS-01, omdat Let's Encrypt een interne load balancer niet bereikt.
- Zijn certificaat is een wildcard, zodat de namen van de operatorroutes niet in de logs van Certificate Transparency staan.

### Tijdelijke operatorroute van dev

De operatorroute van dev loopt tijdelijk via een load balancer in het demo-project.
[Dev: temporary route](../06-deployment.md#dev-temporary-route-through-the-demo-project) beschrijft de opbouw en het beheer, en [#278](https://github.com/ceferonl/polder/issues/278) vervangt haar.
De toegang heeft drie lagen:

1. De listener laat alleen de mesh-router en de reeks van het integratiecluster toe.
2. Een NetworkPolicy op de private Traefik laat alleen de reeks toe waar de load balancer in staat.
   Die laag kan niet op één adres filteren, omdat de API en de state het adres van de amphora niet geven en het kan wijzigen.
   Zij werkt alleen met `externalTrafficPolicy: Local`, want anders ziet de policy een ander bronadres.
   In Cilium geldt een `ipBlock` niet voor pods van het eigen cluster, want die hebben een eigen identiteit.
3. `oauth2-proxy` vraagt een login.

De load balancer stuurt geen PROXY-header, omdat de mesh-router het adres van de operator al vervangt.

Na een nodewissel is eerst `just padc-apply dev` nodig en daarna `just ops-lb-apply dev`.
De twee load balancers staan in twee roots, en de tweede leest de nieuwe nodes uit de state van de eerste.

Een mesh-router die zelf doorstuurt, is afgewezen.
Een nieuwe node vraagt dan een nieuwe router-VM met een nieuwe mesh-sleutel, en de opzet past niet bij [ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md).
Het voordeel was dat er geen load balancer en geen extra rechten in demo nodig zijn.

### Vast adres van een interne load balancer

Zonder de tijdelijke route krijgt de private Traefik een eigen interne load balancer met een vast adres.
De code gebruikt daarvoor `spec.loadBalancerIP` en de annotatie `service.beta.kubernetes.io/openstack-internal-load-balancer: "true"`.
Dat dit een vast privéadres geeft, komt uit de broncode van cloud-provider-openstack en is niet live bewezen.

- Het adres geldt alleen bij het aanmaken.
  Een latere wijziging verplaatst de load balancer niet.
- `spec.loadBalancerIP` is sinds Kubernetes 1.24 verouderd.
- De documentatie van OVHcloud noemt het veld alleen voor het Floating IP van een publieke load balancer.
- Neutron kan het adres eerder aan iets anders geven als het in de adrespool ligt.
  Een kleinere pool lost dat op.
- De terugval is de annotatie `loadbalancer.openstack.org/port-id` met een vooraf gemaakte poort.
  OpenTofu heeft hier geen OpenStack-provider om die te maken.
- `loadBalancerSourceRanges` vraagt Octavia-API 2.12 of nieuwer en dekt de NodePorts niet.

## OpenMetadata

[Pad C: OpenMetadata](../06-deployment.md#pad-c-openmetadata) beschrijft de installatie.

### Vier keuzes

| Keuze | Afgewezen | Reden |
|---|---|---|
| Een eigen HelmRelease | een subchart van SRDP | Elke upgrade hangt dan aan een release van SRDP, en kind en pad B krijgen het onderdeel ook. |
| | losse manifesten | Migratie, probes en secrets moeten dan opnieuw worden gebouwd. |
| De database op de managed Postgres | een eigen Postgres | Dat is een tweede plek met state, zonder managed back-up. |
| OpenSearch in het cluster | managed OpenSearch | OVHcloud bood volgens de documentatie van 6 november 2026 versie 2.19 en 3.3, en OpenMetadata vraagt minstens 3.4.0. |
| | Elasticsearch | De licentie is de Elastic License. |
| Een eigen login achter de mesh en `oauth2-proxy` | OIDC via Zitadel | Dat vraagt een tweede client, een extra route en een nieuw bottoken na elke herbouw. |

Een latere overstap naar OIDC kan met dezelfde database en index.
Een latere overstap naar managed OpenSearch vraagt een ander adres, een login, TLS en een nieuwe index.

### Instellingen met een reden

- De server krijgt een eigen RSA-sleutel.
  De sleutel in het image is publiek, en wie de server bereikt, kan er een beheertoken mee maken.
- De private sleutel is PKCS#8 en de publieke X.509 SPKI.
  Bij een andere vorm schrijft de server alleen een logregel.
- De sleutels komen via `extraVolumes`, omdat `keysSecret` samen met `extraVolumeMounts` ongeldige YAML geeft.
- `majorVersion` staat op `"3"`, omdat de chart van OpenSearch de tag als versie leest en een digest dan faalt.
- De beveiligingsplugin van OpenSearch staat uit, dus de NetworkPolicy is de grens van de index.
- Het netwerkbeleid van de OpenMetadata-chart staat uit, omdat het elke bron toelaat en policies bij elkaar optellen.
  Een eigen policy laat alleen de private Traefik en de codelocatie toe.
- `allow_mmap` staat uit, zodat geen geprivilegieerde container `vm.max_map_count` hoeft te zetten.
- `enableInitChown` staat uit, omdat die stap `busybox:latest` zonder digest gebruikt.
- De herindexering gebruikt `--force`.
  Zonder die optie vergelijkt zij hashes in Postgres, slaat zij alles over en eindigt zij toch met code 0.
  Dat komt uit de documentatie en de broncode.
- De route `/api` heeft geen middleware voor foutpagina's, zodat de UI haar eigen 401 ziet.
- De release hangt af van `srdp`, omdat de setupstap de database maakt.
  Andersom is er geen afhankelijkheid.
- De time-out van de release is 15 minuten, omdat de eerste start de database migreert.
- De login van Airflow staat uit, omdat de pod anders naar een Secret verwijst dat niet bestaat.
- De databaserol heeft geen superuser nodig, omdat de eigenaar van een database `pgcrypto` en `pg_trgm` zelf mag installeren.

De sensor in Dagster start gestopt.
OpenMetadata start met een standaardwachtwoord, en drie mislukte logins blokkeren het beheeraccount tien minuten.
Dagster bewaart de stand van een sensor in zijn eigen database, dus na een herbouw start de sensor weer gestopt.

## Namen wijzigen

[Rename a cloud resource](../06-deployment.md#pad-c-rename-a-cloud-resource) beschrijft de stappen.
Dit is gelezen in de broncode van provider `ovh/ovh` 2.27.0:

| Naam wijzigt ter plekke | Nieuwe naam vervangt de resource |
|---|---|
| cluster, netwerk, subnet en gateway | bucket (`name`, `owner_user_id`) |
| Floating IP, load balancer, listener en pool | `ovh_cloud_project_user` (`description`) |
| instance | `ovh_me_identity_user` (`login`) |
| database (`description`) | `ovh_me_identity_group` (`name`) |
| IAM-policy en OAuth2-client | `ovh_cloud_ssh_key` (`name`) |
| OKMS-domein (`display_name`) | |

De live run van 25 december 2026 op dev, een upgrade, bevestigde dit voor het netwerk, het cluster, de load balancer en de database.
Het plan toont het `id` dan wel als onbekend, waardoor afhankelijke resources ten onrechte als vervanging verschijnen.
Pas zo'n volledig plan nooit toe, want het verwijdert het cluster.
[Pad C: rename a cloud resource](../06-deployment.md#pad-c-rename-a-cloud-resource) geeft de veilige volgorde.

- `tofu state mv` en een `moved`-blok wijzigen alleen het adres in de state.
  De naam bij OVHcloud blijft dan gelijk.
- Een vervangen gebruiker krijgt een nieuw token of een nieuwe sleutel, en die moet daarna nog worden uitgerold.
- De naam van de mesh-router en zijn loginserver staan in cloud-init, dus een nieuwe naam vervangt die VM.
- Een lokaal statebestand waarvan de naam de projectnaam bevat, moet mee.
  Bij `bootstrap` geeft een leeg bestand een tweede state-bucket, en bij `access` een tweede set accounts en OKMS-domeinen.
- Een oude en een nieuwe state-bucket hebben elk eigen S3-sleutels, en één `tofu init -migrate-state` kent er maar één.
  Haal de state op met de oude sleutel en schrijf haar met de nieuwe.
- Een stap die de secrets van een omgeving wijzigt, vraagt daarna een apply van de hub.
- dlt bewaart zijn cursor per naam van de pipeline.
  Onder een nieuwe naam laadt de eerste run alles opnieuw.
- Een schedule met een nieuwe naam krijgt zijn standaardstand.
  De stappen staan in [Upgrade to the new Dagster names](../06-deployment.md#upgrade-to-the-new-dagster-names).

### Waarom dev niet opnieuw is opgebouwd

Dev kreeg zijn nieuwe namen ter plekke.
Afbreken en opnieuw opbouwen vroeg geen migratiestappen en had meteen een schone installatie getest.
Het integratiecluster moest dan eerst weg, de volumes van het cluster gingen verloren, en de hub moest toch ter plekke wijzigen.

### Een ander domein

De wissel van het domein van de omgevingen staat open in [#358](https://github.com/ceferonl/polder/issues/358).
Deze punten gelden als dat op een draaiende omgeving gebeurt.
Ze komen uit het ontwerp en zijn niet live getest:

- Een nieuw domein geeft Zitadel een nieuwe issuer.
  De setupfase van Zitadel moet dan opnieuw draaien, en `just padc-oidc <omgeving>` ook.
- Open eerst break-glass, want de mesh valt weg.
- Laat in het hubplan de DNS-policy niet weg, want juist die moet wijzigen.
- De VM van Atlantis logt niet vanzelf opnieuw in op de mesh, en een nieuwe loginserver vervangt de VM van de mesh-router.
- De webhook-URL's van de Apps en de redirect-URI's bij de identity provider wijzigen mee.
- De hubsleutel houdt rechten op de oude zones.
  Zonder die rechten leest de provider een oud record als verdwenen, en dan weigert de planbewaking.
- De oude zones en redirect-URI's blijven staan tot alle controles slagen.
  Terug gaat in omgekeerde volgorde.

## Metingen op dev

Alle metingen zijn van december 2026.
De omgeving van de metingen voor #131 staat in [PR #267](https://github.com/ceferonl/polder/pull/267).
Daar is de chart eerst nieuw geïnstalleerd en daarna op hetzelfde cluster bijgewerkt, met chart `0.1.0-rc.5` en Kubernetes 1.35.11.
De PR zegt niet welke meting voor of na de upgrade viel.
"Niet vastgelegd" betekent dat het verslag niet zegt of het een nieuwe installatie of een upgrade was.

### 23 december: netwerk en ingang

| Onderwerp | Installatie | Uitkomst |
|---|---|---|
| Kubernetes-API ([#124](https://github.com/ceferonl/polder/issues/124)) | nieuw, Kubernetes 1.35.11 | De API blijft publiek en krijgt geen privé-endpoint. Van buiten de IP-restrictie faalt TLS. Het adres van de gateway is genoeg om de nodes `Ready` te krijgen. |
| Load balancer ([#131](https://github.com/ceferonl/polder/issues/131)) | nieuw en daarna upgrade, Kubernetes 1.35.11 | Met `disable_public_networking` maakt het cluster alleen interne load balancers. De annotatie `load-balancer-id` geeft `internal Service cannot share a load balancer`, ook met de interne annotatie op `"false"`. |
| Nodewissel (#131) | nieuw en daarna upgrade, Kubernetes 1.35.11 | Een nieuwe node krijgt pas verkeer na een apply. De health monitor haalt een verdwenen node er vanzelf uit. |
| Clientadres (#131) | nieuw en daarna upgrade, Kubernetes 1.35.11 | PROXY v2 met `externalTrafficPolicy: Local` bewaart het adres van de client. Met `Cluster` toonde een deel van het verkeer het adres van een pod. Traefik negeert de header van een pod. |
| Postgres (#131) | nieuw en daarna upgrade, Kubernetes 1.35.11 | De beheerder van de managed Postgres kan rollen en databases maken. |
| external-dns (#131) | nieuw en daarna upgrade, Kubernetes 1.35.11 | Werkt met een OAuth2-client en vraagt ook de actie `soa/get`. |
| Certificaten (#131) | nieuw en daarna upgrade, Kubernetes 1.35.11 | Zonder DNS-record mislukt de aanvraag. Let's Encrypt weigert na vijf fouten per host per uur. Dev kreeg de certificaten na een herstart van Traefik. |

Dat na een MKS-upgrade alle leden op `ERROR` staan tot de volgende apply, is afgeleid en niet live getest.
Of een nieuwe omgeving haar certificaten zonder herstart van Traefik krijgt, is ook niet getest.

### 23 december: secrets en mesh

| Onderwerp | Installatie | Uitkomst |
|---|---|---|
| Secret Manager ([#183](https://github.com/ceferonl/polder/issues/183)) | niet vastgelegd | De twee sets IAM-acties en `%2F` in een pad. `ca\.crt` werkt als `property`, en `ca.crt` meldt een ontbrekend veld. |
| Van resource naar recept ([#229](https://github.com/ceferonl/polder/issues/229)) | upgrade, OpenTofu 1.13.13 | `0 added, 0 changed, 0 destroyed, 5 forgotten`, en daarna `No changes`. Een gelijk getal geeft geen nieuwe versie. |
| Headscale en router ([#192](https://github.com/ceferonl/polder/issues/192)) | nieuwe VM's op een bestaande state, Headscale 0.29.9 en Tailscale 1.106.6 | TLS-ALPN-01 gaf bij de eerste start een certificaat. De lookups van image en flavor werken, en een secret met een lijst is aan te maken. |

OVHcloud host een losse DNS-zone voor een subdomein, ook als het domein erboven elders staat.
Het nam de zones op 22 december aan, en de catalogus gaf prijs 0.

Dat Headscale `extra_records_path` zonder herstart opnieuw leest, is offline getest (#125).

### 24 december: afbreken en opnieuw opbouwen

[#230](https://github.com/ceferonl/polder/issues/230) brak dev af met het apply-account en bouwde haar op als nieuwe installatie, met Kubernetes 1.35.11.

- 25 paden in Secret Manager hadden voor en na het afbreken dezelfde versie, ook de Zitadel-masterkey.
- `just padc-secrets dev` gaf na de herbouw alleen de vijf gewijzigde paden uit OpenTofu een nieuwe versie.
  Een update via de API werkt dus, ook met een getal als waarde.
- Een update van een lijst is niet getoond, omdat de mesh-routes gelijk bleven.
- De apply in twee passen werkte op een lege omgeving.
- De eerste synchronisatie stopte na 900 seconden op de HelmRelease `srdp`.
  De tweede slaagde na 30 seconden.
- De verwijdering van Flux liep in de tijdslimiet door finalizers.
  De volgorde onder *Afbreken* lost dat nu op.
- Het subnet gaf een 409 `ResourceInUse` door een onbekende interface.
  Een geforceerde verwijdering via de API loste dat op, en de oorzaak is niet bekend.
- Zonder cluster faalt elk plan op `data.kubernetes_nodes.all`.
  De uitweg staat in [Destroy through Atlantis](../06-deployment.md#destroy-through-atlantis).

### 24 december: operatorroute

[#236](https://github.com/ceferonl/polder/issues/236) was een upgrade, met Kubernetes 1.35.11.

- Cilium handhaaft een gewone NetworkPolicy ook op verkeer via een NodePort.
  De private NodePort gaf een time-out, en de publieke op dezelfde node antwoordde.
- De probes van de kubelet hebben geen eigen regel nodig.
- `allowed_cidrs` werkt op een load balancer zonder Floating IP.
- De 16 IAM-acties zijn genoeg om de load balancer te maken en te lezen, en om leden te maken en te verwijderen.
  Wijzigen en verwijderen van de load balancer en de listener is niet live getest.
- Het wildcardcertificaat kwam via DNS-01.
- Na een nodewissel werkt de operatorroute pas na beide recepten.
- De resolver van een `tailscaled` in userspace gaf het extra DNS-record, en zijn SOCKS5-poort niet.

### 25 december: OpenMetadata

De controle na de merge van [#117](https://github.com/ceferonl/polder/issues/117) mat een nieuwe installatie van OpenMetadata 2.1.2 en OpenSearch 3.4.0.
Dev draaide Kubernetes 1.35.11 en chart `0.1.0-rc.5`.
Een upgrade is niet getest.

- De catalogus bevatte alle 19 tabellen, met zes lineage-relaties naar de platinum-tabel.
- Na het verwijderen van het volume van de index was de index leeg.
  De job uit `cron-reindex` herstelde 74 indexen met 356 documenten, en de controle slaagde weer.
- Een pod zonder toegestaan label kreeg een time-out op poort 9200 en 8585.
  Met het juiste label werkte de verbinding.
- Een token dat met de sleutel uit het image was ondertekend, gaf een 401.
  Een echt token gaf een 200.
- Met OpenMetadata uit bleef de keten slagen, en alleen de sensor van OpenMetadata faalde.
- Op het publieke adres gaf de host van OpenMetadata een 404.
