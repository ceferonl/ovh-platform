# Pad C: productie-inrichting op OVHcloud (ontwerp)

*Ontwerp voor milestone 1, "Pad C: productie-inrichting op OVHcloud", 22 december 2026.
Bouwt voort op pad B (`docs/specs/2026-12-21-issue-55-ovhcloud-deployment-design.md`, ADR 0020) en neemt de bedoeling van ADR 0019 over.*

## Kern

- **Doel:** het dataplatform (bron, lakehouse en API op Gold) draait in drie omgevingen op OVHcloud, elk in een eigen netwerk, met beheer alleen over een privé-pad en SRDP zelf via Flux uit git.
- **Waarom:** pad B is bewust één publieke omgeving voor de demo. Zodra de HHs echte data of een publieke URL wil, is een inrichting nodig met grenzen per omgeving, managed state en een gecontroleerde weg voor wijzigingen. Pad D (#104) bouwt zijn integratieclusters op dezelfde netwerk- en Flux-opzet.
- **Cluster:** OVHcloud Managed Kubernetes Service (MKS) op het plan `standard`, met private nodes. De SecNumCloud-toets (§1) laat zien dat MKS buiten de kwalificatie valt, en dat is voor pad C aanvaardbaar.
- **Indeling:** een hub-project plus één Public Cloud-project per omgeving (dev, stage, prod), elk met een eigen vRack, state en serviceaccount.
- **Beheerpad:** een Headscale-mesh met een mesh-router per omgeving, en een tweede Traefik voor de operator-routes.
- **Infrastructuurwijzigingen:** Atlantis op een VM in het hub-project.
- **Upstream:** pad C wacht niet op een multi-cloud-laag van upstream SRDP.
- **Pad B blijft:** de bestaande stack in `deploy/opentofu/ovhcloud/` blijft de goedkope demo-route. Pad C komt ernaast.
- **Workloads:** pad C draait de SRDP-chart plus de HHs-onderdelen `hr-source`, `hhs-hr` en de OEAPI-API. Ze komen uit een eigen release van deze repo.
- **Domein:** prod, stage en dev draaien naast elkaar op `prod.hhs.platform.cefero.nl`, `stage.hhs.platform.cefero.nl` en `dev.hhs.platform.cefero.nl`. De zone `platform.cefero.nl` en een gedelegeerde zone per omgeving staan bij OVHcloud *(uitkomst #123)*.
- **Goedkeuring:** de agent plant, past toe en merget ook prod zelf (besluit van de maintainer, 2026-12-23, #133). #178 zet de goedkeuring van prod later terug.
- **Kosten:** dev blijft draaien. Stage en prod gaan na hun verificatie weer weg en komen met dezelfde stappen terug.

## 1. SecNumCloud-toets

De milestone vraagt deze toets eerst, omdat een ander cluster dan MKS de hele OpenTofu-laag zou veranderen.

### Uitkomst per dienst

Stand op 22 december 2026, uit secundaire bronnen en de productpagina's van OVHcloud.
De kwalificatielijst van ANSSI zelf gaf bij het uitlezen een lege pagina en is dus niet gecontroleerd.

| Dienst die pad C gebruikt | SecNumCloud | Bron |
|---|---|---|
| Managed Kubernetes Service (MKS) | Niet gekwalificeerd. Op SNC Cloud Platform staat managed Kubernetes op "coming soon" | [Qovery](https://www.qovery.com/blog/numspot-ovhcloud-scaleway-secnumcloud-sovereign-cloud-comparison), [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/) |
| Public Cloud Databases (PostgreSQL) | Niet gekwalificeerd, "coming soon" op SNC Cloud Platform | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/) |
| Object Storage | Beschikbaar op SNC Cloud Platform. De Public Cloud-variant die pad B gebruikt valt erbuiten | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/) |
| vRack, Gateway, Load Balancer | Netwerkdiensten staan op "coming soon" op SNC Cloud Platform | [OVHcloud SNC](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/) |
| Secret Manager (OKMS), Managed Private Registry | Geen SecNumCloud-status gevonden | Idem |
| Instances (voor Headscale, routers, Atlantis) | Gewone Public Cloud-instances vallen erbuiten | Idem |

De gekwalificeerde OVHcloud-diensten zijn Bare Metal Pod, Hosted Private Cloud (VMware) en, sinds september 2026, SNC Cloud Platform ([OVHcloud Q3 FY26](https://www.ovhcloud.com/en-gb/lp/quarterly-product-update-q3-fy26/), [Bare Metal Pod](https://www.ovhcloud.com/en/bare-metal/secnumcloud/)).
De bronnen spreken elkaar tegen over SNC Cloud Platform: OVHcloud noemt het gekwalificeerd, en Qovery (oktober 2026) ziet het nog als "en cours" in de ANSSI-catalogus.
SNC Cloud Platform bestel je via sales.

### Gevolg voor pad C

Een gekwalificeerde clusterlaag kan vandaag alleen met een eigen Kubernetes-distributie op SNC-instances of Bare Metal Pod.
Dat botst met de no-go "geen eigen Kubernetes-distributie" en voegt etcd-beheer, upgrades en een salestraject toe.
SecNumCloud is een Frans kader, en de onderzoeksnotitie noemt het DICTU Toetsingsinstrument als het kader voor de HHs (`docs/research/2026-12-20-eu-soevereiniteit-srdp-tooling.md:328-342`).
Pad C draait op synthetische data.

Daarom kiest de maintainer MKS.
De ADR van pad C legt vast dat SecNumCloud geen eis is zolang er synthetische data draait, en dat de clusterlaag een eigen OpenTofu-module is.
Wordt managed Kubernetes op SNC Cloud Platform gekwalificeerd, of besluit de HHs tot echte data, dan wisselt alleen die module en de regio.
De ADR vult daarnaast de vijftien DICTU-criteria in voor de diensten uit de tabel hierboven, zoals de onderzoeksnotitie vraagt (`docs/research/2026-12-20-eu-soevereiniteit-srdp-tooling.md:379-390`).

## 2. Beslissingen

| # | Beslissing | Waarom |
|---|---|---|
| C1 | MKS op plan `standard` met `disable_public_networking = true`, private nodes in een vRack-subnet en een eigen `ovh_cloud_gateway` per omgeving | Maintainer-besluit na §1. `disable_public_networking` en `use_user_gateway` bestaan alleen op `standard` (Context7, `/ovh/terraform-provider-ovh`, `docs/resources/cloud_project_kube.md`). Pad B draait `free` (`deploy/opentofu/ovhcloud/variables.tf`, `kube_plan`). Met `disable_public_networking` maakt MKS alleen interne load balancers, en de vlag ligt vast na het aanmaken. C1 blijft staan, en OpenTofu maakt daarom per omgeving zelf een publieke load balancer met Floating IP (§3.2, §7) *(uitkomst #131)* |
| C2 | Een hub-project plus één Public Cloud-project per omgeving, elk met een eigen vRack, state-bucket, serviceaccount en budgetalert | Maintainer-besluit A1. Een project per omgeving geeft de grens van ADR 0006 voor IAM, netwerk en facturering. Eén project met drie VLAN's laat een dev-sleutel prod wijzigen |
| C3 | Pad C staat naast pad B, in `deploy/opentofu/ovhcloud/pad-c/` met modules en een root per `hub/` en `envs/<env>/` | Maintainer-besluit B1. De DoD vraagt pad C naast pad B in `docs/06-deployment.md` |
| C4 | Headscale-mesh in het hub-project, een mesh-router zonder publiek IP per omgeving | Maintainer-besluit. OVHcloud heeft geen client-VPN, en de Site-to-Site IPsec-dienst is alpha in alleen GRA7 ([OVHcloud](https://docs.ovhcloud.com/en/guides/public-cloud/network-services/site-to-site-vpn-getting-started)). De router belt uit, dus een omgeving houdt nul inkomende paden voor beheer |
| C5 | Atlantis op een VM in het hub-project, met een plan- en een apply-sleutel per omgeving en een eigen VM voor prod. Elke Atlantis-server heeft een eigen config, statusnaam en commandonaam (§5.3) | Maintainer-besluit. OVHcloud IAM kent alleen SAML-federatie voor mensen en geen OIDC voor workloads ([OVHcloud IAM](https://corporate.ovhcloud.com/en/newsroom/news/identity-and-access-management/)). Een GitHub-hosted runner zou dan een langlevende sleutel in een publieke repo nodig hebben. De splitsing in een plan- en een apply-sleutel van OVHcloud houdt op de Atlantis-VM stand door aparte gebruikers per omgeving (#254). Een `plan` leest wel de state van zijn omgeving, met de admin-kubeconfig van het cluster (§5.3) |
| C6 | Managed PostgreSQL van OVHcloud per omgeving, alleen op het vRack | Milestone. ADR 0013 laat een externe Postgres toe met TLS en een rol per app (`docs/adr/0013-platform-state-and-network-needs.md:31-40`) |
| C7 | External Secrets Operator met de native OVHcloud-provider op Secret Manager (OKMS). ESO gaat van `0.10.4` naar minstens `2.3.0` | De native provider bestaat vanaf ESO 2.3.0 ([OVHcloud](https://blog.ovhcloud.com/en/posts/discover-the-external-secret-operator-eso-ovhcloud-provider-to-manage-your-kubernetes-secrets/)). `platform/base` pint nu `0.10.4` (`deploy/gitops/platform/base/helmrelease.yaml`) |
| C8 | SRDP als HelmRelease in `deploy/gitops/srdp/base/`, naast `platform/`, met waarden per leaf | Maintainer-besluit "niet wachten". Upstream #38 is gesloten als not planned, en de opvolger upstream #86 is een open spike zonder code. De maintainer van upstream stelde deze plek zelf voor in een reactie op upstream #38 |
| C9 | Een tweede Traefik voor de operator-routes, zoals deel 2 van ADR 0019 | Een route blijft dan privé tenzij hij publiek wil zijn, en de publieke Traefik kent de operator-routes niet |
| C10 | De leaf van pad B heet `clusters/ovhcloud/demo`. Pad C gebruikt `clusters/ovhcloud/{dev,stage,prod}` | Eigen keuze van de ontwerper. Pad B is een demo, en de naam `prod` botst met de prod-omgeving van pad C. De hernoeming komt na de merge van PR #118 en raakt `deploy/opentofu/ovhcloud/flux.tf`, `tests/deploy/test_ovhcloud.py`, `deploy/gitops/README.md`, `docs/06-deployment.md`, `docs/10-kubernetes-primer.md`, ADR 0020 en `DEMO-CHANGES.md`. Een draaiend pad B-cluster heeft daarna een nieuwe `just prod-apply` nodig *(eigen keuze na spec-review, r1-f17)* |
| C11 | Een nieuwe ADR, de eerstvolgende vrije (verwacht 0021): "OVHcloud production deployment" | DoD van de milestone. ADR 0020 blijft geldig voor pad B, en ADR 0019 is ontwerpbron |
| C12 | Zone `platform.cefero.nl`, en tot de delegatie bij Antagonist er staat het testdomein `demo-platform.eu` (§7). De maintainer delegeert hem met NS-records bij Antagonist naar OVHcloud, en OpenTofu beheert de zone en één gedelegeerde zone per omgeving *(uitkomst #123)*. De HHs-omgevingen staan naast elkaar onder `hhs.platform.cefero.nl`, ook prod (`prod.hhs.platform.cefero.nl`). Het domein is per omgeving één waarde (`global.domain` in de leaf) | Maintainer-besluit. `platform.cefero.nl` blijft vrij voor een andere klant of een landingspagina. Geen omgeving ligt onder het domein van een andere, dus geen DNS-sleutel van een omgeving raakt de delegatie van een andere. DNS-01 voor `ops.`-namen en een hostnaam voor Headscale werken niet met nip.io. `cefero.nl` staat bij Antagonist (whois van SIDN) |
| C13 | Geen omgeving vraagt een review. De agent plant, past toe en merget dev, stage en prod zelf (besluit van de maintainer, 2026-12-23, #133). #178 zet de review van prod terug | Maintainer-besluit van 2026-12-23, als test voor een latere demo. De drie upstream-namen in `.github/CODEOWNERS` gaan eruit, want ze zijn geen eigenaar van deze kopie, en er komt geen nieuwe eigenaar voor in de plaats |
| C19 | De agent werkt in pad C als GitHub App `srdp-hhs-agent`. Hij opent PR's en geeft Atlantis-commando's met een kortlevend app-token. De private key staat in `~/.config/srdp-hhs/github-app-srdp-hhs-agent.pem` (mode 600) en verlaat de machine van de operator niet. Elke Atlantis-server heeft een eigen App (§5.3) | Maintainer-besluit na spec-review (r1-f2). Met het gh-token van de maintainer staat elke PR op naam van `@CorneeldH`, en GitHub laat een auteur zijn eigen PR niet goedkeuren. De prod-review kon dus nooit slagen |
| C14 | Dev draait door. Stage en prod gaan na de verse-installatieverificatie weg en komen met dezelfde stappen terug. Na het afbreken blijven per omgeving alleen de state-bucket en Secret Manager over. De zones en de delegatie blijven in de hub *(eigen keuze na spec-review, r2-f1)*. De Atlantis-VM van prod wordt dan geshelved. Elk project krijgt een budgetalert | Maintainer-besluit. Drie omgevingen kosten drie keer geld (risico in de milestone). Stage en prod kosten geld zolang ze draaien. Bij een verificatie is dat enkele uren tot dagen |
| C15 | Pad C draait ook `hr-source`, de code location `hhs-hr` en de OEAPI-API (`srdp-hhs-api`). De bron `hr-source` wordt een database op de managed Postgres van de omgeving, met een eigen rol en Secret *(eigen keuze na spec-review, r1-f15)* | Keuze van de ontwerper, uit de milestone: "bron, lakehouse en API op Gold". Die onderdelen staan nu alleen in `deploy/docker/docker-compose.hhs.yml`, en pad B liet `hhs-hr` buiten de chart (`docs/specs/2026-12-21-issue-55-ovhcloud-deployment-design.md`, §4.5). In Compose is `hr-source` een eigen Postgres-container (`deploy/docker/docker-compose.hhs.yml:16-27`) |
| C16 | Deze repo publiceert de chart als OCI en de eigen images naar `ghcr.io/ceferonl`, onder één release-tag. Een leaf pint die tag | Keuze van de ontwerper. De repo heeft geen releases (alleen de tag `srdp-base-5512ad0`), en `.github/workflows/images.yml` pusht naar `ghcr.io/srdp-hub`, waar deze repo niet bij kan. Pad C wijzigt de chart (§6.3), dus de upstream-chart volstaat niet |
| C17 | `srdp-setup` maakt alle databases en rollen op de managed Postgres, ook die van `hr-source` en de Gold-ODS van #96. De leaf zet ze in `setup.databases`. OpenTofu maakt alleen de instantie en de admin-gebruiker *(eigen keuze na spec-review, r1-f6)* | Uit de milestone. `srdp-setup` doet dit al voor kind en Compose (`src/srdp/setup/bootstrap.py:86-98`), dus er komt geen tweede pad. Het schema van de Gold-ODS blijft bij #96 |
| C18 | Een operator past de root `hub/` lokaal toe. Atlantis plant en past alleen `envs/*` toe | Keuze van de ontwerper. Atlantis draait in de hub, en een mislukte apply van zijn eigen VM zou het pad voor herstel wegnemen |

## 3. Indeling bij OVHcloud

### 3.1 Projecten

| Project | Inhoud |
|---|---|
| `srdp-hhs-hub` | Headscale-VM, Atlantis-VM voor dev en stage, Atlantis-VM voor prod, en de state-bucket van de hub |
| `srdp-hhs-dev` | vRack, privé-netwerk, gateway, MKS, managed Postgres, Object Storage, Secret Manager, mesh-router |
| `srdp-hhs-stage` | Idem |
| `srdp-hhs-prod` | Idem |

Voor dev geldt een tijdelijke uitzondering ([ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md)).
Het project `srdp-hhs-demo` hangt in de vRack van dev, en draagt het integratiecluster en de load balancer van de tweede Traefik.
Stage en prod houden één project per omgeving *(besluit van 2026-12-23, #273)*.

Een project is een bestelstap in de console.
De maintainer maakt de projecten aan, net als in #66.
Elk project krijgt een budgetalert voordat er iets wordt geprovisiond.

De hub en de omgevingen zijn niet gekoppeld via vRack.
Een omgeving bereikt Headscale en Atlantis op hun publieke adres, via haar gateway.
Dat volgt ADR 0019: een gekoppelde hub zou een netwerkpad naar elke omgeving zijn.

### 3.2 Netwerk per omgeving

- Alle drie de roots draaien in MKS-regio `RBX-A`, want MKS Standard bestaat niet in GRA11. Het state-bucket van de bootstrap staat in `GRA` (de standaard van de bootstrap) en het DuckLake-bucket staat in `RBX`.
- Dev gebruikt de vRack die het project al had. De access-root bestelt geen vRack. De eerste apply van de root `envs/dev` importeerde de bestaande koppeling eenmalig, en de netwerkmodule bevat zelf geen import.
- Een vRack met één privé-netwerk en één subnet. Het subnet ontwijkt `10.2.0.0/16` en `10.3.0.0/16`, want MKS gebruikt die intern ([OVHcloud](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-kubernetes/using-vrack)). De ranges van de omgevingen overlappen niet, zodat een latere koppeling kan.
- Een `ovh_cloud_gateway` met `external_gateway.enabled = true` geeft NAT en één vast uitgaand IP.
- MKS gebruikt `private_network_configuration.use_user_gateway = true` met die gateway. Alle nodes gaan dan via het gateway-IP naar buiten.
- Geen node heeft een publiek IP.
- De publieke load balancer van de publieke Traefik is het enige inkomende pad voor eindgebruikers.
  OpenTofu maakt hem per omgeving in de module `pad-c/modules/public-lb`, met een eigen Floating IP en een VIP op het subnet.
  De leden zijn de nodes op de NodePorts 30080 en 30443 van de publieke Traefik *(uitkomst #131)*.
- Alleen het subnet bereikt de NodePorts.
  De nodes hebben geen publiek adres, en het Floating IP en het gateway-IP geven geen antwoord op 30080 en 30443 (2026-12-23, dev) *(uitkomst #131)*.
- De privé load balancer van de tweede Traefik staat alleen op het subnet.

### 3.3 De Kubernetes-API

MKS documenteert geen privé API-endpoint.
`ovh_cloud_project_kube_iprestrictions` beperkt wel wie de API bereikt.

- De restrictie noemt het gateway-IP van de omgeving, het publieke IP van de Atlantis-VM die de omgeving bedient, en één break-glass-`/32`.
- Een operator op de mesh bereikt de API via de mesh-router, en die gaat via de gateway naar buiten. Daardoor dekt het gateway-IP alle operators.
- Atlantis bereikt de API rechtstreeks vanaf zijn eigen IP. Zo werkt de eerste apply van een nieuwe omgeving ook voordat haar mesh-router bestaat *(eigen keuze na spec-review, r1-f9)*.
- In dev blijft de break-glass-`/32` staan. In stage en prod staat hij er alleen in zolang hij in gebruik is.
- Een validatie in de module weigert `0.0.0.0/0` en elke prefix korter dan `/24`.

De DoD-regel "de API-server heeft geen publiek endpoint" wordt zo: de API accepteert alleen verkeer van het gateway-IP en de break-glass-`/32`.
Het eerste bouwissue (§8, C-net) zoekt uit of MKS `standard` met `disable_public_networking` de API toch alleen privé aanbiedt, en legt de uitkomst vast in de ADR.
De uitkomst staat in §12: de API blijft publiek en de restrictie is de enige netwerkbescherming.
Dezelfde vlag geldt voor load balancers.
De cloud controller van MKS maakt dan alleen interne load balancers, dus de publieke ingang komt uit OpenTofu (§3.2, §7) *(uitkomst #131)*.

## 4. OpenTofu

### 4.1 Mappen

```
deploy/opentofu/ovhcloud/pad-c/
  modules/
    network/       vRack-koppeling, privé-netwerk, subnet, gateway
    cluster/       MKS standard, nodepool, API-IP-restrictie
    postgres/      managed PostgreSQL op het subnet, admin-gebruiker
    storage/       DuckLake-bucket, writer- en reader-gebruiker, alleen nog op dev tot de bucketwissel van #388
    storage-per-service/  lake-bucket met een eigen eigenaar, en een S3-gebruiker per dienst (#388)
    secrets/       schrijft outputs en externe secrets naar Secret Manager
    mesh-router/   VM op het subnet, zonder publiek IP
    flux/          flux2 en flux2-sync, zoals deploy/opentofu/ovhcloud/flux.tf
  hub/             Headscale-VM en Atlantis-VM's, met nftables op de VM
  envs/
    dev/           roept de modules aan met de waarden van dev
    stage/
    prod/
```

Elke root heeft een eigen state-key in de state-bucket van zijn project.
De bootstrap van pad B (`deploy/opentofu/ovhcloud/bootstrap/`) maakt die buckets.
De hub heeft voorlopig lokale state in `~/.config/srdp-hhs/ovhcloud-padc-hub.tfstate`, tot de bootstrap per project bestaat.
Het recept geeft elk project een eigen lokaal state-bestand, `~/.config/srdp-hhs/ovhcloud-bootstrap-<project>.tfstate`.
Met het vaste pad van nu (`Justfile`, recept `prod-bootstrap`) zou een tweede project de state-gebruiker en de bucket van pad B vervangen *(eigen keuze na spec-review, r1-f16)*.

`envs/dev`, `envs/stage` en `envs/prod` verschillen alleen in hun waarden: subnet-range, nodepool-grootte, Postgres-plan en de leaf voor Flux.

### 4.2 Secrets en outputs

OpenTofu geeft deze waarden als gevoelige output `okms_secrets` van `envs/<env>`, een map van pad naar data *(uitkomst #229)*:

- de admin-gegevens van managed Postgres,
- de S3-sleutels van DuckLake (writer en reader), alleen nog op dev tot de bucketwissel van #388,
- de niet-geheime outputs die de chart nodig heeft, zoals de Postgres-host en de bucketnamen,
- `mesh/routes`, alleen als `mesh_router` aan staat.

De S3-sleutels per dienst staan in een eigen gevoelige output `lake_service_secrets`, met zes paden `srdp/srdp-ducklake-s3-<dienst>` *(uitkomst #388)*.
De sleutel van de eigenaar van de bucket gaat niet naar Secret Manager.

`just padc-secrets <env>` leest beide outputs met het plan-account en schrijft de paden met het apply-account.
OpenTofu schrijft ze zelf niet, want `ovh_okms_secret` kent geen import en weigert een bestaand pad.
Het apply-account houdt zo geen delete-recht.

ESO leest Secret Manager met een token dat OpenTofu als Kubernetes-Secret in de namespace `external-secrets` zet.
Dat is de enige plek waar OpenTofu in het cluster schrijft, naast Flux.
Een ExternalSecret in de leaf maakt er de Secrets met de vaste namen uit `deploy/secrets.toml` van.

De overige secrets uit `deploy/secrets.toml` maakt niemand in het cluster.
`srdp-setup` leest ze alleen (`deploy/kubernetes/srdp-chart/templates/setup-job.yaml`), en in kind maakt `just local-secrets` ze (`src/srdp/setup/local_secrets.py:1-8`).
Pad C krijgt daarom een recept `just padc-secrets <env>`.
Het maakt elke secret uit `deploy/secrets.toml` met het formaat dat daar staat, en zet hem in Secret Manager van de omgeving.
Het schrijft ook de paden uit de output `okms_secrets`.
Het slaat twee groepen over *(eigen keuze na spec-review, r2-f3)*:

- `srdp-garage`, want pad C gebruikt Object Storage van OVHcloud en geen Garage,
- `srdp-oauth2-proxy/client-id` en `client-secret`, want die vult het OIDC-recept (§6.4).

Een gegenereerde waarde die al bestaat, vervangt het niet, zodat een herbouwde omgeving dezelfde Zitadel-masterkey en rolwachtwoorden houdt.
Een pad uit `okms_secrets` met andere data krijgt een nieuwe versie met de volledige data, en een gelijk pad blijft ongemoeid.
Zonder de output stopt het voordat het iets schrijft, dus het recept draait na de eerste apply.
De secrets met formaat `placeholder` (de OIDC-client) vult het recept uit §6.4.
Het recept zet ook de DNS-sleutel van de omgeving (§7) in Secret Manager.
Die waarde overschrijft het wel, want de hub is de bron van de sleutel *(uitkomst #123)*.
Er is geen `PushSecret` nodig *(eigen keuze na spec-review, r1-f1)*.

Elke state-bucket bevat daardoor gegenereerde wachtwoorden en de kubeconfig.
De buckets zijn privé, versioned, en alleen leesbaar voor de serviceaccounts van dat project.

### 4.3 Provider-toegang

Elk project krijgt twee serviceaccounts met een IAM-policy op alleen dat project.

- Plan: lezen, en schrijven op de lock in de state-bucket.
- Apply: wijzigen.

Afwijking (besluit 3a op #124, 2026-12-22): het plan-account houdt `publicCloudProject:apiovh:user/s3Credentials/secret/display`.
Dat is nodig voor de refresh van `ovh_cloud_project_user_s3_credential`.
Het account kan daardoor de S3-sleutel van de state-gebruiker lezen en dus de state schrijven.
De demo accepteert dit, want de data is synthetisch.

Atlantis houdt de sleutels van dev en stage op de ene VM en die van prod op de andere.
Op de VM staan ze per omgeving in `/etc/padc/<env>/`, in een bestand voor de plan-gebruiker en een bestand voor de apply-gebruiker (`padc-<env>-plan` en `padc-<env>-apply`).
`atlantis` zelf leest ze niet (§5.3, #254).
De sleutels van de operator voor een lokale break-glass-apply staan in `~/.config/srdp-hhs/ovhcloud-<env>.secrets` (mode 600), zoals `AGENTS.md` voorschrijft.

## 5. Hub: Headscale en Atlantis

### 5.1 Headscale

- Eén VM in het hub-project met een publiek IP, de hostnaam `mesh.hhs.platform.cefero.nl`, een Let's Encrypt-certificaat via TLS-ALPN-01 *(uitkomst #125, eigen keuze)*, de ingebouwde DERP-relay met STUN op UDP 3478, en SQLite.
- De ACL weigert standaard alles. Operators bereiken per omgeving de subnet-range en het API-adres op poort 443. Operators bereiken ook `tag:atlantis-<server>` op poort 4141 (#338).
- `tagOwners` en `autoApprovers.routes` koppelen `tag:router-<env>` aan die routes.
- MagicDNS staat aan. `extra_records_path` wijst naar een bestand met één record per operator-hostnaam, zoals `dagster.ops.dev.hhs.platform.cefero.nl`, naar het vaste privé-IP van de load balancer van die omgeving (§7). `extra_records` neemt volledige namen en geen wildcards *(eigen keuze na spec-review, r1-f11)*.
- Zitadel speelt geen rol in het aanmelden, zodat beheer werkt als het cluster stuk is (ADR 0015).
- Het certificaat komt van de ingebouwde ACME van Headscale met `tls_letsencrypt_challenge_type: TLS-ALPN-01` *(uitkomst #125)*. Headscale staat toch open voor iedereen op 443, en dit werkt zonder sleutel. DNS-01 vraagt een sleutel op de bovenste zone, en die sleutel kan de NS-delegaties wijzigen, die alleen de operator van de hub beheert (§7). Een gekaapte hub-VM kon dan de publieke namen van elke omgeving omleiden.

Sleutels *(eigen keuze na spec-review, r1-f9)*:

- Elke operator krijgt een eigen pre-auth-key die verloopt. De operator die de hub toepast, maakt die keys aan.
- De pre-auth-key van de router komt uit het recept `just padc-mesh-key <env>` *(uitkomst #125)*. Headscale maakt de key zelf, en OpenTofu kan dat alleen met een provider van derden. Het recept maakt de herbruikbare key met de tag `tag:router-<env>` via SSH op de hub-VM. De root `hub/` schrijft hem daarna met `ovh_okms_secret` in Secret Manager van het project van die omgeving. De router meldt zich zonder `--advertise-tags`, want Headscale 0.29.9 weigert dat samen met een pre-auth-key. De tag komt uit de key, en `tagOwners` heeft lege eigenaarlijsten, zodat geen gebruiker een node tot router kan taggen.
- De operator die de hub lokaal toepast, heeft daarvoor schrijfrecht op Secret Manager van elke omgeving. De serviceaccounts van een omgeving houden alleen rechten op hun eigen project.
- De root `envs/<env>` leest de key uit Secret Manager van zijn eigen project en geeft hem aan de mesh-router via cloud-init.

### 5.2 Mesh-router per omgeving

- Een kleine VM op het subnet, zonder publiek IP.
- Hij adverteert de subnet-range en het API-adres.
- SNAT blijft aan, zodat het subnet geen route terug naar de mesh nodig heeft.
- De runbook gebruikt `tailscale set --accept-routes --accept-dns`, omdat `tailscale up` niet-genoemde voorkeuren reset.

### 5.3 Atlantis

De regels van ADR 0019, deel 3, gelden met deze afwijkingen.
Goedkeuring, `CODEOWNERS` en review vervallen tot #178 (besluit van 2026-12-23, #133).
Het GitHub-team wordt een allowlist van gebruikers (besluit 3 hieronder), en de workflow van een project volgt uit het repo-bestand van de server (besluit 4).
`allowed_workflows` en de mapcontrole in `padc-run` houden de regel dat een PR de workflow van een omgeving niet kan wisselen.
De belangrijkste regels:

- GitHub stuurt alleen webhooks, ondertekend met een gedeeld secret, en houdt geen OVHcloud-sleutel.
- De firewall op de VM laat alleen poort 443 toe, vanaf de webhook-ranges die GitHub publiceert. Het certificaat komt daarom via DNS-01 *(eigen keuze na spec-review, r1-f19)*.
- Er zijn twee Atlantis-servers. Elke server heeft een eigen repo-config (besluit 4 hieronder) die alleen zijn eigen projecten noemt: `envs/dev` en `envs/stage` op de ene, `envs/prod` op de andere. Ze hebben ook een eigen commandonaam (`atlantis` en `atlantis-prod`) en een eigen statusnaam, zodat een PR die `modules/` raakt geen dubbele plan of apply start *(eigen keuze na spec-review, r1-f8)*.
  Atlantis accepteert op elke server ook het voorvoegsel `run` en `@<gebruiker>`.
  Met een App per server bereikt `@<app>` alleen die ene server.
  De agent gebruikt toch alleen `atlantis` en `atlantis-prod`.
- Elke server meldt zich aan als zijn eigen GitHub App, `srdp-hhs-atlantis-nonprod` of `srdp-hhs-atlantis-prod`.
  Elke App krijgt een eigen webhook-URL naar zijn server en een eigen secret.
  Repo-webhooks vervallen.
  De Apps staan niet op de allowlist, dus een App van Atlantis kan geen commando geven aan een van beide servers.
  De rechten en webhook-events van de Apps staan in `docs/06-deployment.md`.
  #237 maakt de Apps aan en installeert ze (#254).
- Een reverse proxy laat alleen het webhook-pad door. De firewall op de VM laat poort 4141 alleen toe op `tailscale0`, en Traefik stuurt alleen `POST /events` door. Toegang tot de UI loopt over de mesh (#338): de VM zit als `atlantis-<server>` in de mesh, en operators openen `http://atlantis-<server>.nodes.mesh.internal:4141` (besluit 5 van #133, 2026-12-23). De link naar de UI in de PR-comments van Atlantis wijst naar de publieke naam en geeft daar 404.
- De hostnamen liggen in de zone van de omgeving, `atlantis.dev.hhs.<parent_zone>` voor `nonprod` en `atlantis.prod.hhs.<parent_zone>` voor `prod`. De DNS-01-sleutel van een server mag dan alleen records in die ene zone wijzigen, want een sleutel op de bovenste zone kan de NS-delegaties wijzigen. Elke server houdt al de apply-sleutels van die omgeving, dus de DNS-sleutel geeft geen extra macht (besluit 2 van #133, 2026-12-23).
- De server-side config van Atlantis kent geen `projects`. Elke server zet daarom `repo_config_file` op zijn eigen bestand in de repo (`deploy/opentofu/ovhcloud/pad-c/atlantis-nonprod.yaml` of `atlantis-prod.yaml`). `allowed_workflows` staat alleen op de workflows van de eigen omgevingen en `allow_custom_workflows` is `false`. `allowed_workflows` en de mapcontrole in `padc-run` houden een PR tegen die de workflow van een omgeving wisselt (besluit 4 van #133, 2026-12-23).
  De code van een PR draait tijdens `plan` als `padc-<env>-plan` en tijdens `apply` als `padc-<env>-apply`.
  `padc-run` stuurt alleen de map `pad-c/` zonder `.git` als tar naar `padc-tofu`.
  `atlantis` leest `plan.secrets`, `apply.secrets` en `backend.hcl` niet.
  De plan- en de apply-gebruiker lezen de pem, `atlantis.env` en `.git-credentials` niet.
  Wat blijft en wat de scheiding niet beschermt, staat in §5 van `docs/specs/2026-12-23-issue-254-atlantis-sleutelscheiding-design.md`.
  Apply-code leest de apply-sleutel van haar eigen omgeving, en het plan-account kan de state schrijven (besluit 3a op #124).
  Plan-code leest de admin-kubeconfig in de state van haar omgeving, ook op prod.
  Wie het proces `atlantis` overneemt, kan via sudo een apply starten in de omgevingen van die server.
  #237 zet de schakelaar aan en toont de grens live.
- Voor elk project, ook `envs/prod`, vraagt Atlantis alleen `mergeable`, door het besluit van de maintainer van 2026-12-23 (#133). #178 zet `approved` voor prod terug.
- `CODEOWNERS` noemt geen eigenaar, door het besluit van de maintainer van 2026-12-23 (#133). #178 zet de eigenaar van de prod-paden terug.
- De regel `* @dkapitan @thomasstart @yannick-vinkesteijn` gaat uit `.github/CODEOWNERS`, omdat deze kopie geen upstream-eigenaar heeft.
- Branch protection op `main` vraagt groene checks en geen review, door het besluit van de maintainer van 2026-12-23 (#133). #178 zet de review terug. De agent merget elke PR zelf.
- Atlantis negeert PR's uit forks (`allow-fork-prs: false`). Alleen gebruikers op een allowlist mogen Atlantis-commando's geven. De bot `srdp-hhs-agent[bot]` kan geen lid van een team zijn, dus de server-side config gebruikt `team_authz` met een script dat `USER_NAME` toetst aan `var.atlantis_command_users` (standaard `srdp-hhs-agent[bot]` en `CorneeldH`). Atlantis keurt goed bij exit 0 als de laatste regel `pass` is (besluit 3 van #133, 2026-12-23).
- Atlantis zet geen volledige plan-uitvoer in een publieke PR-reactie.
- De Atlantis-config noemt alleen `envs/dev`, `envs/stage` en `envs/prod`, zodat een andere PR geen plan start (C18).

Tot Atlantis draait, past een operator dev lokaal toe met `use_lockfile`.
#66 legt vast of Object Storage de conditional writes heeft die dat vraagt.
Stage en prod komen pas als Atlantis draait.

### 5.4 Firewall op de VM

OVHcloud weigert het aanmaken van security groups met `403 Client::Forbidden::SMTPPort25Restricted`.
De maintainer besloot daarom op 2026-12-23 (#192) dat de VM zelf de grens bewaakt.
De groep `default` van OVHcloud laat alles toe, dus nftables is de enige grens.

Elke VM krijgt dezelfde basisruleset uit `pad-c/templates/nftables.conf.tftpl`.
De ruleset vervangt alleen de eigen tabel `inet srdp_firewall`, en gebruikt geen `flush ruleset`, zodat de tabellen van `tailscaled` blijven staan.
De `input`-chain staat op `policy drop`.
De basisregels laten toe:

- verkeer op `lo`;
- pakketten van een bestaande verbinding (conntrack `established` en `related`);
- ICMPv6 Neighbor Discovery;
- DHCPv6 vanaf `fe80::/10`, en DHCP, zodat de VM zijn adres houdt.

Er is geen `forward`-chain.
De mesh-router routeert verkeer van `tailscale0` naar het subnet, en een drop in `forward` zou die routes breken.

De poorten per VM:

- Headscale (`hub/mesh.tf`): TCP 443 en UDP 3478 vanaf `0.0.0.0/0`, en TCP 22 vanaf `operator_ssh_cidr`.
- Atlantis (`hub/atlantis.tf`): TCP 443 vanaf elke range in `github_hook_cidrs`, en TCP 22 vanaf `operator_ssh_cidr`. Poort 4141 staat alleen open op de interface `tailscale0`, en de ACL laat alleen `group:operators` toe.
- Mesh-router (`modules/mesh-router/main.tf`): geen inkomende regel.

Alle bronnen zijn IPv4, want de validaties weigeren IPv6.
Op IPv6 staat dus geen dienstpoort open.

Elke cloud-init schrijft `/etc/nftables.conf` met `defer: true`.
Het schrijven gebeurt dan na de pakketinstallatie, zodat de standaardversie van het Debian-pakket (`policy accept`) het bestand niet overschrijft.
De ene `runcmd` doet `nft -f /etc/nftables.conf`, dan `systemctl enable nftables.service`, en start daarna het installatiescript.
De regels staan dus vóór de dienst.
Een drop-in `nftables.service.d/override.conf` laat `ExecStop` alleen de tabel `srdp_firewall` verwijderen, zodat een herstart of pakketupgrade de tabellen van `tailscaled` niet wist.
Een gewijzigde ruleset laadt de operator met `nft -f /etc/nftables.conf`, want de unit is tot de eerste reboot niet actief en `reload` faalt dan.
Tot de `runcmd` draait, luistert `sshd` al sinds de boot zonder filter.
De cloud-init sluit dat venster zodra de pakketinstallatie klaar is en de `runcmd` start.

De schakelaar `security_groups_enabled` houdt de security groups van OVHcloud in de code, standaard uit.
Staat hij uit, dan is `security_group_ids` `null` en krijgt de VM de groep `default`.
Een lege lijst `[]` zou geen groep betekenen en alle inkomend verkeer weigeren, dus de code gebruikt die waarde nooit.
#281 zet de schakelaar later aan, als OVHcloud de groepen toestaat.

Een latere wijziging van een bereik bereikt de VM niet vanzelf, omdat `ignore_changes = [user_data]` de cloud-init bevriest.
Headscale volgt een nieuwe `operator_ssh_cidr` via `terraform_data.headscale_files`, die de ruleset opnieuw neerzet en laadt, zolang de operator nog via SSH binnenkomt.
De Atlantis-VM's volgen `github_hook_cidrs` en `operator_ssh_cidr` alleen met `tofu apply -replace`.
Valt het IP van de operator al buiten de regel, dan is de rescue-modus van OVHcloud de weg terug.
De KVM-console helpt niet, want deze cloud-inits zetten geen lokaal wachtwoord en Debian vergrendelt dat van `debian`.
In rescue-modus koppelt de operator de systeemschijf, past `/etc/nftables.conf` aan en start de instance weer normaal.
De stappen staan in `docs/11-operator-mesh.md`.

## 6. GitOps

### 6.1 Boom

```
deploy/gitops/
  platform/base/          ESO (>= 2.3.0), namespaces
  srdp/base/              HelmRepository (OCI, ghcr.io/ceferonl) en HelmRelease van de chart
  clusters/ovhcloud/
    demo/                 pad B (was prod)
    dev/                  pad C
    stage/
    prod/
```

Een leaf van pad C heeft twee mappen, elk met een eigen Flux-Kustomization *(eigen keuze na spec-review, r1-f4)*.
Eén Kustomization kan geen ClusterSecretStore toepassen in dezelfde run als de HelmRelease die de CRD's van ESO installeert.

- `infra/` bevat `platform/base`, dus ESO en de namespaces.
- `apps/` heeft `dependsOn: infra` en bevat:
  - `clustersecretstore.yaml` met de `ovh`-provider en de OKMS-endpoint van de regio,
  - `externalsecrets.yaml` met de Secrets uit `deploy/secrets.toml`, de CA van Postgres en één Secret met de chartwaarden uit de OpenTofu-outputs,
  - `srdp/base` met `values.yaml` als patch: de release-tag, het domein, de Postgres-host per subchart en `setup.databases`,
  - de HelmRelease van de tweede Traefik met zijn Ingress voor `dagster.ops.<domain>`,
  - external-dns (§7).

De module `flux` maakt de twee Kustomizations, en de regel "één leaf is één Kustomization" in `deploy/gitops/README.md` wordt "één leaf per cluster".
De HelmRelease leest de OpenTofu-outputs met `valuesFrom` uit het Secret dat ESO maakt.
De HelmRelease van SRDP zet `install.disableWait` en `upgrade.disableWait` op `true`.
`srdp-setup` is een post-install-hook waar de andere pods op wachten, dus wachten op die pods zou vastlopen (`deploy/kubernetes/srdp-chart/templates/setup-job.yaml:7-9`) *(eigen keuze na spec-review, r1-f3)*.

De update van ESO in `platform/base` naar 2.3 of hoger raakt ook de leaf `demo` van pad B.
C-flux test die leaf mee *(eigen keuze na spec-review, r1-f18)*.

### 6.2 Versies en promotie

- Elke leaf pint één release-tag van deze repo (C16). Die tag zet de chart en de images samen.
- Een merge op `main` die de dev-leaf wijzigt, is een deploy naar dev.
- Promotie naar stage en prod is een PR die de bewezen pin en waarden kopieert.
- Prod pint alleen releases. Dev en stage mogen een release candidate pinnen.
- `CODEOWNERS` noemt geen eigenaar tot #178 (besluit van 2026-12-23, #133).

### 6.3 De chart

ADR 0013 noemt een externe Postgres als optie van de chart.
De chart heeft die optie nog niet helemaal: `db-postgresql` staat vast in de waarden van Zitadel, Dagster, Marquez en de wait-containers (`deploy/kubernetes/srdp-chart/values.yaml`, onder meer regels 136, 169, 370, 388, 483 en 589).

Pad C maakt de optie af *(eigen keuze na spec-review, r1-f5, r1-f6, r1-f14)*:

- `zitadel-db.enabled: false` schakelt de subchart uit, en ook `certs-job.yaml` en het clientcertificaat `zitadel-cert`. Die job draait nu altijd en overschrijft `postgres-ca` met een eigen CA (`deploy/kubernetes/srdp-chart/templates/certs-job.yaml`).
- `values.yaml` is geen template, dus een subchart leest `global.postgresqlHost` niet vanzelf. De leaf zet de host daarom op elke plek die nu `db-postgresql` noemt.
- Elke component maakt verbinding met `sslmode=verify-full` en de CA van OVHcloud uit het Secret `postgres-ca`, dat ESO vult. Dat zijn Zitadel (`dbSslCaCrtSecret`), Dagster, Marquez (JDBC), de DuckLake-catalogus (`src/srdp/io/ducklake.py`), `srdp-setup` en de wait-containers. C-pg noemt per component de instelling in zijn acceptatiecriteria.
- De chart krijgt `setup.pgUser`. `srdp-setup` meldt zich aan met de admin-gebruiker van de managed Postgres en maakt de databases en rollen (C17). Nu staat de gebruiker vast op `postgres` (`src/srdp/setup/bootstrap.py:90`).
- Alleen `srdp-setup` krijgt de admin-gegevens. Geen andere workload krijgt ze.

Compose verandert niet, want Compose houdt zijn eigen Postgres (ADR 0013) en de milestone verbiedt een wijziging aan pad A.
`DEMO-CHANGES.md` noemt de chartwijziging.

### 6.4 De OIDC-client

Pad B maakt de OIDC-client van oauth2-proxy met de hand in de Zitadel-console (`docs/06-deployment.md`, stap D).
Onder Flux kan dat niet in git.
Pad C maakt de client met een `just`-recept dat Zitadel over de mesh aanspreekt.
Het recept zet de client-ID en het secret in Secret Manager, en ESO maakt `srdp-oauth2-proxy`.
Een herbouwde omgeving heeft een nieuwe Zitadel-database, dus het recept draait bij elke opbouw en overschrijft de oude client in Secret Manager *(eigen keuze na spec-review, r1-f12)*.
Hoe het recept Zitadel aanspreekt, kiest de bouwer.

### 6.5 Afbreken en opbouwen

Stage en prod gaan na hun verificatie weg (C14) *(eigen keuze na spec-review, r1-f12)*.
`tofu destroy` faalt zolang er load balancers bestaan (`.github/instructions/deploy.instructions.md`, "Known gotchas").
Een recept `just padc-down <env>` werkt in deze volgorde:

1. De Flux-Kustomizations `infra` en `apps` van de omgeving schorsen, zodat Flux niets terugzet. De HelmReleases zelf blijven actief, want helm-controller verwijdert een geschorste HelmRelease zonder `helm uninstall` *(eigen keuze na spec-review, r2-f1)*.
2. De HelmReleases van SRDP en de tweede Traefik verwijderen, zodat helm-controller ze uninstallt, de load balancers vrijkomen en external-dns de publieke records weghaalt.
3. Wachten tot OVHcloud de load balancers heeft vrijgegeven.
4. `tofu destroy` op `envs/<env>` via Atlantis.
   De publieke load balancer en zijn Floating IP staan in die state.
   De load balancer hangt aan het subnet, en het subnet wacht op de gateway, dus `tofu destroy` haalt de leden, listeners, pools en de load balancer weg voordat het subnet en de gateway gaan *(uitkomst #131)*.
   Stap 3 wacht daarom alleen op de load balancers van de cloud controller, zoals die van de tweede Traefik.

`just padc-up <env>` draait de apply en direct daarna `just padc-secrets <env>` *(uitkomst #229)*.
Na een herbouw staan de oude waarden in Secret Manager tot dat recept klaar is.
Daarna wacht het op Flux, laat het ESO opnieuw synchroniseren en draait het OIDC-recept.
De volledige volgorde van beide recepten staat in `docs/specs/2026-12-23-issue-134-padc-up-down-design.md`.
external-dns gaat daar pas weg na stap 3, want het moet eerst de records opruimen.

## 7. Ingress en certificaten

De publieke Traefik is die van de chart, met IngressClass `srdp-traefik`.
De tweede Traefik heet `srdp-traefik-private`, met een eigen IngressClass die de standaard van het cluster is.
De drie chartwaarden uit ADR 0014 zetten de publieke Traefik op alleen zijn eigen class.
Dan leest de publieke Traefik alleen IngressRoutes met de annotatie `kubernetes.io/ingress.class: srdp-traefik`.
De IngressRoute van Zitadel krijgt die annotatie (`deploy/kubernetes/srdp-chart/templates/zitadel-ingressroute.yaml`, ADR 0014), anders werkt `auth.<domain>` niet meer *(eigen keuze na spec-review, r1-f7)*.

De operator-hostnamen staan onder `ops.<domain>` en resolven alleen op de mesh.
Let's Encrypt bereikt een privé load balancer niet over HTTP-01, dus de tweede Traefik gebruikt DNS-01.
Dat vraagt een echte DNS-zone, en nip.io van pad B volstaat dan niet.

**Tijdelijke route voor dev via demo (#236).**
Dev heeft een quotum van 1 load balancer per regio, en de publieke Traefik gebruikt die (#264), dus de operator-route van dev loopt voorlopig over een load balancer in `srdp-hhs-demo`.
Die load balancer heeft het vaste adres `10.10.15.253` en geen Floating IP.
De pool is een TCP-pool op de NodePort `30444` van de nodes van dev, waar de private Traefik op luistert.
Drie lagen bepalen wie erdoor komt.
De listener laat alleen het `/32` van de mesh-router toe, een NetworkPolicy op de private Traefik laat alleen het adresbereik van demo toe, en `oauth2-proxy` eist een login.
De ontwerpnotitie `docs/specs/2026-12-23-issue-236-operator-traefik-via-demo-design.md` beschrijft de lagen en het restrisico.
Issue #278 vervangt deze route en verwijdert de root `ops-lb/envs/dev`, de recepten, de patch in de leaf van dev en de key `ops-lb-source-cidr`.

De bovenste zone is `platform.cefero.nl` bij OVHcloud (C12).
Pad C draait voorlopig op het testdomein `demo-platform.eu`, dat de maintainer op 2026-12-22 bij OVHcloud bestelde *(uitkomst #123)*.
Lees tot de overstap in elke naam `demo-platform.eu` in plaats van `platform.cefero.nl`, zoals `dev.hhs.demo-platform.eu`.
Domein en DNS staan dan allebei bij OVHcloud, dus een delegatie bij Antagonist is nog niet nodig.
De hub leest het domein uit `padc_zone` in de `Justfile`.
De overstap is die waarde wijzigen, de hub opnieuw toepassen, het domein per leaf aanpassen en de NS-records bij Antagonist zetten (#171).
Elke omgeving heeft daaronder een eigen gedelegeerde zone (§7) *(uitkomst #123)*.
Een ander domein kiezen is één waarde per leaf plus de `domainFilter` van external-dns. Een domein buiten de zone, zoals `hhs.cefero.nl`, vraagt ook een eigen zone en een delegatie bij Antagonist. Bij elke wissel krijgt Zitadel een andere issuer, dus het OIDC-recept (§6.4) draait opnieuw.

| Naam | Wat |
|---|---|
| `mesh.hhs.platform.cefero.nl` | Headscale in de hub |
| `dev.hhs.platform.cefero.nl`, `stage.hhs.platform.cefero.nl` | `<domain>` van dev en stage |
| `prod.hhs.platform.cefero.nl` | `<domain>` van prod |
| `*.ops.<domain>` | Operator-routes, alleen via MagicDNS op de mesh |

De zones en de delegatie komen in een vroeg issue (C-dns), want Headscale, Atlantis en de login hebben ze nodig *(eigen keuze na spec-review, r1-f10)*.

De publieke hostnamen, zoals `auth.dev.hhs.platform.cefero.nl`, zijn zichtbaar voor gebruikers.
De load balancers krijgen hun IP pas als Flux de Services van Traefik maakt, en bij elke herbouw een nieuw IP.
Voor de publieke Traefik is dat anders *(uitkomst #131)*.
OpenTofu maakt zijn load balancer en Floating IP, en het Floating IP is een eigen resource, zodat het adres een nieuwe load balancer overleeft.
De Service van de publieke Traefik is een `NodePort` met `externalTrafficPolicy: Local`, en heeft dus geen load balancer-status.
Traefik zet het Floating IP daarom zelf in de status van elke Ingress van klasse `srdp-traefik` (`--providers.kubernetesingress.ingressendpoint.ip`).
Het adres komt uit de key `public-ip` van `srdp/srdp-chart-values`, en een template van de ExternalSecret maakt er het argument van.
De pools sturen een PROXY v2-header, en Traefik vertrouwt die header alleen vanaf het subnet van de omgeving, op `web` en `websecure`.
Bij een nieuwe node werkt alleen een nieuwe `just padc-apply <env>` de leden bij (`docs/06-deployment.md`).
Daarom beheert external-dns met de OVH-provider in elk cluster de publieke records van zijn omgeving *(eigen keuze na spec-review, r1-f11)*.
Het haalt ze ook weg als de Services verdwijnen (§6.5), zodat geen record naar een vrijgegeven IP wijst.
De instanties delen dezelfde keten van bovenliggende zones, dus elke instantie krijgt naast haar eigen zone ook grenzen als tweede bescherming *(eigen keuze na spec-review, r2-f2; uitkomst #123)*:

- een eigen `txtOwnerId` per omgeving en `policy: sync`, zodat een instantie alleen records van haar eigen omgeving weghaalt,
- een `domainFilter` op het domein van de omgeving. De domeinen liggen naast elkaar, dus geen filter raakt een andere omgeving en `excludeDomains` is niet nodig,
- alleen bronnen van de publieke Traefik, zodat een route van de privé Traefik nooit een publiek record krijgt. `--ingress-class` filtert alleen de bron `ingress`, en de bron `traefik-proxy` filtert alleen op een annotatie. Daarom draaien er per cluster twee instanties: één met bron `ingress` en `--ingress-class=srdp-traefik`, en één met bron `traefik-proxy` en `--annotation-filter=kubernetes.io/ingress.class=srdp-traefik`. Elk heeft een eigen `txtOwnerId` *(eigen keuze na spec-review, r3-f1)*.

De zones hebben geen wildcard-record.
De sleutel van een omgeving reikt alleen tot haar eigen zone en kan geen NS-delegatie wijzigen.
De privé load balancer krijgt een vast IP op het subnet via een annotatie op de Service, zodat de records in Headscale (§5.1) stabiel blijven.
De wildcard-certificaten komen in de openbare Certificate Transparency-logs, zonder de losse operator-hostnamen.
Elke Traefik en elke external-dns krijgen een DNS-sleutel die alleen de records van hun omgeving mag wijzigen.
OVHcloud kan een IAM-policy alleen aan een hele zone koppelen en kent geen voorwaarde op een subdomein.
Daarom krijgt elke omgeving een eigen gedelegeerde zone *(uitkomst #123)*.
Er zijn vier standalone zones bij OVHcloud: `platform.cefero.nl`, `prod.hhs.platform.cefero.nl`, `stage.hhs.platform.cefero.nl` en `dev.hhs.platform.cefero.nl`.
`cefero.nl` verwijst met NS-records naar `platform.cefero.nl`, en die zone verwijst rechtstreeks naar de drie zones van de omgevingen.
Alleen de operator van de hub beheert die delegaties.
De maintainer bestelde de zones in de OVHcloud-console, en OpenTofu leest ze alleen.
De hub-sleutel heeft daardoor geen bestel- of betaalrechten, en een apply kan geen zone opzeggen *(uitkomst #123)*.
Elke omgeving krijgt één OAuth2-client met een IAM-policy op de URN van alleen haar eigen zone.
OVHcloud antwoordt met 404 op een zone waar de sleutel geen recht op heeft, en niet met 403 *(uitkomst #123)*.

Twee tests bewijzen dat routes standaard privé zijn.

1. Een offline test rendert elke leaf en faalt als een Ingress of IngressRoute voor `*.ops.<domain>` een andere class heeft dan `srdp-traefik-private`, of als een IngressRoute zonder class-annotatie bestaat.
2. `curl --resolve dagster.ops.<domain>:443:<publiek LB-IP> https://dagster.ops.<domain>/` geeft 404.

## 8. Bouwissues

Elk issue staat in milestone 1.
Elk issue met een live stap noemt de regio, de Kubernetes-versie en een verse installatie in zijn PR.

| Kort | Titel | Hangt af van |
|---|---|---|
| #122 C-adr | ADR voor pad C met de SecNumCloud-uitkomst en de DICTU-toets | Niets |
| #123 C-dns | Vier zones bij OVHcloud (`platform.cefero.nl` plus één gedelegeerde zone per omgeving), delegatie en één DNS-sleutel per omgeving | Niets |
| #124 C-net | Netwerk en MKS per omgeving, eerst dev | #66 (pad B live, PR #118) |
| #125 C-mesh | Hub met Headscale en een mesh-router per omgeving | C-net, C-dns |
| #126 C-pg | Managed Postgres per omgeving en externe Postgres in de chart | C-net |
| #127 C-flux | Flux per omgeving met ESO 2.3, twee Kustomizations, een ClusterSecretStore op Secret Manager en `just padc-secrets` | C-net |
| #129 C-release | Chart als OCI en eigen images naar `ghcr.io/ceferonl` onder één release-tag | Niets |
| #130 C-hhs | `hr-source`, de code location `hhs-hr` en de OEAPI-API in de chart | C-release |
| #131 C-srdp | SRDP als HelmRelease via Flux, met external-dns en de OIDC-client uit Secret Manager | C-pg, C-flux, C-hhs, C-dns |
| #132 C-ops | Tweede Traefik, operator-routes en DNS-01-certificaten | C-mesh, C-srdp |
| #133 C-atlantis | Atlantis in de hub, de GitHub App, `CODEOWNERS` en branch protection | C-mesh, C-dns |
| #134 C-rollout | Stage en prod via promotie, `just padc-up` en `just padc-down`, en `docs/06-deployment.md` voor pad C | C-ops, C-atlantis |

De maintainer doet drie dingen buiten de issues om.

1. De vier Public Cloud-projecten aanmaken.
2. De NS-records voor `platform.cefero.nl` bij Antagonist zetten, vóór de overstap van het testdomein (§7, #171).
3. De GitHub App `srdp-hhs-agent` aanmaken en op de repo installeren (C19).

Het goedkeuren van PR's met een prod-pad vervalt tot #178 (besluit van 2026-12-23, #133).

#104 (integratiecluster, pad D) is blocked-by #124 en #127.
#117 (OpenMetadata op pad C) is blocked-by #126 en #127.

## 9. Testen en verificatie

### 9.1 Offline, per PR

- `tofu fmt -check` en `tofu validate` op elke root onder `pad-c/`, na `tofu init -backend=false`.
- `tflint` en `yamllint` via pre-commit.
- `kustomize build` op elke leaf, en de route-test uit §7.
- Een test dat de module `cluster` `0.0.0.0/0` en prefixen korter dan `/24` weigert.
- Een test dat geen leaf een secretwaarde bevat. Elke Secret komt uit een ExternalSecret.
- `uv run pytest tests/deploy`.

### 9.2 Live, als verse installatie

Per omgeving:

- `kubectl get nodes -o wide` toont geen extern IP.
- `kubectl` over de mesh werkt. Vanaf een adres dat niet in de API-restrictie staat, krijgt `kubectl` geen verbinding. De PR noemt dat adres. In dev telt het break-glass-adres niet als zo'n adres *(eigen keuze na spec-review, r1-f21)*.
- `flux get kustomizations` en `flux get helmreleases` zijn Ready.
- `kubectl get externalsecrets -A` toont alleen `SecretSynced`.
- Alle SRDP-pods zijn Ready, en de login op `auth.<domain>` werkt.
- De curl-test uit §7 geeft 404 op het publieke IP, en de Dagster-UI opent over de mesh.
- De Postgres van de omgeving heeft geen publiek endpoint.

## 10. Doelen en grenzen

**Doelen:** de DoD van milestone 1.

**Niet in pad C:**

- Een tweede cloudprovider.
- Echte HHs-data. De ADR noemt de voorwaarden voor echte data uit ADR 0019 ("Customer data").
- Een wijziging aan pad A.
- Een eigen Kubernetes-distributie.
- Een eigen registry in de hub. De images en de chart komen uit `ghcr.io/ceferonl` (C16). `[deploy] registry` in `srdp.toml` blijft `ghcr.io/srdp-hub` voor de platform-images die deze repo niet wijzigt. C-release bepaalt welke images naar `ghcr.io/ceferonl` gaan *(eigen keuze na spec-review, r1-f13)*.
- VPC-koppeling tussen hub en omgevingen.
- Een egress-allowlist. De ADR noemt hem als volgende stap.

**Anti-doelen:**

- ADR 0019 per regel nabouwen. Waar OVHcloud iets zelf biedt, kiest pad C dat.
- Een omgeving die alleen werkt met een handmatige `helm install`.
- Een secret in git, in een Helm-value of in een PR-reactie van Atlantis.

## 11. Wat aan de bouwer is

- De exacte MKS-regio en of alle drie de omgevingen in één regio staan.
- De nodepool-flavor en de Postgres-plannen per omgeving.
- De subnet-ranges, zolang ze niet overlappen en `10.2.0.0/16` en `10.3.0.0/16` ontwijken.
- Hoe het OIDC-recept Zitadel aanspreekt (§6.4).
- De image en de versie van Headscale en Atlantis, vastgepind op digest.

## 12. Nog te verifiëren

- Of MKS `standard` met `disable_public_networking` de API privé aanbiedt (§3.3) *(uitkomst #124)*.
  Nee, de API blijft publiek en MKS biedt geen privé-endpoint (2026-12-23, dev).
  De restrictie houdt een adres buiten de lijst tegen, want de TLS-verbinding faalt.
- Of de API-IP-restrictie het gateway-IP accepteert als bron voor verkeer van de nodes zelf *(uitkomst #124)*.
  Ja, met alleen het gateway-IP en het break-glass-adres werden beide nodes `Ready` (2026-12-23, dev).
- De OKMS-endpoint per regio en de vorm van de `ovh`-provider in ESO 2.3.
- Of de IAM-policies op de OKMS-URN met de acties `okms:apikms:secret/...` de secret-aanroepen dekken *(uitkomst #183)*.
  Ze dekken alleen de KMS-API op `https://eu-west-rbx.okms.ovh.net`, en die API gebruiken `just padc-secrets` en ESO (2026-12-23, dev).
  `ovh_okms_secret` roept de OVHcloud-API aan (`/v2/okms/resource/<id>/secret`), en die controleert `okms:apiovh:secret/...`.
  `pad-c/access` geeft het plan- en het apply-account daarom beide sets.
  De KMS-API wil een slash in een pad als `%2F`, en geeft anders `404 page not found`.
- Of de KMS-API een lijst als waarde aanneemt in `mesh/routes` *(uitkomst #229)*.
  `padc-secrets` schrijft `routes` als lijst, en de live run op dev bewijst dat zodra dev een mesh-router heeft.
  De paden komen sinds #229 uit `padc-secrets` en niet uit `ovh_okms_secret`, zodat een apply ook slaagt als een pad al bestaat.
  De live run op dev (2026-12-23, OpenTofu 1.13.13, upgrade van een bestaande state) gaf dit resultaat.
  De eerste apply meldde `0 added, 0 changed, 0 destroyed, 5 forgotten`, en daarna stond geen `ovh_okms_secret` meer in de state.
  De tweede apply meldde `No changes`, terwijl `srdp/postgres-ca` wel in Secret Manager stond en niet in de state.
  `just padc-secrets dev` schreef de eerste keer alleen drie ontbrekende platformsecrets, en de tweede keer niets.
  De SHA-256 van `ca.crt` in `srdp/postgres-ca` is gelijk aan die van de output `postgres_ca_certificate`.
  `postgres-port` in `srdp/srdp-chart-values` komt als getal terug, dus een gelijk getal geeft geen nieuwe versie.
  Dev had de vijf paden al, dus `padc-secrets` schreef daar geen OpenTofu-pad.
  Een update via de REST-API met een getal of een lijst is daarom nog niet bewezen.
  Dat bewijs volgt bij de eerste herbouw (#134 of #230).
  Een create met een lijst werkt wel *(uitkomst #192)*.
  `just padc-secrets dev` schreef `mesh/routes` met `routes` als lijst, en de hub las de lijst terug (2026-12-23, dev).
- Of ESO de key `ca.crt` van `srdp/postgres-ca` als één property leest *(uitkomst #183)*.
  Ja, met `property: ca\.crt` (2026-12-23, dev).
  ESO leest een punt in `property` als een stap in het pad, en meldt met `property: ca.crt` dat de property ontbreekt.
  Het Secret bevat één PEM-certificaat, dus de waarde is niet dubbel gecodeerd.
- Of managed Postgres van OVHcloud een rol `CREATEROLE` geeft aan de admin, zodat `srdp-setup` de rollen kan maken.
  Ja, `srdp-setup` maakte alle databases en rollen *(uitkomst #131, 2026-12-23, dev)*.
- Of de privé load balancer van MKS op het subnet werkt met de annotaties van de Octavia-controller, en welke annotatie een vast IP geeft (§7) *(uitkomst #132, uit docs; live in #278)*.
  De keuze is `spec.loadBalancerIP` met het vaste IP en de annotatie `service.beta.kubernetes.io/openstack-internal-load-balancer: "true"`.
  De OpenStack-controller zet `spec.loadBalancerIP` als VIP-adres van de load balancer zodra de Service intern is ([cloud-provider-openstack, `pkg/openstack/loadbalancer.go`](https://github.com/kubernetes/cloud-provider-openstack/blob/a8a25b1768f35345dbc32b4d474523206c43ecfb/pkg/openstack/loadbalancer.go#L320-L326)).
  De docs van de controller en van OVHcloud noemen `spec.loadBalancerIP` alleen als Floating IP van een publieke load balancer ([OVHcloud](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-kubernetes/expose-applications-using-load-balancer), [cloud-provider-openstack](https://github.com/kubernetes/cloud-provider-openstack/blob/master/docs/openstack-cloud-controller-manager/expose-applications-using-loadbalancer-type-service.md)).
  Voor een vast privé-IP noemt OVHcloud de annotatie `loadbalancer.openstack.org/port-id`, met een poort op het netwerk en subnet van het cluster.
  Die poort moet vooraf bestaan, en pad C heeft geen OpenStack-provider in OpenTofu die hem kan maken.
  Faalt `spec.loadBalancerIP` in #278, dan is `port-id` met een poort op `ops_lb_ip` de terugvaloptie.
  Bij `disable_public_networking` is de interne annotatie niet nodig.
  Met `internal-lb` in de config van de controller is elke Service intern, en een cluster met `disable_public_networking` maakt alleen interne load balancers (uitkomst #131 hieronder).
  De annotatie houdt de Service ook privé als die instelling ooit wegvalt.
  `spec.loadBalancerSourceRanges` werkt met Octavia vanaf API-versie 2.12, en een Service zonder lijst heeft geen restrictie (OVHcloud, zelfde gids).
  De Traefik-chart 37.4.0 schrijft `service.spec` letterlijk in de Service, dus het waardenpad is `service.spec.loadBalancerIP`, en `service.loadBalancerSourceRanges` voor de bronlijst.
  Dat de VIP live op `ops_lb_ip` komt, is niet bewezen.
  Dev gebruikt in #236 een NodePort en toetst `spec.loadBalancerIP` dus niet, en dat bewijs volgt met #278.
  Open punt voor #278: `ops-lb-ip` is `cidrhost(subnet, -2)` en het subnet heeft geen allocation pool (`deploy/opentofu/ovhcloud/pad-c/modules/network/main.tf`, DHCP staat aan).
  Neutron kan dat adres dus aan een andere poort geven voordat de load balancer bestaat.
  #278 controleert dit, en een smallere allocation pool is de oplossing bij een botsing.
  Sinds de apply van #192 heeft het subnet van dev de pool uit #275, van `10.10.0.2` tot `10.10.11.254` (2026-12-23, dev).
  `ops_lb_ip` (`10.10.15.254`) ligt daarbuiten, en ook buiten de integratiepool `10.10.12.2` tot `10.10.15.253`.
  Sinds #236 wijkt dev hiervan af: `ops_lb_ip` is daar `10.10.15.253`, binnen de integratiepool (zie §7).
  Open punt voor #278: `spec.loadBalancerIP` is verouderd sinds Kubernetes 1.24.
  De Octavia-controller zet de VIP alleen als hij de load balancer maakt, dus een latere wijziging van `ops-lb-ip` verplaatst de VIP niet.
- OVHcloud host een losse DNS-zone voor een subdomein, volgens de gids "Can I create a DNS zone for a subdomain?" op docs.ovhcloud.com *(uitkomst #123)*.
  Een zone krijgt twee naamservers.
  OVHcloud nam op 2026-12-22 de vier zones aan, terwijl `cefero.nl` niet bij OVHcloud staat.
  Alle vier staan op `dns17.ovh.net` en `ns17.ovh.net`.
  De catalogus (`ovhSubsidiary=FR`) geeft plan `zone` tegen prijs 0 met interval 12 voor `renew`, en de zone is account-breed.
- Of Headscale `extra_records_path` herleest zonder herstart *(uitkomst #125)*.
  Ja, Headscale 0.29.9 leest het bestand opnieuw via fsnotify, zonder herstart.
  `systemctl reload` (SIGHUP) leest alleen de policy opnieuw en niet de config. De provisioner herstart daarom bij een wijziging van de config en draait anders `reload-or-restart`.
  Dit is offline getest en nog niet live bewezen.
- Wat de live run van #125 in dev liet zien *(uitkomst #192)*.
  De run was een verse installatie van de Headscale-VM en de mesh-router, op een bestaande state van de hub en van dev (2026-12-23, OpenTofu 1.13.13, Headscale 0.29.9, Tailscale 1.106.6 op de router).
  - Headscale kreeg bij de eerste start een certificaat van Let's Encrypt via TLS-ALPN-01, en `/health` gaf `pass`. Het A-record en de eerste handshake hadden geen extra wachttijd nodig.
  - De opzoeking van image "Debian 12" en flavor `d2-2` werkt in `GRA11` en in `RBX-A`. De output `mesh_router_private_ip` gaf het adres van de router uit `current_state` (`10.10.0.75`).
  - De eerste create van de router in `RBX-A` faalde met `No valid host was found. There are not enough hosts available.` De tweede poging slaagde. Een gebrek aan capaciteit bij OVHcloud kan een herbouw van de router dus tijdelijk tegenhouden.
  - Na de create meldde de provider `Provider produced inconsistent result after apply` en markeerde de router als tainted, terwijl de VM `READY` was. `tofu untaint` loste dat op.
  - Elk plan van dev toont daarna een in-place update van de router, omdat de provider `auto_assign_public_ip = false` niet in de state bewaart. De update eindigt op dezelfde providerfout, en de router houdt zijn VM en zijn adres (2026-12-24, dev, #236).
  - nftables op de Headscale-VM laadt bij de start, en `nftables.service` staat op `enabled`. Via IPv4 gaf alleen poort 443 antwoord, en poort 22 alleen vanaf het operator-adres. Poort 3478, 5355, 8080, 9090 en 50443 gaven geen antwoord. Via IPv6 is de weigering niet van buiten getest, want de testhost heeft geen IPv6.
  - `autoApprovers` keurde beide routes van de router goed na de policy-reload met `routed = true`. Goedkeuring met de hand was niet nodig.
  - De userspace-`tailscaled` lost de API-host via SOCKS (`socks5h`) op. curl 8.18 meldt een SOCKS-verbinding als `Opened SOCKS connection` en een weigering als `cannot complete SOCKS5 connection to … (1)` met exit 97. `just padc-mesh-probe` kent beide vormen.
  - Ongeveer een kwart van de nieuwe verbindingen naar de API via de mesh liep na 5 seconden vast (5 van 20, `socks5: client connection failed: context deadline exceeded`). Het verkeer ging via de DERP-relay op de Headscale-VM. Vanuit een pod in het cluster faalde geen van 30 aanroepen. De oorzaak was de hypervisor van de router-VM bij OVHcloud (#323). Dezelfde router op twee andere hypervisors gaf 0 time-outs in 200 aanroepen. De probe doet sindsdien één poging, en het runbook beschrijft hoe een operator de router naar een andere hypervisor verplaatst.
  - Acceptatiecriteria 2 tot en met 4 van #125 zijn bewezen. De router staat als `tag:router-dev` in Headscale, `kubectl get nodes -o wide` werkt via de mesh met break-glass uit, en poort 22 en 10250 zijn via de mesh geweigerd.
  - Met de router gebruikt dev 3 van de 3 instances en 5 van de 6 cores in `RBX-A`. De autoscaler kan dus geen node toevoegen, en een upgrade met een extra node past niet.
- Wat van #125 nog open is na de live run.
  - Of de extra records buiten `base_domain` oplossen op een client met een gewone netwerkinterface. De resolver van een userspace-`tailscaled` met `--accept-dns` geeft het adres wel, maar zijn SOCKS5-poort niet (2026-12-24, dev, #236).
  - De in-place update van `ovh_okms_secret` met een nieuwe routersleutel. De run maakte de sleutel alleen voor het eerst aan.
- Of external-dns met de OVH-provider een OAuth2-client accepteert.
  De handleiding beschrijft alleen een applicatiesleutel met consumer key.
  De provider gebruikt go-ovh 1.10.0, dat `OVH_CLIENT_ID` en `OVH_CLIENT_SECRET` uit de omgeving leest.
  Issue #131 test dat.
  De OAuth2-client werkt, want external-dns vindt zijn zone (2026-12-23, dev).
  external-dns heeft ook `dnsZone:apiovh:soa/get` nodig en stopt anders met 403.
  Die actie staat sinds 2026-12-23 met de hand op de drie DNS-policies, gelijk aan `pad-c/hub/keys.tf`.
  De eerstvolgende hub-apply zet alleen nog de omschrijving van die policies terug.
  De hub-applies van #192 lieten de policies met `-exclude=ovh_iam_policy.dns` buiten het plan, want het akkoord gaf onder (b) alleen de get-acties.
  Dat terugzetten staat dus nog open, en vraagt een hub-account met `iam/policy/edit`.
  lego ondersteunt OAuth2 met `OVH_CLIENT_ID`, `OVH_CLIENT_SECRET` en `OVH_ENDPOINT` *(uitkomst #123)*.
- Of SRDP zonder handwerk uit git komt *(uitkomst #131)*.
  Flux installeert de chart uit de OCI-registry met de vier lagen uit `valuesFiles`, en alle ExternalSecrets lezen hun pad met `extract` (2026-12-23, dev).
  Na `just padc-oidc dev` werkt de login op `auth.dev.hhs.demo-platform.eu`.
  Zonder DNS-record mislukken de eerste certificaataanvragen, en na vijf fouten per host per uur weigert Let's Encrypt nieuwe aanvragen.
  Dev kreeg de certificaten na een herstart van Traefik, toen de records er waren.
  Of Traefik ze op een verse omgeving zonder herstart ophaalt, is niet getest.
- Of een cluster met `disable_public_networking` een publieke load balancer krijgt *(uitkomst #131)*.
  Nee, de cloud controller maakt alleen interne load balancers (2026-12-23, dev).
  Een Service met de annotatie `loadbalancer.openstack.org/load-balancer-id` van een load balancer uit OpenTofu weigert hij met `internal Service cannot share a load balancer`, ook met `service.beta.kubernetes.io/openstack-internal-load-balancer: "false"`.
  OpenTofu beheert daarom de listeners, de pools en de leden zelf, met de nodes uit `data.kubernetes_nodes`.
- Hoe de leden een nodewissel volgen *(uitkomst #131)*.
  Een nieuwe node krijgt pas verkeer na de volgende apply, en een weggehaalde node valt uit de pools door de TCP-health-monitor (2026-12-23, dev).
  De apply daarna haalt de leden van de weggehaalde node weg.
  Een MKS-upgrade vervangt elke node, dus dan zijn alle leden `ERROR` tot de volgende `just padc-apply <env>`.
  Dat is afgeleid uit de test met één node en niet live getest.
  In een verse omgeving zijn de nodes onbekend tot het cluster bestaat.
  `just padc-apply <env>` past daarom eerst alleen het cluster toe en daarna de rest.
  Dat is offline getest en niet als verse installatie.
- Of Traefik het adres van de client ziet achter de load balancer *(uitkomst #131)*.
  Ja, met PROXY v2 op de pools en `externalTrafficPolicy: Local` op de Service (2026-12-23, dev).
  Met `Cluster` ging een deel van het verkeer via de andere node, en Traefik zag dan een pod-adres (`10.240.x`).
  Via de eigen node zag Traefik het adres van de amphora op het subnet.
  Een PROXY-header van een pod buiten het subnet negeert Traefik.
  Hij toont dan het pod-adres.
  Dat geldt ook voor een pod die een vervalste PROXY v2-header naar een node-adres op 30080 of 30443 stuurt, op beide nodes, want Cilium houdt het pod-adres als bron (2026-12-23, dev).
- Of `trustedIPs` smaller kan dan het subnet *(uitkomst #131)*.
  Nee, nog niet.
  De load balancer verbindt vanaf het adres van zijn amphora (`10.10.0.131` op dev), en dat adres is niet de VIP (`10.10.1.195`).
  De OVHcloud-API en de state van OpenTofu geven alleen de VIP en het Floating IP, en het adres van de amphora kan wisselen als OVHcloud de amphora vervangt (2026-12-23, dev).
  Het restrisico is een host met een eigen adres op het subnet, zoals een node of de mesh-router, die een clientadres kan vervalsen.
  Geen publieke route gebruikt het clientadres voor toegang, dus het raakt alleen de logs en de doorgestuurde headers.
- Of Cilium in MKS NetworkPolicy afdwingt zonder extra instellingen *(uitkomst #236)*.
  Ja, een gewone NetworkPolicy werkt ook voor verkeer via een NodePort (2026-12-24, dev, Kubernetes 1.35.11).
  Een pod van dev krijgt een time-out op NodePort `30444` van de private Traefik, terwijl de publieke NodePort `30443` op dezelfde node antwoordt.
  De load balancer in demo komt er wel door, want zijn adres valt in het toegelaten bereik van demo.
  De probes van de kubelet werken zonder eigen regel.
- Wat de live run van de tijdelijke route via demo liet zien *(uitkomst #236)*.
  Het bewijs staat in [de comment op #236](https://github.com/ceferonl/polder/issues/236#issuecomment-8043956341) (2026-12-24, dev, upgrade van een bestaande installatie).
  - De listener past `allowed_cidrs` toe op een privé load balancer. Een pod van dev krijgt een time-out op `10.10.15.253:443`, en de mesh-router komt erdoor.
  - `10.10.15.253` was vrij, en de load balancer kreeg dat adres.
  - De 16 acties van `srdp-hhs-dev-apply-ops-lb` volstaan om de load balancer te maken en te lezen, en om een lid te maken en te verwijderen. De lijst staat in `ops_lb_apply_actions` in `deploy/opentofu/ovhcloud/pad-c/access/main.tf`. Een update of delete van de load balancer en de listener is niet live getest.
  - Traefik kreeg via DNS-01 een wildcardcertificaat van Let's Encrypt voor `*.ops.dev.hhs.demo-platform.eu`.
  - Na een nodewissel werkt de operator-route pas weer na `just padc-apply dev` en `just ops-lb-apply dev`.
  - `just padc-apply dev` eindigt daarbij op de providerfout over `auto_assign_public_ip`, maar de leden en de output `node_addresses` zijn dan al bijgewerkt.

## Bronnen

- [Qovery: Numspot, OVHcloud en Scaleway met SecNumCloud](https://www.qovery.com/blog/numspot-ovhcloud-scaleway-secnumcloud-sovereign-cloud-comparison)
- [OVHcloud: SecNumCloud-omgeving](https://www.ovhcloud.com/en/solutions/uc-secnumcloud-environment/)
- [OVHcloud: Quarterly Product Update Q3 FY26](https://www.ovhcloud.com/en-gb/lp/quarterly-product-update-q3-fy26/)
- [OVHcloud: Bare Metal Pod](https://www.ovhcloud.com/en/bare-metal/secnumcloud/)
- [OVHcloud: IAM](https://corporate.ovhcloud.com/en/newsroom/news/identity-and-access-management/)
- [OVHcloud: Site-to-Site VPN](https://docs.ovhcloud.com/en/guides/public-cloud/network-services/site-to-site-vpn-getting-started)
- [OVHcloud: MKS met vRack](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-kubernetes/using-vrack)
- [OVHcloud: ESO-provider](https://blog.ovhcloud.com/en/posts/discover-the-external-secret-operator-eso-ovhcloud-provider-to-manage-your-kubernetes-secrets/)

## Open na review

Ronde 3 haalde de rondegrens met deze punten open. Ze zijn aanvaard als `accepted_open`;
de volgende fase of de PR-review weegt ze opnieuw.

- **r3-f1** (MAJOR, §7 Ingress en certificaten (external-dns grenzen)): The class bound is stated as one filter per instance ('alleen bronnen met IngressClass `srdp-traefik` (Ingress en IngressRoute)'), but one external-dns instance cannot apply it to both sources. `--ingress-class` only filters the `ingress` source. The `traefik-proxy` source is only filtered by `--annotation-filter`. That filter applies to every source, and it cannot be combined with `--ingress-class` on `kubernetes.io/ingress.class`. The chart's public Ingresses set `spec.ingressClassName: srdp-traefik` without the annotation, while Zitadel's `auth.<domain>` is an IngressRoute, so both sources are needed.
