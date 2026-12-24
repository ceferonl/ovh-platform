# Verkenning: SRDP-HHs bij Vancis (#364)

Deze notitie is een verkenning op papier, zonder account en zonder resources bij Vancis.
De bronnen zijn openbare documentatie en nieuwsberichten, opgehaald op 24 december 2026, met een link per bewering.
Een bewering zonder link komt uit deze repo en noemt het bestand.
Een eigen schatting of afleiding staat er als zodanig bij.
Tarieven en klantnamen staan niet in deze notitie.
Er is geen contact opgenomen met Vancis.

De notitie hoort bij de milestone "Verkenning: SRDP-HHs op andere clouds" en volgt de opzet van de verkenningen voor [Azure](2026-12-24-verkenning-azure.md) (#342), [Scaleway](2026-12-24-scaleway-verkenning.md) (#344) en [Open Telekom Cloud](2026-12-24-verkenning-open-telekom-cloud.md) (#363).
Ze voedt de vergelijking in #351.
Een testrun bij Vancis valt onder de No-Gos van de milestone.
Het advies over een testrun staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).

## Uitgangspunt

Anders dan bij de andere omgevingen was vooraf niet bekend wat Vancis nu levert.
Het korte antwoord is dat Vancis een managed private cloud op VMware levert, met beheer door Vancis, en geen diensten zoals beheerde Kubernetes, objectopslag of beheerde PostgreSQL publiceert.
Sinds 18 december 2026 is Vancis van Leaseweb, en Leaseweb heeft die diensten deels wel.
Deze notitie scheidt daarom wat Vancis zelf levert en wat via het platform van Leaseweb beschikbaar komt.

[ADR-0017](../adr/0017-core-platform-and-reference-deployments.md) belooft dat de kern alleen standaardinterfaces van de operator vraagt: het Postgres-protocol, de S3-API en credentials met vaste namen.
Bij Vancis zelf levert geen beheerde dienst die interfaces.
SRDP-HHs moet ze dan zelf draaien, op virtuele machines van Vancis.
De chart kan dat al, met Garage voor de opslag (`deploy/kubernetes/srdp-chart/values.yaml`, regel 692) en een Postgres in het cluster (`.github/instructions/deploy.instructions.md`, sectie PostgreSQL).

De vergelijking gaat over één testomgeving zoals in #66 en pad C op OVHcloud, zonder hub, Atlantis, stage of prod (No-Gos van de milestone).

## Aanbod, eigenaar en geschiedenis

### Eigenaar

