# Verkenning: SRDP-HHs op Scaleway (#344)

Deze notitie verkent op papier hoe SRDP-HHs op Scaleway draait, voor het lakehouse en voor de integratielaag.
Ze bepaalt wat de testruns op Scaleway bouwen: #349 voor het lakehouse en #350 voor de integratielaag.
Er is geen account gebruikt en er draaiden geen resources in de cloud.
De bronnen zijn de code in de tag `srdp-base-5512ad0`, de huidige code op `main` en de openbare documentatie van Scaleway en van de open-sourceprojecten.
Elke bewering over Scaleway heeft een link naar die documentatie.
De site van Scaleway weigert geautomatiseerde fetches, dus de beweringen komen uit zoekresultaten op die pagina's.
Controleer daarom elke bewering bij de start van #349 in de console of de API, en noteer een afwijking in de PR.
Tarieven en klantnamen staan niet in deze notitie.

## Uitgangspunt

Upstream SRDP had een referentie-deployment op Scaleway, beschreven in [ADR-0019](../adr/0019-scaleway-reference-deployment.md).
Die ADR koos voor een hub met spokes, met één Scaleway Project per omgeving, nodes zonder publiek IP, een Public Gateway per omgeving, een Headscale-mesh voor operators en Flux per cluster.
De demo verving die deployment in #55 door Kubernetes op OVHcloud ([ADR-0020](../adr/0020-ovhcloud-reference-deployment.md)).
De code van Scaleway staat nog in de tag `srdp-base-5512ad0`, onder `deploy/scaleway/` en `deploy/gitops/clusters/scaleway/`.

Sinds die tag veranderde het volgende, en de oude code kent het niet.

