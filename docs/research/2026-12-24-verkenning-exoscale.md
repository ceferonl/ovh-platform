# Verkenning: SRDP-HHs op Exoscale (#366)

Deze notitie is een verkenning op papier, zonder account en zonder resources in de cloud.
De bronnen zijn openbare documentatie, opgehaald op 24 december 2026, met een link per bewering.
Een bewering zonder link komt uit deze repo en noemt het bestand.
Een eigen schatting of afleiding staat er als zodanig bij.
Tarieven en klantnamen staan niet in deze notitie.

De notitie hoort bij de milestone "Verkenning: SRDP-HHs op andere clouds".
Ze volgt de opzet van de verkenningen voor [Azure](2026-12-24-verkenning-azure.md) (#342), [Scaleway](2026-12-24-scaleway-verkenning.md) (#344) en [Open Telekom Cloud](2026-12-24-verkenning-open-telekom-cloud.md) (#363).
Ze voedt de vergelijking in #351.
Een testrun op Exoscale valt onder de No-Gos van de milestone.
Het advies over een testrun staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).

## Uitgangspunt

Exoscale is een merk van Akenes SA in Lausanne, onder Zwitsers recht ([voorwaarden](https://www.exoscale.com/terms/), sectie 14.9).
Akenes is voor 100% een dochter van A1 Telekom Austria Group ([jaarverslag A1 2025](https://a1.com/wp-content/uploads/sites/6/2026/05/A1-Group-Annual-financial-report-2025.pdf)).
De API van Exoscale begon op Apache CloudStack, en Exoscale is daar "gradually" van weggegroeid ([changelog](https://changelog.exoscale.com/deprecation-api-v1-as-of-may-1st-2024/)).
API v2 volgt OpenAPI en draait sinds november 2020, en de CloudStack-API v1 is sinds 1 mei 2024 uitgefaseerd (zelfde bron).
Voor SRDP-HHs telt alleen de beheerde laag, met SKS, DBaaS, SOS en de OpenTofu-provider.

[ADR-0017](../adr/0017-core-platform-and-reference-deployments.md) belooft dat de kern alleen standaardinterfaces van de operator vraagt: het Postgres-protocol, de S3-API en credentials met vaste namen.
Exoscale levert een S3-API op Simple Object Storage (SOS) en een beheerde PostgreSQL.
De belofte staat daarom op papier niet onder druk.

De beheerde databases van Exoscale draaien op een controlelaag van Aiven ([DBaaS](https://community.exoscale.com/product/dbaas/overview/)).
De beheerde databases van OVHcloud gebruiken dezelfde techniek, met `avnadmin` en `defaultdb` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`, regels 20 en 21).
De catalogus en de broker lijken daardoor meer op OVHcloud dan bij de andere verkenningen.
De grootste verschillen zitten in het netwerk naar de databases, de rechten op de opslag en de kostenbewaking.

De vergelijking gaat over één testomgeving zoals in #66 en pad C op OVHcloud, zonder hub, Atlantis, stage of prod (No-Gos van de milestone).

## Zone

Exoscale heeft negen zones ([zones](https://community.exoscale.com/platform/dc-zones/)).

| Zone | Plaats | In de EU |
|:---|:---|:---|
| `at-vie-1` en `at-vie-2` | Wenen, Oostenrijk | ja |
| `bg-sof-1` | Sofia, Bulgarije | ja |
| `de-fra-1` | Frankfurt, Duitsland | ja |
| `de-muc-1` | München, Duitsland | ja |
| `es-mad-1` | Madrid, Spanje, sinds 2 december 2026 ([changelog](https://changelog.exoscale.com/exoscale-arrives-in-madrid/)) | ja |
| `hr-zag-1` | Zagreb, Kroatië | ja |
| `ch-gva-2` | Genève, Zwitserland | nee |
| `ch-dk-2` | Zürich, Zwitserland | nee |

SKS, DBaaS, SOS, NLB en Block Storage zijn in alle zones beschikbaar ([SKS](https://community.exoscale.com/product/compute/containers/service-boundaries/limits-and-quotas/), [DBaaS](https://community.exoscale.com/product/dbaas/service-boundaries/limits-and-quotas/), [SOS](https://community.exoscale.com/product/storage/object-storage/service-boundaries/limits-and-quotas/), [NLB](https://community.exoscale.com/product/networking/nlb/service-boundaries/limits-and-quotas/), [Block Storage](https://community.exoscale.com/product/storage/block-storage/service-boundaries/limits-and-quotas/)).
Een cluster, een bucket, een NLB en een volume horen elk bij één zone, en API-sleutels en security groups zijn globaal ([zones](https://community.exoscale.com/platform/dc-zones/)).
Een bucket blijft in de zone waar hij staat, en Exoscale verplaatst geen data ([SOS quick start](https://community.exoscale.com/product/storage/object-storage/quick-start/)).

Het advies is `de-fra-1`.
Frankfurt ligt in de EU en van de EU-zones het dichtst bij Nederland, als eigen afleiding uit de kaart, zonder meting van de latentie.
Een testrun gebruikt één zone, net als Gravelines op OVHcloud (`docs/reference/keuzes-nu-en-later.md`, rij "Regio").
Een SKS-cluster hangt toch altijd aan één zone ([SKS-limieten](https://community.exoscale.com/product/compute/containers/service-boundaries/limits-and-quotas/)).

## Score in "Later: volledig Europees"

[EU Sovereignty Score](https://eusovereigntyscore.eu/en/vendors/exoscale) geeft Exoscale een totaal van 63 van 100, laatst gecontroleerd op 9 oktober 2026.
De deelscores zijn jurisdictie 50, dataresidentie 90, sleutelsoevereiniteit 60, vrijheid van lock-in 60 en soevereiniteit van broncode en runtime 55.
In de termen van de tabel ["Later: volledig Europees"](../reference/keuzes-nu-en-later.md#later-volledig-europees) is dat J 50, L 60 en B 55.
Exoscale past dus niet, want de grens van die tabel is J 100 en L en B elk minstens 80.
OVHcloud staat in dezelfde tabel op 100 / 60 / 55, dus Exoscale scoort op J lager dan OVHcloud en op L en B gelijk.

### Gevolgen van Zwitsers eigendom

De pagina van de score geeft geen toelichting per deelscore.
Ze noemt wel "Uiteindelijke moederonderneming: Mexico" en zegt dat Exoscale deel is van A1 Digital en de A1 Group ([score, Nederlands](https://eusovereigntyscore.eu/nl/vendors/exoscale)).

De keten van eigendom staat in het jaarverslag van A1 over 2025 ([jaarverslag](https://a1.com/wp-content/uploads/sites/6/2026/05/A1-Group-Annual-financial-report-2025.pdf)).

- Akenes SA in Lausanne is voor 100% een dochter van de A1 Group.
- De uiteindelijke moeder van de A1 Group is América Móvil, S.A.B. de C.V., in Mexico, via América Móvil B.V. in Amsterdam.
- Op 31 december 2025 had América Móvil 60,94%, de Oostenrijkse staatsholding ÖBAG 28,42% en de vrije beurshandel 10,64%.
- América Móvil draagt 8 van de 10 zetels in de raad van commissarissen en de CEO voor.
- ÖBAG heeft een veto en een blokkerende minderheid zolang het minstens 25% plus één aandeel heeft.

Onze eigen afleiding is dat J 50 vooral de Mexicaanse moeder meet, en minder de Zwitserse vestiging.
De pagina zegt dat zelf niet.

Zwitserland ligt buiten de EU, en de AVG geldt er niet rechtstreeks.
De EU heeft wel een adequaatheidsbesluit voor Zwitserland (2000/518/EG), en de Commissie bevestigde dat op 15 januari 2024 ([Bundesamt für Justiz](https://www.bj.admin.ch/en/adequacy-of-switzerland-by-the-eu)).
Zwitserland heeft sinds 1 september 2023 een herziene wet op de gegevensbescherming (revFADP) ([EDÖB](https://www.edoeb.admin.ch/en/ubersicht-der-wesentlichen-anderungen-des-offentlichkeitsgesetzes)).
Voor een testrun in `de-fra-1` blijven de data in Duitsland, want SOS bewaart data en replica's in het land van de zone ([SOS overview](https://community.exoscale.com/product/storage/object-storage/overview/)).
Het contract blijft wel Zwitsers, met de rechtbanken van het kanton Vaud ([voorwaarden](https://www.exoscale.com/terms/), sectie 14.9).

Het Zwitserse Bundesamt für Justiz schreef in 2021 dat de CLOUD Act geldt voor aanbieders onder Amerikaanse jurisdictie ([rapport](https://www.bj.admin.ch/de/gutachten-des-bundesamts-fuer-justiz-vom-17-september-2021)).
In de keten van Exoscale is geen Amerikaanse schakel gevonden, maar dat is niet getoetst aan een juridisch advies.
Of Mexicaans recht een Zwitserse dochter kan dwingen data af te geven, is niet onderzocht.
De voorwaarden van Exoscale staan afgifte toe als de wet die afdwingt, ook aan buitenlandse overheden, met een melding vooraf waar dat mag ([voorwaarden](https://www.exoscale.com/terms/), sectie 8.3).
De compliancepagina zegt niets over de CLOUD Act of over toegang vanuit het buitenland ([compliance](https://www.exoscale.com/compliance/)).

De controlelaag van DBaaS komt van Aiven in Finland ([DBaaS](https://community.exoscale.com/product/dbaas/overview/)).
Aiven als bedrijf scoort 70 / 60 / 35 (`docs/reference/keuzes-nu-en-later.md`, rij "Berichtschema's").

Voor de rij in de tabel geldt daarom 50 / 60 / 55 met de aantekening "Zwitserse vestiging, Mexicaanse moeder".
De rij voor Exoscale in `docs/reference/keuzes-nu-en-later.md` volgt met de vergelijking van #351.

Exoscale noemt ISO/IEC 27001:2022, 27017 en 27018, BSI C5, SOC 2 en HDS ([compliance](https://www.exoscale.com/compliance/)).
De certificaten zelf zijn niet ingezien.
SecNumCloud en EUCS staan niet op die pagina.

## Onderdelen

De kolom "Beheerd of zelf" zegt wie het onderdeel op Exoscale draait.
"Zelf" betekent een pod of Job in SKS uit de chart van SRDP.
De laatste kolom zegt wat een testrun anders bouwt dan de OVHcloud-stack.

### Lakehouse

| Onderdeel van SRDP-HHs | Dienst van Exoscale | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kubernetes-cluster | [Scalable Kubernetes Service (SKS)](https://community.exoscale.com/product/compute/containers/overview/), plan Starter of Pro | beheerd | ja | Nieuwe OpenTofu met `exoscale_sks_cluster` en `exoscale_sks_nodepool`, in plaats van `ovh_cloud_project_kube` ([resources](https://github.com/exoscale/terraform-provider-exoscale/tree/master/docs/resources)). Kubernetes 1.38 is er sinds 18 december 2026 ([changelog](https://changelog.exoscale.com/sks-kubernetes-138-now-available/)), en een minor krijgt ongeveer 14 maanden ondersteuning ([lifecycle](https://community.exoscale.com/product/compute/containers/how-to/lifecycle-management/)). De laatste CNCF-entry is [`v1.37/exoscale`](https://github.com/cncf/k8s-conformance/tree/master/v1.37/exoscale). Starter heeft geen HA en geen SLA, en is als eigen afleiding genoeg voor een testrun. De OpenTofu-provider kiest standaard `pro` ([`sks_cluster`](https://github.com/exoscale/terraform-provider-exoscale/blob/master/docs/resources/sks_cluster.md)). Karpenter vraagt Pro en is niet nodig ([Karpenter](https://community.exoscale.com/product/compute/containers/how-to/karpenter/)). |
| Netwerk en uitgaand verkeer | Publiek IPv4 op elke node, en security groups | beheerd | ja | Een nodepool kent alleen `inet4` en `dual` als publieke adressering, dus een node zonder publiek adres kan niet ([nodepool-API](https://community.exoscale.com/reference/api/sks/nodepool/)). Een beheerde NAT-gateway bestaat niet ([VPC](https://community.exoscale.com/product/networking/vpc/overview/)). De nodes gaan dus rechtstreeks naar buiten. De security group vraagt TCP 30000 tot 32767, TCP 10250 binnen de groep en UDP 4789 voor Calico ([quick start](https://community.exoscale.com/product/compute/containers/quick-start/)), en SKS kan die regels zelf maken ([changelog](https://changelog.exoscale.com/sks-option-to-automatically-create-security-group-rules-on-cluster-creation/)). |
| Ingress (Traefik) en load balancer | [Network Load Balancer (NLB)](https://github.com/exoscale/exoscale-cloud-controller-manager/blob/master/docs/service-loadbalancer.md) via een Service van type `LoadBalancer` | LB beheerd, Traefik zelf | ja | Pad C gebruikt een NodePort met een Floating IP, met `publishedService.enabled: false` (`deploy/gitops/srdp/base/helmrelease.yaml`, regels 41 en 42). Op Exoscale maakt de cloud controller manager een NLB per Service, en `publishedService` mag aan. Exoscale heeft een eigen [gids voor Traefik](https://community.exoscale.com/product/compute/containers/how-to/loadbalancer-ingress/) achter een NLB. De NLB werkt op laag 4, dus TLS blijft bij Traefik ([NLB-limieten](https://community.exoscale.com/product/networking/nlb/service-boundaries/limits-and-quotas/)). Met `externalTrafficPolicy: Local` blijft het IP van de client zichtbaar ([CCM](https://github.com/exoscale/exoscale-cloud-controller-manager/blob/master/docs/service-loadbalancer.md)). |
| TLS-certificaten | Let's Encrypt via Traefik | zelf | nee | De publieke Traefik gebruikt `tlsChallenge`, en dat werkt op elke cloud. Een testrun heeft geen operator-Traefik met DNS-01 nodig. Voor DNS-01 houdt Exoscale zelf een [webhook voor cert-manager](https://github.com/exoscale/cert-manager-webhook-exoscale) bij. |
| DNS | DNS van Exoscale bestaat, het advies is de zone bij OVHcloud | geen dienst van Exoscale (advies) | nee | external-dns heeft nog een eigen provider `exoscale`, ook in v0.24.0, maar zonder maintainer ([README](https://github.com/kubernetes-sigs/external-dns/blob/master/README.md), [code](https://github.com/kubernetes-sigs/external-dns/tree/master/provider/exoscale)). Een testrun zet de A-records in de zone bij OVHcloud, zoals de Azure- en de OTC-verkenning ook doen. |
| PostgreSQL (Zitadel, Dagster, Marquez, DuckLake-catalogus) | [DBaaS for PostgreSQL](https://community.exoscale.com/product/dbaas/service-specific/postgresql/overview/service-architecture/), op techniek van Aiven | beheerd | deels | `setup.pgUser` blijft `avnadmin` en `setup.pgDatabase` blijft `defaultdb` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`, regels 20 en 21). Het verschil zit in het netwerk, want DBaaS heeft alleen een publiek endpoint met een IP-filter. Zie [Catalogus](#catalogus). |
| HR-bron (`hr-source`) | geen | zelf | nee | De chart draait de bron in het cluster (#191), op elke cloud gelijk. |
| Objectopslag van DuckLake | [Simple Object Storage (SOS)](https://community.exoscale.com/product/storage/object-storage/quick-start/) met de S3-API | beheerd | ja | `DuckLakeSettings` werkt zonder codewijziging, met `endpoint` `sos-de-fra-1.exo.io`, `url_style` `path` en `region` `de-fra-1` (`src/srdp/io/ducklake.py`, regels 131 tot 133). OVHcloud gebruikt een S3-gebruiker per rol met een eigen policy (`deploy/opentofu/ovhcloud/storage.tf`). Op Exoscale krijgt elke rol een IAM-rol met regels voor de dienst `sos`, en een API-sleutel aan die rol. Zie [Advies voor de opslag](#advies-voor-de-opslag). |
| Secrets | [KMS](https://community.exoscale.com/product/security/kms/overview/) beheert alleen sleutels, het advies is Kubernetes-Secrets uit de operator | zelf (advies) | ja | External Secrets heeft geen provider voor Exoscale ([providerlijst](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)). Zie [Secrets](#secrets). |
| GitOps | geen leaf, de chart met Helm | zelf | ja | Zie [De GitOps-leaf](#de-gitops-leaf). |
| Images | ghcr.io en `dhi.io` | geen dienst van Exoscale | nee | De images komen van buiten, via het publieke adres van de nodes. |
| Dagster, dlt, Marquez, Zitadel, oauth2-proxy, OEAPI-API, Streamlit | geen | zelf | nee | De chart draait ze in het cluster, met dezelfde values als op OVHcloud behalve domein, Postgres-host en S3-endpoint. |
| Persistente volumes | [Block Storage via de CSI-add-on](https://community.exoscale.com/product/storage/block-storage/how-to/per-vol/) | beheerd | deels | De add-on staat in OpenTofu standaard uit, dus zet `exoscale_csi = true` ([`sks_cluster`](https://github.com/exoscale/terraform-provider-exoscale/blob/master/docs/resources/sks_cluster.md)). De StorageClass heet `exoscale-sbs`, met `ReadWriteOnce` en één zone per volume ([Block Storage](https://community.exoscale.com/product/storage/block-storage/overview/)). Een volume groeit alleen na loskoppelen ([per-vol](https://community.exoscale.com/product/storage/block-storage/how-to/per-vol/)). |
| Operator-toegang | Publiek endpoint van de API-server met een IP-allowlist | beheerd | ja | Pad C gebruikt een Headscale-mesh met een tweede Traefik (ADR-0015, #297). Sinds 26 november 2026 neemt SKS ten hoogste 16 IPv4-CIDR's in `allowed_networks` op, en de nodes staan er vanzelf in ([allowlist](https://community.exoscale.com/product/compute/containers/how-to/restrict-api-server-access-ip-allowlist/)). Een testrun zet daar alleen het IP van de operator in. De kubeconfig komt uit `exo compute sks kubeconfig` met een `--ttl` ([quick start](https://community.exoscale.com/product/compute/containers/quick-start/)). |
| OpenTofu en state | Provider [`exoscale/exoscale`](https://registry.opentofu.org/v1/providers/exoscale/exoscale/versions) 0.79.1, state in SOS | beheerd | ja | De provider heeft geen resource voor een bucket, alleen `exoscale_sos_bucket_policy`. Exoscale maakt buckets met de provider `hashicorp/aws` en de `skip_*`-vlaggen ([gids](https://community.exoscale.com/product/storage/object-storage/how-to/terraform/)). Een gids voor de S3-backend op SOS is niet gevonden. Een maintainer van Exoscale raadde `skip_s3_checksum = true` aan ([issue #314](https://github.com/exoscale/terraform-provider-exoscale/issues/314)), en de OVHcloud-stack zet dat al (`deploy/opentofu/ovhcloud/versions.tf`, regel 27). |
| Kostenbewaking | Alleen een melding bij weinig tegoed, voor een vooruitbetaald account | beheerd | ja | Een budget- of verbruiksalert is niet gevonden ([billing](https://community.exoscale.com/platform/billing/)). Zie [Account en budget](#account-en-budget). |

### Integratielaag

| Onderdeel van SRDP-HHs | Dienst van Exoscale | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kafka | [DBaaS for Kafka](https://community.exoscale.com/product/dbaas/service-specific/kafka/overview/), op techniek van Aiven | beheerd (advies) | deels | OVHcloud levert een managed Kafka met een certificaat en ACL's per gebruiker (spike #165), en Exoscale ook. Exoscale biedt Kafka 3.9, 4.2 en 4.3, en de demo draait 4.4 (`deploy/docker/docker-compose.hhs.yml`, regel 112). Zie [Advies voor de broker](#advies-voor-de-broker). |
| Kafka Connect met Debezium | geen bruikbare dienst | zelf | nee | De geïntegreerde Kafka Connect van Exoscale vraagt een Business- of Premium-plan ([changelog](https://changelog.exoscale.com/integrated-kafka-connect/)), staat geen eigen JAR's toe ([Kafka-limieten](https://community.exoscale.com/product/dbaas/service-specific/kafka/service-boundaries/limits-and-quotas/)), en Debezium staat niet in de documentatie van Exoscale. Connect draait daarom in het cluster, met het image uit `deploy/docker/hhs-kafka-connect/`, zoals het advies voor OVHcloud (`docs/reference/keuzes-nu-en-later.md`, rij "Broker"). |
| Camel (UC3 en SOAP), SFTP-ontvanger en SOAP-stub | geen | zelf | nee | Deze draaien in het cluster volgens de manifesten van #105. |
| Gateway (Gravitee) en de database van Gravitee | geen eigen dienst; de database kan in DBaaS | zelf | nee | Op Compose heeft Gravitee een eigen `postgres:18-alpine` (`deploy/docker/docker-compose.pad-d.yml`, regel 52). Op Exoscale kan dat een extra database in de DBaaS-instantie zijn. |
| Gold-ODS | DBaaS for PostgreSQL | beheerd | nee | Een extra database in dezelfde instantie, aangemaakt door `srdp-setup`. |
| Monitoring van pad D (Prometheus en Grafana) | geen keuze nodig | zelf | nee | De testset van #341 controleert de monitoring van pad D, dus die stack draait gelijk aan Compose. |

## Koppelingen

De tabel zet elke koppeling tussen de onderdelen naast de vorm op OVHcloud.
Een koppeling binnen het cluster verandert niet, en staat er alleen in als de testset hem controleert.

| Koppeling | Op OVHcloud | Op Exoscale | Wat moet anders |
|:---|:---|:---|:---|
| Internet naar Traefik | Floating IP met een NodePort (pad C) | NLB via de Service van Traefik | Service van type `LoadBalancer` met `externalTrafficPolicy: Local`, en `publishedService` mag aan. |
| Let's Encrypt naar Traefik | `tlsChallenge` | `tlsChallenge` | niets |
| DNS naar Traefik | external-dns met provider `ovh` (`deploy/gitops/srdp/ovhcloud/external-dns/`) | A-record in de zone bij OVHcloud | Het IP van de NLB als A-record, met de hand of met een sleutel voor de OVHcloud-zone. |
| Nodes naar internet (images, ACME, GitHub) | publiek netwerk of gateway van pad C | publiek IPv4 van elke node | niets in de chart. Zonder NAT-gateway heeft het cluster geen vast uitgaand adres. |
| Operator naar de Kubernetes-API | mesh (pad C) of publiek endpoint | publiek endpoint met `allowed_networks` | Alleen het IP van de operator in de allowlist. |
| Secrets naar het cluster | External Secrets met provider `ovh` (`deploy/gitops/clusters/ovhcloud/dev/apps/clustersecretstore.yaml`) | Kubernetes-Secrets met vaste namen, gemaakt door de operator | Geen `ClusterSecretStore`, zie [Secrets](#secrets). |
| Dagster en `srdp-setup` naar de catalogus | managed Postgres op het privénetwerk (vRack, `docs/research/2026-12-23-netwerkproef-vrack.md`), `verify-full` | publiek endpoint van DBaaS met een IP-filter, `verify-full` | Host, poort en de CA van de dienst in het Secret `postgres-ca`. Het IP-filter bevat de publieke adressen van de nodes, zie [Catalogus](#catalogus). |
| Dagster en dlt naar de opslag (schrijven) | S3-gebruiker met een policy voor lezen en schrijven | API-sleutel aan een IAM-rol met lezen en schrijven op de bucket | Secret `srdp-ducklake-s3-writer` met de sleutel van de schrijfrol. dlt schrijft via zijn `ducklake`-bestemming en dus via DuckDB (`projects/hhs-hr/src/etl/ingest.py`, regel 76). |
| Apps naar de opslag (lezen) | S3-gebruiker met een leespolicy | API-sleutel aan een IAM-rol met alleen `get-`, `head-` en `list-` op de bucket | Secret `srdp-ducklake-s3-reader`. De testset controleert dat een app niet kan schrijven. |
| Apps naar de catalogus (lezen) | rol `ducklake_reader` | rol `ducklake_reader` | niets, want `avnadmin` mag rollen maken (zie [Catalogus](#catalogus)) |
| Wachtcontrole van de chart naar de bucket | `curl --aws-sigv4` op de URL in de gekozen stijl (`deploy/kubernetes/srdp-chart/values.yaml`, regels 566 tot 570) | dezelfde controle met `path` | niets, want de controle bouwt beide stijlen zelf. |
| Debezium naar de HR-bron | logische replicatie op `hr-source` | logische replicatie op `hr-source` | niets, want de bron draait in het cluster. |
| Debezium (Connect) naar Kafka | eigen Connect naar beheerde Kafka, mTLS per gebruiker | eigen Connect in SKS naar DBaaS for Kafka, mTLS per gebruiker | Het IP-filter van Kafka bevat de adressen van de nodes. De ACL's per gebruiker komen uit `exoscale_dbaas_kafka_topic_acl` ([changelog provider](https://github.com/exoscale/terraform-provider-exoscale/blob/master/CHANGELOG.md)). |
| Gold-listener en Camel naar Kafka | mTLS per gebruiker | mTLS per gebruiker | Dezelfde ACL's op topics als in `deploy/docker/hhs-kafka-init.sh`. Een ACL op een consumentengroep kan niet, zie [Advies voor de broker](#advies-voor-de-broker). |
| Camel naar de Gold-ODS | managed Postgres | DBaaS for PostgreSQL | Host en CA van de dienst. |
| Camel naar de SFTP-ontvanger en de SOAP-stub | in het cluster | in het cluster | niets |
| Gravitee naar de OEAPI-API | in het cluster | in het cluster | niets |
| Prometheus naar de doelen | in het cluster | in het cluster | niets |

## Advies voor de opslag

SOS heet S3-compatibel, en Exoscale zegt dat een overstap alleen andere credentials en een ander endpoint vraagt ([quick start](https://community.exoscale.com/product/storage/object-storage/quick-start/)).
Een lijst per S3-operatie is er niet.
De IAM-referentie noemt wel de operaties die een policy afschermt, zoals `put-object` voor PutObject, de multipart upload en CopyObject, en `delete-object` voor DeleteObject en DeleteObjects ([IAM voor SOS](https://community.exoscale.com/reference/iam/sos/)).
Versiebeheer, object lock, bucket policies en CORS zijn er ([versiebeheer](https://community.exoscale.com/product/storage/object-storage/how-to/versioning/), [bucket policy](https://community.exoscale.com/product/storage/object-storage/how-to/bucketpolicy/), [CORS](https://community.exoscale.com/product/storage/object-storage/how-to/cors/)).
Lifecycle kan sinds 19 oktober 2026, alleen voor het verlopen van objecten ([changelog](https://changelog.exoscale.com/sos-bucket-lifecycle-ga/)), terwijl de limietenpagina lifecycle nog als niet ondersteund noemt ([limieten](https://community.exoscale.com/product/storage/object-storage/service-boundaries/limits-and-quotas/)).
Voorwaardelijke schrijfacties met `If-None-Match: *` werken sinds 15 november 2024 ([changelog](https://changelog.exoscale.com/conditional-writes-now-supported-in-sos/), [voorwaardelijke requests](https://community.exoscale.com/product/storage/object-storage/how-to/conditionalrequests/)).
DuckLake heeft die niet nodig, omdat de commit in de Postgres-catalogus gebeurt.
De state-backend van OpenTofu gebruikt ze wel met `use_lockfile = true` (`deploy/opentofu/ovhcloud/versions.tf`, regel 29), en dat kan op SOS als eigen afleiding ook.

De punten uit het issue zijn de volgende.

| Punt | Wat SOS doet | Gevolg voor SRDP |
|:---|:---|:---|
| Adressering | Beide stijlen werken, als `https://sos-<zone>.exo.io/<bucket>/` en als `https://<bucket>.sos-<zone>.exo.io` ([quick start](https://community.exoscale.com/product/storage/object-storage/quick-start/)). Een aanbeveling staat er niet. De CLI en de OpenTofu-provider van Exoscale zetten zelf `UsePathStyle = true` ([CLI](https://github.com/exoscale/cli/blob/230c37a2ad94cb88667b8879b5d0464e9a96125f/pkg/storage/sos/client.go), [provider](https://github.com/exoscale/terraform-provider-exoscale/blob/28f77286e23148a96cb37baa2915abe09cbadb67/pkg/sos/sos.go)) | Zet `DUCKLAKE_S3_URL_STYLE=path`, omdat Exoscale die stijl in zijn eigen tools gebruikt. Kies een bucketnaam zonder punt, want de regels voor een punt en TLS zijn niet gevonden. `vhost` is de tweede keus. |
| Regio | De regio is de naam van de zone, en een verkeerde regio geeft een fout met de verwachte zone ([AWS CLI](https://community.exoscale.com/product/storage/object-storage/how-to/awscli/), [postgres-operator #761](https://github.com/zalando/postgres-operator/issues/761)) | `DUCKLAKE_S3_REGION=de-fra-1`. Een request naar de verkeerde zone krijgt een redirect ([data events](https://community.exoscale.com/product/storage/object-storage/how-to/data-events/)). |
| Ondertekening | V4 sinds 2018 ([blog](https://exoscale.com/blog/object-storage)). Of V2 nog werkt, is niet gevonden | DuckDB `httpfs` en de `curl --aws-sigv4` van de chart gebruiken V4. |
| Presigned URL's | `exo storage presign` met `--expires` en `--method get` of `put` ([CLI](https://community.exoscale.com/reference/cli/exo/storage/presign/)), en een API-operatie voor een download-URL ([API](https://community.exoscale.com/reference/api/object-storage/)). Een maximale looptijd is niet gevonden | De code van SRDP-HHs maakt geen presigned URL's (geen treffer op `presign` in `src/`, `projects/` en `deploy/`). Het punt telt dus pas als een afnemer ze vraagt. |
| Checksums van nieuwe SDK's | CRC32, CRC32C en CRC64NVME werken ([checksums](https://community.exoscale.com/product/storage/object-storage/how-to/checksum/)), en sinds 3 februari 2026 ook voor de hele multipart upload ([changelog](https://changelog.exoscale.com/sos-full_object-checksums-for-multipart-uploads/)). In 2023 faalde de S3-backend van Terraform 1.6 op SOS ([issue #314](https://github.com/exoscale/terraform-provider-exoscale/issues/314)) | `uv.lock` heeft geen botocore, en dlt schrijft via DuckDB. De state-backend zet `skip_s3_checksum = true`, zoals op OVHcloud. |
| Rechten per prefix | Een regel voor `sos` kan een prefix noemen, zoals `parameters.key.startsWith('public')`, en `list-objects` kent `parameters.prefix` ([policy-gids](https://community.exoscale.com/product/security/iam/how-to/policy-guide/), [IAM voor SOS](https://community.exoscale.com/reference/iam/sos/)) | Een rol per laag met een regel op zijn prefix kan, zoals spike #164 op OVHcloud adviseert (`docs/research/2026-12-23-toegang-opslag-ovhcloud.md`). |

DuckDB `httpfs` is volgens DuckDB alleen getest op AWS S3, MinIO, Google Cloud en lakeFS ([httpfs S3 API](https://duckdb.org/docs/stable/core_extensions/httpfs/s3api)).
Een melding van DuckDB, DuckLake of dlt op SOS is niet gevonden, in de issues van DuckDB, `duckdb-httpfs`, DuckLake en dlt en op het web.
DuckDB vraagt Range-requests, ListObjectsV2 voor globs en de multipart upload voor schrijven (zelfde bron).
De IAM-referentie van SOS noemt alleen `list-objects`, dus of ListObjectsV2 daaronder valt, staat er niet expliciet.

De rechten lopen via IAM van Exoscale.
Een policy heeft per dienst een lijst regels in CEL, met een `expression` en een `action`, en de eerste passende regel beslist ([policy-gids](https://community.exoscale.com/product/security/iam/how-to/policy-guide/)).
Past geen regel, dan weigert IAM het request.
De gids toont een rol die alleen leest in één bucket.
Die rol weigert eerst elk request met `resources.bucket != '<bucket>'`, en staat daarna operaties toe die met `get-`, `head-` of `list-` beginnen.
Een API-sleutel hoort bij één rol, en die rol kan niet meer wijzigen ([sleutels](https://community.exoscale.com/product/security/iam/how-to/users-keys/)).
Een wijziging aan een policy werkt mogelijk niet direct, en Exoscale raadt aan sleutels te roteren in plaats van rollen te wijzigen ([IAM](https://community.exoscale.com/product/security/iam/overview/)).
Een organisatie heeft ten hoogste 100 API-sleutels ([IAM-limieten](https://community.exoscale.com/product/security/iam/service-boundaries/limits-and-quotas/)) en 20 buckets ([SOS-limieten](https://community.exoscale.com/product/storage/object-storage/service-boundaries/limits-and-quotas/)).
STS of tijdelijke sleutels voor SOS zijn niet gevonden.
Dat is gelijk aan OVHcloud, waar STS faalt (spike #164, rij "Toegang tot de opslag" in `docs/reference/keuzes-nu-en-later.md`).

Het advies is SOS met `url_style` `path`, één bucket zonder punt in de naam, en een IAM-rol met een eigen API-sleutel voor de schrijver en voor de lezer.
De reden is dat de testset dan de S3-belofte van ADR-0017 op een beheerde opslag test, zonder wijziging aan `src/srdp/`, net als op OVHcloud.
De rechten per rol zijn op Exoscale fijner dan een bucket policy, want een regel kan een operatie, een bucket en een prefix tegelijk noemen.
Garage in SKS via `garage.enabled` is de terugvaloptie als DuckDB op SOS faalt, zoals de Azure-verkenning voor Azure adviseert.

## Catalogus

DBaaS for PostgreSQL biedt de versies 15 tot en met 19, met 18 als standaard ([versies](https://community.exoscale.com/product/dbaas/service-specific/postgresql/reference/version-lifecycle/)).
De limietenpagina noemt 15 tot en met 18, met 18 voor nieuwe diensten ([limieten](https://community.exoscale.com/product/dbaas/service-specific/postgresql/service-boundaries/limits-and-quotas/)).
De demo draait `postgres:18-alpine` (`deploy/docker/docker-compose.hhs.yml`, regel 41), dus kies 18.
De plannen `hobbyist` en `startup` hebben één node, `business` heeft een standby en `premium` twee, allemaal in één zone ([HA](https://community.exoscale.com/product/dbaas/service-specific/postgresql/overview/high-availability/)).
Voor een testrun is één node genoeg, als eigen afleiding.

De beheerder is `avnadmin`, eigenaar van `defaultdb` ([architectuur](https://community.exoscale.com/product/dbaas/service-specific/postgresql/overview/service-architecture/)).
`avnadmin` heeft `CREATEDB`, `CREATEROLE`, `REPLICATION` en `BYPASSRLS`, en is geen superuser ([gebruikers en databases](https://community.exoscale.com/product/dbaas/service-specific/postgresql/how-to/manage-users-and-databases/)).
`srdp-setup` maakt elke database en rol aan en zet elk wachtwoord opnieuw (`.github/instructions/deploy.instructions.md`, sectie PostgreSQL).
Dat past bij deze rechten, en het is dezelfde beheerrol als op OVHcloud.
Na een `ALTER ROLE ... PASSWORD` in SQL toont `exo dbaas user reveal-secrets` een leeg wachtwoord (zelfde bron).
Dat raakt SRDP niet, omdat de wachtwoorden in de Secrets met vaste namen staan.
Exoscale beschrijft zelf een leesrol met `GRANT SELECT` en `ALTER DEFAULT PRIVILEGES FOR ROLE avnadmin` ([leesrol](https://community.exoscale.com/product/dbaas/service-specific/postgresql/how-to/create-read-only-users/)).

TLS is verplicht, met TLS 1.2 of 1.3 en wachtwoorden in SCRAM-SHA-256 ([security](https://community.exoscale.com/product/dbaas/service-specific/postgresql/overview/security/)).
De CA komt uit `exo dbaas ca-certificate`, en `verify-full` werkt met de hostnaam uit `exo dbaas show` ([psql](https://community.exoscale.com/product/dbaas/service-specific/postgresql/how-to/connect-with-psql/)).
Een eigen CNAME faalt op de hostnaam (zelfde bron).
In OpenTofu staat de CA als `ca_certificate` op `exoscale_dbaas` ([Terraform](https://community.exoscale.com/product/dbaas/service-specific/postgresql/how-to/use-terraform/)).
De chart eist `verify-full` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`, regel 17), en dat past dus zonder zwakkere instelling.

Het netwerk wijkt af van OVHcloud.
DBaaS heeft een publiek endpoint, en het IP-filter is de lijst CIDR's die mag verbinden ([architectuur](https://community.exoscale.com/product/dbaas/service-specific/postgresql/overview/service-architecture/)).
Een leeg filter laat niets door, en elke wijziging vervangt het hele filter ([IP-filter](https://community.exoscale.com/product/dbaas/service-specific/postgresql/how-to/restrict-connections/)).
DBaaS kent nog geen security groups, en een koppeling aan een privénetwerk of de VPC is niet gevonden ([SKS en IP-filter](https://community.exoscale.com/product/dbaas/how-to/sks-ip-filter/), [VPC](https://changelog.exoscale.com/virtual-private-cloud/)).
Exoscale levert een automatisering die het IP-filter gelijk houdt met de adressen van de nodes van SKS ([SKS en IP-filter](https://community.exoscale.com/product/dbaas/how-to/sks-ip-filter/)).
Een testrun zet de adressen van de twee nodes in het filter via OpenTofu, en schaalt het cluster tijdens de run niet.
Bij een nieuwe node wijzigt het filter, en dat is een reden om de automatisering in een productie te gebruiken.

De OpenTofu-provider heeft `exoscale_dbaas`, `exoscale_dbaas_pg_database` en `exoscale_dbaas_pg_user`, en eigenaars en grants blijven SQL ([Terraform](https://community.exoscale.com/product/dbaas/service-specific/postgresql/how-to/use-terraform/)).
Een testrun gebruikt alleen `exoscale_dbaas`, omdat `srdp-setup` de databases en rollen aanmaakt.
Een wijziging van `pg.version` in OpenTofu vervangt de dienst door een nieuwe lege dienst (zelfde bron).

## Advies voor de broker

Er zijn twee opties.

| | DBaaS for Kafka | Strimzi in SKS |
|:---|:---|:---|
| Versie | Kafka 3.9, 4.2 en 4.3, met 4.3 als standaard ([versies](https://community.exoscale.com/product/dbaas/service-specific/kafka/reference/version-lifecycle/)) | Strimzi 1.4.0 ondersteunt Kafka 4.3.0 tot en met 4.4.0, getest op Kubernetes 1.32 tot en met 1.37 ([downloads](https://strimzi.io/downloads/), [release](https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0)). De demo draait `dhi.io/kafka:4.4.0` (`deploy/docker/docker-compose.hhs.yml`, regel 112) |
| Inloggen | mTLS per gebruiker als standaard, en SASL/PLAIN als optie ([Kafka](https://community.exoscale.com/product/dbaas/service-specific/kafka/overview/)). SCRAM is niet gevonden | SCRAM of mTLS per `KafkaUser` |
| ACL's | Alleen ACL's op topics en op de schema registry, met `read`, `write`, `readwrite` of `admin` per gebruiker en topicpatroon ([API](https://community.exoscale.com/reference/api/dbaas/dbaas-kafka/)). Bij Aiven geven zulke ACL's toegang tot alle consumentengroepen ([Aiven](https://aiven.io/docs/products/kafka/concepts/acl)) | Kafka-ACL's op topics en groepen, zoals nu in `hhs-kafka-init.sh` |
| Compacted topics | `log_cleanup_policy` kent `compact`, en topics komen er met een Kafka-adminclient ([quick start](https://community.exoscale.com/product/dbaas/service-specific/kafka/quick-start/), [verbinden](https://community.exoscale.com/product/dbaas/service-specific/kafka/how-to/connect-instance/)). API en OpenTofu hebben geen resource voor een topic | `cleanup.policy=compact` per topic, zoals `hhs-kafka-init.sh` regel 31 |
| Kafka Connect | Geïntegreerd vanaf Business, zonder eigen JAR's en zonder Debezium in de documentatie. Connect van Exoscale draait buiten het cluster, en bereikt `hr-source` dan alleen via een publiek adres | Eigen Connect in het cluster |
| Netwerk | Publiek endpoint met een IP-filter, zoals PostgreSQL | Een Service binnen het cluster |
| Opslag van de brokers | Beheerd door Exoscale | Block Storage met `exoscale-sbs`, `ReadWriteOnce` en één zone per volume |
| Bewijs | Spike #165 draaide Debezium, een Python-client en Camel met mTLS op de Kafka van OVHcloud, op dezelfde techniek van Aiven ([spike #165](2026-12-23-managed-kafka-ovhcloud.md)) | Een melding van Strimzi op SKS is niet gevonden. SKS heeft wel de CSI-driver voor Block Storage ([SKS](https://community.exoscale.com/product/compute/containers/overview/)) |
| Beheer | Door Exoscale | Door het team, met upgrades van Strimzi en Kafka, zoals [#165](2026-12-23-managed-kafka-ovhcloud.md#vraag-5-eigen-cluster) beschrijft |

Het advies is DBaaS for Kafka met een eigen Kafka Connect in SKS.
De reden is dat dit dezelfde opzet is als het advies voor OVHcloud (`docs/reference/keuzes-nu-en-later.md`, rij "Broker"), op dezelfde techniek van Aiven.
Wat spike #165 voor Debezium, de Python-client en Camel liet zien, geldt hier daarom naar verwachting ook.
Een testrun op Exoscale meet dan vooral het verschil in netwerk, met het IP-filter en de publieke adressen van de nodes.

De groepscontrole van de testset blijft een open punt, op OVHcloud en op Exoscale.
`etl.event_access_check` verwacht dat Kafka een vreemde consumentengroep weigert (`check_foreign_group_is_denied` in `projects/hhs-hr/src/etl/event_access_check.py`, regel 79).
Spike #165 vond op OVHcloud dat de ACL `readwrite` op een topic genoeg was voor de groepen van elke client, en dat geen ACL de groepen noemt (`docs/research/2026-12-23-managed-kafka-ovhcloud.md`, regels 291 en 292).
De API van Exoscale kent ook geen ACL op een groep ([API](https://community.exoscale.com/reference/api/dbaas/dbaas-kafka/)).
Onze afleiding is dat die controle op beide beheerde Kafka's niet groen wordt.
Strimzi in SKS is de terugvaloptie als die controle groen moet, of als Kafka 4.4 nodig is.

Dit beantwoordt voor Exoscale de open vraag van de milestone over een beheerde Kafka of een eigen Kafka in het cluster.

## Secrets

Exoscale heeft sinds 2 juli 2026 een KMS ([changelog](https://changelog.exoscale.com/key-management-service-available/)).
KMS beheert sleutels voor versleutelen en ondertekenen, en bewaart geen willekeurige secrets ([KMS](https://community.exoscale.com/product/security/kms/overview/)).
Een eigen secretsbeheer van Exoscale is niet gevonden.
De Marketplace heeft een beheerde HashiCorp Vault van een partner ([Marketplace](https://www.exoscale.com/marketplace/listing/glasskube-vault/)).
External Secrets heeft geen provider voor Exoscale ([providerlijst](https://github.com/external-secrets/external-secrets/tree/main/providers/v1), [stabiliteit](https://external-secrets.io/latest/introduction/stability-support/)).
De Secrets Store CSI-driver heeft ook geen provider voor Exoscale ([providers](https://secrets-store-csi-driver.sigs.k8s.io/providers)).

Er zijn drie wegen naast de `ClusterSecretStore` van pad C (#127).

- Kubernetes-Secrets met de vaste namen uit `deploy/secrets.toml`, gemaakt door de operator. In kind doet `just local-secrets` dat met `src/srdp/setup/local_secrets.py` (`Justfile`, regels 125 tot 127). Of dat script ook tegen een ander cluster mag draaien, volgt uit de eerste run.
- OpenBao in SKS met de provider `openbao` van External Secrets. Dan staat er een tweede stateful dienst in het cluster. KMS van Exoscale kan sinds 11 december 2026 een Vault automatisch ontsluiten ([changelog](https://changelog.exoscale.com/tags/new/)), en of dat ook voor OpenBao geldt, is niet nagegaan.
- De provider `vault` van External Secrets tegen de Vault uit de Marketplace. Dan hangt een tweede partij in de keten.

Het advies voor een testrun is de eerste weg, omdat een testrun geen blijvende secret-opslag nodig heeft en de vaste namen dan gelijk blijven.
Voor een productie op Exoscale is OpenBao met de provider `openbao` de kortste weg naar een `ClusterSecretStore`, en dat krijgt een eigen issue.
Dat is hetzelfde advies als voor Open Telekom Cloud.

## De GitOps-leaf

Een leaf onder `deploy/gitops/clusters/` raakt `test_no_scaleway_gitops_leaf_is_left` in `tests/deploy/test_ovhcloud.py` (regel 27), want die eist dat er alleen `ovhcloud` staat.
Het advies is geen leaf voor Exoscale, en de chart met Helm te installeren, zoals de Azure- en de OTC-verkenning adviseren.
Zo blijft de test gelijk, en komt er geen blijvende omgeving buiten OVHcloud.
Exoscale heeft geen gids voor Flux, alleen een blog over Argo CD op SKS uit 2021 ([blog](https://www.exoscale.com/blog/argocd-sks-part-1/)).

## Wat een testrun nodig heeft

### Account en budget

- Een organisatie bij Exoscale, alleen voor de testrun, zodat na de run niets anders achterblijft. Dat is een eigen advies.
- Een vooruitbetaald tegoed met een melding onder een drempel ([billing](https://community.exoscale.com/platform/billing/), [changelog](https://changelog.exoscale.com/customizable-credit-threshold-alert/)). Een budget- of verbruiksalert is niet gevonden. Het verbruik per uur staat onder Organization, Billing, Usage Details ([usage](https://community.exoscale.com/platform/usage-report/)). Een melding stopt geen resources, dus de operator breekt de omgeving direct na de run af.
- De standaardquota zijn 3 SKS-clusters, 5 NLB's, 20 buckets en 100 API-sleutels ([SKS](https://community.exoscale.com/product/compute/containers/service-boundaries/limits-and-quotas/), [NLB](https://community.exoscale.com/product/networking/nlb/service-boundaries/limits-and-quotas/), [SOS](https://community.exoscale.com/product/storage/object-storage/service-boundaries/limits-and-quotas/), [IAM](https://community.exoscale.com/product/security/iam/service-boundaries/limits-and-quotas/)). Dat is genoeg voor één testrun.
- Een NLB met `-external: "true"` verdwijnt niet vanzelf, en een verwijderd cluster ruimt zijn NLB's niet altijd op ([Traefik-gids](https://community.exoscale.com/product/compute/containers/how-to/loadbalancer-ingress/)). Controleer na het afbreken dat er geen NLB over is.
- Uit welk account en budget de run draait, legt de maintainer vast (milestone, "Nog niet vastgelegd").

### Rechten

- Een IAM-rol voor OpenTofu, bijvoorbeeld `srdp-hhs-tofu`, met een API-sleutel. De policy staat standaard op weigeren, met een toestemming voor `compute`, `dbaas`, `sos` en `iam` ([IAM](https://community.exoscale.com/product/security/iam/overview/)). Compute dekt SKS, NLB, security groups en volumes, als eigen afleiding uit de IAM-referentie, en een testrun controleert dat eerst.
- De regel voor `sos` noemt alleen de twee buckets van de testrun.
- Het recht om IAM-rollen en API-sleutels te maken, voor de schrijver en de lezer van DuckLake (`exoscale_iam_role`, `exoscale_iam_api_key`). Dat recht geldt voor de hele organisatie, en verdwijnt met de organisatie na de run.
- De add-ons CCM en CSI krijgen sinds juni 2025 elk een eigen rol en sleutel `sks-<add-on>-<cluster-id>` ([changelog](https://changelog.exoscale.com/decoupled-ccm-csi-add_ons/)). Dat doet SKS zelf.
- Geen toegang tot de omgeving van een instelling.

De stack maakt twee IAM-rollen met elk één taak.

| Rol | Regels voor `sos` | Secret in het cluster |
|:---|:---|:---|
| DuckLake-schrijver | `get-`, `head-`, `list-`, `put-object` en `delete-object` op de DuckLake-bucket | `srdp-ducklake-s3-writer` |
| DuckLake-lezer | Alleen `get-`, `head-` en `list-` op de DuckLake-bucket | `srdp-ducklake-s3-reader` |

De sleutel van `srdp-hhs-tofu` staat buiten de repo, in een bestand in `~/.config/srdp-hhs/` met mode 600, volgens `AGENTS.md`.

### Resources

Dit is een eigen schatting, afgeleid van de omgeving van #66 (twee nodes, `deploy/opentofu/ovhcloud/cluster.tf`) en van de OTC-verkenning.

| Resource | Lakehouse | Met integratielaag |
|:---|:---|:---|
| Organisatie en zone | 1, in `de-fra-1` | Gelijk |
| SKS-cluster | 1 cluster, Starter, met Calico en de add-ons CCM en CSI | Gelijk |
| Nodepool | 2 nodes `standard.extra-large` (4 vCPU, 16 GB) ([formaten](https://www.exoscale.com/pricing/)) | Daarbij ruimte voor Kafka Connect, Camel, Gravitee en de monitoring, met een derde node of grotere nodes |
| Security group | 1, met de regels die SKS zelf maakt | Gelijk |
| Block Storage als PVC | Voor Traefik (ACME) en de Dagster-data | Daarbij voor Prometheus |
| NLB | 1, voor Traefik | Gelijk |
| DBaaS for PostgreSQL | 1 dienst met één node, met de databases van `srdp-setup` en het IP-filter op de nodes | Daarbij de ODS en de database van Gravitee, in dezelfde dienst |
| DBaaS for Kafka | geen | 1 dienst, met gebruikers, ACL's en het IP-filter op de nodes |
| SOS-buckets | 1 voor DuckLake en 1 voor de OpenTofu-state | Gelijk |
| IAM-rollen met API-sleutel | `srdp-hhs-tofu`, de schrijver en de lezer | Daarbij geen, want Kafka gebruikt eigen gebruikers |
| DNS | A-records in de zone bij OVHcloud | Gelijk |
| Looptijd | Enkele uren per run, daarna afbreken | Gelijk |

## Samenvatting en advies

Op Exoscale past het lakehouse op papier zonder wijziging aan `src/srdp/`.
SOS heeft een S3-API met V4, path-style adressering en rechten per bucket en prefix in IAM.
DBaaS levert PostgreSQL 18 met `avnadmin`, `defaultdb` en `verify-full`, net als op OVHcloud.
De integratielaag past met DBaaS for Kafka en een eigen Kafka Connect, net als het advies voor OVHcloud.
De grootste verschillen met OVHcloud zijn het publieke endpoint van de databases met een IP-filter, de ontbrekende provider voor External Secrets en de ontbrekende budgetalert.

### Advies per onderdeel

1. De opslag is SOS met `url_style` `path`, een bucket zonder punt en een IAM-rol per rol. Garage in SKS is de terugvaloptie.
2. De broker is DBaaS for Kafka 4.3 met een eigen Kafka Connect in SKS. Strimzi in SKS is de terugvaloptie als de groepscontrole groen moet of Kafka 4.4 nodig is.
3. De catalogus is DBaaS for PostgreSQL 18 met `avnadmin` als `setup.pgUser`, `defaultdb` als `setup.pgDatabase` en de adressen van de nodes in het IP-filter.
4. De secrets zijn Kubernetes-Secrets met de vaste namen, zonder `ClusterSecretStore`.
5. De zone is `de-fra-1`.
6. De chart komt er met Helm, zonder GitOps-leaf.
7. De operator bereikt de API-server via `allowed_networks` met alleen zijn IP, zonder mesh.

### Advies over een testrun

Het advies is nu geen testrun op Exoscale.

- Op de drie deelscores van "Later: volledig Europees" scoort Exoscale 50 / 60 / 55, en dus lager dan OVHcloud op jurisdictie. De uiteindelijke moeder is América Móvil in Mexico. Een overstap wint dus niets aan soevereiniteit.
- PostgreSQL en Kafka draaien op dezelfde techniek van Aiven als bij OVHcloud. Een testrun zou voor de catalogus en de broker weinig nieuws meten.
- De interfaces die wel nieuw zijn, zijn SOS met rechten in IAM en de NLB voor Traefik. Scaleway (#349 en #350) test al een andere S3-opslag en een beheerde load balancer.
- De twee open punten met het meeste risico zijn DuckDB op SOS en het IP-filter van DBaaS met de adressen van de nodes. Die zijn in een uur te controleren met één bucket, één kleine database en één VM, zonder volledige testrun.
- De milestone sluit een testrun op Exoscale uit, dus een testrun wordt in elk geval een volgende milestone.

Een testrun wordt zinvol als een instelling Exoscale al gebruikt of vraagt, bijvoorbeeld voor hosting in Oostenrijk of Zwitserland.
Begin dan met het lakehouse, en controleer eerst DuckDB op SOS en `srdp-setup` op DBaaS via het IP-filter.
#351 neemt dit advies mee in de vergelijking.

### Open punten

- Of DuckDB 2.0.0 (`uv.lock`) met `httpfs` foutloos op SOS schrijft, met `path` of `vhost`, is niet getest.
- Of ListObjectsV2 onder de IAM-operatie `list-objects` valt, staat niet expliciet in de documentatie.
- Of de S3-backend van OpenTofu met `use_lockfile` op SOS werkt, is niet getest.
- Of `exoscale-sbs` de standaard-StorageClass is, is niet nagegaan.
- Of de groepscontrole van de testset op een beheerde Kafka van Aiven groen kan worden, is op OVHcloud en op Exoscale niet gevonden.
- Of Mexicaans recht via América Móvil een Zwitserse dochter tot afgifte van data kan dwingen, is niet onderzocht.
- Of `src/srdp/setup/local_secrets.py` ook buiten kind mag draaien, is niet nagegaan.

## Bronnen

- [Zones](https://community.exoscale.com/platform/dc-zones/), [voorwaarden](https://www.exoscale.com/terms/), [compliance](https://www.exoscale.com/compliance/) en [changelog](https://changelog.exoscale.com/)
- [EU Sovereignty Score voor Exoscale](https://eusovereigntyscore.eu/en/vendors/exoscale)
- [Jaarverslag A1 Group 2025](https://a1.com/wp-content/uploads/sites/6/2026/05/A1-Group-Annual-financial-report-2025.pdf)
- [Adequaatheid van Zwitserland](https://www.bj.admin.ch/en/adequacy-of-switzerland-by-the-eu) en het [rapport over de CLOUD Act](https://www.bj.admin.ch/de/gutachten-des-bundesamts-fuer-justiz-vom-17-september-2021)
- Documentatie van [SKS](https://community.exoscale.com/product/compute/containers/overview/), [SOS](https://community.exoscale.com/product/storage/object-storage/quick-start/), [DBaaS for PostgreSQL](https://community.exoscale.com/product/dbaas/service-specific/postgresql/overview/service-architecture/), [DBaaS for Kafka](https://community.exoscale.com/product/dbaas/service-specific/kafka/overview/), [IAM](https://community.exoscale.com/product/security/iam/overview/), [KMS](https://community.exoscale.com/product/security/kms/overview/) en [Block Storage](https://community.exoscale.com/product/storage/block-storage/overview/)
- [Cloud controller manager](https://github.com/exoscale/exoscale-cloud-controller-manager/blob/master/docs/service-loadbalancer.md) en [CSI-driver](https://github.com/exoscale/exoscale-csi-driver/)
- [OpenTofu-provider `exoscale`](https://github.com/exoscale/terraform-provider-exoscale) en de [registry van OpenTofu](https://registry.opentofu.org/v1/providers/exoscale/exoscale/versions)
- [external-dns](https://github.com/kubernetes-sigs/external-dns/blob/master/README.md) en de [webhook voor cert-manager](https://github.com/exoscale/cert-manager-webhook-exoscale)
- [Providers van External Secrets](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)
- [Strimzi 1.4.0](https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0)
- [DuckDB httpfs met de S3-API](https://duckdb.org/docs/stable/core_extensions/httpfs/s3api)