Leaseweb heeft Vancis per 18 december 2026 overgenomen ([Vancis](https://vancis.nl/vancis-gaat-verder-als-onderdeel-van-leaseweb/), [Computable](https://www.computable.nl/2026/12/21/leaseweb-weekt-vancis-los-van-your-cloud/), [ITdaily](https://itdaily.com/news/business/leaseweb-acquires-vancis/)).
Vancis gaat verder onder de eigen naam, met de toevoeging "powered by Leaseweb" ([Vancis](https://vancis.nl/vancis-gaat-verder-als-onderdeel-van-leaseweb/)).
Klanten houden volgens de aankondiging hun contactpersonen, contracten en serviceniveaus, en krijgen toegang tot het platform van Leaseweb en tot 26 datacenters ([Dutch IT Channel](https://www.dutchitchannel.nl/news/768003/vancis-gaat-verder-als-onderdeel-van-leaseweb)).
Volgens de kop van Computable wordt Vancis daarmee losgemaakt van Your.Cloud ([Computable](https://www.computable.nl/2026/12/21/leaseweb-weekt-vancis-los-van-your-cloud/)).
Leaseweb is een Nederlands bedrijf met het hoofdkantoor in Amsterdam, in private handen en zonder buitenlandse moeder ([EU Sovereignty Score](https://eusovereigntyscore.eu/nl/vendors/leaseweb)).

De overname is zes dagen oud.
Wat Leaseweb met het aanbod van Vancis doet, staat nog niet in een openbare bron.

### Geschiedenis

- 2008: Vancis start als dochter van SARA, de ICT-dienstverlener van het hoger onderwijs ([Computable](https://www.computable.nl/2026/12/21/leaseweb-weekt-vancis-los-van-your-cloud/), [over Vancis](https://vancis.nl/over-vancis/)).
- 2012: SURF neemt SARA over, en Vancis komt als zelfstandige partij onder de holding van SURF ([Computable](https://www.computable.nl/2026/12/21/leaseweb-weekt-vancis-los-van-your-cloud/)).
- 30 maart 2016: SURF verkoopt Vancis aan Strikwerda Investments ([Telecompaper](https://www.telecompaper.com/news/strikwerda-investments-nieuwe-eigenaar-vancis--1136053)).
- Februari 2017: Interxion neemt de datacenteractiviteiten van Vancis op Amsterdam Science Park over. Vancis houdt de cloud- en managed services ([Emerce](https://www.emerce.nl/wire/interxion-acquireert-datacenter-activiteiten-vancis)).
- 2019: Vancis, toen deel van Total Specific Hosting, neemt DatacenterNext over en gaat met die partij verder onder de naam Vancis ([Dutch IT Channel](https://www.dutchitchannel.nl/people/110708/arnold-juffer-leidt-fusiebedrijf-vancis-en-datacenternext)). Total Specific Hosting heet later Your.Cloud ([Computable](https://www.computable.nl/2026/12/21/leaseweb-weekt-vancis-los-van-your-cloud/)).
- 18 december 2026: Leaseweb neemt Vancis over.

### Huidig aanbod

De site van Vancis noemt vier vormen van de Vancis cloud ([Vancis cloud](https://vancis.nl/cloud-connectivity/vancis-cloud/)).

- Vancis core cloud, de IaaS met "veel selfservice".
- Vancis power cloud, een private omgeving voor zware toepassingen.
- Vancis protect cloud, een doel voor back-up en uitwijk.
- Vancis Edge cloud, op de locatie van de klant.

Daarnaast levert Vancis connectiviteit, back-up en disaster recovery als dienst, een SOC met SIEM, firewalls en een werkplek ([security en compliance](https://vancis.nl/security-compliance/), [modern workplace](https://vancis.nl/modern-workplace/), [cloud en connectivity](https://vancis.nl/cloud-connectivity/)).
De clouds van Vancis zijn "geoptimaliseerde VMware based clouds", en Vancis draait ook in Azure en AWS ([over Vancis](https://vancis.nl/over-vancis/)).
Leaseweb noemt een VMware Cloud Service Provider Pinnacle-partnerschap ([Vancis](https://vancis.nl/vancis-gaat-verder-als-onderdeel-van-leaseweb/)).

Op de pagina's van Vancis staan geen beheerde Kubernetes, geen objectopslag met een S3-API, geen beheerde PostgreSQL, geen beheerde Kafka en geen DNS-dienst ([home](https://vancis.nl/), [cloud en connectivity](https://vancis.nl/cloud-connectivity/), [onderwijs](https://vancis.nl/onderwijs/), [onderzoek](https://vancis.nl/onderzoek/)).
De pagina over Vancis noemt "virtuele machines en containers" alleen in het voorbijgaan, zonder product ([over Vancis](https://vancis.nl/over-vancis/)).

Vancis heeft volgens zijn eigen opgave ISO 9001, ISO/IEC 27001, 27017 en 27018, NEN 7510 en ISAE 3402 type I ([kwaliteit](https://vancis.nl/over-vancis/kwaliteit/)).
De certificaten zelf zijn niet ingezien.

### Model

De cloudpagina zegt dat de klant veel diensten "zelf via de portal" beheert ([Vancis cloud](https://vancis.nl/cloud-connectivity/vancis-cloud/)).
Een API, een Terraform-provider of een OpenTofu-provider van Vancis staat niet op de site.
De diensten worden verkocht via een adviesgesprek en een contactformulier, met "pay-per-use contracten" ([over Vancis](https://vancis.nl/over-vancis/), [DRaaS](https://vancis.nl/security-compliance/draas-disaster-recovery-as-a-service/)).

Onze eigen afleiding is dat Vancis een dienst op contract is, met inrichting door Vancis en een portal voor de dagelijkse wijzigingen.
Welk product die portal is, en of er een API achter zit, staat nergens.
Als het VMware Cloud Director is, bestaat daarvoor de OpenTofu-provider `vmware/vcd`, maar dat is niet nagegaan.

### Verhouding tot SURF

Vancis noemt zich een spin-off van SURFsara ([onderzoek](https://vancis.nl/onderzoek/)).
In 2016 contracteerde SURFnet Vancis als een van de leveranciers van clouddiensten via SURFcumulus ([Dutch IT Channel 2016](https://www.dutchitchannel.nl/news/59390/surfnet-gunt-vancis-als-cloudleverancier-voor-nederlands-onderwijs-en-onderzoek)).
Vancis is nu een van de gecontracteerde leveranciers onder de raamovereenkomst GÉANT OCRE 2024, die SURF voor Nederland afsluit ([Vancis OCRE](https://vancis.nl/public-pricelist-ocre-2024/), [Dutch IT Channel 2025](https://www.dutchitchannel.nl/news/591105/vancis-neemt-deel-aan-g%C3%A9ant-ocre-2024-mantelovereenkomst)).
Instellingen nemen die diensten af via SURFcumulus, zonder eigen aanbesteding ([Computable 2025](https://computable.nl/2025/03/25/onderzoeks-en-onderwijsveld-kan-voor-450-miljoen-aan-clouddiensten-inkopen)).
Onder dezelfde overeenkomst staan ook OVHcloud en T-Systems ([Computable 2025](https://computable.nl/2025/03/25/onderzoeks-en-onderwijsveld-kan-voor-450-miljoen-aan-clouddiensten-inkopen)).
De onderwijspagina noemt SURFconext en SURFcumulus ([onderwijs](https://vancis.nl/onderwijs/)).

Het SURF Developer Platform (#343) is het eigen platform van SURF, met Kubernetes en beheerde diensten (milestone, "Problem / Opportunity").
Vancis is een commerciële leverancier onder een raamovereenkomst van SURF, en geen deel van SURF.
De twee overlappen dus niet als product, alleen in de doelgroep.

## Locatie van de datacenters

Vancis noemt geen stad, alleen "Hosting in de top datacenters op Nederlandse bodem" ([over Vancis](https://vancis.nl/over-vancis/)).
Het bedrijf zit in Almere ([over Vancis](https://vancis.nl/over-vancis/)).
De eigen datacenters op Amsterdam Science Park gingen in 2017 naar Interxion ([Emerce](https://www.emerce.nl/wire/interxion-acquireert-datacenter-activiteiten-vancis)), en Vancis bood daarna colocatie aan via een samenwerking met Interxion.
Waar de Vancis cloud nu draait, staat niet in een openbare bron.

Leaseweb heeft voor objectopslag de regio `nl-01` ([developer](https://developer.leaseweb.com/aws/)), en Managed Kubernetes is in Nederland beschikbaar ([Kubernetes](https://kb.leaseweb.com/?p=10295)).
Welke datacenters daarachter staan, is niet nagegaan.

## Score in "Later: volledig Europees"

[EU Sovereignty Score](https://eusovereigntyscore.eu/nl) heeft geen pagina voor Vancis, want `eusovereigntyscore.eu/nl/vendors/vancis` geeft 404.
De nieuwe eigenaar [Leaseweb](https://eusovereigntyscore.eu/nl/vendors/leaseweb) scoort 59 van 100, laatst gecontroleerd op 9 oktober 2026.
In de termen van de tabel ["Later: volledig Europees"](../reference/keuzes-nu-en-later.md#later-volledig-europees) is dat J 100, L 40 en B 45.
Leaseweb past dus niet, want de grens is J 100 en L en B elk minstens 80.
OVHcloud staat in dezelfde tabel op 100 / 60 / 55, dus Leaseweb scoort lager op lock-in en op broncode en runtime.

Onze eigen afleiding is dat de score van Leaseweb ook voor Vancis een redelijke maat is.
J is 100, want beide bedrijven zijn Nederlands.
Bij Vancis zou B naar verwachting niet hoger uitvallen, omdat de cloud op VMware draait, en dat is gesloten software van een Amerikaanse eigenaar.
De rij voor Vancis in `docs/reference/keuzes-nu-en-later.md` volgt met de vergelijking van #351.

## Onderdelen

De kolom "Dienst van Vancis" noemt alleen wat Vancis zelf publiceert.
Wat via het platform van Leaseweb komt, staat in de laatste kolom.
"Zelf" betekent een pod of Job in een eigen cluster op virtuele machines van Vancis, uit de chart van SRDP.
De laatste kolom zegt wat een testrun anders bouwt dan de OVHcloud-stack.

### Lakehouse

| Onderdeel van SRDP-HHs | Dienst van Vancis | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kubernetes-cluster | geen | zelf | ja | Een eigen cluster op VM's van de Vancis core cloud, bijvoorbeeld met K3s of Gardener uit de tabel "Later: volledig Europees". Dat vervangt `ovh_cloud_project_kube` door een eigen installatie, met upgrades door het team. Via Leaseweb bestaat [Managed Kubernetes](https://kb.leaseweb.com/?p=10295), met een beheerd control plane, CNCF-conformiteit ([cncf/k8s-conformance](https://github.com/cncf/k8s-conformance/tree/master/v1.36/leaseweb)) en bestellen via de Customer Portal ([bestellen](https://kb.leaseweb.com/?p=14353)). |
| Virtuele machines | Vancis core cloud op VMware | beheerd | ja | VM's in plaats van een beheerde node pool. Wie de VM's aanmaakt, Vancis of de klant via de portal, hangt af van het contract. |
| Netwerk en uitgaand verkeer | connectiviteit van Vancis ([cloud en connectivity](https://vancis.nl/cloud-connectivity/)) | beheerd | ja | Netwerk, firewall en uitgaand verkeer richt Vancis in op contract. Managed Kubernetes van Leaseweb heeft nog geen privénetwerk ([limieten](https://kb.leaseweb.com/kb/managing-a-kubernetes-cluster/limits-known-issues/)). |
| Ingress (Traefik) en load balancer | geen | zelf | ja | Pad C gebruikt een NodePort met een Floating IP en `publishedService.enabled: false` (`deploy/gitops/srdp/base/helmrelease.yaml`, regels 40 tot 42). Op VM's van Vancis wordt dat een NodePort of `hostPort` achter een publiek IP of een firewall van Vancis. Op Managed Kubernetes van Leaseweb heeft elk cluster drie publieke IP's ([limieten](https://kb.leaseweb.com/kb/managing-a-kubernetes-cluster/limits-known-issues/)), en of een Service van type `LoadBalancer` werkt, staat niet in de documentatie. |
| TLS-certificaten | geen | zelf | nee | De publieke Traefik gebruikt `tlsChallenge`, en dat werkt op elke cloud. |
| DNS | geen | geen dienst van Vancis (advies) | nee | external-dns heeft geen provider voor Vancis of Leaseweb ([providers](https://github.com/kubernetes-sigs/external-dns/tree/master/provider)). Leaseweb heeft DNS met de resource `leaseweb_dns_resource_record_set` ([provider](https://github.com/LeaseWeb/terraform-provider-leaseweb/tree/main/docs/resources)). Een testrun zet de A-records in de zone bij OVHcloud, zoals de andere verkenningen. |
| PostgreSQL (Zitadel, Dagster, Marquez, DuckLake-catalogus) | geen | zelf | ja | Pad C gebruikt een managed Postgres met `verify-full` (#196). Zonder beheerde dienst draait Postgres in het cluster, met de subchart `zitadel-db`, of op een eigen VM. Back-up en herstel worden eigen werk. Bij Leaseweb is geen beheerde PostgreSQL gevonden. |
| HR-bron (`hr-source`) | geen | zelf | nee | De chart draait de bron in het cluster (#191), op elke cloud gelijk. |
| Objectopslag van DuckLake | geen | zelf | ja | Garage in het cluster met `garage.enabled` (`deploy/kubernetes/srdp-chart/values.yaml`, regel 692), met `urlStyle: path` (regel 683). Via Leaseweb bestaat [Object Storage](https://kb.leaseweb.com/kb/object-storage/object-storage-overview/) met een S3-API in `nl-01`, zie [Advies voor de opslag](#advies-voor-de-opslag). |
| Secrets | geen | zelf | ja | External Secrets heeft geen provider voor Vancis of Leaseweb ([providerlijst](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)). Zie [Secrets](#secrets). |
| GitOps | geen | zelf | ja | Zie [OpenTofu en GitOps](#opentofu-en-gitops). |
| Images | geen | geen dienst van Vancis | nee | De images komen van ghcr.io en `dhi.io`, dus de cluster heeft uitgaand verkeer naar internet nodig. |
| Dagster, dlt, Marquez, Zitadel, oauth2-proxy, OEAPI-API, Streamlit | geen | zelf | nee | De chart draait ze in het cluster, met dezelfde values als op OVHcloud behalve domein, Postgres-host en S3-endpoint. |
| Persistente volumes | opslag van VMware | beheerd | deels | Op VM's van Vancis vraagt dat de vSphere-CSI-driver of lokale opslag op de nodes. Op Managed Kubernetes van Leaseweb is de StorageClass `cloudstack-custom` met alleen `ReadWriteOnce` ([volumes](https://kb.leaseweb.com/kb/kubernetes/kubernetes-kubernetes-persistent-volumes/)). |
| Operator-toegang | geen | zelf | ja | Pad C gebruikt een Headscale-mesh met een tweede Traefik (ADR-0015, #297). Op VM's van Vancis bereikt de operator de API-server via een VPN of een firewallregel van Vancis. Of het control plane van Leaseweb op IP te beperken is, staat niet in de documentatie. |
| OpenTofu en state | geen provider van Vancis | geen | ja | Zie [OpenTofu en GitOps](#opentofu-en-gitops). |
| Kostenbewaking | geen | geen | ja | Een budgetalert is niet gevonden, bij Vancis noch bij Leaseweb. Bij een contract met Vancis liggen de kosten vooraf vast, en dan is een alert minder nodig. |

### Integratielaag

| Onderdeel van SRDP-HHs | Dienst van Vancis | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kafka | geen | zelf | ja | OVHcloud levert een managed Kafka met een certificaat en ACL's per gebruiker (spike #165). Bij Vancis en bij Leaseweb is geen beheerde Kafka gevonden. Zie [Advies voor de broker](#advies-voor-de-broker). |
| Kafka Connect met Debezium | geen | zelf | ja | Connect draait in het cluster, met het image uit `deploy/docker/hhs-kafka-connect/`. |
| Camel (UC3 en SOAP), SFTP-ontvanger en SOAP-stub | geen | zelf | nee | Deze draaien in het cluster volgens de manifesten van #105. |
| Gateway (Gravitee) en de database van Gravitee | geen | zelf | nee | Een extra database in de eigen Postgres. |
| Gold-ODS | geen | zelf | ja | Een extra database in de eigen Postgres, aangemaakt door `srdp-setup`. Op OVHcloud is dat de managed Postgres. |
| Monitoring van pad D (Prometheus en Grafana) | geen | zelf | nee | De testset van #341 controleert de monitoring van pad D, dus die stack draait gelijk aan Compose. |

## Koppelingen

De tabel zet elke koppeling tussen de onderdelen naast de vorm op OVHcloud.
De kolom "Bij Vancis" gaat uit van een eigen cluster op VM's van Vancis, met Garage en Postgres in het cluster.
Een koppeling binnen het cluster verandert niet, en staat er alleen in als de testset hem controleert.

| Koppeling | Op OVHcloud | Bij Vancis | Wat moet anders |
|:---|:---|:---|:---|
| Internet naar Traefik | Floating IP met een NodePort (pad C) | Publiek IP of NAT van Vancis naar een NodePort | De firewall of NAT van Vancis stuurt poort 80 en 443 door. Dat richt Vancis in op contract. |
| Let's Encrypt naar Traefik | `tlsChallenge` | `tlsChallenge` | niets |
| DNS naar Traefik | external-dns met provider `ovh` (`deploy/gitops/srdp/ovhcloud/external-dns/`) | A-record in de zone bij OVHcloud | Het publieke IP als A-record, met de hand of met een sleutel voor de OVHcloud-zone. |
| Nodes naar internet (images, ACME, GitHub) | publiek netwerk of gateway van pad C | uitgaand verkeer via de firewall van Vancis | De firewall laat ghcr.io, `dhi.io`, Let's Encrypt en GitHub door. |
| Operator naar de Kubernetes-API | mesh (pad C) of publiek endpoint | VPN of firewallregel van Vancis | Een regel voor alleen het IP van de operator, of de mesh van ADR-0015 op een eigen VM. |
| Secrets naar het cluster | External Secrets met provider `ovh` (`deploy/gitops/clusters/ovhcloud/dev/apps/clustersecretstore.yaml`) | Kubernetes-Secrets met vaste namen, gemaakt door de operator | Geen `ClusterSecretStore`, zie [Secrets](#secrets). |
| Dagster en `srdp-setup` naar de catalogus | managed Postgres, `verify-full` | Postgres in het cluster | `setup.pgUser` en `setup.pgDatabase` volgen de eigen Postgres, in plaats van `avnadmin` en `defaultdb` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`, regels 19 tot 21). TLS naar de eigen Postgres vraagt een eigen CA. |
| Dagster en dlt naar de opslag (schrijven) | S3-gebruiker met een policy voor lezen en schrijven | Garage-sleutel met lees- en schrijfrecht op de bucket | Secret `srdp-ducklake-s3-writer` met de sleutel uit Garage. |
| Apps naar de opslag (lezen) | S3-gebruiker met een leespolicy | Garage-sleutel met alleen leesrecht | Secret `srdp-ducklake-s3-reader`. De testset controleert dat een app niet kan schrijven. |
| Apps naar de catalogus (lezen) | rol `ducklake_reader` | rol `ducklake_reader` | niets, want `srdp-setup` maakt de rol aan in de eigen Postgres (`.github/instructions/deploy.instructions.md`, sectie PostgreSQL). |
| Debezium naar de HR-bron | logische replicatie op `hr-source` | logische replicatie op `hr-source` | niets, want de bron draait in het cluster. |
| Debezium (Connect) naar Kafka | beheerde Connect naar beheerde Kafka, mTLS per gebruiker | Connect in het cluster naar Strimzi, mTLS of SCRAM per gebruiker | Een `KafkaUser` per client met ACL's, zodat `just hhs-check-kafka-access` dezelfde weigeringen ziet. |
| Gold-listener en Camel naar Kafka | mTLS per gebruiker | via Strimzi, per gebruiker | Dezelfde ACL's als in `deploy/docker/hhs-kafka-init.sh`. |
| Camel naar de Gold-ODS | managed Postgres | Postgres in het cluster | Host en CA van de eigen Postgres. |
| Camel naar de SFTP-ontvanger en de SOAP-stub | in het cluster | in het cluster | niets |
| Gravitee naar de OEAPI-API | in het cluster | in het cluster | niets |
| Prometheus naar de doelen | in het cluster | in het cluster | niets |

## Advies voor de opslag

Vancis publiceert geen objectopslag met een S3-API.
Er zijn twee opties.

- Garage in het eigen cluster, met `garage.enabled`. Dat is de terugvaloptie van de andere verkenningen, en hier de enige optie bij Vancis zelf. De instelling beheert dan de opslag en de back-up zelf (`docs/reference/keuzes-nu-en-later.md`, rij "Opslag" van "Later: volledig Europees").
- Object Storage van Leaseweb in `nl-01`, op `https://nl.object-storage.io` ([developer](https://developer.leaseweb.com/aws/)).

Over Object Storage van Leaseweb zegt de documentatie het volgende.

| Punt | Wat Leaseweb zegt | Gevolg voor SRDP |
|:---|:---|:---|
| Adressering | De voorbeelden tonen virtual-hosted en path-style ([overzicht](https://kb.leaseweb.com/kb/object-storage/object-storage-overview/)) | `DuckLakeSettings` kent beide (`src/srdp/io/ducklake.py`, regel 132). |
| Regio | `us-east-1` mag niet als regio, en scripts gebruiken `nl-01` ([aan de slag](https://kb.leaseweb.com/kb/object-storage/object-storage-getting-started-with-object-storage/)) | Zet `region` op `nl-01` (`src/srdp/io/ducklake.py`, regel 133). |
| Rechten | Bucket policies in JSON met een `urn:sgws:s3:::`-resource, gebruikers en lokale groepen met een groepspolicy, en sleutels per gebruiker uit de Customer Portal ([overzicht](https://kb.leaseweb.com/kb/object-storage/object-storage-overview/), [aan de slag](https://kb.leaseweb.com/kb/object-storage/object-storage-getting-started-with-object-storage/)) | Een schrijf- en een leesgebruiker met elk een sleutel lijken mogelijk. De `sgws`-prefix is van NetApp StorageGRID, en dat is onze eigen afleiding uit de naam. |
| Lijst van S3-operaties | Niet gepubliceerd | Of DuckDB `httpfs` erop werkt, volgt pas uit een test. |
| Netwerk | Verkeer van Managed Kubernetes naar Object Storage gaat over het publieke netwerk ([limieten](https://kb.leaseweb.com/kb/managing-a-kubernetes-cluster/limits-known-issues/)) | Geen privé-endpoint, dus TLS naar een publiek adres. |

Het advies bij Vancis zelf is Garage in het cluster.
De reden is dat Vancis geen opslag met een S3-API publiceert, en dat de chart Garage al kent.
Object Storage van Leaseweb hoort bij een verkenning van Leaseweb, en niet bij Vancis.

## Advies voor de broker

Vancis en Leaseweb publiceren geen beheerde Kafka.
Het advies is daarom Strimzi in het eigen cluster, met Kafka Connect ook in het cluster.
Strimzi 1.4.0 ondersteunt Kafka 4.3.0 tot en met 4.4.0 ([release](https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0)), en de demo draait `dhi.io/kafka:4.4.0` (`deploy/docker/docker-compose.hhs.yml`, regel 112).
Met Kafka-ACL's op topics en groepen kan `etl.event_access_check` een vreemde consumentengroep weigeren (`check_foreign_group_is_denied` in `projects/hhs-hr/src/etl/event_access_check.py`, regel 79).
Het team beheert dan de upgrades van Strimzi en Kafka, zoals [#165](2026-12-23-managed-kafka-ovhcloud.md#vraag-5-eigen-cluster) beschrijft.

Dit beantwoordt voor Vancis de open vraag van de milestone over een beheerde Kafka of een eigen Kafka in het cluster, omdat er geen beheerde keuze is.

## Secrets

Vancis publiceert geen secret manager, en External Secrets heeft geen provider voor Vancis of Leaseweb ([providerlijst](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)).
Er zijn twee wegen naast de `ClusterSecretStore` van pad C (#127).

- Kubernetes-Secrets met de vaste namen uit `deploy/secrets.toml`, gemaakt door de operator. In kind doet `just local-secrets` dat met `src/srdp/setup/local_secrets.py` (`Justfile`, regels 125 tot 127).
- OpenBao in het cluster met de provider `openbao` van External Secrets. Dan staat er een tweede stateful dienst in het cluster.

Het advies voor een testrun is de eerste weg, omdat een testrun geen blijvende secret-opslag nodig heeft en de vaste namen dan gelijk blijven.

## OpenTofu en GitOps

### OpenTofu

Bij Vancis zelf werkt OpenTofu niet zoals op OVHcloud.
Vancis publiceert geen API en geen provider, dus de VM's, het netwerk, de firewall en de publieke IP's komen er via de portal of via Vancis op contract.
Als de portal VMware Cloud Director is, kan de provider `vmware/vcd` de VM's en het netwerk aanmaken, maar dat moet Vancis bevestigen.

Leaseweb heeft een provider `leaseweb/leaseweb`, versie 1.32.1 van 23 oktober 2026 ([releases](https://github.com/LeaseWeb/terraform-provider-leaseweb/releases)), die ook in de registry van OpenTofu staat ([registry](https://registry.opentofu.org/v1/providers/leaseweb/leaseweb/versions)).
De resources dekken dedicated servers, IP-beheer, DNS-records en public cloud: instances, images, IP's, load balancers en target groups ([resources](https://github.com/LeaseWeb/terraform-provider-leaseweb/tree/main/docs/resources)).
Er is geen resource voor een Kubernetes-cluster, voor Object Storage of voor sleutels van Object Storage.
Een cluster van Managed Kubernetes komt er dus via de Customer Portal ([bestellen](https://kb.leaseweb.com/?p=14353)).

De handmatige stappen bij Vancis worden de volgende, als eigen afleiding.

1. Vancis maakt op contract de VM's, het netwerk, de firewallregels en het publieke IP aan, of de operator doet dat in de portal.
2. De operator installeert Kubernetes op de VM's, bijvoorbeeld K3s, en haalt de kubeconfig op.
3. De operator maakt de Secrets met de vaste namen.
4. De operator zet de A-records in de zone bij OVHcloud.

### GitOps

Flux werkt op elk cluster met een kubeconfig, dus GitOps hangt niet af van Vancis.
Een leaf onder `deploy/gitops/clusters/` raakt `test_no_scaleway_gitops_leaf_is_left` in `tests/deploy/test_ovhcloud.py` (regel 26), want die eist dat er alleen `ovhcloud` staat.
Het advies is geen leaf voor Vancis, en de chart met Helm te installeren, zoals de verkenningen voor Azure en Open Telekom Cloud adviseren.
Zo blijft de test gelijk, en komt er geen blijvende omgeving buiten OVHcloud.

## Wat een testrun nodig heeft

Deze sectie is een eigen schatting voor het geval dat een volgende milestone toch een testrun kiest.

### Account en contract

- Een contract of proefomgeving bij Vancis, want self-service bestellen staat niet op de site. Dat vraagt een gesprek met Vancis, en dat valt buiten dit issue.
- Uit welk account en budget de run draait, legt de maintainer vast (milestone, "Nog niet vastgelegd").
- Een afspraak dat Vancis de omgeving direct na de run afbreekt.

### Rechten

- Een account in de portal van Vancis met rechten op alleen de testomgeving.
- Geen toegang tot de omgeving van een instelling.
- De gegevens van dat account staan buiten de repo, in een bestand in `~/.config/srdp-hhs/` met mode 600, volgens `AGENTS.md`.

### Resources

Dit is afgeleid van de omgeving van #66 (twee nodes `b3-8`, `deploy/opentofu/ovhcloud/cluster.tf`) en van de andere verkenningen.

| Resource | Lakehouse | Met integratielaag |
|:---|:---|:---|
| VM's voor Kubernetes | 3, van ongeveer 4 vCPU en 16 GiB, één als control plane | Daarbij 3 VM's voor de brokers van Strimzi, of grotere VM's |
| Opslag | Disks voor Garage, Postgres, Traefik (ACME) en de Dagster-data | Daarbij een disk per broker |
| Netwerk | Eén netwerk, een publiek IP en firewallregels voor 80, 443 en de operator | Gelijk |
| DNS | A-records in de zone bij OVHcloud | Gelijk |
| Looptijd | Enkele uren per run, daarna afbreken | Gelijk |

## Samenvatting en advies

Vancis is een Nederlandse managed service provider met een private cloud op VMware, wortels bij SARA en SURF, en een plek in de raamovereenkomst OCRE 2024 van SURF.
Sinds 18 december 2026 is Vancis van Leaseweb.
Vancis publiceert geen beheerde Kubernetes, objectopslag, PostgreSQL, Kafka of DNS, en geen API of provider voor OpenTofu.
SRDP-HHs kan op VM's van Vancis draaien, maar dan draait het team elk onderdeel zelf, en de belofte van ADR-0017 wordt niet getest tegen beheerde diensten.

### Advies per onderdeel

1. Het cluster is een eigen Kubernetes op VM's van de Vancis core cloud, bijvoorbeeld K3s.
2. De opslag is Garage in het cluster met `url_style` `path`.
3. De catalogus is een eigen Postgres in het cluster.
4. De broker is Strimzi in het cluster met Kafka 4.4 en een eigen Kafka Connect.
5. De secrets zijn Kubernetes-Secrets met de vaste namen, zonder `ClusterSecretStore`.
6. De chart komt er met Helm, zonder GitOps-leaf.
7. Netwerk, firewall en publiek IP richt Vancis in op contract.

### Advies over een testrun

Het advies is geen testrun bij Vancis.

- Vancis levert geen van de standaardinterfaces als beheerde dienst. Een testrun test dus de eigen installatie van Kubernetes, Garage en Postgres, en niet de provider. Dat bewijs levert de Beelink al met Compose, en kind met de chart.
- Vancis werkt op contract met inrichting door Vancis, en publiceert geen API of provider. Een testrun vraagt dus een gesprek en een contract, en de runs van deze milestone zijn self-service.
- De overname door Leaseweb is zes dagen oud. Wat Vancis na de integratie levert, is nog niet bekend.
- Leaseweb scoort met 100 / 40 / 45 lager dan OVHcloud met 100 / 60 / 55, op lock-in en op broncode en runtime. Een overstap wint dus niets aan soevereiniteit.
- De milestone sluit een testrun bij Vancis uit, dus een testrun wordt in elk geval een volgende milestone.

Een testrun wordt zinvol als een hogeschool al bij Vancis host en SRDP-HHs daar wil draaien.
Dan is de vraag eerder of Vancis een cluster voor de instelling beheert, en dat is een gesprek en geen testrun.
Het platform van Leaseweb, met Managed Kubernetes en Object Storage in Nederland, is een eigen verkenning waard als #351 een Nederlandse aanbieder zoekt.
Die verkenning is geen deel van dit issue.

### Open punten

Deze vragen kan alleen Vancis beantwoorden.

- Welke datacenters de Vancis cloud nu gebruikt, en of die na de overname naar Leaseweb gaan.
- Welk product de portal van de Vancis core cloud is, en of er een API of een provider voor OpenTofu achter zit, zoals `vmware/vcd` bij VMware Cloud Director.
- Of de klant VM's, netwerken en firewallregels zelf in de portal aanmaakt, of dat Vancis dat op contract doet.
- Of Vancis een beheerd Kubernetes-cluster levert, op VMware of via Leaseweb, en wie dan het control plane beheert.
- Of Vancis-klanten Managed Kubernetes en Object Storage van Leaseweb onder hun Vancis-contract of onder OCRE 2024 kunnen afnemen.
- Of het aanbod onder OCRE 2024 en SURFcumulus na de overname gelijk blijft.
- Of de vSphere-CSI-driver op de VM's van Vancis beschikbaar is voor persistente volumes.

Deze vragen kan alleen Leaseweb beantwoorden.

- Of een Service van type `LoadBalancer` op Managed Kubernetes een publiek IP krijgt, zodat Traefik zonder NodePort werkt.
- Of het control plane van Managed Kubernetes op IP te beperken is.
- Welke S3-operaties Object Storage ondersteunt, en of DuckDB 2.0 met `httpfs` erop schrijft.

## Bronnen

- Vancis: [home](https://vancis.nl/), [over Vancis](https://vancis.nl/over-vancis/), [kwaliteit](https://vancis.nl/over-vancis/kwaliteit/), [Vancis cloud](https://vancis.nl/cloud-connectivity/vancis-cloud/), [cloud en connectivity](https://vancis.nl/cloud-connectivity/), [onderwijs](https://vancis.nl/onderwijs/), [onderzoek](https://vancis.nl/onderzoek/), [OCRE 2024](https://vancis.nl/public-pricelist-ocre-2024/) en [aankondiging van de overname](https://vancis.nl/vancis-gaat-verder-als-onderdeel-van-leaseweb/)
- Nieuws over de overname: [Computable](https://www.computable.nl/2026/12/21/leaseweb-weekt-vancis-los-van-your-cloud/), [ITdaily](https://itdaily.com/news/business/leaseweb-acquires-vancis/), [Dutch IT Channel](https://www.dutchitchannel.nl/news/768003/vancis-gaat-verder-als-onderdeel-van-leaseweb) en [Emerce](https://www.emerce.nl/wire/nederlandse-combinatie-biedt-publieke-gereguleerde-organisaties-sterk-europees-alternatief)
- Geschiedenis: [Telecompaper 2016](https://www.telecompaper.com/news/strikwerda-investments-nieuwe-eigenaar-vancis--1136053), [Emerce 2017](https://www.emerce.nl/wire/interxion-acquireert-datacenter-activiteiten-vancis) en [Dutch IT Channel 2019](https://www.dutchitchannel.nl/people/110708/arnold-juffer-leidt-fusiebedrijf-vancis-en-datacenternext)
- SURF: [Dutch IT Channel 2016](https://www.dutchitchannel.nl/news/59390/surfnet-gunt-vancis-als-cloudleverancier-voor-nederlands-onderwijs-en-onderzoek), [Dutch IT Channel 2025](https://www.dutchitchannel.nl/news/591105/vancis-neemt-deel-aan-g%C3%A9ant-ocre-2024-mantelovereenkomst) en [Computable 2025](https://computable.nl/2025/03/25/onderzoeks-en-onderwijsveld-kan-voor-450-miljoen-aan-clouddiensten-inkopen)
- [EU Sovereignty Score voor Leaseweb](https://eusovereigntyscore.eu/nl/vendors/leaseweb)
- Leaseweb: [Managed Kubernetes](https://kb.leaseweb.com/?p=10295), [bestellen](https://kb.leaseweb.com/?p=14353), [limieten](https://kb.leaseweb.com/kb/managing-a-kubernetes-cluster/limits-known-issues/), [volumes](https://kb.leaseweb.com/kb/kubernetes/kubernetes-kubernetes-persistent-volumes/), [Object Storage](https://kb.leaseweb.com/kb/object-storage/object-storage-overview/), [S3-endpoints](https://developer.leaseweb.com/aws/) en [CNCF-conformiteit](https://github.com/cncf/k8s-conformance/tree/master/v1.36/leaseweb)
- [OpenTofu-provider `leaseweb`](https://github.com/LeaseWeb/terraform-provider-leaseweb)
- [Providers van External Secrets](https://github.com/external-secrets/external-secrets/tree/main/providers/v1) en [providers van external-dns](https://github.com/kubernetes-sigs/external-dns/tree/master/provider)
- [Strimzi 1.4.0](https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0)
