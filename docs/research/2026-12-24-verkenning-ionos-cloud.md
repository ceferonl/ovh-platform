# Verkenning: SRDP-HHs op IONOS Cloud (#367)

Deze notitie is een verkenning op papier, zonder account en zonder resources in de cloud.
De bronnen zijn openbare documentatie, opgehaald op 24 december 2026, met een link per bewering.
Een bewering zonder link komt uit deze repo en noemt het bestand.
Een eigen schatting of afleiding staat er als zodanig bij.
Tarieven en klantnamen staan niet in deze notitie.

De documentatie van IONOS staat op [docs.ionos.com/cloud](https://docs.ionos.com/cloud).
Elke pagina is daar ook als Markdown te lezen, met `.md` achter het pad.

De notitie hoort bij milestone 10 en volgt de opzet van de verkenningen voor [Azure](2026-12-24-verkenning-azure.md) (#342), [Scaleway](2026-12-24-scaleway-verkenning.md) (#344) en [Open Telekom Cloud](2026-12-24-verkenning-open-telekom-cloud.md) (#363).
Ze voedt de vergelijking in #351.
Een testrun op IONOS valt onder de No-Gos van de milestone.
Het advies over een testrun staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).

## Uitgangspunt

[ADR-0017](../adr/0017-core-platform-and-reference-deployments.md) belooft dat de kern alleen standaardinterfaces van de operator vraagt: het Postgres-protocol, de S3-API en credentials met vaste namen.
IONOS levert een S3-API op Object Storage en een beheerde PostgreSQL ([service catalog](https://docs.ionos.com/cloud/support/general-information/service-catalog)).
De belofte staat daarom op papier niet onder druk.

Het issue noemde Managed Stackable als reden voor deze verkenning.
IONOS biedt Managed Stackable niet meer aan, zie [Managed Stackable](#managed-stackable).
Daarmee valt de vraag weg die deze verkenning van de andere onderscheidde.
De rest van de notitie vergelijkt IONOS daarom op dezelfde punten als Open Telekom Cloud.

De vergelijking gaat over één testomgeving zoals in #66 en pad C op OVHcloud, zonder hub, Atlantis, stage of prod (No-Gos van de milestone).

## Regio

IONOS heeft in de EU locaties in Berlijn (`de/txl`), Frankfurt (`de/fra`, `de/fra/1` en `de/fra/2`), Karlsruhe (`de/fkb`), Parijs (`fr/par`) en Logroño (`es/vit`) ([service catalog](https://docs.ionos.com/cloud/support/general-information/service-catalog)).
IONOS heeft geen locatie in Nederland.

Managed Kubernetes kan in de EU alleen in Frankfurt een cluster maken: "You can only create clusters in the following locations: Germany: Frankfurt am Main (de/fra)" ([clusterbeheer](https://docs.ionos.com/cloud/containers/managed-kubernetes/how-tos/cluster_management)).
De FAQ zegt dat het control plane in Duitsland blijft ([FAQ](https://docs.ionos.com/cloud/containers/managed-kubernetes/kubernetes-faq)).
DBaaS for PostgreSQL staat in alle locaties, ook in `de/fra` ([overzicht](https://docs.ionos.com/cloud/databases/postgresql/overview)).
Event Streams for Apache Kafka staat onder meer in `de-fra` ([overzicht](https://docs.ionos.com/cloud/data-analytics/kafka/overview)).
Object Storage heeft in Frankfurt het endpoint `s3.eu-central-4.ionoscloud.com` voor contract-owned buckets in `de/fra/2`, en `s3.eu-central-1.ionoscloud.com` voor user-owned buckets ([endpoints](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/endpoints)).
NAT Gateway en Network Load Balancer staan in alle locaties ([service catalog](https://docs.ionos.com/cloud/support/general-information/service-catalog)).

Het advies is `de/fra`, omdat Managed Kubernetes in de EU alleen daar draait.
De opslag komt dan in `eu-central-4`, in dezelfde stad.

## Score in "Later: volledig Europees"

[EU Sovereignty Score](https://eusovereigntyscore.eu/nl/vendors/ionos) geeft IONOS een totaal van 64 van 100, laatst gecontroleerd op 9 oktober 2026.
In de termen van de tabel ["Later: volledig Europees"](../reference/keuzes-nu-en-later.md#later-volledig-europees) is dat J 100, L 65 en B 45.
Dezelfde pagina zegt "Open-source: Nee".
IONOS past dus niet, want de grens van die tabel is J 100 en L en B elk minstens 80.
OVHcloud staat in dezelfde tabel op 100 / 60 / 55 (`docs/reference/keuzes-nu-en-later.md`, regel 88).
IONOS scoort dus 5 punten hoger op lock-in en 10 punten lager op broncode en runtime.

IONOS Group SE is een Duits bedrijf.
Op 31 maart 2026 hield United Internet AG 63,8 procent van de aandelen ([tussentijds bericht Q1 2026](https://ionos-group.com/fileadmin/Publications/Finanzergebnisse/Q1_2026/IONOS_Interim_Statement_Q1_2026.pdf)).
Warburg Pincus verkocht zijn aandelen in 2025 ([jaarverslag United Internet 2025](https://report.united-internet.de/annual-report/2025/management-report/economic-report/position-of-the-company.html)).

IONOS kreeg in november 2023 een C5-attest van type 1 voor Compute Engine, Cloud Cubes en S3 Object Storage ([aankondiging](https://ionos-group.com/investor-relations/publications/announcements/ionos-receives-c5-certification-for-compute-engine-cloud-cubes-and-s3-object-storage.html)).
Managed Kubernetes valt volgens die bron niet onder het attest.
`docs/research/2026-12-20-eu-soevereiniteit-notities/alternatives_per_role.md` (regel 125) noemt op gezag van een vergelijking van Qovery een C5:2020 van type 2.
Een bron van IONOS zelf voor type 2 is niet gevonden.
De certificaten zelf zijn niet ingezien.

Of het platform van IONOS een eigen stack is of op OpenStack draait, staat niet in een primaire bron die is gevonden.
Het issue noemt een eigen platform zonder OpenStack, en de diensten in de service catalog hebben eigen API's.
De lijst van CNCF heeft een entry "IONOS Cloud Managed Kubernetes" voor v1.35.6 ([cncf/k8s-conformance](https://github.com/cncf/k8s-conformance/blob/master/v1.35/ionos-cloud/PRODUCT.yaml)).

Voor de rij in de tabel geldt 100 / 65 / 45.
De rij voor IONOS in `docs/reference/keuzes-nu-en-later.md` volgt met de vergelijking van #351.

## Onderdelen

De kolom "Beheerd of zelf" zegt wie het onderdeel op IONOS draait.
"Zelf" betekent een pod of Job in het cluster uit de chart van SRDP.
De laatste kolom zegt wat een testrun anders bouwt dan de OVHcloud-stack.

### Lakehouse

| Onderdeel van SRDP-HHs | Dienst van IONOS | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kubernetes-cluster | [Managed Kubernetes](https://docs.ionos.com/cloud/containers/managed-kubernetes/how-tos/cluster_management), versies 1.32 tot en met 1.36 ([schema](https://docs.ionos.com/cloud/containers/managed-kubernetes/overview/managed-k8s-schedule)) | beheerd | ja | Nieuwe OpenTofu met `ionoscloud_k8s_cluster` en `ionoscloud_k8s_node_pool`, in plaats van `ovh_cloud_project_kube`. Een node pool is publiek of privé, en dat ligt vast bij het maken. Kies een publieke node pool, zie de rij hieronder. |
| Netwerk en uitgaand verkeer | Publieke nodes, of een [NAT Gateway](https://docs.ionos.com/cloud/containers/managed-kubernetes/overview/private_node_pools) voor privé-nodes | beheerd | ja | Een publieke node pool heeft eigen publieke IP's, dus de nodes gaan zonder NAT-gateway naar buiten. De node pool hangt ook aan het privé-LAN van PostgreSQL en eventueel Kafka, met `lans` op `ionoscloud_k8s_node_pool`. |
| Ingress (Traefik) en load balancer | Service van type `LoadBalancer`, uitgevoerd als [statisch IP op één node](https://docs.ionos.com/cloud/containers/managed-kubernetes/use-cases/assign-static-ip-address) | IP beheerd, Traefik zelf | deels | IONOS maakt geen load balancer, maar "reserves a static public IP address and assigns it as a secondary IP address to one of your worker nodes". Dat lijkt op het Floating IP met een NodePort van pad C (`deploy/gitops/srdp/base/helmrelease.yaml`, regels 39 tot 42). Op privé-nodes werkt type `LoadBalancer` niet ([limitations](https://docs.ionos.com/cloud/containers/managed-kubernetes/overview/limitations)). IONOS documenteert ingress-nginx met `externalTrafficPolicy: Local` en de annotatie `cloud.ionos.com/node-selector` ([bron-IP](https://docs.ionos.com/cloud/containers/managed-kubernetes/use-cases/preserve-source-internet)). Een gids voor Traefik is niet gevonden. |
| TLS-certificaten | Let's Encrypt via Traefik | zelf | nee | De publieke Traefik gebruikt `tlsChallenge`, en dat werkt op elke cloud. Voor DNS-01 heeft IONOS een eigen [webhook voor cert-manager](https://github.com/ionos-cloud/cert-manager-webhook-ionos-cloud). |
| DNS | [Cloud DNS](https://docs.ionos.com/cloud/support/general-information/service-catalog) bestaat, het advies is de zone bij OVHcloud | geen dienst van IONOS (advies) | nee | external-dns kent IONOS via een [webhook](https://github.com/ionos-cloud/external-dns-ionos-webhook), die de README van [external-dns](https://github.com/kubernetes-sigs/external-dns) noemt. Een testrun zet de A-records in de zone bij OVHcloud, zoals de verkenningen voor Azure en Open Telekom Cloud doen. |
| PostgreSQL (Zitadel, Dagster, Marquez, DuckLake-catalogus) | [DBaaS for PostgreSQL](https://docs.ionos.com/cloud/databases/postgresql/overview), API v2 | beheerd | deels | Pad C gebruikt ook een managed Postgres met `verify-full` (#196). `setup.pgUser` wordt de eerste gebruiker van het cluster en `setup.pgDatabase` de database die bij het maken is opgegeven, in plaats van `avnadmin` en `defaultdb` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`, regels 19 tot 21). Zie [Catalogus](#catalogus). |
| HR-bron (`hr-source`) | geen | zelf | nee | De chart draait de bron in het cluster (#191), op elke cloud gelijk. |
| Objectopslag van DuckLake | [Object Storage](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/concepts/s3-api-compatibility) met de S3-API, contract-owned bucket in `eu-central-4` | beheerd | ja | `DuckLakeSettings` werkt zonder codewijziging, met `endpoint` `s3.eu-central-4.ionoscloud.com`, `url_style` `path` en `region` `eu-central-4` (`src/srdp/io/ducklake.py`, regels 131 tot 133). Elke rol krijgt een technische gebruiker met een sleutel, en de bucket policy geeft de rechten per prefix. Zie [Advies voor de opslag](#advies-voor-de-opslag). |
| Secrets | geen dienst; het advies is Kubernetes-Secrets uit de operator | zelf (advies) | ja | IONOS heeft geen secretbeheer of KMS. De sectie Security noemt alleen Certificate Manager, Network Security Groups en SSH Key Manager ([security](https://docs.ionos.com/cloud/security/security)). External Secrets heeft geen provider voor IONOS ([providerlijst](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)). Zie [Secrets](#secrets). |
| GitOps | geen leaf, de chart met Helm | zelf | ja | Zie [De GitOps-leaf](#de-gitops-leaf). |
| Images | ghcr.io en `dhi.io` | geen dienst van IONOS | nee | De images komen van buiten. Publieke nodes trekken ze direct. |
| Dagster, dlt, Marquez, Zitadel, oauth2-proxy, OEAPI-API, Streamlit | geen | zelf | nee | De chart draait ze in het cluster, met dezelfde values als op OVHcloud behalve domein, Postgres-host en S3-endpoint. |
| Persistente volumes | CSI met de klassen `ionos-cloud-performance` (standaard) en `ionos-cloud-essential`, met `WaitForFirstConsumer` ([volumes](https://docs.ionos.com/cloud/containers/managed-kubernetes/how-tos/create-persistent-volumes-and-claims)) | beheerd | deels | De standaardklasse volstaat voor Traefik (ACME) en de Dagster-data. |
| Operator-toegang | Publieke API-server met "Allowed IPs" ([clusterbeheer](https://docs.ionos.com/cloud/containers/managed-kubernetes/how-tos/cluster_management)) | beheerd | ja | Pad C gebruikt een Headscale-mesh met een tweede Traefik (ADR-0015, #297). Een testrun zet alleen het IP van de operator in `api_subnet_allow_list` van `ionoscloud_k8s_cluster`. |
| OpenTofu en state | Provider [`ionos-cloud/ionoscloud`](https://registry.opentofu.org/v1/providers/ionos-cloud/ionoscloud/versions) 6.7.44 | beheerd | ja | De provider staat in de registry van OpenTofu. Een gids voor de S3-backend van de state op Object Storage is niet gevonden. Zie [Advies voor de opslag](#advies-voor-de-opslag). |
| Kostenbewaking | [Cost Alert Notification](https://docs.ionos.com/cloud/set-up-ionos-cloud/management/usage/cost-alert) | beheerd | ja | Een mail "when your spending reaches predefined thresholds", in de DCD of via de Billing API. De alert stopt geen resources. |

### Integratielaag

| Onderdeel van SRDP-HHs | Dienst van IONOS | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kafka | [Event Streams for Apache Kafka](https://docs.ionos.com/cloud/data-analytics/kafka/overview) bestaat, het advies is Strimzi in het cluster | zelf (advies) | ja | OVHcloud levert een managed Kafka met een certificaat en ACL's per gebruiker (spike #165). Event Streams documenteert één beheerder en geen ACL's, zie [Advies voor de broker](#advies-voor-de-broker). |
| Kafka Connect met Debezium | geen | zelf | ja | Een beheerde Kafka Connect is niet gevonden. Connect draait in het cluster, met het image uit `deploy/docker/hhs-kafka-connect/`. |
| Camel (UC3 en SOAP), SFTP-ontvanger en SOAP-stub | geen | zelf | nee | Deze draaien in het cluster volgens de manifesten van #105. |
| Gateway (Gravitee) en de database van Gravitee | geen eigen dienst; de database kan in DBaaS | zelf | nee | Op Compose heeft Gravitee een eigen `postgres:18-alpine` (`deploy/docker/docker-compose.pad-d.yml`, regel 52). Op IONOS kan dat een extra database in het PostgreSQL-cluster zijn. |
| Gold-ODS | DBaaS for PostgreSQL | beheerd | nee | Een extra database in hetzelfde cluster, aangemaakt door `srdp-setup`. |
| Monitoring van pad D (Prometheus en Grafana) | geen keuze nodig | zelf | nee | De testset van #341 controleert de monitoring van pad D, dus die stack draait gelijk aan Compose. |

## Koppelingen

De tabel zet elke koppeling tussen de onderdelen naast de vorm op OVHcloud.
Een koppeling binnen het cluster verandert niet, en staat er alleen in als de testset hem controleert.

| Koppeling | Op OVHcloud | Op IONOS | Wat moet anders |
|:---|:---|:---|:---|
| Internet naar Traefik | Floating IP met een NodePort (pad C) | Statisch IP als tweede adres op één node, via de Service van type `LoadBalancer` | `externalTrafficPolicy: Local`, en eventueel `loadBalancerIP` met een vooraf gereserveerd IP. Of `publishedService` dan aan mag, volgt uit de status van de Service in een testrun. |
| Let's Encrypt naar Traefik | `tlsChallenge` | `tlsChallenge` | niets |
| DNS naar Traefik | external-dns met provider `ovh` (`deploy/gitops/clusters/ovhcloud/dev/apps/external-dns-values.yaml`) | A-record in de zone bij OVHcloud | Het statische IP als A-record, met de hand of met een sleutel voor de OVHcloud-zone. |
| Nodes naar internet (images, ACME, GitHub) | publiek netwerk of gateway van pad C | publieke IP's van de nodes | niets, bij een publieke node pool |
| Operator naar de Kubernetes-API | mesh (pad C) of publiek endpoint | publiek endpoint met `api_subnet_allow_list` | Alleen het IP van de operator in de lijst. |
| Secrets naar het cluster | External Secrets met provider `ovh` (`deploy/gitops/clusters/ovhcloud/dev/apps/clustersecretstore.yaml`) | Kubernetes-Secrets met vaste namen, gemaakt door de operator | Geen `ClusterSecretStore`, zie [Secrets](#secrets). |
| Dagster en `srdp-setup` naar de catalogus | managed Postgres, `verify-full` | DBaaS op een privé-LAN, met een certificaat van Let's Encrypt voor de DNS-naam van het cluster | De node pool aan het LAN van de database hangen. Host, eerste gebruiker en database van het cluster, en `ISRG Root X1` in het Secret `postgres-ca`. |
| Dagster en dlt naar de opslag (schrijven) | S3-gebruiker met een policy voor lezen en schrijven | technische gebruiker met een sleutel, rechten in de bucket policy | Secret `srdp-ducklake-s3-writer` met de sleutel van de schrijfgebruiker. dlt schrijft via zijn `ducklake`-bestemming en dus via DuckDB (`projects/hhs-hr/src/etl/ingest.py`, regel 76). |
| Apps naar de opslag (lezen) | S3-gebruiker met een leespolicy | technische gebruiker die de bucket policy alleen lezen en `ListBucket` op de prefix geeft | Secret `srdp-ducklake-s3-reader`. De testset controleert dat een app niet kan schrijven. |
| Apps naar de catalogus (lezen) | rol `ducklake_reader` | rol `ducklake_reader` | niets, als de eerste gebruiker rollen mag maken (zie [Catalogus](#catalogus)) |
| Wachtcontrole van de chart naar de bucket | `curl --aws-sigv4` op de URL in de gekozen stijl (`deploy/kubernetes/srdp-chart/values.yaml`, regels 566 tot 570) | dezelfde controle met `path` | niets |
| Debezium naar de HR-bron | logische replicatie op `hr-source` | logische replicatie op `hr-source` | niets, want de bron draait in het cluster. |
| Debezium (Connect) naar Kafka | beheerde Connect naar beheerde Kafka, mTLS per gebruiker | Connect in het cluster naar Strimzi, mTLS of SCRAM per gebruiker | Een `KafkaUser` per client met ACL's, zodat `just hhs-check-kafka-access` dezelfde weigeringen ziet. |
| Gold-listener en Camel naar Kafka | mTLS per gebruiker | mTLS of SCRAM per gebruiker via Strimzi | Dezelfde ACL's als in `deploy/docker/hhs-kafka-init.sh`. |
| Camel naar de Gold-ODS | managed Postgres | DBaaS for PostgreSQL | Host en LAN van het cluster. |
| Camel naar de SFTP-ontvanger en de SOAP-stub | in het cluster | in het cluster | niets |
| Gravitee naar de OEAPI-API | in het cluster | in het cluster | niets |
| Prometheus naar de doelen | in het cluster | in het cluster | niets |

Het privé-LAN van de database en van Kafka mag niet overlappen met door IONOS gereserveerde reeksen.
PostgreSQL reserveert `10.233.0.0/18` en `10.233.64.0/18` ([limitations](https://docs.ionos.com/cloud/databases/postgresql/overview/limitations)).
Event Streams noemt `10.224.0.0/11` als "unavailable IP range" ([Terraform-resource](https://github.com/ionos-cloud/terraform-provider-ionoscloud/blob/master/docs/resources/kafka_cluster.md)).
Kies voor het LAN daarom een reeks buiten `10.224.0.0/11`.

## Advies voor de opslag

IONOS publiceert een tabel met de S3-operaties per type bucket ([compatibiliteit](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/concepts/s3-api-compatibility)).
Multipart upload, presigned URL's, versiebeheer, Object Lock en Legal Hold staan voor beide typen op ja.
Kopiëren staat bij contract-owned buckets op "Yes, only for buckets without encryption".
IAM staat bij contract-owned buckets op "No, available in the near future", en STS staat voor beide typen op nee.
`ListObjectsV2`, `CopyObject` en `DeleteObjects` staan in de [API-referentie](https://docs.ionos.com/cloud/api-reference/backup-and-storage/ionos-object-storage/ionos-object-storage-for-contract-owned-buckets/objects).
Een voorwaardelijke schrijfactie met `If-None-Match` is niet gevonden, want de API-referentie noemt die header alleen bij `GetObject` en `HeadObject`.
DuckLake heeft die niet nodig, omdat de commit in de Postgres-catalogus gebeurt.

IONOS heeft twee typen buckets ([bucket types](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/concepts/bucket-types)).
Bij een contract-owned bucket is de eigenaar van het contract eigenaar van elke bucket.
Bij een user-owned bucket is elke gebruiker eigenaar van zijn eigen buckets.
IONOS schrijft dat het contract-owned model "the primary focus of future Object Storage updates" wordt.
Het advies is daarom een contract-owned bucket.

De punten uit het issue zijn de volgende.

| Punt | Wat Object Storage doet | Gevolg voor SRDP |
|:---|:---|:---|
| Adressering | De API-referentie beschrijft virtual-hosted en path-style. De gids voor S3 Browser zegt "Addressing model: Leave Path style" ([S3 Browser](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/s3-tools/s3browser)). Alleen buckets voor een statische website mogen een punt in de naam hebben ([limitations](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/overview/limitations)) | Zet `DUCKLAKE_S3_URL_STYLE=path`, omdat IONOS die stijl in zijn eigen gids aanraadt. Kies een bucketnaam zonder punt. |
| Ondertekening | V4, zoals het voorbeeld voor boto3 met `signature_version = 's3v4'` toont ([boto3](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/s3-tools/boto3-python-sdk)) | DuckDB `httpfs` en de `curl --aws-sigv4` van de chart gebruiken V4. |
| Presigned URL's | Ondersteund voor beide typen buckets ([compatibiliteit](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/concepts/s3-api-compatibility)) | De code van SRDP-HHs maakt geen presigned URL's (geen treffer op `presign` in `src/`, `projects/` en `deploy/`). Het punt telt pas als een afnemer ze vraagt. |
| Rechten per prefix | Een bucket policy kan een gebruiker rechten op een prefix geven, met `Principal` `arn:aws:iam:::user/CONTRACT_USER_ID`, `Resource` `arn:aws:s3:::my-bucket/prefix/*` en de conditie `s3:prefix` ([voorbeelden](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/settings/bucket-policy/examples)) | Dit volgt de opzet van spike #164 op OVHcloud, met een gebruiker per laag of per rol en een policy op zijn prefix (`docs/reference/keuzes-nu-en-later.md`, regel 24). |
| Tools met de AWS SDK | boto3 vanaf 1.36.0 faalt op `put_object` met "InvalidTrailer", en de omweg is `AWS_REQUEST_CHECKSUM_CALCULATION=when_required` en `AWS_RESPONSE_CHECKSUM_VALIDATION=when_required` ([FAQ](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/object-storage-faqs)) | `uv.lock` heeft geen botocore, en dlt schrijft via DuckDB. De state-backend van OpenTofu gebruikt de AWS SDK voor Go, en de OVHcloud-stack zet al `skip_s3_checksum = true` (`deploy/opentofu/ovhcloud/versions.tf`, regel 27). |

DuckDB `httpfs` is volgens DuckDB alleen getest op AWS S3, MinIO, GCS en lakeFS ([httpfs S3 API](https://duckdb.org/docs/2.0/core_extensions/httpfs/s3api.html)).
Een melding van DuckDB op Object Storage van IONOS is niet gevonden.
Onze eigen afleiding is dat de fout met de checksums DuckDB niet raakt, omdat `httpfs` een eigen S3-client heeft en geen AWS SDK.

Elke gebruiker heeft ten hoogste vijf sleutels, en IONOS raadt technische gebruikers aan voor andere rechten ([sleutels](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/concepts/key-management)).
Een bucket policy mag bij een contract-owned bucket 1 MiB groot zijn, en bij een user-owned bucket 20 KiB ([limitations](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/overview/limitations)).
Tijdelijke sleutels zijn er niet, want STS staat op nee.
Dat raakt de rij "Toegang tot de opslag" van `docs/reference/keuzes-nu-en-later.md` op dezelfde manier als OVHcloud, waar STS faalt (spike #164).

Een gids voor de S3-backend van OpenTofu op Object Storage is niet gevonden.
IONOS documenteert alleen de AWS-provider tegen zijn endpoint, met `skip_region_validation`, `skip_credentials_validation` en `skip_requesting_account_id` ([AWS Terraform](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/s3-tools/awsterraform/awsterraform-configure)).
Een testrun probeert de backend met dezelfde `skip_*`-vlaggen en `skip_s3_checksum`, en valt terug op een lokale state, want de omgeving leeft maar enkele uren.

Het advies is Object Storage met een contract-owned bucket in `eu-central-4`, `url_style` `path`, een naam zonder punt en een bucket policy per gebruiker en prefix.
De reden is dat de testset dan de S3-belofte van ADR-0017 op een beheerde opslag test, zonder wijziging aan `src/srdp/`, net als op OVHcloud.
De rechten per prefix volgen dezelfde vorm als op OVHcloud.
Garage in het cluster via `garage.enabled` is de terugvaloptie als DuckDB op Object Storage faalt.

## Catalogus

DBaaS for PostgreSQL biedt met API v2 de versies 14 tot en met 18, en 17 en 18 alleen via v2 ([FAQ](https://docs.ionos.com/cloud/databases/postgresql/postgresql-faq)).
IONOS migreert clusters van v1 vanaf 29 juli 2026 naar v2 ([migratie](https://docs.ionos.com/cloud/databases/postgresql/how-tos/migrate-from-v1-v2)).
De demo draait `postgres:18-alpine` (`deploy/docker/docker-compose.hhs.yml`, regel 41), dus kies 18 via v2.

IONOS "does not allow superuser access" ([overzicht](https://docs.ionos.com/cloud/databases/postgresql/overview)).
De documentatie van v1 zegt dat de eerste gebruiker "only has `CREATEDB` and `CREATEROLE`, but not `SUPERUSER`, `REPLICATION` or `BYPASSRLS`" ([v1-API](https://docs.ionos.com/cloud/databases/postgresql/api/v1-api/create-a-database)).
Voor v2 staat dat niet expliciet in de documentatie.
De API-referentie van v2 zegt alleen dat de klant met SQL "additional users, databases, and access grants" kan maken ([v2-API](https://docs.ionos.com/cloud/api-reference/databases/postgresql-v2/clusters)).
`srdp-setup` maakt elke database en rol aan en zet elk wachtwoord opnieuw (`.github/instructions/deploy.instructions.md`, sectie PostgreSQL).
Met `CREATEDB` en `CREATEROLE` past dat, en een testrun controleert het als eerste stap.

Bij v2 kan een client niet met de database `postgres` verbinden, en moet hij de database gebruiken die bij het maken is opgegeven ([FAQ](https://docs.ionos.com/cloud/databases/postgresql/postgresql-faq)).
`ionoscloud_pg_cluster_v2` neemt één blok `credentials` met `username`, `password` en `database` ([Terraform-resource](https://github.com/ionos-cloud/terraform-provider-ionoscloud/blob/master/docs/resources/pg_cluster_v2.md)).
`setup.pgUser` en `setup.pgDatabase` krijgen daarom die twee waarden.
De resources `ionoscloud_pg_user` en `ionoscloud_pg_database` horen bij v1, en dat past, omdat `srdp-setup` de andere rollen en databases maakt.

Elke verbinding gebruikt TLS, en de client kan dat niet uitzetten ([overzicht](https://docs.ionos.com/cloud/databases/postgresql/overview)).
Het servercertificaat komt van Let's Encrypt, met `ISRG Root X1` als root, en geldt voor de DNS-naam van het cluster.
De pagina noemt `verify-full` expliciet.
De chart eist `verify-full` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`, regel 17), en dat werkt dan met de DNS-naam als host en `ISRG Root X1` als CA.

Het cluster hangt aan een privé-LAN in een datacenter, met `connections` in de Terraform-resource.
De node pools van Managed Kubernetes moeten aan dat LAN hangen: "you must connect the node pools to the private LAN in which the database is exposed" ([vanuit Kubernetes](https://docs.ionos.com/cloud/databases/postgresql/api/v1-api/connect-from-kubernetes)).
Het cluster heeft geen publiek IP, en een testrun heeft er ook geen nodig.

## Advies voor de broker

Er zijn drie opties.
Managed Stackable valt af, zie [Managed Stackable](#managed-stackable).
Stackable zelf draaien op Managed Kubernetes kan volgens Stackable zonder "special setup steps" ([Stackable op IONOS](https://docs.stackable.tech/home/stable/kubernetes/ionos-managed-k8s/)).

| | Event Streams for Apache Kafka | Stackable in het cluster | Strimzi in het cluster |
|:---|:---|:---|:---|
| Versie | Alleen Kafka 4.0.0 ([overzicht](https://docs.ionos.com/cloud/data-analytics/kafka/overview)), GA sinds november 2024 | De Kafka-versies van de release van Stackable, in spike #176 4.3.1 (`docs/research/2026-12-24-stackable-platform.md`) | Strimzi 1.4.0 ondersteunt Kafka 4.3.0 tot en met 4.4.0 ([release](https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0)). De demo draait `dhi.io/kafka:4.4.0` (`deploy/docker/docker-compose.hhs.yml`, regel 112) |
| Inloggen | mTLS met een certificaat dat 365 dagen geldt ([toegang](https://docs.ionos.com/cloud/data-analytics/kafka/api-howtos/configure-access)). SCRAM is niet gevonden | TLS of Kerberos voor clients (spike #176) | SCRAM of mTLS per `KafkaUser` |
| Gebruikers en ACL's | De credentials "belong to the Kafka administrator user" ([credentials](https://docs.ionos.com/cloud/data-analytics/kafka/api-howtos/fetch-access)). De API heeft voor gebruikers alleen GET-aanroepen ([SDK](https://github.com/ionos-cloud/sdk-go-bundle/blob/v2/products/kafka/docs/api/UsersApi.md)). Een ACL op een topic of groep is niet gevonden | Kafka-autorisatie via OPA (spike #176) | Kafka-ACL's op topics en groepen, zoals nu in `hhs-kafka-init.sh` |
| Compacted topics | Een topic heeft alleen naam, replicatie, partities, retentietijd en segmentgrootte ([topic maken](https://docs.ionos.com/cloud/data-analytics/kafka/api-howtos/create-topic)). `cleanup.policy` is niet gevonden | `cleanup.policy=compact` per topic | `cleanup.policy=compact` per topic, zoals `hhs-kafka-init.sh` regel 31 |
| Kafka Connect | Niet beheerd. Een eigen Connect met het certificaat van de beheerder kan naar verwachting op het LAN verbinden (eigen afleiding) | Eigen Connect in het cluster | Eigen Connect in het cluster |
| Netwerk | Alleen een privé-LAN, met brokers op poort 9093 ([cluster maken](https://docs.ionos.com/cloud/data-analytics/kafka/dcd-howtos/create-kafka-cluster)) | in het cluster | in het cluster |
| Bewijs | Niet van toepassing | Spike #176 faalde op de Beelink, voordat Kafka startte | Een melding van Strimzi op Managed Kubernetes van IONOS is niet gevonden. Strimzi zegt dat het op elke Kubernetes werkt ([Strimzi](https://strimzi.io/docs/operators/latest/deploying)) |
| Beheer | Door IONOS | Door het team, met een ondersteuning van Stackable zonder openbare prijs | Door het team, zoals [#165](2026-12-23-managed-kafka-ovhcloud.md#vraag-5-eigen-cluster) beschrijft |

Het advies is Strimzi in het cluster, met Kafka Connect ook in het cluster.
De reden is de toegangscontrole van de testset.
`etl.event_access_check` verwacht dat Kafka een vreemde consumentengroep weigert (`check_foreign_group_is_denied` in `projects/hhs-hr/src/etl/event_access_check.py`, regel 79).
Event Streams documenteert één beheerder en geen ACL's, dus elke client zou dezelfde rechten hebben, en die controle kan daar naar verwachting niet groen worden.
Event Streams documenteert ook geen `cleanup.policy`, en Kafka Connect vraagt compacted topics voor zijn interne topics.

Stackable in het cluster is een reële tweede keuze, maar IONOS voegt er niets aan toe ten opzichte van Managed Kubernetes bij OVHcloud.
De open punten van #176 blijven daarom staan, en de live run van #176 kan net zo goed op OVHcloud.

Event Streams blijft een vergelijkingspunt voor #351, voor een instelling die geen Kafka wil beheren.
Dan vraagt de integratielaag een opzet met één gebruiker, topics zonder compactie en een andere vorm van de groepscontrole.
Dat is een grotere afwijking dan bij DMS for Kafka op Open Telekom Cloud, dat wel rechten per gebruiker per topic heeft.

Dit beantwoordt voor IONOS de open vraag van de milestone over een beheerde Kafka of een eigen Kafka in het cluster.

## Managed Stackable

IONOS biedt Managed Stackable niet meer aan.

- De productpagina uit het issue, [cloud.ionos.com/solutions/managed-stackable](https://cloud.ionos.com/solutions/managed-stackable), geeft HTTP 404.
- De pagina `docs.ionos.com/cloud/data-analytics/managed-stackable/overview` geeft HTTP 404, en de index van de documentatie ([llms.txt](https://docs.ionos.com/cloud/llms.txt)) noemt Stackable niet.
- De OpenTofu-provider schrapte de dienst in 6.7.14 met "Remove Dataplatform service" ([CHANGELOG](https://github.com/ionos-cloud/terraform-provider-ionoscloud/blob/master/CHANGELOG.md)).
- De Duitse pagina over big data noemt Stackable nog als "Technologiepartner", en verwijst naar partners en een adviesgesprek ([big data](https://cloud.ionos.de/loesungen/big-data)).

Een formele aankondiging van het einde is niet gevonden.

Een oude revisie van de documentatie beschrijft wat de dienst was ([revisie](https://docs.ionos.com/cloud/~/revisions/1AlFSZBNMIBgs7fiOwFD/managed-services/managed-stackable/overview)).
Een "DataPlatformCluster" was een Kubernetes-cluster in het datacenter van de klant, met onder meer Airflow, Druid, HBase, HDFS, Hive, Kafka, NiFi, Spark, Superset, ZooKeeper en Trino.
IONOS beheerde de beheer-API, Managed Kubernetes, de distributie van Stackable en de beveiligingsupdates.
De klant deed de eerste inrichting, de configuratie van de stack, de verwerking en de opslag.
Stackable bood daarnaast eigen ondersteuning en advies aan ([Stackable, augustus 2023](https://stackable.tech/en/news/managed-stackable-data-platform-launch-of-our-open-source-data-platform-at-ionos/)).

De tabel zet elk open punt uit het advies van #176 (`docs/research/2026-12-24-stackable-platform.md`, sectie "Samenvatting en advies") naast IONOS.

| Open punt van #176 | Lost IONOS het op | Reden |
|:---|:---|:---|
| Failover van Kafka met drie nodes is niet getest | nee | De dienst bestaat niet meer. Ook de oude documentatie noemt geen failover of SLA. Een eigen Stackable op Managed Kubernetes omzeilt wel het probleem met kind op de Beelink, maar dat doet elk beheerd cluster, ook bij OVHcloud. |
| De keten met Debezium is niet getest | nee | Debezium en Kafka Connect zaten niet in het aanbod. |
| Trino op Iceberg via Lakekeeper is niet getest | nee | Een document over Trino met een REST-catalogus in Managed Stackable is niet gevonden. |
| De images staan niet op `dhi.io` | nee | De herkomst van de images in Managed Stackable is niet gevonden. |
| Airflow en Superset ondersteunen voor OIDC alleen Keycloak | nee | De oude revisie noemt alleen "common authentication and authorization", zonder Keycloak of OIDC. |
| De ondersteuning heeft geen openbare prijs | nee | Een SLA of ondersteuning door IONOS is niet gevonden, en de pagina verwijst nu naar partners en een adviesgesprek. |
| External Secrets blijft nodig voor geheimen uit een kluis | nee, en het wordt lastiger | IONOS heeft geen secretbeheer en External Secrets geen provider voor IONOS, zie [Secrets](#secrets). |
| Het geheugen is niet gemeten | nee | Een meting hoort bij de live run van #176. |

Managed Stackable op IONOS verandert dus niets aan het advies van #176.

## Secrets

IONOS heeft geen dienst voor secrets of sleutels ([security](https://docs.ionos.com/cloud/security/security)).
External Secrets heeft geen provider voor IONOS ([providerlijst](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)).
Een provider voor de Secrets Store CSI-driver is ook niet gevonden.

Er zijn twee wegen naast de `ClusterSecretStore` van pad C (#127).

- Kubernetes-Secrets met de vaste namen uit `deploy/secrets.toml`, gemaakt door de operator. In kind doet `just local-secrets` dat met `src/srdp/setup/local_secrets.py` (`Justfile`, regels 125 tot 127). Of dat script ook tegen een ander cluster mag draaien, volgt uit de eerste run.
- OpenBao in het cluster met de provider `openbao` van External Secrets. Dan staat er een tweede stateful dienst in het cluster.

Een derde weg is een kluis bij een andere partij, zoals Secret Manager bij OVHcloud met de provider `ovh`.
Dan hangt een omgeving op IONOS af van een account bij OVHcloud, en dat is voor een testrun niet nodig.

Het advies voor een testrun is de eerste weg, omdat een testrun geen blijvende secret-opslag nodig heeft en de vaste namen dan gelijk blijven.
Voor een productie op IONOS is OpenBao met de provider `openbao` de kortste weg naar een `ClusterSecretStore`, en dat krijgt een eigen issue.

## De GitOps-leaf

Een leaf onder `deploy/gitops/clusters/` raakt `test_no_scaleway_gitops_leaf_is_left` in `tests/deploy/test_ovhcloud.py` (regel 27), want die eist dat er alleen `ovhcloud` staat.
Het advies is geen leaf voor IONOS, en de chart met Helm te installeren, zoals de verkenningen voor Azure en Open Telekom Cloud adviseren.
Zo blijft de test gelijk, en komt er geen blijvende omgeving buiten OVHcloud.

## Wat een testrun nodig heeft

### Account en budget

- Een contract bij IONOS Cloud, met één datacenter (VDC) in `de/fra`.
- Een Cost Alert Notification, ingesteld voordat OpenTofu iets aanmaakt ([cost alert](https://docs.ionos.com/cloud/set-up-ionos-cloud/management/usage/cost-alert)). De alert "does not execute any other operation", en door de periodieke afrekening kan de melding later komen. De operator breekt de omgeving dus direct na de run af.
- Uit welk account en budget de run draait, legt de maintainer vast (milestone, "Nog niet vastgelegd").

### Rechten

IONOS geeft rechten via groepen, en een gebruiker krijgt de rechten van al zijn groepen samen ([groepen](https://docs.ionos.com/cloud/set-up-ionos-cloud/management/identity-access-management/user-management/manage-groups)).

- Een gebruiker voor OpenTofu, bijvoorbeeld `srdp-hhs-tofu`, in een groep met rechten op alleen de VDC van de testrun ([resource access](https://docs.ionos.com/cloud/set-up-ionos-cloud/management/identity-access-management/user-management/manage-resource-access)).
- De groep heeft de rechten voor een VDC ("Create Virtual Data Center"), het reserveren van IP's, Managed Kubernetes, DBaaS for PostgreSQL en Object Storage. De exacte namen van de andere rechten staan op de pagina's per dienst en zijn niet nagegaan.
- Een token uit de [Token Manager](https://docs.ionos.com/cloud/set-up-ionos-cloud/management/identity-access-management/token-manager) voor OpenTofu, met een korte geldigheid.
- Het recht om technische gebruikers en hun sleutels voor Object Storage te maken, voor de schrijf- en de leesgebruiker van DuckLake. Trek dat recht na de run in.
- Geen recht op andere VDC's, en geen toegang tot de omgeving van een instelling.

De stack maakt twee technische gebruikers met elk één taak.

| Gebruiker | Rechten | Secret in het cluster |
|:---|:---|:---|
| DuckLake-schrijver | Lezen en schrijven op de prefix van DuckLake, in de bucket policy | `srdp-ducklake-s3-writer` |
| DuckLake-lezer | Alleen lezen en `ListBucket` op de prefix van DuckLake | `srdp-ducklake-s3-reader` |

Het token van `srdp-hhs-tofu` staat buiten de repo, in een bestand in `~/.config/srdp-hhs/` met mode 600, volgens `AGENTS.md`.

### Resources

Dit is een eigen schatting, afgeleid van de omgeving van #66 (twee nodes `b3-8`, `deploy/opentofu/ovhcloud/cluster.tf`) en van de verkenning voor Open Telekom Cloud.

| Resource | Lakehouse | Met integratielaag |
|:---|:---|:---|
| VDC en privé-LAN | 1 VDC in `de/fra`, 1 LAN buiten `10.224.0.0/11` | Gelijk |
| Managed Kubernetes | 1 cluster met een publieke node pool van 2 nodes van ongeveer 4 vCPU en 16 GiB, aan het LAN, met `api_subnet_allow_list` | Daarbij 3 nodes voor de brokers van Strimzi, of grotere nodes |
| Gereserveerd IP | 1, voor de Service van Traefik | Gelijk |
| Persistente volumes | Voor Traefik (ACME) en de Dagster-data, in `ionos-cloud-performance` | Daarbij een volume per broker |
| DBaaS for PostgreSQL 18 | 1 cluster met 1 instantie, met de databases van `srdp-setup` | Daarbij de ODS en de database van Gravitee, in hetzelfde cluster |
| Object Storage | 1 contract-owned bucket in `eu-central-4` voor DuckLake, en eventueel 1 voor de OpenTofu-state | Gelijk |
| Gebruikers | `srdp-hhs-tofu`, de schrijver en de lezer | Gelijk |
| DNS | A-records in de zone bij OVHcloud | Gelijk |
| Looptijd | Enkele uren per run, daarna afbreken | Gelijk |

## Samenvatting en advies

Op IONOS past het lakehouse op papier zonder wijziging aan `src/srdp/`.
Object Storage heeft een S3-API met V4, path-style en een bucket policy per prefix, en DBaaS levert PostgreSQL 18 met een certificaat dat `verify-full` toelaat.
De integratielaag past met Strimzi in het cluster, omdat Event Streams één beheerder, geen ACL's en geen compacted topics documenteert.
Managed Stackable bestaat niet meer, en IONOS heeft geen secretbeheer.

### Advies per onderdeel

1. De opslag is Object Storage met een contract-owned bucket in `eu-central-4`, `url_style` `path`, een naam zonder punt en een bucket policy per gebruiker en prefix. Garage in het cluster is de terugvaloptie.
2. De broker is Strimzi in het cluster met Kafka 4.4 en een eigen Kafka Connect. Event Streams blijft een vergelijkingspunt voor #351.
3. De catalogus is DBaaS for PostgreSQL 18 via API v2, met de eerste gebruiker en de eerste database als `setup.pgUser` en `setup.pgDatabase`, en `ISRG Root X1` als CA.
4. De secrets zijn Kubernetes-Secrets met de vaste namen, zonder `ClusterSecretStore`.
5. De regio is `de/fra`, omdat Managed Kubernetes in de EU alleen daar draait.
6. De chart komt er met Helm, zonder GitOps-leaf.
7. De operator bereikt de API-server via `api_subnet_allow_list` met alleen zijn IP, zonder mesh.

### Advies over een testrun

Het advies is nu geen testrun op IONOS, en ook geen testrun met Managed Stackable.

- Managed Stackable bestaat niet meer, dus de reden die IONOS van de andere clouds onderscheidde, valt weg. Een eigen Stackable op Managed Kubernetes kan net zo goed op OVHcloud draaien, waar het account al is.
- Op de drie deelscores van "Later: volledig Europees" scoort IONOS 100 / 65 / 45, tegen 100 / 60 / 55 voor OVHcloud. Een overstap wint dus niets aan soevereiniteit.
- De interfaces die een testrun zou testen, zijn een S3-API met path-style, een beheerde PostgreSQL zonder superuser en Kafka met Strimzi. Scaleway (#349 en #350) test dezelfde soort interfaces al.
- IONOS heeft geen secretbeheer en geen provider in External Secrets, en dat maakt een productie zwaarder dan op OVHcloud of Scaleway.
- De milestone sluit een testrun op IONOS uit, dus een testrun wordt in elk geval een volgende milestone.

Een testrun wordt zinvol als een instelling IONOS al gebruikt of vraagt.
Begin dan met het lakehouse, en controleer eerst `srdp-setup` op DBaaS v2 en DuckDB op Object Storage.
#351 neemt dit advies mee in de vergelijking.

### Open punten

- Of de eerste gebruiker van DBaaS v2 `CREATEDB` en `CREATEROLE` heeft, staat alleen in de documentatie van v1.
- Of DuckDB 2.0.0 (`uv.lock`) met `httpfs` foutloos op Object Storage schrijft, is niet getest.
- Of de S3-backend van OpenTofu op Object Storage werkt, staat niet in een gids.
- Of Traefik op één node met een statisch IP werkt, en of `publishedService` dan aan mag, staat niet in een gids.
- Of de gereserveerde reeksen van DBaaS en Event Streams botsen met de pod- en service-reeksen van Managed Kubernetes, is niet nagegaan.
- Of `src/srdp/setup/local_secrets.py` ook buiten kind mag draaien, is niet nagegaan.
- Waarom IONOS Managed Stackable stopte, en of er een opvolger komt, is niet gevonden.

## Bronnen

- [Service catalog van IONOS Cloud](https://docs.ionos.com/cloud/support/general-information/service-catalog) en [index van de documentatie](https://docs.ionos.com/cloud/llms.txt)
- [EU Sovereignty Score voor IONOS](https://eusovereigntyscore.eu/nl/vendors/ionos)
- Eigendom en certificaten: [tussentijds bericht Q1 2026](https://ionos-group.com/fileadmin/Publications/Finanzergebnisse/Q1_2026/IONOS_Interim_Statement_Q1_2026.pdf), [jaarverslag United Internet 2025](https://report.united-internet.de/annual-report/2025/management-report/economic-report/position-of-the-company.html), [C5-attest 2023](https://ionos-group.com/investor-relations/publications/announcements/ionos-receives-c5-certification-for-compute-engine-cloud-cubes-and-s3-object-storage.html) en [CNCF-conformiteit](https://github.com/cncf/k8s-conformance/blob/master/v1.35/ionos-cloud/PRODUCT.yaml)
- Documentatie van [Managed Kubernetes](https://docs.ionos.com/cloud/containers/managed-kubernetes/how-tos/cluster_management), [Object Storage](https://docs.ionos.com/cloud/backup-and-storage/ionos-object-storage/concepts/s3-api-compatibility), [DBaaS for PostgreSQL](https://docs.ionos.com/cloud/databases/postgresql/overview), [Event Streams for Apache Kafka](https://docs.ionos.com/cloud/data-analytics/kafka/overview), [Users & Groups](https://docs.ionos.com/cloud/set-up-ionos-cloud/management/identity-access-management/user-management) en [Cost Alert](https://docs.ionos.com/cloud/set-up-ionos-cloud/management/usage/cost-alert)
- [OpenTofu-provider `ionoscloud`](https://github.com/ionos-cloud/terraform-provider-ionoscloud) en de [registry van OpenTofu](https://registry.opentofu.org/v1/providers/ionos-cloud/ionoscloud/versions)
- [Webhook voor external-dns](https://github.com/ionos-cloud/external-dns-ionos-webhook) en [webhook voor cert-manager](https://github.com/ionos-cloud/cert-manager-webhook-ionos-cloud)
- [Providers van External Secrets](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)
- Managed Stackable: [oude revisie](https://docs.ionos.com/cloud/~/revisions/1AlFSZBNMIBgs7fiOwFD/managed-services/managed-stackable/overview), [aankondiging van Stackable](https://stackable.tech/en/news/managed-stackable-data-platform-launch-of-our-open-source-data-platform-at-ionos/), [big data bij IONOS](https://cloud.ionos.de/loesungen/big-data) en [Stackable op IONOS Managed Kubernetes](https://docs.stackable.tech/home/stable/kubernetes/ionos-managed-k8s/)
- [Strimzi 1.4.0](https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0)
- [DuckDB httpfs met de S3-API](https://duckdb.org/docs/2.0/core_extensions/httpfs/s3api.html)
