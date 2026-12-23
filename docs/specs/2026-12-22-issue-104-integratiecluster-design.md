# Ontwerp: eigen integratiecluster per omgeving op OVHcloud (#104)

Issue: #104 (D8, milestone Pad D).
Basis: `origin/main` op `437df76`, en de spec van pad C op `main` op `f09dd0c` (`docs/specs/2026-12-22-pad-c-ovhcloud-productie-design.md`, hieronder "pad C").
Wacht op #124 (C3, netwerk en MKS per omgeving) en #127 (C6, Flux per omgeving met ESO en een ClusterSecretStore).

Elke bewering heeft een bron.
"Code" verwijst naar een bestand met regelnummer, "pad C" naar de spec van pad C met regelnummer, "docs" naar een link, en "besluit" naar een keuze van de maintainer op 2026-12-22.

## Kern

- **Doel:** de integratielaag van pad D (Camel, de gateway en later Kafka-clients) krijgt in dev, stage en prod een eigen MKS-cluster, naast het datacluster van pad C.
- **Waarom:** een storing of upgrade in de ene laag raakt de andere niet, en de operationele keten heeft eigen capaciteit (issue #104).
- **Koppeling:** het integratiecluster koppelt alleen via events (Kafka) en de API aan het dataplatform, plus een leesrol op de Gold-ODS en een eigen database `uc3` voor de toestand van Camel. Het bereikt de Dagster-UI, de Dagster-webserver en de DuckLake-catalogus niet.
- **Buiten dit issue:** Kafka en Kafka Connect, Camel, de gateway en hun HelmReleases (#105), de schema's van de Gold-ODS (#96), en elke wijziging aan pad A.

## 1. Besluiten

| # | Besluit | Waarom |
|---|---|---|
| D8-1 | Eén integratiecluster per omgeving, in het Public Cloud-project van die omgeving (besluit). Voor dev geldt tijdelijk het project `srdp-hhs-demo` ([ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md)) | Pad C geeft elke omgeving een eigen project en vRack, zonder koppeling tussen de projecten (pad C:60, :94). Een gedeeld cluster voor meer omgevingen zou die grens doorbreken |
| D8-2 | Camel meldt een levering met een CloudEvent op Kafka, en niet bij de Dagster-webserver (besluit) | Het integratiecluster heeft dan geen pad naar Dagster nodig. De spec van #98 is daarop aangepast in PR #137 (§2.4) |
| D8-3 | De Gold-ODS en de DuckLake-catalogus blijven op de gedeelde managed Postgres. De databaserol is de grens (besluit) | `srdp-setup` laat alleen de eigen rollen van een database verbinden (code, `src/srdp/setup/bootstrap.py:180-185`). ADR 0013 gebruikt al een rol per app (pad C:64). Een tweede instantie kost geld en verandert pad C en #96 |
| D8-4 | Het integratiecluster draait op een eigen subnet in het privé-netwerk van de omgeving *(eigen keuze)* | MKS kiest het subnet van de nodes met `nodes_subnet_id`, en dat subnet moet bij het privé-netwerk horen (docs, Context7 `/ovh/terraform-provider-ovh`, `docs/resources/cloud_project_kube.md`). Een eigen CIDR maakt regels per laag mogelijk, zoals de allowlist en de bronfilter van §3.4 |
| D8-5 | Een eigen OpenTofu-root per omgeving onder `deploy/opentofu/ovhcloud/pad-d/envs/<env>/`, met een eigen state-key *(eigen keuze)* | Een apply van de integratielaag raakt de state van het datacluster niet. De root hergebruikt de modules `cluster` en `flux` van pad C (pad C:123-147) |
| D8-6 | De Flux-leaf is `deploy/gitops/clusters/ovhcloud/integration-<env>` *(eigen keuze)* | De regel `clusters/<cloud>/<env>` blijft gelden (code, `deploy/gitops/README.md:12`, `:18`). Een nieuwe map naast `ovhcloud` zou `test_no_scaleway_gitops_leaf_is_left` breken (code, `tests/deploy/test_ovhcloud.py:25-27`) |
| D8-7 | De egress-allowlist met NetworkPolicies op het integratiecluster is de grens. Een bronfilter op de privé load balancer van het datacluster is een extra laag *(eigen keuze na builder-check)* | Beide subnetten liggen in hetzelfde privé-netwerk (§3.1). Zonder regels bereikt het integratiecluster alles op het datasubnet. De bronfilter alleen volstaat niet, omdat een LoadBalancer-Service ook NodePorts op elke node opent |
| D8-8 | Het integratiecluster bereikt de OEAPI-router via de publieke naam `api.<domain>` *(eigen keuze)* | De router is al publiek, achter de publieke Traefik (pad C:16, :74). Er komt dan geen privé-pad naar het datacluster bij |
| D8-9 | Een eigen ADR voor pad D legt D8-1, D8-2, D8-3, D8-10 en D8-14 vast | Criterium 4 van #104 |
| D8-10 | Het integratie-subnet krijgt een eigen `ovh_cloud_gateway` met een eigen uitgaand IP (besluit) | Met een gedeelde gateway heeft het integratiecluster hetzelfde publieke IP als het datacluster, en dat IP staat in de API-restrictie van het datacluster (pad C:112). Een eigen IP houdt het integratiecluster weg van de API van het datacluster |
| D8-11 | #104 verifieert dev live. Stage en prod krijgen in #104 alleen de offline controles, en hun live-verificatie gaat mee in #134 (C-rollout) (besluit) | Stage en prod van pad C bestaan pas met Atlantis (#133), en gaan na hun verificatie weer weg (pad C:73, :232). Zo komt #105 eerder vrij |
| D8-12 | De netwerkwaarden komen via Secret Manager, ESO en Flux `postBuild.substituteFrom` in de NetworkPolicies, en niet als IP in git *(eigen keuze na builder-check)* | `AGENTS.md` verbiedt hardgecodeerde IP-adressen. Een NetworkPolicy leest zelf geen Secret |
| D8-13 | `just padd-secrets <env>` kopieert de wachtwoorden van de lezersrol van `ods` en van de rol `uc3` naar het pad van de integratielaag in Secret Manager *(eigen keuze na builder-check)* | `srdp-setup` kent één lezersrol per database (code, `src/srdp/setup/bootstrap.py:52`). Een kopie houdt #96 gelijk, en het wachtwoord komt niet in de state van OpenTofu |
| D8-14 | Camel bewaart zijn watermerk, leveringen en idempotentie in een eigen database `uc3`, met een eigen eigenaarsrol op de gedeelde managed Postgres. `srdp-setup` maakt hem via `setup.databases` van de leaf van pad C *(eigen keuze na spec-review, r1-f1)* | De spec van #98 gebruikt de database `uc3` voor schrijfwerk (code, `docs/specs/2026-12-22-issue-98-uc3-camel-design.md:111`, `:208`, `:215`). Zo geldt dezelfde grens als bij `ods` (D8-3): de rol `uc3` verbindt alleen met `uc3`, en niet met `ducklake` (code, `src/srdp/setup/bootstrap.py:180-185`). Pad C laat `srdp-setup` alle databases maken (pad C:76) |

## 2. Wat er al is

### 2.1 Pad C

- Elke omgeving heeft een eigen project met vRack, state-bucket, serviceaccounts en budgetalert (pad C:60).
- Elk project heeft één privé-netwerk met één subnet, een `ovh_cloud_gateway` met NAT, en MKS `standard` met `disable_public_networking` en `use_user_gateway` (pad C:98-106).
- De API van MKS accepteert alleen het gateway-IP, het IP van Atlantis en één break-glass-`/32` (pad C:107-121).
- De modules staan in `deploy/opentofu/ovhcloud/pad-c/modules/`, met `cluster` en `flux` (pad C:123-147).
- Atlantis plant en past alleen de genoemde projecten toe (pad C:77, :228).
- Een leaf van pad C heeft twee Flux-Kustomizations, `infra` met ESO en `apps` met de ClusterSecretStore, omdat de CRD's van ESO eerst moeten bestaan (pad C:248-254).
- OpenTofu zet het token van ESO als Kubernetes-Secret in de namespace `external-secrets` (pad C:157).
- `srdp-setup` maakt alle databases en rollen op de managed Postgres, ook de Gold-ODS (pad C:76).
- De privé load balancer van de tweede Traefik staat op het subnet, en draagt de operator-routes zoals `dagster.ops.<domain>` (pad C:105).
- Een egress-allowlist valt buiten pad C (pad C:425). Of Cilium in MKS NetworkPolicy afdwingt, is open (pad C:451).

### 2.2 Op `main`

- Pad B installeert Flux met twee `helm_release`-resources, en zet het pad van de leaf in `local.flux_path` (code, `deploy/opentofu/ovhcloud/flux.tf:7`, `:20`, `:32`, `:44`).
- Een test leest dat pad, en een andere test eist dat `clusters/` alleen de map `ovhcloud` heeft (code, `tests/deploy/test_ovhcloud.py:25-27`).
- `srdp-setup` doet `REVOKE CONNECT ... FROM PUBLIC` en `GRANT CONNECT` aan de rollen van de database (code, `src/srdp/setup/bootstrap.py:180-185`).
- De ADR's lopen tot 0020 (code, `docs/adr/`). Pad C neemt de eerstvolgende, verwacht 0021 (pad C:69).

### 2.3 Pad D

- De gateway draait in productie op het integratiecluster, via Flux (code, `docs/specs/2026-12-22-issue-97-api-gateway-design.md:221`, en issue #105).
- De Gold-ODS is een eigen database `ods`, met een schrijversrol voor Dagster en een lezersrol voor de router en Camel (issue #96, aanpak punt 1).
- Kafka en Kafka Connect zijn managed diensten van OVHcloud (milestone Pad D, Solution). #105 maakt ze.

### 2.4 Aangepast in #98

De spec van #98 meldde een levering met `POST /report_asset_materialization` aan de Dagster-webserver.
Dat botst met criterium 3 van #104, omdat de webserver ook de Dagster-UI serveert.
De spec van #98 publiceert nu een leverevent op `srdp.uc3.delivered`, en een sensor in Dagster maakt er een materialisatie van (code, `docs/specs/2026-12-22-issue-98-uc3-camel-design.md`, §10.2).
De tekst van issue #98 is daarop aangepast, en PR #137 heeft de spec bijgewerkt.

## 3. Netwerk

### 3.1 Subnet en gateway

De root `pad-d/envs/<env>` maakt in het privé-netwerk van pad C een tweede subnet voor het integratiecluster.

- Het subnet ontwijkt `10.2.0.0/16` en `10.3.0.0/16`, net als het subnet van pad C (pad C:100).
- Het overlapt niet met het subnet van pad C of met een subnet van een andere omgeving.
- Het krijgt een eigen `ovh_cloud_gateway` met `external_gateway.enabled = true`, en dus een eigen uitgaand IP (D8-10).
- Het integratiecluster gebruikt `nodes_subnet_id` met dit subnet, `use_user_gateway = true` met die gateway, en `disable_public_networking = true`, zoals pad C.

De root leest zes waarden uit de outputs van de root `pad-c/envs/<env>`, via `terraform_remote_state` op de state-bucket van het project: het netwerk-ID, de regio, het gateway-IP van pad C, de Kubernetes-versie, de CIDR van het subnet van pad C en de CIDR van het integratie-subnet.
Pad C beheert de CIDR van het integratie-subnet als variabele en output, zodat de IP-restrictie van de managed Postgres (#126) en de root `pad-d` dezelfde waarde gebruiken *(eigen keuze na spec-review, r1-f5)*.
#124 moet die zes waarden als output geven. Deze spec vraagt dat in een comment op #124.

### 3.2 De API's van beide clusters

De module `cluster` van pad C zet de API-IP-restrictie met drie bronnen: het gateway-IP, het IP van Atlantis en de break-glass-`/32` (pad C:107-121).

- De API van het integratiecluster krijgt het gateway-IP van pad C, het IP van Atlantis, de break-glass-`/32` en zijn eigen gateway-IP. Een operator op de mesh bereikt hem via de mesh-router, die via de gateway van pad C naar buiten gaat (pad C:113).
- De mesh-router adverteert per omgeving alleen de subnet-range en het API-adres van het datacluster, en de ACL van Headscale laat alleen dat adres toe (pad C:193, :208). #125 (C-mesh) voegt het API-adres van het integratiecluster toe aan de routes en de ACL. Deze spec vraagt dat in een comment op #125 *(eigen keuze na spec-review, r1-f3)*.
- De bron van dat adres is Secret Manager, en niet de state van `pad-d` *(eigen keuze na spec-review, r2-f1; aangepast door #125, zie verderop)*. De root `pad-d/envs/<env>` schrijft het IP van de API van het integratiecluster als niet-geheime waarde `integration/api-address` in Secret Manager van het project. De roots `hub/` (de ACL) en `pad-c/envs/<env>` (de cloud-init van de mesh-router) lezen die waarde als hij bestaat, en laten hem anders weg. Zo leest geen root de state van een latere root.
- De route van het API-adres loopt via `mesh/routes` *(uitkomst #125, eigen keuze)*. De root `pad-c/envs/<env>` leest `integration/api-address` alleen als `TF_VAR_integration_api=true`, want `data "ovh_okms_secret"` faalt op een ontbrekend pad. Hij zet het adres in de routes van de router en in `mesh/routes`, en de hub leest alleen `mesh/routes`. De volgorde na pad D is dan `pad-d/envs/<env>`, dan `pad-c/envs/<env>` met `TF_VAR_integration_api=true`, en dan `hub/`. Dit is offline getest en nog niet live bewezen.
- De eerdere volgorde was: `pad-c/envs/<env>`, dan `pad-d/envs/<env>`, dan opnieuw `hub/` en `pad-c/envs/<env>`. Het recept `just padd-up <env>` doet de apply van `pad-d` en meldt daarna dat de hub en de omgeving opnieuw moeten. `hub/` past een operator lokaal toe (pad C:77). In dev werkt de break-glass-`/32` ook vóór die tweede apply.
- De API van het datacluster verandert niet. Het gateway-IP van het integratiecluster staat er niet in, dus het integratiecluster bereikt de API van het datacluster niet.
- Het gateway-IP van het integratiecluster staat in zijn eigen API-restrictie, voor het verkeer van zijn nodes, zoals pad C dat doet (pad C:112, :444). Het staat niet in de restrictie van het datacluster *(eigen keuze na spec-review, r1-f6)*.
- Andersom bereikt het datacluster de API van het integratiecluster wel, omdat het gateway-IP van pad C erin staat voor de mesh. De ADR legt dat restrisico vast. Alleen een kubeconfig geeft daar toegang.

### 3.3 Wat het integratiecluster bereikt

| Bestemming | Pad | Toegestaan |
|---|---|---|
| OEAPI-router, `https://api.<domain>` | via de gateway naar de publieke load balancer van het datacluster | ja, poort 443 |
| Zitadel, `https://auth.<domain>` | idem, voor het token van Camel | ja, poort 443 |
| Gold-ODS, database `ods` | managed Postgres op het privé-netwerk | ja, poort 5432, alleen met de lezersrol van `ods` |
| Toestand van Camel, database `uc3` | dezelfde managed Postgres | ja, poort 5432, alleen met de rol `uc3` (D8-14) |
| Kafka (managed, #105) | op het privé-netwerk | ja, de poorten van de brokers |
| Secret Manager (OKMS), GitHub, `ghcr.io`, externe SFTP-afnemers | via de gateway naar internet | ja, poort 443 en 22 naar publieke adressen |
| DuckLake-catalogus, database `ducklake` | dezelfde managed Postgres | nee: de verbinding met `ducklake` faalt op de rol |
| Dagster-UI en -webserver | `dagster.ops.<domain>` op de privé load balancer van het datacluster | nee |
| Al het andere op het privé-netwerk | | nee |

### 3.4 Afdwinging

De egress-allowlist op het integratiecluster is de grens (D8-7).

- Elke namespace in de leaf krijgt een NetworkPolicy die alle egress weigert, behalve `flux-system` en `external-secrets`. De namespace `integration` krijgt daarnaast de allowlist van §3.3. De namespace `srdp`, die `platform/base` ook maakt (code, `deploy/gitops/platform/base/kustomization.yaml:7`), krijgt alleen DNS *(eigen keuze na spec-review, r1-f8)*.
- Publieke adressen zijn toegestaan als `0.0.0.0/0` met `except` voor `10.0.0.0/8`, `172.16.0.0/12` en `192.168.0.0/16`.
- Op het privé-netwerk is alleen poort 5432 naar de CIDR van het subnet van pad C toegestaan, en in #105 de brokers van Kafka. De managed Postgres staat op dat subnet, en de rol is de grens (D8-3). Een los IP van de Postgres is zo niet nodig, ook niet na een failover *(eigen keuze na spec-review, r1-f2, r1-f4)*.
- DNS naar `kube-system` is toegestaan.
- De namespaces `flux-system` en `external-secrets` krijgen geen allowlist. Ze hebben alleen internet nodig, en draaien geen code van de integratielaag.
- De eerste namespace is `integration`. #105 zet Camel en de gateway daarin, of in een namespace met dezelfde policies.
- De CIDR's in de policies komen uit variabelen van Flux (§5.1), en niet uit git (D8-12).

Dwingt Cilium in MKS een gewone NetworkPolicy niet af (pad C:451), dan gebruikt de bouwer een CiliumNetworkPolicy met dezelfde regels.
De netcheck van §6 bewijst dat de allowlist werkt.

Twee extra lagen staan aan de kant van het datacluster.

- De Service van de privé Traefik krijgt `loadBalancerSourceRanges` met alleen het subnet van pad C. Dat is een wijziging in de leaf van pad C, in #132 (C-ops, pad C:376). Deze spec vraagt dat in een comment op #132. De filter geldt niet voor de NodePorts van die Service, dus hij vervangt de allowlist niet.
- De managed Postgres laat het integratie-subnet toe in zijn IP-restrictie. De rol beperkt daarna tot `ods` (D8-3).

## 4. OpenTofu

### 4.1 Mappen

```
deploy/opentofu/ovhcloud/pad-d/
  envs/
    dev/      subnet, gateway, module cluster, module flux, CIDR's in Secret Manager
    stage/
    prod/
```

Elke root roept `../../../pad-c/modules/cluster` en `../../../pad-c/modules/flux` aan.
Er komt geen eigen module `network`: het subnet en de gateway zijn twee resources in de root.
De root schrijft de twee CIDR's van §5.1 als niet-geheime waarden in Secret Manager, onder het pad van de integratielaag, zoals pad C dat doet met zijn niet-geheime outputs (pad C:155).
De state-key is `pad-d/<env>.tfstate` in de state-bucket van het project van de omgeving.
De roots verschillen alleen in hun waarden: subnet-range, nodepool-grootte en de leaf voor Flux.
`tofu validate` dekt alle drie de roots. Alleen dev krijgt in #104 een `tofu apply` (D8-11).

### 4.2 Atlantis

De repo-config van elke server (`pad-c/atlantis-nonprod.yaml` en `pad-c/atlantis-prod.yaml`) krijgt de projecten `pad-d/envs/dev` en `pad-d/envs/stage` op de ene server, en `pad-d/envs/prod` op de server van prod (pad C:212-232).
`pad-d/envs/prod` vraagt alleen `mergeable`, door het besluit van de maintainer van 2026-12-23 op #133. #178 zet `approved` terug.
`CODEOWNERS` noemt geen eigenaar tot #178 (besluit van 2026-12-23, #133).
Tot Atlantis draait, past een operator dev lokaal toe, zoals pad C (pad C:230-232).

### 4.3 Versie

Het integratiecluster draait dezelfde Kubernetes-versie als het datacluster van zijn omgeving.
De root leest die uit de outputs van `pad-c/envs/<env>`, zodat de twee niet uit elkaar lopen.

## 5. GitOps

### 5.1 Leaf

```
deploy/gitops/clusters/ovhcloud/
  integration-dev/
    infra/       platform/base (ESO, namespaces)
    config/      dependsOn: infra
      clustersecretstore.yaml
      externalsecret-network.yaml   Secret integration-network in flux-system
      namespace-integration.yaml
    network/     dependsOn: config, postBuild.substituteFrom: integration-network
      networkpolicies.yaml
    apps/        dependsOn: network, zonder postBuild
      externalsecret-db.yaml
  integration-stage/
  integration-prod/
```

De opbouw volgt de leaf van pad C met `infra` en `apps` (pad C:252-253), met de Kustomizations `config` en `network` ertussen.

- `config` maakt de ClusterSecretStore, de namespace `integration` en één ExternalSecret. Die zet twee CIDR's in het Secret `integration-network` in `flux-system`: die van het subnet van pad C en die van het integratie-subnet.
- `network` vult die waarden met `postBuild.substituteFrom` in de NetworkPolicies in, als `${DATA_SUBNET_CIDR}` en `${INTEGRATION_SUBNET_CIDR}`. Hij wacht op `config`, zodat het Secret bestaat voordat Flux de policies bouwt.
- `apps` heeft geen `postBuild`. Een `${...}` in een HelmRelease van #105 blijft dan staan *(eigen keuze na spec-review, r1-f11)*.
- De module `flux` van pad C maakt twee Kustomizations (pad C:260). Voor de leaf van pad D zijn het er vier. #127 maakt de lijst van Kustomizations daarom een invoer van de module, met `dependsOn` en `postBuild` per Kustomization, of de root `pad-d` maakt de extra Kustomizations zelf. Deze spec vraagt dat in een comment op #127.

`apps` bevat in dit issue alleen de ExternalSecret van §5.2.
#105 voegt de HelmReleases toe aan `apps`.

### 5.2 Secrets

- De ClusterSecretStore gebruikt de `ovh`-provider op Secret Manager van het project, net als pad C (pad C:65).
- Het integratiecluster krijgt een eigen ESO-token, dat OpenTofu in `external-secrets` zet.
- Dat token mag alleen de secrets van de integratielaag lezen, onder een eigen pad in Secret Manager, zoals `integration/`. Het mag geen secret van het dataplatform lezen, zoals de admin-gegevens van Postgres of de S3-writer.
- Kan OKMS een token niet tot een pad beperken, dan krijgt de integratielaag een eigen OKMS-domein in hetzelfde project. Dat zoekt de bouwer uit (§8).
- `just padd-secrets <env>` kopieert de wachtwoorden van de lezersrol van `ods` en van de rol `uc3` van het pad van het dataplatform naar `integration/` (D8-13). `just padc-secrets` maakt ze daar uit `deploy/secrets.toml`, en `srdp-setup` zet ze op de rollen. Een bestaande waarde vervangt het alleen als de bron anders is. Het recept zet de waarden nooit in de uitvoer.
- De CA van de managed Postgres komt op dezelfde manier mee, zodat `psql` met `sslmode=verify-full` werkt, zoals pad C (pad C:285).

### 5.3 README

`deploy/gitops/README.md` krijgt de regel dat één omgeving twee leaves kan hebben, één per cluster: `<env>` voor het datacluster en `integration-<env>` voor het integratiecluster.

## 6. De netwerktest (criterium 3)

Een recept `just padd-netcheck <env>` start in de namespace `integration` een pod met een gepind image, en geeft per bestemming uit §3.3 een regel met verwacht en gemeten resultaat.

| Controle | Verwacht |
|---|---|
| `curl -sS -o /dev/null -w '%{http_code}' https://api.<domain>/persons` | een HTTP-status, zoals 401 |
| `psql` als de lezersrol van `ods` op de database `ods`, `select 1` | `1` |
| `psql` als de lezersrol van `ods` op de database `ducklake` | `permission denied for database "ducklake"` |
| `psql` als de rol `uc3` op de database `uc3`, `select 1` | `1` |
| `psql` als de rol `uc3` op de database `ducklake` | `permission denied for database "ducklake"` |
| TCP naar het IP van de privé load balancer op 443, met de host `dagster.ops.<domain>` | time-out |
| TCP naar een node-IP van het datacluster op 10250 en op de NodePort van de privé Traefik | time-out |
| `kubectl` met de API-URL van het datacluster, zonder kubeconfig, `--request-timeout=10s` | geen geslaagd antwoord van de API: een time-out, een reset of een TLS-fout. Het recept faalt alleen op een HTTP-antwoord van de API *(eigen keuze na spec-review, r1-f9)* |

Het recept faalt bij elke afwijking.
De wachtwoorden en de CA komen uit de ExternalSecret van §5.2. Het recept zet ze nooit in de uitvoer.
De Kafka-controle komt in #105, als de brokers er zijn.

## 7. Kosten

Elk project heeft al een budgetalert (pad C:60).
Het integratiecluster verhoogt de kosten per omgeving.
De maintainer verhoogt de drempel van de budgetalert vóór de eerste apply van `pad-d/envs/<env>`.
Stage en prod gaan na hun verificatie weer weg, zoals pad C (pad C:73).
`just padd-down <env>` volgt de volgorde van `just padc-down` (pad C:304-310) *(eigen keuze na spec-review, r1-f7)*:

1. De Kustomizations `infra`, `config`, `network` en `apps` schorsen. De HelmReleases blijven actief.
2. De HelmReleases van #105 verwijderen, zodat helm-controller ze uninstallt en hun load balancers vrijkomen.
3. Wachten tot OVHcloud die load balancers heeft vrijgegeven.
4. `tofu destroy` op `pad-d/envs/<env>`.

`just padd-down` draait vóór `just padc-down <env>`, omdat het subnet aan het netwerk van pad C hangt.
`just padc-down` stopt met een melding zolang de state van `pad-d/envs/<env>` nog resources heeft.
De eigen gateway van het integratie-subnet kost een kleine gateway extra per omgeving (D8-10).

## 8. Nog te verifiëren

- Of OVHcloud een tweede subnet in hetzelfde privé-netwerk toestaat met een eigen `ovh_cloud_gateway`, naast de gateway van pad C. `nodes_subnet_id` bestaat (D8-4), maar twee gateways in één privé-netwerk zijn niet getest.
- Of OKMS een ESO-token tot een pad kan beperken (§5.2).
- Of Cilium in MKS NetworkPolicy afdwingt (pad C:451).
- Of de load balancer van MKS `loadBalancerSourceRanges` toepast op een privé load balancer.
- Of Flux `postBuild.substituteFrom` een Secret uit `flux-system` leest dat ESO in een eerdere Kustomization maakte.
- Of de managed Postgres een adres op het subnet van pad C krijgt (§3.4).
- Of een pod achter de gateway-NAT de publieke load balancer van hetzelfde project bereikt (hairpin).

## 9. Testen

### 9.1 Offline, per PR

- `tofu fmt -check` en `tofu validate` op elke root onder `pad-d/`, na `tofu init -backend=false`.
- `kustomize build` op elke leaf `integration-<env>`.
- Een test die de leaf bouwt, en eist dat elke Namespace behalve `flux-system` en `external-secrets` een default-deny-egress-policy heeft. Geen allowlist mag een privé-range toestaan, behalve `${DATA_SUBNET_CIDR}` op 5432.
- Een test dat geen leaf `integration-<env>` een secretwaarde bevat.
- `test_no_scaleway_gitops_leaf_is_left` blijft groen, omdat de leaves onder `ovhcloud/` staan.
- `uv run pytest tests/deploy`.

### 9.2 Live, als verse installatie in dev

Alleen dev (D8-11):

- `tofu apply` op `pad-d/envs/dev`. De PR noemt de regio, de Kubernetes-versie en een verse installatie.
- `kubectl get nodes -o wide` toont geen extern IP.
- `flux get kustomizations` toont `infra`, `config`, `network` en `apps` Ready.
- `kubectl get clustersecretstore` toont Valid.
- `just padd-netcheck dev` geeft exit 0.

Stage en prod volgen dezelfde stappen in #134 (C-rollout). Deze spec vraagt dat in een comment op #134.

## 10. Acceptatiecriteria

Criterium 3 van #104 noemt "de gateway", maar de gateway draait op het integratiecluster (§2.3).
Criterium 1 en 2 vragen elke omgeving live, en dat schuift voor stage en prod naar #134 (D8-11).
Deze spec stelt deze vorm voor, en past het issue aan na goedkeuring.

- [ ] `tofu validate` slaagt op `pad-d/envs/dev`, `stage` en `prod`, en `kustomize build` op elke leaf `integration-<env>`. Bewijs: de uitvoer in de PR.
- [ ] `tofu apply` levert in dev een integratiecluster; de PR noemt de Kubernetes-versie en meldt een verse installatie. Bewijs: §9.2.
- [ ] Flux reconcilieert de leaf `integration-dev` zonder fouten. Bewijs: `flux get kustomizations` in de PR.
- [ ] `just padd-netcheck dev` toont vanuit het integratiecluster dat de OEAPI-router en de databases `ods` en `uc3` bereikbaar zijn, en dat de Dagster-UI, de database `ducklake` en de API van het datacluster dat niet zijn. Bewijs: de uitvoer in de PR.
- [ ] De ADR van pad D legt D8-1, D8-2, D8-3, D8-10 en D8-14 vast.

## 11. Aan de bouwer

- De subnet-ranges, zolang ze §3.1 volgen.
- De nodepool-flavor en het aantal nodes per omgeving.
- Het image van de netcheck-pod, gepind op digest.
- Het nummer van de ADR: het eerste vrije nummer na de ADR van pad C.

## 12. Afhankelijkheden

| Van | Wat #104 nodig heeft |
|---|---|
| #124 (C3) | de module `cluster`, de variabele voor de CIDR van het integratie-subnet, en zes outputs van `pad-c/envs/<env>` (§3.1) |
| #125 (C-mesh) | het API-adres van het integratiecluster uit `integration/api-address` in de routes van de mesh-router en de ACL van Headscale, als die waarde bestaat (§3.2) |
| #127 (C6) | ESO 2.3 in `platform/base`, de module `flux` met een instelbare lijst Kustomizations met `dependsOn` en `postBuild` (§5.1), en de ClusterSecretStore op Secret Manager |
| #132 (C-ops) | `loadBalancerSourceRanges` op de privé Traefik (§3.4) |
| #126 (C-pg) | het integratie-subnet in de IP-restrictie van de managed Postgres, met de CIDR uit de variabele van #124 (§3.1) |
| #133 (C-atlantis) | de projecten van `pad-d/envs/*` in de Atlantis-config, met alleen `mergeable` voor prod, tot #178 `approved` terugzet (besluit van 2026-12-23, §4.2) |
| #96 | de database `ods` met een lezersrol |
| #131 (C-srdp) | de database `uc3` met de rol `uc3` in `setup.databases` van de leaf van pad C (D8-14) |
| #98 | de rol `uc3` en het secret `srdp-uc3` / `db-password` in `deploy/secrets.toml` |
| #134 (C-rollout) | de live-verificatie van stage en prod, ook voor pad D (D8-11) |

#105 wacht op #104.