- De chart kreeg 13 commits na #55 (`git log srdp-base-5512ad0..origin/main -- deploy/kubernetes/srdp-chart`).
  De belangrijkste zijn de externe Postgres met `verify-full` (#196), de instelbare beheerdatabase van `srdp-setup` (#204), de HR-bron, `hhs-hr` en de OEAPI-API in de chart (#191), het HR-dashboard (#209), SRDP als HelmRelease via Flux (#267) en de tweede Traefik voor de operator-routes (#297).
- De DuckLake-opslag heeft nu een schrijfrol en een leesrol, met de Secrets `srdp-ducklake-s3-writer` en `srdp-ducklake-s3-reader` (zie `.github/instructions/deploy.instructions.md`).
  De oude blueprint had één IAM-applicatie `data_app` met `ObjectStorageFullAccess` voor alles (`deploy/scaleway/modules/spoke/main.tf`, regel 133 in de tag).
- Pad C op OVHcloud heeft eigen modules onder `deploy/opentofu/ovhcloud/pad-c/modules/` (`cluster`, `network`, `postgres`, `storage`, `secrets`, `flux`, `mesh-router`, `public-lb`).
- De GitOps-leaf van pad C splitst `infra` en `apps`, en de app-laag gebruikt de overlays `deploy/gitops/srdp/base` en `deploy/gitops/srdp/ovhcloud` (`deploy/gitops/clusters/ovhcloud/dev/apps/kustomization.yaml`).
  De oude leaf `deploy/gitops/clusters/scaleway/dev/kustomization.yaml` verwees alleen naar `platform/base`.
- De Flux-stack van OVHcloud gebruikt de Helm-provider `~> 3.3` met `set` als lijst (`deploy/opentofu/ovhcloud/versions.tf` en `flux.tf`, regel 44).
  De oude module `flux` gebruikt de blokvorm `set { }` van Helm-provider 2.
- De integratielaag van pad D draait alleen op Compose (`deploy/docker/docker-compose.pad-d.yml`).
  De Kubernetes-manifesten komen uit #105, en #350 wacht daarop.

## Onderdelen

De tabel zet elk onderdeel van SRDP-HHs naast een dienst van Scaleway.
"Beheerd" betekent dat Scaleway de dienst draait, en "zelf" betekent dat het onderdeel in het Kapsule-cluster draait.
De laatste kolom zegt wat de testrun anders bouwt dan de OVHcloud-stack.

### Lakehouse (#349)

| Onderdeel van SRDP-HHs | Dienst van Scaleway | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kubernetes-cluster | [Kubernetes Kapsule](https://www.scaleway.com/en/kubernetes-kapsule/) | beheerd | ja | Nieuwe OpenTofu met `scaleway_k8s_cluster` en één nodepool, in plaats van `ovh_cloud_project_kube`. Kies een minor uit de [versielijst van Kapsule](https://www.scaleway.com/en/docs/kubernetes/reference-content/version-support-policy/), want de oude standaard `1.32` uit de module `kapsule` is te oud. |
| Netwerk en uitgaand verkeer | VPC, [Private Network](https://www.scaleway.com/en/docs/kubernetes/reference-content/multi-az-clusters/) en Public Gateway (modules `networking` en `egress-gateway`) | beheerd | ja | OVHcloud gebruikt het vRack of een publiek netwerk. Op Scaleway hangen Kapsule, de database en een eventuele Kafka aan één Private Network, en de nodes gaan via de Public Gateway naar buiten. |
| Ingress (Traefik) en load balancer | [Scaleway Load Balancer](https://www.scaleway.com/en/docs/kubernetes/reference-content/kubernetes-load-balancer/) via de cloud controller manager | LB beheerd, Traefik zelf | ja | Pad C op OVHcloud gebruikt een NodePort met een Floating IP, en `valuesFrom` zet het adres in de status van elke Ingress (`deploy/gitops/srdp/base/helmrelease.yaml`, regels 40 en 41). Op Scaleway krijgt Traefik een Service van type `LoadBalancer`, en de instellingen van de LB staan als annotaties op die Service. De NodePort-patch hoort daarom niet in de Scaleway-leaf. |
| TLS-certificaten | Let's Encrypt via Traefik | zelf | nee | De publieke Traefik gebruikt `tlsChallenge` en dat werkt op elke cloud. De operator-Traefik van pad C gebruikt DNS-01 met de provider `ovh`. Een testrun heeft geen operator-Traefik nodig. |
| DNS | [Domains and DNS](https://www.scaleway.com/en/docs/domains-and-dns/how-to/add-external-domain/) met [external-dns, provider `scaleway`](https://kubernetes-sigs.github.io/external-dns/v0.14.2/tutorials/scaleway) | beheerd | ja | Delegeer een subzone van het demodomein naar Scaleway, en zet external-dns op `provider: scaleway` met een eigen IAM-sleutel. De OVHcloud-overlay `deploy/gitops/srdp/ovhcloud/external-dns/` zet nu `provider: ovh`. |
| PostgreSQL (Zitadel, Dagster, Marquez, DuckLake-catalogus) | [Managed Database for PostgreSQL](https://www.scaleway.com/en/managed-postgresql-mysql/) | beheerd | deels | Pad C gebruikt ook een managed Postgres met `verify-full` (#196). Op Scaleway krijgt de instantie een [private endpoint](https://www.scaleway.com/en/docs/managed-databases-for-postgresql-and-mysql/reference-content/shared-responsibility-model/) zonder publiek endpoint, en het [TLS-certificaat is te downloaden](https://www.scaleway.com/en/docs/managed-databases-for-postgresql-and-mysql/reference-content/shared-responsibility-model/) voor het Secret `postgres-ca`. `setup.pgUser` en `setup.pgDatabase` krijgen de beheerrol en de beheerdatabase van Scaleway, in plaats van `avnadmin` en `defaultdb` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`). |
| HR-bron (`hr-source`) | geen | zelf | nee | De chart draait de bron in het cluster (#191), op elke cloud gelijk. |
| Objectopslag van DuckLake | [Object Storage](https://www.scaleway.com/en/docs/object-storage/api-cli/bucket-policy/), S3-compatibel | beheerd | ja | `DuckLakeSettings` werkt zonder codewijziging, want het endpoint is een kale host zoals `s3.nl-ams.scw.cloud` (`src/srdp/io/ducklake.py`, regel 131). Het rechtenmodel verschilt wel. OVHcloud geeft elke gebruiker een eigen S3-policy (`deploy/opentofu/ovhcloud/storage.tf`). Op Scaleway slaagt een actie alleen als een [IAM-policy en de bucket policy](https://www.scaleway.com/en/docs/object-storage/api-cli/combining-iam-and-object-storage/) hem allebei toestaan, met de principal `application_id:<id>`. |
| Secrets | [Secret Manager](https://www.scaleway.com/en/docs/secret-manager/api-cli/external-secrets/) met External Secrets | beheerd | ja | De `ClusterSecretStore` krijgt de provider `scaleway` met regio, project-ID en een sleutel uit een Kubernetes-Secret, in plaats van `ovh` met een OKMS-token (`deploy/gitops/clusters/ovhcloud/dev/apps/clustersecretstore.yaml`). Het voorbeeld van Scaleway verwijst naar een secret met `id:<SECRET_ID>`. Of `remoteRef.key` ook een naam of pad als `srdp/<naam>` aanneemt, is niet gevonden en volgt uit de eerste run. |
| GitOps | Flux in het cluster | zelf | deels | Flux zelf blijft gelijk. De leaf en de overlay voor Scaleway zijn nieuw, zie [De GitOps-leaf](#de-gitops-leaf). |
| Images | ghcr.io en `dhi.io` | geen dienst van Scaleway | nee | ADR-0019 deel 4 haalde de chart al van ghcr.io. De Container Registry van Scaleway is daarom niet nodig. |
| Dagster, dlt, Marquez, Zitadel, oauth2-proxy, OEAPI-API, Streamlit | geen | zelf | nee | De chart draait ze in het cluster, met dezelfde values als op OVHcloud behalve domein en Postgres-host. |
| Operator-toegang | ACL op de API van Kapsule (`scaleway_k8s_acl` in de module `kapsule`) | beheerd | ja | Pad C gebruikt een Headscale-mesh met een tweede Traefik (#297). Een testrun gebruikt alleen de ACL van de Kapsule-API met het IP van de operator, zoals de oude module `kapsule` met `api_allowed_cidrs` doet. |
| OpenTofu-state | Object Storage als S3-backend | beheerd | nee | Hetzelfde patroon als `deploy/opentofu/ovhcloud/bootstrap/`, met een eigen bucket in het testproject. |
| Kostenbewaking | [Billing alerts](https://www.scaleway.com/en/docs/billing/how-to/use-billing-alerts/) | beheerd | ja | Een budget per maand met meldingen op een percentage, via de console of [`scw billing budget create`](https://www.scaleway.com/en/developers/cli/billing). Een alert stopt het verbruik niet. |

### Integratielaag (#350)

| Onderdeel van SRDP-HHs | Dienst van Scaleway | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kafka | [Clusters for Apache Kafka](https://www.scaleway.com/en/docs/clusters-for-kafka/faq/) bestaat, het advies is Kafka in het cluster (Strimzi) | zelf (advies) | ja | OVHcloud levert een managed Kafka met een eigen certificaat per gebruiker en ACL's per gebruiker ([spike #165](2026-12-23-managed-kafka-ovhcloud.md)). Scaleway staat maar [één gebruikersnaam en wachtwoord per cluster](https://www.scaleway.com/en/docs/clusters-for-kafka/faq/) toe, zie [Advies over Kafka](#advies-over-kafka). |
| Kafka Connect met Debezium | geen gevonden | zelf | ja | De documentatie van Clusters for Apache Kafka noemt geen beheerde Kafka Connect, en een [vergelijking van Tensor9](https://docs.tensor9.com/cloud-adapter/service-catalog/aws/messaging-streaming/msk-kafka) noemt die voor Scaleway afwezig. Connect draait daarom in het cluster, met het image uit `deploy/docker/hhs-kafka-connect/`. OVHcloud heeft een beheerde Kafka Connect (#165). |
| Camel (UC3 en SOAP), SFTP-ontvanger en SOAP-stub | geen | zelf | nee | Deze draaien in het cluster volgens de manifesten van #105. |
| Gateway (Gravitee) en de database van Gravitee | geen eigen dienst; de database kan in Managed PostgreSQL | zelf | nee | Gravitee draait in het cluster. Op Compose heeft Gravitee een eigen `postgres:18-alpine` (`deploy/docker/docker-compose.pad-d.yml`, regel 52). Op Scaleway kan dat een extra database in de managed instantie zijn. |
| Gold-ODS | Managed Database for PostgreSQL | beheerd | nee | Een extra database in dezelfde instantie, aangemaakt door `srdp-setup`. |
| Monitoring van pad D (Prometheus en Grafana) | Cockpit bestaat, het advies is de eigen stack | zelf | nee | ADR-0019 noemt Cockpit als beheerde dienst. De testset van #341 controleert de monitoring van pad D, dus die stack draait gelijk aan Compose. |

## Koppelingen

De tabel zet elke koppeling tussen de onderdelen naast de vorm op OVHcloud.
Een koppeling binnen het cluster verandert niet, en staat er alleen in als de testset hem controleert.

| Koppeling | Op OVHcloud | Op Scaleway | Wat moet anders |
|:---|:---|:---|:---|
| Internet naar Traefik | Floating IP met een NodePort (pad C) | Load Balancer via de cloud controller manager | Service van type `LoadBalancer` met annotaties, en `publishedService` mag aan blijven. |
| Let's Encrypt naar Traefik | `tlsChallenge` | `tlsChallenge` | niets |
| external-dns naar DNS | provider `ovh` met een sleutel uit Secret Manager | provider `scaleway` met `SCW_ACCESS_KEY` en `SCW_SECRET_KEY` | Een IAM-applicatie voor DNS en een eigen overlay. |
| Nodes naar internet (images, ACME, API's van Scaleway) | publiek netwerk of gateway van pad C | Public Gateway op het Private Network | De gateway uit de module `egress-gateway`, en het IP van de gateway in de ACL van de Kapsule-API als de nodes geen publiek IP hebben (beschrijving van `api_allowed_cidrs` in de module `kapsule`). |
| Operator naar de Kubernetes-API | mesh (pad C) of publiek endpoint | publiek endpoint met ACL | Alleen het IP van de operator en het IP van de gateway in de ACL. |
| Flux naar GitHub | HTTPS | HTTPS via de Public Gateway | niets |
| External Secrets naar Secret Manager | provider `ovh`, OKMS-token | provider `scaleway`, sleutel van een IAM-applicatie met alleen leesrechten | Nieuwe `ClusterSecretStore`, en de `secretStoreRef` in elke ExternalSecret wijst naar die store. |
| Dagster en `srdp-setup` naar Postgres | managed Postgres, `verify-full` | managed Postgres op het Private Network, `verify-full` | Host, poort, beheerrol en CA van Scaleway. |
| Dagster en dlt naar de opslag (schrijven) | S3-gebruiker met een policy voor lezen en schrijven | IAM-applicatie met een IAM-policy, plus een bucket policy | Secret `srdp-ducklake-s3-writer` met de sleutel van de schrijfapplicatie. |
| Apps naar de opslag (lezen) | S3-gebruiker met een leespolicy | IAM-applicatie die de bucket policy alleen `s3:GetObject` en `s3:ListBucket` geeft | Secret `srdp-ducklake-s3-reader`. De testset controleert dat een app niet kan schrijven. Een bucket policy [sluit elke principal buiten die hij niet noemt](https://www.scaleway.com/en/docs/object-storage/api-cli/combining-iam-and-object-storage/), dus de policy noemt ook de schrijfapplicatie. |
| Apps naar de catalogus (lezen) | rol `ducklake_reader` | rol `ducklake_reader` | niets |
| Dagster naar Marquez, oauth2-proxy naar Zitadel | in het cluster | in het cluster | niets |
| Debezium naar de HR-bron | logische replicatie op `hr-source` | logische replicatie op `hr-source` | niets, want de bron draait in het cluster |
| Debezium (Connect) naar Kafka | beheerde Connect naar beheerde Kafka, mTLS per gebruiker | Connect in het cluster naar Strimzi, SCRAM per gebruiker | Een `KafkaUser` per client met ACL's, zodat `just hhs-check-kafka-access` dezelfde weigeringen ziet. |
| Gold-listener en Camel naar Kafka | mTLS per gebruiker | SCRAM per gebruiker via Strimzi | Zelfde ACL's als in `deploy/docker/hhs-kafka-init.sh`. |
| Camel naar de Gold-ODS | managed Postgres | managed Postgres | Host en CA van Scaleway. |
| Camel naar de SFTP-ontvanger en de SOAP-stub | in het cluster | in het cluster | niets |
| Gravitee naar de OEAPI-API | in het cluster | in het cluster | niets |
| Prometheus naar de doelen | in het cluster | in het cluster | niets |

De uitvoering in #350 gebruikt mTLS per client waar deze tabel SCRAM noemt, en de brokers krijgen elk 20Gi op StorageClass `sbs-default` ([draaiboek](../demo/testrun-scaleway.md#koppelingen-van-de-integratielaag)).

## Advies over Kafka

Het advies is een eigen Kafka in het cluster met de Strimzi-operator, en Kafka Connect ook in het cluster.
De reden is de toegangscontrole van de testset.
`just hhs-check-kafka-access` draait `etl.event_access_check` en verwacht dat Kafka een verkeerde gebruiker weigert bij publiceren, bij een consumentengroep en bij inloggen (`projects/hhs-hr/src/etl/event_access_check.py`).
Dat vraagt meer gebruikers met eigen ACL's.
Clusters for Apache Kafka staat maar [één set inloggegevens per cluster](https://www.scaleway.com/en/docs/clusters-for-kafka/faq/) toe, en de [gebruikersnaam is na het aanmaken niet te wijzigen](https://www.scaleway.com/en/docs/clusters-for-kafka/how-to/create-cluster/).
Met de beheerde dienst kan die controle dus niet groen worden.
De dienst is ook [alleen via een Private Network bereikbaar](https://www.scaleway.com/en/docs/clusters-for-kafka/faq/), en de documentatie noemt geen beheerde Kafka Connect.
De status is onduidelijk: het [Pulumi-pakket](https://www.pulumi.com/registry/packages/scaleway/api-docs/kafka/cluster/) noemt de dienst Public Beta, en de [productrecap van Q2 2026](https://www.scaleway.com/en/q2-2026-product-recap/) meldt general availability.
De [API](https://www.scaleway.com/en/developers/api/clusters-for-kafka) staat op `v1alpha1`.

De beheerde dienst blijft een vergelijkingspunt voor #351.
Noteer in de PR van #350 dat de toegangscontrole op de beheerde dienst niet kan slagen, met de link naar de FAQ.

## Modules van `deploy/scaleway/` in `srdp-base-5512ad0`

De tag heeft 15 modules onder `deploy/scaleway/modules/`, vier omgevingen onder `deploy/scaleway/envs/` en een bootstrap.
Het issue noemt er zeven, en de tabel behandelt ze allemaal.
Een testrun is één omgeving zonder hub, Atlantis, stage of prod (No-Gos van de milestone).
De modules die terugkomen gaan daarom plat in `deploy/opentofu/scaleway/`, zoals de root-stack van `deploy/opentofu/ovhcloud/`.

| Module of map | Komt terug | Reden |
|:---|:---|:---|
| `modules/kapsule` | ja, aangepast | De cluster, de nodepool, de ACL en `public_ip_disabled` passen. Kies een actuele Kubernetes-versie in plaats van `1.32`, en één pool in plaats van `system` en `compute`, omdat de OVHcloud-stack ook één pool heeft (`deploy/opentofu/ovhcloud/cluster.tf`). |
| `modules/lakehouse` | ja, aangepast | DuckLake gebruikt één bucket met een prefix (`ducklakeStorage.s3` in `values.yaml`), dus één bucket in plaats van `landing`, `lakehouse` en `staging`. De bucket krijgt een bucket policy voor de schrijf- en de leesapplicatie. |
| `modules/postgres` | ja, aangepast | De instantie met private endpoint en `encryption_at_rest` past. De lijst `databases` gaat eruit, want `srdp-setup` maakt elke database en rol aan uit `setup.databases`. Kies een actuele PostgreSQL-versie in plaats van `PostgreSQL-16`. |
| `modules/secrets` | ja, aangepast | De vorm met `scaleway_secret` en `scaleway_secret_version` past. De namen volgen de vaste namen van `deploy/secrets.toml`. |
| `modules/flux` | ja, herschreven | Neem `deploy/opentofu/ovhcloud/flux.tf` als basis, met de Helm-provider 3 en de Kustomizations `infra` en `apps`. De oude module gebruikt de syntaxis van Helm-provider 2 en één Kustomization. |
| `modules/networking` | ja | Een VPC met één Private Network is wat Kapsule, de database en Kafka nodig hebben. |
| `modules/egress-gateway` | ja | Nodes zonder publiek IP hebben de Public Gateway nodig voor images, ACME en de API's van Scaleway. |
| `modules/iam-app` | ja, vaker gebruikt | Eén applicatie per rol: DuckLake-schrijver, DuckLake-lezer, External Secrets en external-dns. De beschrijving van `default_project_id` zegt dat een sleutel voor Object Storage een voorkeursproject nodig heeft. |
| `modules/spoke-k8s` | deels | Het Secret met de sleutel van External Secrets komt terug in de root-stack. De aanroep van de oude module `flux` vervalt. |
| `modules/spoke` | nee | Deze module bindt de spoke aan een hub met VPC-peering en een mesh. De onderdelen die blijven gaan plat in de root-stack. |
| `modules/registry` | nee | De images komen van ghcr.io en `dhi.io`. |
| `modules/hub-network` | nee | Een hub valt onder de No-Gos van de milestone. |
| `modules/headscale-vm` | nee | De mesh hoort bij de hub, en een testrun gebruikt de ACL van de Kapsule-API. |
| `modules/mesh-router` | nee | Om dezelfde reden als `headscale-vm`. |
| `modules/ci-runner` | nee | De testset draait vanaf de machine van de operator, en Atlantis valt onder de No-Gos. |
| `envs/dev`, `envs/stage`, `envs/prod`, `envs/hub` | nee | Eén omgeving per provider is genoeg. De root-stack vervangt `envs/dev`. |
| `deploy/bootstrap` | ja, aangepast | De state-bucket per project, gelijk aan `deploy/opentofu/ovhcloud/bootstrap/`. De oude regio `nl-ams` (`envs/dev/variables.tf`) blijft de standaard. |
| `deploy/gitops/clusters/scaleway/{dev,stage,prod}` | alleen één leaf, herschreven | Zie [De GitOps-leaf](#de-gitops-leaf). |

## De GitOps-leaf

Een leaf voor Scaleway raakt drie tests in `tests/deploy/test_ovhcloud.py`.

- `test_no_scaleway_gitops_leaf_is_left` eist dat `deploy/gitops/clusters/` alleen `ovhcloud` heeft.
  #349 verandert die test, zodat hij `ovhcloud` en `scaleway` toestaat.
- `test_scaleway_only_in_allowed_files` staat het woord "Scaleway" alleen toe in een vaste lijst bestanden en in `docs/research/` en `docs/specs/`.
  `deploy/opentofu/scaleway/`, `deploy/gitops/clusters/scaleway/`, `deploy/gitops/srdp/scaleway/` en de nieuwe recepten in de `Justfile` moeten in die lijst.
- `test_justfile_has_no_scaleway_recipe` eist dat er geen recept `scaleway` is.
  Geef de recepten een naam als `scaleway-up` en `scaleway-down`, of verander de test.

De leaf zelf volgt `deploy/gitops/clusters/ovhcloud/dev/`, met een map `infra` naar `platform/base` en een map `apps` naar `srdp/base` en een nieuwe overlay `srdp/scaleway`.
Die overlay heeft de ExternalSecrets met de store van Scaleway en external-dns met `provider: scaleway`.
De operator-Traefik uit `srdp/ovhcloud/traefik-private` hoort er niet in.
Leg de wijziging van de tests vast in `DEMO-CHANGES.md`.

## Account, rechten en resources voor een testrun

### Account

Een testrun heeft een Scaleway Organization nodig, en die bestaat nog niet voor de demo.
Het advies is één nieuw Project in de Organization van de maintainer, bijvoorbeeld `srdp-hhs-clouds`, voor #349 en #350 samen.
Een Project is de grens voor netwerk, IAM en facturering (ADR-0019 deel 1), dus het afbreken van het Project ruimt alles op wat de stack vergat.
De maintainer zet een [billing alert](https://www.scaleway.com/en/docs/billing/how-to/use-billing-alerts/) op de Organization voordat de eerste `tofu apply` draait.
Scaleway zegt zelf dat een alert een schatting is en het verbruik niet blokkeert, dus de testrun breekt de omgeving dezelfde dag af.

### Rechten

OpenTofu draait met één IAM-applicatie, bijvoorbeeld `srdp-hhs-tofu`, met een API-sleutel en een IAM-policy op alleen het testproject.
De policy krijgt de [permission sets](https://www.scaleway.com/en/docs/iam/reference-content/permission-sets/) voor Kapsule, VPC en Public Gateway, Load Balancer, Managed Databases, Object Storage met bucket policies, Secret Manager en Domains and DNS.
De applicatie maakt ook de andere IAM-applicaties en hun policies aan.
IAM is een dienst op het niveau van de Organization, dus die rechten gelden breder dan het Project.
Maak die rol daarom kortlevend, en trek de sleutel in na de run.
De exacte namen van de permission sets staan op de gelinkte pagina en volgen uit de eerste `tofu plan`.

De stack maakt vier IAM-applicaties met elk één taak.

| Applicatie | Rechten | Secret in het cluster |
|:---|:---|:---|
| DuckLake-schrijver | Object Storage lezen en schrijven, in IAM en in de bucket policy | `srdp-ducklake-s3-writer` |
| DuckLake-lezer | Object Storage alleen lezen | `srdp-ducklake-s3-reader` |
| External Secrets | Secret Manager lezen, met `SecretManagerSecretAccess` en `SecretManagerReadOnly` zoals de oude module `spoke` (regel 145 in de tag) | sleutel voor de `ClusterSecretStore` |
| external-dns | Domains and DNS schrijven, alleen op de subzone | sleutel van external-dns |

De sleutel van `srdp-hhs-tofu` staat buiten de repo, in een bestand in `~/.config/srdp-hhs/` met mode 600, volgens `AGENTS.md`.
Een voorbeeldbestand naast de stack, zoals `deploy/opentofu/ovhcloud/secrets.sh.example`, heeft alleen `CHANGE_ME_`-waarden voor `SCW_ACCESS_KEY`, `SCW_SECRET_KEY`, `SCW_DEFAULT_PROJECT_ID` en de sleutels van de S3-backend.

### Resources van de testrun met het lakehouse (#349)

- Eén bucket voor de OpenTofu-state, aangemaakt door de bootstrap en als laatste verwijderd.
- Eén VPC met één Private Network en één Public Gateway met een publiek IP.
- Eén Kapsule-cluster met één nodepool van twee of drie nodes, zonder publiek IP op de nodes.
- Eén load balancer, die de cloud controller manager voor Traefik aanmaakt.
- Eén instantie van Managed Database for PostgreSQL, zonder HA, met een private endpoint.
- Eén bucket voor DuckLake met een bucket policy.
- De secrets in Secret Manager uit `deploy/secrets.toml`.
- Eén DNS-subzone met de records van external-dns.
- De vier IAM-applicaties hierboven.

### Extra resources van de testrun met de integratielaag (#350)

- Ruimte in de nodepool voor Strimzi met Kafka, Kafka Connect, Camel, Gravitee, Prometheus en Grafana, waarschijnlijk één of twee nodes extra.
- Extra databases in dezelfde Postgres-instantie voor de Gold-ODS en voor Gravitee.
- Geen beheerde Kafka, zie [Advies over Kafka](#advies-over-kafka).

## Open punten voor de eerste run

- Of `remoteRef.key` van External Secrets een naam of pad aanneemt, of alleen `id:<SECRET_ID>`.
- De naam van de beheerrol en de beheerdatabase van Managed Database for PostgreSQL, voor `setup.pgUser` en `setup.pgDatabase`.
- Welke Kubernetes-versie en welke PostgreSQL-versie Scaleway op de dag van de run aanbiedt.
- Of elke dienst in `nl-ams` beschikbaar is.

## Bronnen

- [ADR-0019: Scaleway reference deployment](../adr/0019-scaleway-reference-deployment.md)
- [Kubernetes Kapsule](https://www.scaleway.com/en/kubernetes-kapsule/) en de [versielijst](https://www.scaleway.com/en/docs/kubernetes/reference-content/version-support-policy/)
- [Load Balancer-service in Kapsule](https://www.scaleway.com/en/docs/kubernetes/reference-content/kubernetes-load-balancer/)
- [Managed Database for PostgreSQL](https://www.scaleway.com/en/managed-postgresql-mysql/) en het [shared responsibility model](https://www.scaleway.com/en/docs/managed-databases-for-postgresql-and-mysql/reference-content/shared-responsibility-model/)
- [Bucket policies](https://www.scaleway.com/en/docs/object-storage/api-cli/bucket-policy/) en [IAM met bucket policies](https://www.scaleway.com/en/docs/object-storage/api-cli/combining-iam-and-object-storage/)
- [Secret Manager met External Secrets](https://www.scaleway.com/en/docs/secret-manager/api-cli/external-secrets/)
- [external-dns op Scaleway](https://kubernetes-sigs.github.io/external-dns/v0.14.2/tutorials/scaleway) en [een extern domein toevoegen](https://www.scaleway.com/en/docs/domains-and-dns/how-to/add-external-domain/)
- [Clusters for Apache Kafka, FAQ](https://www.scaleway.com/en/docs/clusters-for-kafka/faq/), [een cluster aanmaken](https://www.scaleway.com/en/docs/clusters-for-kafka/how-to/create-cluster/) en de [API](https://www.scaleway.com/en/developers/api/clusters-for-kafka)
- [IAM permission sets](https://www.scaleway.com/en/docs/iam/reference-content/permission-sets/)
- [Billing alerts](https://www.scaleway.com/en/docs/billing/how-to/use-billing-alerts/)
