# Verkenning: SRDP-HHs op Open Telekom Cloud (#363)

Deze notitie is een verkenning op papier, zonder account en zonder resources in de cloud.
De bronnen zijn openbare documentatie, opgehaald op 24 december 2026, met een link per bewering.
Een bewering zonder link komt uit deze repo en noemt het bestand.
Een eigen schatting of afleiding staat er als zodanig bij.
Tarieven en klantnamen staan niet in deze notitie.

`docs.otc.t-systems.com` weigert geautomatiseerde fetches met een botcontrole.
De beweringen over de documentatie komen daarom uit de bronbestanden van diezelfde documentatie op GitHub, in de organisatie [`opentelekomcloud-docs`](https://github.com/opentelekomcloud-docs).
Elke pagina staat op het portaal onder hetzelfde pad, met `.html` in plaats van `.rst`.

De notitie hoort bij milestone pad G en volgt de opzet van de verkenningen voor [Azure](2026-12-24-verkenning-azure.md) (#342) en [Scaleway](2026-12-24-scaleway-verkenning.md) (#344).
Ze voedt de vergelijking in #351.
Een testrun op Open Telekom Cloud valt onder de No-Gos van de milestone.
Het advies over een testrun staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).

## Uitgangspunt

Open Telekom Cloud heet sinds januari 2026 T Cloud Public, met dezelfde diensten en dezelfde contacten ([aankondiging](https://www.t-cloud-public.com/en/blog/product-news/t-cloud-public-new-name-for-open-telekom-cloud), [heise](https://heise.de/-11171710)).
De API-endpoints blijven `*.otc.t-systems.com` ([regio's en endpoints](https://github.com/opentelekomcloud-docs/regions-and-endpoints/blob/main/doc/source/index.rst)).
Deze notitie gebruikt de naam Open Telekom Cloud (OTC), omdat het issue, de documentatie en de OpenTofu-provider die naam dragen.

[ADR-0017](../adr/0017-core-platform-and-reference-deployments.md) belooft dat de kern alleen standaardinterfaces van de operator vraagt: het Postgres-protocol, de S3-API en credentials met vaste namen.
OTC levert een S3-API op Object Storage Service (OBS) en een beheerde PostgreSQL.
De belofte staat daarom op papier niet onder druk.
Wel verschillen de details van de S3-API, de rechten van de beheerrol van PostgreSQL en de koppeling met External Secrets.

De vergelijking gaat over één testomgeving zoals in #66 en pad C op OVHcloud, zonder hub, Atlantis, stage of prod (No-Gos van de milestone).

## Regio

OTC heeft twee regio's in de EU ([OpenStack Marketplace](https://www.openstack.org/marketplace/public-clouds/deutsche-telekom/open-telekom-cloud), [regio's en endpoints](https://github.com/opentelekomcloud-docs/regions-and-endpoints/blob/main/doc/source/index.rst)).

- `eu-de` ligt in Biere (`eu-de-01` en `eu-de-03`) en Magdeburg (`eu-de-02`).
- `eu-nl` ligt in Aalsmeer (`eu-nl-01` en `eu-nl-03`) en Almere (`eu-nl-02`), en draait sinds juni 2021 ([release note](https://www.open-telekom-cloud.com/en/support/release-notes/june-2021-update-service-description)).

`eu-ch2` in Zwitserland is een aparte omgeving met een eigen documentatiesite, en Zwitserland ligt buiten de EU ([facts](https://www.t-cloud-public.com/en/facts)).
De endpointlijst noemt voor `eu-nl` onder meer CCE, RDS, OBS, DMS, DNS, ELB, NAT Gateway, KMS en VPC endpoint ([regio's en endpoints](https://github.com/opentelekomcloud-docs/regions-and-endpoints/blob/main/doc/source/index.rst)).
CCE Turbo is in `eu-nl` sinds mei 2025 ([release note](https://www.t-cloud-public.com/en/support/release-notes/cloud-container-engine-turbo-cce-turbo-is-released-in-eu-nl-region)).

Het advies is `eu-nl`, omdat die regio in Nederland ligt.
Een testrun gebruikt één zone, net als Gravelines op OVHcloud (`docs/reference/keuzes-nu-en-later.md`, rij "Regio").
Een OTC-gids voor de Gateway API noemt voor een automatisch gemaakte ELB in `eu-nl` alleen de zones `eu-nl-01` en `eu-nl-02` ([gids](https://github.com/opentelekomcloud/docs-next/blob/main/docs/best-practices/containers/cloud-container-engine/enabling-external-traffic-with-gateway-api.mdx)).
Kies daarom `eu-nl-01`.

## Score in "Later: volledig Europees"

[EU Sovereignty Score](https://eusovereigntyscore.eu/nl/vendors/open-telekom-cloud) geeft "T Cloud Public (formerly Open Telekom Cloud)" een totaal van 73 van 100, laatst gecontroleerd op 9 oktober 2026.
In de termen van de tabel ["Later: volledig Europees"](../reference/keuzes-nu-en-later.md#later-volledig-europees) is dat J 100, L 60 en B 55.
OTC past dus niet, want de grens van die tabel is J 100 en L en B elk minstens 80.
OVHcloud staat in dezelfde tabel op 100 / 60 / 55, dus op de drie deelscores die wij gebruiken scoort OTC gelijk aan OVHcloud.

De pagina van de score noemt Huawei niet en geeft geen toelichting per deelscore.
De herkomst van de stack onder OTC en CCE staat in andere bronnen.

- Huawei schreef in 2016, met een citaat van T-Systems, dat OTC "uses Huawei's OpenStack-based FusionSphere solution" ([Huawei](https://www.huawei.com/en/news/2016/7/openstack-based-public-cloud-insights)).
- T-Systems schrijft dat Huawei "the cloud operating system Huawei OpenStack Distribution" levert, dat de hardware ook van westerse fabrikanten komt en dat Huawei tijdens de exploitatie geen toegang heeft ([T Cloud Public-blog](https://www.t-cloud-public.com/en/blog/benefits/the-secure-cloud-made-in-europe)).
- Light Reading schreef in augustus 2025 dat Huawei sinds een deal uit 2015 hardware en software voor OTC levert, en dat "much of the software comes from Huawei" ([Light Reading 2025](https://www.lightreading.com/cloud/huawei-meets-us-tech-in-deutsche-telekom-s-sovereign-cloud)).
- Light Reading schreef in februari 2026 dat Huawei "still appears to be a feature of T Cloud Public", terwijl de aparte Industrial AI Cloud in München geen Huawei-producten gebruikt ([Light Reading 2026](https://www.lightreading.com/ai-machine-learning/deutsche-telekom-breaks-with-huawei-and-us-big-tech-in-new-clouds)).
- Qovery noemt OTC "built on a Huawei Cloud-derived OpenStack stack", en zegt dat CCE zijn conformiteit erft van de CCE-stack van Huawei Cloud ([Qovery](https://www.qovery.com/blog/kubernetes-platform-stackit-ionos-open-telekom-cloud-comparison)).
- De lijst van CNCF heeft een entry voor "HUAWEI CLOUD Cloud Container Engine" en geen entry voor OTC of T Cloud Public ([cncf/k8s-conformance](https://github.com/cncf/k8s-conformance/blob/master/v1.36/huawei-cce/PRODUCT.yaml)).

De bewering uit `docs/research/2026-12-20-eu-soevereiniteit-notities/alternatives_per_role.md` (regel 125) klopt dus volgens meerdere bronnen.
Een aankondiging dat T Cloud Public de software van Huawei vervangt, is niet gevonden.
Een Duitse beperking op Huawei-onderdelen in OTC is ook niet gevonden, want de regels van juli 2024 gaan over 5G-netwerken ([FragDenStaat](https://fragdenstaat.de/artikel/exklusiv/2024/07/huawei-zte-verbot-wissing-genereller-ausschluss-nicht-vorgesehen/)).

Onze eigen afleiding is dat J 100 de jurisdictie van de exploitant meet, en niet de herkomst van de software.
De stack onder CCE komt van een Chinese leverancier, en die afhankelijkheid zit hooguit in B 55.
Voor de rij in de tabel geldt daarom 100 / 60 / 55 met de aantekening "stack van Huawei".
De rij voor OTC in `docs/reference/keuzes-nu-en-later.md` volgt met de vergelijking van #351.

OTC heeft volgens zijn eigen opgave BSI C5:2020 type 2, ISO/IEC 27001, 27017, 27018 en 27701, SOC 2 type 2 en TISAX niveau 3 ([facts](https://www.t-cloud-public.com/en/facts)).
De certificaten zelf zijn niet ingezien.

## Onderdelen

De kolom "Beheerd of zelf" zegt wie het onderdeel op OTC draait.
"Zelf" betekent een pod of Job in CCE uit de chart van SRDP.
De laatste kolom zegt wat een testrun anders bouwt dan de OVHcloud-stack.

### Lakehouse

| Onderdeel van SRDP-HHs | Dienst van OTC | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kubernetes-cluster | [Cloud Container Engine (CCE)](https://github.com/opentelekomcloud-docs/cloud-container-engine/blob/main/umn/source/clusters/creating_a_cluster/comparison_between_cluster_types.rst), standaard met een VPC-netwerk | beheerd | ja | Nieuwe OpenTofu met `opentelekomcloud_cce_cluster_v3` en `opentelekomcloud_cce_node_pool_v3`, in plaats van `ovh_cloud_project_kube`. De console maakt alleen v1.35 en v1.36, en oudere versies tot v1.31 kunnen via de API ([versiebeleid](https://github.com/opentelekomcloud-docs/cloud-container-engine/blob/main/umn/source/product_bulletin/kubernetes_version_policy.rst)). CCE Turbo is niet nodig, want de chart vraagt geen pod-IP's in de VPC. |
| Netwerk en uitgaand verkeer | VPC en [NAT Gateway met SNAT](https://github.com/opentelekomcloud-docs/nat-gateway/blob/main/umn/source/service_overview/what_is_nat_gateway.rst) | beheerd | ja | Nodes zonder EIP gaan via een publieke NAT-gateway naar buiten, met `opentelekomcloud_nat_gateway_v2` en `opentelekomcloud_nat_snat_rule_v2`. CCE, RDS en een eventuele DMS hangen in één VPC. |
| Ingress (Traefik) en load balancer | [Elastic Load Balance (ELB)](https://github.com/opentelekomcloud-docs/cloud-container-engine/blob/main/umn/source/networking/services/loadbalancer/creating_a_loadbalancer_service.rst) via een Service van type `LoadBalancer` | LB beheerd, Traefik zelf | ja | Pad C gebruikt een NodePort met een Floating IP, met `publishedService.enabled: false` (`deploy/gitops/srdp/base/helmrelease.yaml`, regels 40 tot 42). Op OTC krijgt de Service van Traefik `kubernetes.io/elb.class: performance` en `kubernetes.io/elb.autocreate` met een EIP. Een gids van OTC zet zo een andere ingress-controller (Envoy Gateway) achter een ELB ([gids](https://github.com/opentelekomcloud/docs-next/blob/main/docs/best-practices/containers/cloud-container-engine/enabling-external-traffic-with-gateway-api.mdx)). Een gids voor Traefik is niet gevonden. |
| TLS-certificaten | Let's Encrypt via Traefik | zelf | nee | De publieke Traefik gebruikt `tlsChallenge`, en dat werkt op elke cloud. Een testrun heeft geen operator-Traefik met DNS-01 nodig. Voor DNS-01 op OTC bestaat alleen een [webhook voor cert-manager](https://github.com/akyriako/cert-manager-webhook-opentelekomcloud) uit de community. |
| DNS | [DNS van OTC](https://github.com/opentelekomcloud-docs/regions-and-endpoints/blob/main/doc/source/index.rst) bestaat, het advies is de zone bij OVHcloud | geen dienst van OTC (advies) | nee | external-dns heeft geen provider voor OTC in de eigen code, want de Designate-provider is in 2025 verwijderd ([PR #5126](https://github.com/kubernetes-sigs/external-dns/pull/5126)). OTC levert een eigen [webhook voor external-dns](https://github.com/opentelekomcloud/external-dns-t-cloud-public-webhook). Een testrun zet de A-records in de zone bij OVHcloud, zoals de Azure-verkenning ook doet. |
| PostgreSQL (Zitadel, Dagster, Marquez, DuckLake-catalogus) | [RDS for PostgreSQL](https://github.com/opentelekomcloud-docs/relational-database-service/blob/main/umn/source/introduction/db_instance_description/db_engines_and_versions.rst) | beheerd | deels | Pad C gebruikt ook een managed Postgres met `verify-full` (#196). `setup.pgUser` wordt `root` en `setup.pgDatabase` wordt `postgres`, in plaats van `avnadmin` en `defaultdb` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`, regels 19 tot 21). Zie [Catalogus](#catalogus) voor de rechten van `root` en het certificaat. |
| HR-bron (`hr-source`) | geen | zelf | nee | De chart draait de bron in het cluster (#191), op elke cloud gelijk. |
| Objectopslag van DuckLake | [Object Storage Service (OBS)](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/doc/s3api/source/introduction/compatibility_of_obs_rest_apis.rst) met de S3-API | beheerd | ja | `DuckLakeSettings` werkt zonder codewijziging, met `endpoint` `obs.eu-nl.otc.t-systems.com`, `url_style` `vhost` en `region` `eu-nl` (`src/srdp/io/ducklake.py`, regels 131 tot 133). OVHcloud gebruikt een S3-gebruiker per rol met een eigen policy (`deploy/opentofu/ovhcloud/storage.tf`). Op OTC krijgt elke rol een IAM-gebruiker met een sleutel, en de bucket policy geeft de rechten. Zie [Advies voor de opslag](#advies-voor-de-opslag). |
| Secrets | [Cloud Secret Management Service (CSMS)](https://github.com/opentelekomcloud-docs/key-management-service/blob/main/umn/source/service_overview/csms/functions.rst) bestaat, het advies is Kubernetes-Secrets uit de operator | zelf (advies) | ja | External Secrets heeft geen provider voor OTC of Huawei Cloud ([providerlijst](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)), en de OpenTofu-provider heeft geen resource voor een CSMS-secret ([resources](https://github.com/opentelekomcloud/terraform-provider-opentelekomcloud/tree/devel/docs/resources)). Zie [Secrets](#secrets). |
| GitOps | geen leaf, de chart met Helm | zelf | ja | Zie [De GitOps-leaf](#de-gitops-leaf). |
| Images | ghcr.io en `dhi.io` | geen dienst van OTC | nee | De images komen van buiten, dus de SoftWare Repository van OTC is niet nodig. Pull via de NAT-gateway. |
| Dagster, dlt, Marquez, Zitadel, oauth2-proxy, OEAPI-API, Streamlit | geen | zelf | nee | De chart draait ze in het cluster, met dezelfde values als op OVHcloud behalve domein, Postgres-host en S3-endpoint. |
| Persistente volumes | [EVS via `csi-disk-topology`](https://github.com/opentelekomcloud-docs/cloud-container-engine/blob/main/umn/source/storage/storage_basics.rst) | beheerd | deels | Een EVS-disk hangt aan één zone ([EVS](https://github.com/opentelekomcloud-docs/cloud-container-engine/blob/main/umn/source/storage/evs/using_an_evs_disk_through_a_dynamic_pv.rst)). Met één zone maakt dat niet uit, en `csi-disk-topology` voorkomt een PVC in de verkeerde zone. |
| Operator-toegang | EIP op de API-server, met een bronadres in de security group | beheerd | ja | Pad C gebruikt een Headscale-mesh met een tweede Traefik (ADR-0015, #297). Een testrun bindt een EIP aan de API-server en zet poort 5443 van de groep `{cluster}-cce-control` open voor alleen het IP van de operator ([API-server](https://github.com/opentelekomcloud-docs/cloud-container-engine/blob/main/umn/source/clusters/accessing_a_cluster/configuring_a_clusters_api_server_for_internet_access.rst)). |
| OpenTofu en state | Provider [`opentelekomcloud/opentelekomcloud`](https://registry.opentofu.org/v1/providers/opentelekomcloud/opentelekomcloud/versions) 1.37.16, state in OBS | beheerd | ja | De provider staat in de registry van OpenTofu. De S3-backend op OBS vraagt `region = "eu-de"` of `"eu-nl"`, de `skip_*`-vlaggen en de uitgezette checksums van de nieuwe AWS SDK ([backends](https://github.com/opentelekomcloud/terraform-provider-opentelekomcloud/blob/master/docs/guides/backends.md)). De OVHcloud-stack zet al `skip_s3_checksum = true` (`deploy/opentofu/ovhcloud/versions.tf`, regel 27). |
| Kostenbewaking | [Alert Service van het Financial Dashboard](https://github.com/opentelekomcloud-docs/financial-dashboard/blob/main/doc/alerting/source/userinterface.rst) | beheerd | ja | Een alert per dag of maand, of tot een totaal. Een alert gaat alleen naar de gebruiker die hem maakte ([alerting](https://github.com/opentelekomcloud-docs/financial-dashboard/blob/main/doc/alerting/source/index.rst)). |

### Integratielaag

| Onderdeel van SRDP-HHs | Dienst van OTC | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kafka | [Distributed Message Service (DMS) for Kafka](https://github.com/opentelekomcloud-docs/distributed-message-service) bestaat, het advies is Strimzi in CCE | zelf (advies) | ja | OVHcloud levert een managed Kafka met een certificaat en ACL's per gebruiker (spike #165). DMS documenteert geen ACL op een consumentengroep en geen Kafka 4, zie [Advies voor de broker](#advies-voor-de-broker). |
| Kafka Connect met Debezium | geen | zelf | ja | Smart Connect van DMS kopieert alleen van Kafka naar Kafka en schrijft naar OBS, zonder Debezium ([Smart Connect](https://registry.terraform.io/providers/opentelekomcloud/opentelekomcloud/latest/docs/resources/dms_smart_connect_task_v2)). Connect draait daarom in het cluster, met het image uit `deploy/docker/hhs-kafka-connect/`. |
| Camel (UC3 en SOAP), SFTP-ontvanger en SOAP-stub | geen | zelf | nee | Deze draaien in het cluster volgens de manifesten van #105. |
| Gateway (Gravitee) en de database van Gravitee | geen eigen dienst; de database kan in RDS | zelf | nee | Op Compose heeft Gravitee een eigen `postgres:18-alpine` (`deploy/docker/docker-compose.pad-d.yml`, regel 52). Op OTC kan dat een extra database in de RDS-instantie zijn. |
| Gold-ODS | RDS for PostgreSQL | beheerd | nee | Een extra database in dezelfde instantie, aangemaakt door `srdp-setup`. |
| Monitoring van pad D (Prometheus en Grafana) | geen keuze nodig | zelf | nee | De testset van #341 controleert de monitoring van pad D, dus die stack draait gelijk aan Compose. |

## Koppelingen

De tabel zet elke koppeling tussen de onderdelen naast de vorm op OVHcloud.
Een koppeling binnen het cluster verandert niet, en staat er alleen in als de testset hem controleert.

| Koppeling | Op OVHcloud | Op OTC | Wat moet anders |
|:---|:---|:---|:---|
| Internet naar Traefik | Floating IP met een NodePort (pad C) | Dedicated ELB met een EIP via de Service van Traefik | Service van type `LoadBalancer` met de annotaties `elb.class` en `elb.autocreate`, en `publishedService` mag aan. |
| Let's Encrypt naar Traefik | `tlsChallenge` | `tlsChallenge` | niets |
| DNS naar Traefik | external-dns met provider `ovh` (`deploy/gitops/srdp/ovhcloud/external-dns/`) | A-record in de zone bij OVHcloud | Het IP van de ELB als A-record, met de hand of met een sleutel voor de OVHcloud-zone. |
| Nodes naar internet (images, ACME, GitHub) | publiek netwerk of gateway van pad C | NAT-gateway met SNAT | Een SNAT-regel voor het subnet van de nodes. |
| Operator naar de Kubernetes-API | mesh (pad C) of publiek endpoint | EIP op de API-server, poort 5443 alleen voor het IP van de operator | De security group `{cluster}-cce-control` aanpassen, met de CIDR's van VPC en containers erin. |
| Secrets naar het cluster | External Secrets met provider `ovh` (`deploy/gitops/clusters/ovhcloud/dev/apps/clustersecretstore.yaml`) | Kubernetes-Secrets met vaste namen, gemaakt door de operator | Geen `ClusterSecretStore`, zie [Secrets](#secrets). |
| Dagster en `srdp-setup` naar de catalogus | managed Postgres, `verify-full` | RDS in de VPC, SSL altijd aan, CA uit de console | Host, beheerrol `root`, database `postgres` en de CA van OTC in het Secret `postgres-ca`. |
| Dagster en dlt naar de opslag (schrijven) | S3-gebruiker met een policy voor lezen en schrijven | IAM-gebruiker met een sleutel, rechten in de bucket policy | Secret `srdp-ducklake-s3-writer` met de sleutel van de schrijfgebruiker. dlt schrijft via zijn `ducklake`-bestemming en dus via DuckDB (`projects/hhs-hr/src/etl/ingest.py`, regel 76). |
| Apps naar de opslag (lezen) | S3-gebruiker met een leespolicy | IAM-gebruiker die de bucket policy alleen lezen en `ListBucket` geeft | Secret `srdp-ducklake-s3-reader`. De testset controleert dat een app niet kan schrijven. |
| Apps naar de catalogus (lezen) | rol `ducklake_reader` | rol `ducklake_reader` | niets, als `root` rollen mag maken (zie [Catalogus](#catalogus)) |
| Wachtcontrole van de chart naar de bucket | `curl --aws-sigv4` op de URL in de gekozen stijl (`deploy/kubernetes/srdp-chart/values.yaml`, regels 566 tot 570) | dezelfde controle met `vhost` | niets, want de controle bouwt de virtual-hosted URL al zelf. |
| Debezium naar de HR-bron | logische replicatie op `hr-source` | logische replicatie op `hr-source` | niets, want de bron draait in het cluster. |
| Debezium (Connect) naar Kafka | beheerde Connect naar beheerde Kafka, mTLS per gebruiker | Connect in het cluster naar Strimzi, SCRAM per gebruiker | Een `KafkaUser` per client met ACL's, zodat `just hhs-check-kafka-access` dezelfde weigeringen ziet. |
| Gold-listener en Camel naar Kafka | mTLS per gebruiker | SCRAM per gebruiker via Strimzi | Dezelfde ACL's als in `deploy/docker/hhs-kafka-init.sh`. |
| Camel naar de Gold-ODS | managed Postgres | RDS for PostgreSQL | Host en CA van OTC. |
| Camel naar de SFTP-ontvanger en de SOAP-stub | in het cluster | in het cluster | niets |
| Gravitee naar de OEAPI-API | in het cluster | in het cluster | niets |
| Prometheus naar de doelen | in het cluster | in het cluster | niets |

## Advies voor de opslag

OBS zegt dat het "compatible with most Amazon S3 APIs" is, en publiceert een tabel per operatie ([compatibiliteit](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/doc/s3api/source/introduction/compatibility_of_obs_rest_apis.rst)).
Multipart upload, `CopyObject`, `DeleteObjects`, versiebeheer, lifecycle en bucket policies staan op ja.
`ListObjectsV2` staat als eigen operatie gedocumenteerd ([ListObjectsV2](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/doc/s3api/source/operations_on_buckets/get_bucket_v2_list_objects_v2.rst)).
Een voorwaardelijke schrijfactie met `If-None-Match` is niet gevonden.
DuckLake heeft die niet nodig, omdat de commit in de Postgres-catalogus gebeurt.

De vier punten uit het issue zijn de volgende.

| Punt | Wat OBS doet | Gevolg voor SRDP |
|:---|:---|:---|
| Adressering | De documentatie eist dat de bucketnaam voor het domein staat, dus virtual-hosted ([notes and constraints](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/umn/source/service_overview/notes_and_constraints.rst)), met de fout `VirtualHostDomainRequired` ([foutcodes](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/api-ref/source/error_codes.rst)). De OpenTofu-provider gebruikt sinds juni 2026 wel path-style voor namen met een punt ([PR #3415](https://github.com/opentelekomcloud/terraform-provider-opentelekomcloud/pull/3415)). De bronnen spreken elkaar dus tegen | Zet `DUCKLAKE_S3_URL_STYLE=vhost`, en kies een bucketnaam zonder punt. Een naam met een punt faalt bij virtual-hosted op het certificaat ([bucket maken](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/umn/source/obs_console_operation_guide/managing_buckets/creating_a_bucket.rst)). |
| Ondertekening | V2 en V4, met V4 als advies ([authenticatie](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/doc/s3api/source/obs_rest_apis/authenticating_a_request/index.rst)) | DuckDB `httpfs` en de `curl --aws-sigv4` van de chart gebruiken V4. |
| Presigned URL's | "V4 Temporarily Authorized Request" bestaat ([presigned V4](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/doc/s3api/source/obs_rest_apis/authenticating_a_request/v4_temporarily_authorized_request.rst)) | De code van SRDP-HHs maakt geen presigned URL's (geen treffer op `presign` in `src/`, `projects/` en `deploy/`). Het punt telt dus pas als een afnemer ze vraagt. |
| Tools met de AWS SDK | OTC noemt botocore tot en met 1.35.99 en AWS CLI onder 1.37.0 als getest, zonder garantie voor nieuwere versies ([FAQ](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/umn/source/faq/third_party_tools/which_versions_of_aws_tools_work_with_obs.rst)). De Terraform-backend faalt met nieuwe SDK-checksums ([issue #2961](https://github.com/opentelekomcloud/terraform-provider-opentelekomcloud/issues/2961)) | `uv.lock` heeft geen botocore, en dlt schrijft via DuckDB. De state-backend van OpenTofu zet de checksums uit, zoals de gids van de provider zegt. |

DuckDB `httpfs` is volgens DuckDB alleen getest op AWS S3, MinIO, GCS en lakeFS ([httpfs S3 API](https://duckdb.org/docs/2.0/core_extensions/httpfs/s3api.html)).
Een melding van DuckDB op OBS van OTC is niet gevonden.
Een melding op OBS van Huawei Cloud gebruikt `URL_STYLE 'vhost'` met de regio als `REGION` ([duckdb-httpfs #127](https://github.com/duckdb/duckdb-httpfs/issues/127)).

Voor de rechten heeft OBS twee lagen.
Een IAM-policy kan één bucket of één map noemen ([map-rechten](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/doc/permissions-configuration-guide/source/permission_configuration_in_typical_scenarios/granting_permissions_to_multiple_iam_users_or_user_groups_under_the_account/granting_iam_user_groups_specific_permissions_on_a_folder.rst)).
Een bucket policy kan rechten geven aan IAM-gebruikers, met `s3:prefix` op `ListBucket` ([bucket policy](https://github.com/opentelekomcloud-docs/object-storage-service/blob/main/doc/s3api/source/access_control/bucket_policy.rst)).
OBS is een globale dienst, dus een IAM-recht op OBS geldt niet per project ([IAM](https://github.com/opentelekomcloud-docs/identity-access-management/blob/main/umn/source/user_guide/user_groups_and_authorization/creating_a_user_group_and_assigning_permissions.rst)).
De bucket policy is daarom de grens tussen de schrijf- en de leesgebruiker.
Elke IAM-gebruiker heeft ten hoogste twee vaste sleutels ([access keys](https://github.com/opentelekomcloud-docs/identity-access-management/blob/main/doc/mycredential/source/how_do_i_manage_access_keys.rst)).
OTC geeft ook tijdelijke sleutels met een security token uit, voor 15 minuten tot 24 uur ([tijdelijke AK/SK](https://github.com/opentelekomcloud-docs/identity-access-management/blob/main/api-ref/source/apis/access_key_management/obtaining_a_temporary_ak_sk.rst)).
Dat raakt de rij "Toegang tot de opslag" van `docs/reference/keuzes-nu-en-later.md`, waar STS op OVHcloud faalt (spike #164).

Het advies is OBS met `url_style` `vhost`, één bucket zonder punt in de naam, en een bucket policy voor de schrijf- en de leesgebruiker.
De reden is dat de testset dan de S3-belofte van ADR-0017 op een beheerde opslag test, zonder wijziging aan `src/srdp/`, net als op OVHcloud.
Garage in CCE via `garage.enabled` is de terugvaloptie als DuckDB op OBS faalt, zoals de Azure-verkenning voor Azure adviseert.
Of de tijdelijke sleutels van OTC met DuckDB `SESSION_TOKEN` werken, is een vraag voor de toegang per tabel en valt buiten een eerste testrun.

## Catalogus

RDS for PostgreSQL biedt volgens de gebruikersgids de versies 13 tot en met 18, als losse instantie of als primary met standby ([versies](https://github.com/opentelekomcloud-docs/relational-database-service/blob/main/umn/source/introduction/db_instance_description/db_engines_and_versions.rst)).
De API-referentie noemt alleen 13 tot en met 17 ([API-appendix](https://github.com/opentelekomcloud-docs/relational-database-service/blob/main/api-ref/source/appendix/db_engines_and_versions.rst)).
De demo draait `postgres:18-alpine` (`deploy/docker/docker-compose.hhs.yml`, regel 41), dus kies 18 als de console die in `eu-nl` aanbiedt, en anders 17.

De beheerder is `root` op de database `postgres`, poort 5432 ([psql](https://github.com/opentelekomcloud-docs/relational-database-service/blob/main/umn/source/getting_started_with_rds_for_postgresql/step_2_connect_to_a_db_instance/connecting_to_a_postgresql_db_instance_through_a_private_network/connecting_to_a_db_instance_through_psql.rst)).
`root` is geen superuser ([FAQ](https://github.com/opentelekomcloud-docs/relational-database-service/blob/main/umn/source/faqs/database_permission/why_does_the_root_user_not_have_the_super_permissions.rst)).
De best practices van OTC tonen `CREATE ROLE` en `REVOKE` als `root` ([security best practices](https://github.com/opentelekomcloud-docs/relational-database-service/blob/main/umn/source/best_practices/rds_for_postgresql/security_best_practices.rst)).
Dat `root` ook `CREATE DATABASE` mag, is niet gevonden.
`srdp-setup` maakt elke database en rol aan en zet elk wachtwoord opnieuw (`.github/instructions/deploy.instructions.md`, sectie PostgreSQL).
Een testrun controleert dat daarom als eerste stap.

SSL staat altijd aan, met ten minste TLS 1.2, en de CA is te downloaden uit de console ([SSL](https://github.com/opentelekomcloud-docs/relational-database-service/blob/main/umn/source/working_with_rds_for_postgresql/connection_management/configuring_ssl_encryption.rst)).
De pagina noemt `verify-full`, maar welke hostnaam in het certificaat staat, is niet gevonden.
De chart eist `verify-full` (`deploy/kubernetes/srdp-chart/values-external-postgres.example.yaml`, regel 17).
Als het certificaat de private domeinnaam van de instantie niet draagt, faalt `verify-full`, en dan vraagt een zwakkere modus een expliciete instelling volgens `AGENTS.md`.

De instantie is bereikbaar in de VPC, en een EIP kan maar wordt afgeraden ([EIP](https://github.com/opentelekomcloud-docs/relational-database-service/blob/main/umn/source/working_with_rds_for_postgresql/connection_management/binding_and_unbinding_an_eip.rst)).
Een testrun bindt geen EIP.
De OpenTofu-provider heeft `opentelekomcloud_rds_instance_v3` en geen resource voor een database of een rol ([resources](https://github.com/opentelekomcloud/terraform-provider-opentelekomcloud/tree/devel/docs/resources)).
Dat past, omdat `srdp-setup` die aanmaakt.

## Advies voor de broker

Er zijn twee opties.

| | DMS for Kafka | Strimzi in CCE |
|:---|:---|:---|
| Versie | Kafka 2.3.0, 2.7 en 3.x ([FAQ](https://github.com/opentelekomcloud-docs/distributed-message-service/blob/main/umn/source/faqs/instances/which_kafka_versions_are_supported.rst)), met 3.4 in de release notes ([3.x](https://www.t-cloud-public.com/en/support/release-notes/dms-3-x-beta-phase-completed)). Kafka 4 is niet gevonden, en een upgrade vraagt een nieuwe instantie ([upgrade](https://github.com/opentelekomcloud-docs/distributed-message-service/blob/main/umn/source/faqs/instances/can_i_upgrade_kafka_instances.rst)) | Strimzi 1.4.0 ondersteunt Kafka 4.3.0 tot en met 4.4.0 ([release](https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0)). De demo draait `dhi.io/kafka:4.4.0` (`deploy/docker/docker-compose.hhs.yml`, regel 112) |
| Inloggen | SASL_SSL met SCRAM-SHA-512 of PLAIN, zonder mTLS ([toegang](https://github.com/opentelekomcloud-docs/distributed-message-service/blob/main/umn/source/connecting_to_an_instance/configuring_kafka_access_control/configuring_plaintext_or_ciphertext_access_to_kafka_instances.rst), [FAQ](https://github.com/opentelekomcloud-docs/distributed-message-service/blob/main/umn/source/faqs/connections/does_dms_for_kafka_support_authentication_on_clients_by_the_server.rst)) | SCRAM of mTLS per `KafkaUser` |
| ACL's | Per gebruiker per topic met `pub`, `sub` of `all`, via console, API of OpenTofu ([topicrechten](https://github.com/opentelekomcloud-docs/distributed-message-service/blob/main/umn/source/configuring_topics/configuring_kafka_topic_permissions.rst)). Een ACL op een consumentengroep is niet gevonden. `allow.everyone.if.no.acl.found` staat standaard op `true` ([parameters](https://github.com/opentelekomcloud-docs/distributed-message-service/blob/main/umn/source/managing_instances/modifying_kafka_instance_configuration_parameters.rst)) | Kafka-ACL's op topics en groepen, zoals nu in `hhs-kafka-init.sh` |
| Compacted topics | `cleanup.policy` en `compact` staan nergens in de documentatie, en de topic-resource van OpenTofu heeft geen topicconfiguratie ([dms_topic_v2](https://registry.terraform.io/providers/opentelekomcloud/opentelekomcloud/latest/docs/resources/dms_topic_v2)). Een client vanaf 2.2 mag wel `kafka-topics.sh` gebruiken ([topic maken](https://github.com/opentelekomcloud-docs/distributed-message-service/blob/main/umn/source/configuring_topics/creating_a_kafka_topic.rst)) | `cleanup.policy=compact` per topic, zoals `hhs-kafka-init.sh` regel 31 |
| Kafka Connect | Smart Connect zonder Debezium. De namen `__connect-configs`, `__connect-offsets` en `__connect-status` zijn gereserveerd ([topic maken](https://github.com/opentelekomcloud-docs/distributed-message-service/blob/main/umn/source/configuring_topics/creating_a_kafka_topic.rst)). De demo gebruikt `hr-cdc.connect-*` (`hhs-kafka-init.sh`, regel 31) | Eigen Connect in het cluster |
| Opslag van de brokers | Beheerd door OTC | EVS-disks met `csi-disk-topology`, elk in één zone ([EVS](https://github.com/opentelekomcloud-docs/cloud-container-engine/blob/main/umn/source/storage/evs/using_an_evs_disk_through_a_dynamic_pv.rst)) |
| Bewijs op CCE | Niet van toepassing | Strimzi zegt dat het op elke Kubernetes werkt ([Strimzi](https://strimzi.io/docs/operators/latest/deploying)). Een melding van Strimzi op CCE is niet gevonden |
| Beheer | Door OTC | Door het team, met upgrades van Strimzi en Kafka, zoals [#165](2026-12-23-managed-kafka-ovhcloud.md#vraag-5-eigen-cluster) beschrijft |

Het advies is Strimzi in CCE, met Kafka Connect ook in het cluster.
De reden is de toegangscontrole van de testset.
`etl.event_access_check` verwacht dat Kafka een vreemde consumentengroep weigert (`check_foreign_group_is_denied` in `projects/hhs-hr/src/etl/event_access_check.py`, regel 79).
DMS documenteert geen ACL op een groep, dus die controle kan daar naar verwachting niet groen worden.
DMS loopt bovendien een hoofdversie achter op de demo, en zijn documentatie zegt niets over compacted topics voor Kafka Connect.

DMS blijft een vergelijkingspunt voor #351, voor een instelling die geen Kafka wil beheren.
Dan vraagt de integratielaag Kafka 3, topics met `kafka-topics.sh` als de beginnende gebruiker, ACL's uit OpenTofu met `opentelekomcloud_dms_user_permission_v1` en een andere vorm van de groepscontrole.

Dit beantwoordt voor OTC de open vraag van de milestone over een beheerde Kafka of een eigen Kafka in het cluster.

## Secrets

OTC heeft CSMS als onderdeel van Data Encryption Workshop, met een API die een secret op naam leest ([CSMS-API](https://github.com/opentelekomcloud-docs/key-management-service/blob/main/api-ref/source/apis/cloud_secret_management_service/querying_the_secret_version_and_value.rst)).
External Secrets heeft geen provider voor OTC of Huawei Cloud ([providerlijst](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)).
CCE op OTC heeft geen add-on voor de Secrets Store CSI-driver ([add-ons](https://github.com/opentelekomcloud-docs/cloud-container-engine/tree/main/umn/source/add-ons)).
Huawei Cloud heeft wel zo'n add-on, `dew-provider`, maar die is niet gevonden op OTC ([Huawei Cloud](https://support.huaweicloud.com/intl/id-id/usermanual-cce/cce_10_0370.html)).
De OpenTofu-provider heeft geen resource voor een CSMS-secret.

Er zijn drie wegen naast de `ClusterSecretStore` van pad C (#127).

- Kubernetes-Secrets met de vaste namen uit `deploy/secrets.toml`, gemaakt door de operator. In kind doet `just local-secrets` dat met `src/srdp/setup/local_secrets.py` (`Justfile`, regels 125 tot 127). Of dat script ook tegen een ander cluster mag draaien, volgt uit de eerste run.
- OpenBao in CCE met de provider `openbao` van External Secrets. Dan staat er een tweede stateful dienst in het cluster.
- De provider `webhook` van External Secrets tegen de CSMS-API. Die vraagt een token van IAM per aanroep, en dat is niet onderzocht.

Het advies voor een testrun is de eerste weg, omdat een testrun geen blijvende secret-opslag nodig heeft en de vaste namen dan gelijk blijven.
Voor een productie op OTC is OpenBao met de provider `openbao` de kortste weg naar een `ClusterSecretStore`, en dat krijgt een eigen issue.

## De GitOps-leaf

Een leaf onder `deploy/gitops/clusters/` raakt `test_no_scaleway_gitops_leaf_is_left` in `tests/deploy/test_ovhcloud.py` (regel 27), want die eist dat er alleen `ovhcloud` staat.
Het advies is geen leaf voor OTC, en de chart met Helm te installeren, zoals de Azure-verkenning adviseert.
Zo blijft de test gelijk, en komt er geen blijvende omgeving buiten OVHcloud.

## Wat een testrun nodig heeft

### Account en budget

- Een tenant van T Cloud Public, met één project in `eu-nl`, bijvoorbeeld `eu-nl_srdp-pad-g`. Een project hoort bij één regio, en het verwijderen van een subproject verwijdert zijn resources ([projecten](https://github.com/opentelekomcloud-docs/identity-access-management/blob/main/umn/source/user_guide/projects.rst)).
- Een alert in de Alert Service, ingesteld voordat OpenTofu iets aanmaakt. De maker van de alert heeft de rol "Commercial Orderer" of "Financial Dashboard" in MyWorkplace nodig, en alleen hij krijgt de melding ([alerting](https://github.com/opentelekomcloud-docs/financial-dashboard/blob/main/doc/alerting/source/index.rst)). Een alert stopt geen resources, dus de operator breekt de omgeving direct na de run af.
- Uit welk account en budget de run draait, legt de maintainer vast (milestone, "Nog niet vastgelegd").

### Rechten

- Een IAM-gebruiker voor OpenTofu, bijvoorbeeld `srdp-hhs-tofu`, in een groep met rechten op alleen het project in `eu-nl` ([groep en rechten](https://github.com/opentelekomcloud-docs/identity-access-management/blob/main/umn/source/user_guide/user_groups_and_authorization/creating_a_user_group_and_assigning_permissions.rst)).
- De rechten dekken CCE, VPC, NAT Gateway, EIP, ELB, RDS en eventueel DMS. Een eigen policy is mogelijk in JSON ([custom policy](https://github.com/opentelekomcloud-docs/identity-access-management/blob/main/umn/source/user_guide/permissions/creating_a_custom_policy.rst)).
- OBS is een globale dienst, dus het recht op OBS geldt voor het hele account. Beperk het met een eigen policy tot de twee buckets van de testrun.
- Het recht om IAM-gebruikers en hun sleutels te maken, voor de schrijf- en de leesgebruiker van DuckLake (`opentelekomcloud_identity_credential_v3`). Dat recht geldt voor het hele account, dus trek het in na de run.
- Geen recht op andere projecten, en geen toegang tot de omgeving van een instelling.

De stack maakt twee IAM-gebruikers met elk één taak.

| Gebruiker | Rechten | Secret in het cluster |
|:---|:---|:---|
| DuckLake-schrijver | Lezen en schrijven op de DuckLake-bucket, in de bucket policy | `srdp-ducklake-s3-writer` |
| DuckLake-lezer | Alleen lezen en `ListBucket` op de DuckLake-bucket | `srdp-ducklake-s3-reader` |

De sleutel van `srdp-hhs-tofu` staat buiten de repo, in een bestand in `~/.config/srdp-hhs/` met mode 600, volgens `AGENTS.md`.

### Resources

Dit is een eigen schatting, afgeleid van de omgeving van #66 (twee nodes `b3-8`, `deploy/opentofu/ovhcloud/cluster.tf`) en van de Azure-verkenning.

| Resource | Lakehouse | Met integratielaag |
|:---|:---|:---|
| Project, VPC en subnet | 1, in `eu-nl-01` | Gelijk |
| NAT-gateway met een EIP en een SNAT-regel | 1 | Gelijk |
| CCE-cluster, standaard met VPC-netwerk | 1 cluster met 2 nodes van ongeveer 4 vCPU en 16 GiB, met een EIP op de API-server | Daarbij 3 nodes voor de brokers van Strimzi, of grotere nodes |
| EVS-disks als PVC | Voor Traefik (ACME) en de Dagster-data | Daarbij een disk per broker |
| Dedicated ELB met een EIP | 1, voor Traefik | Gelijk |
| RDS for PostgreSQL | 1 losse instantie, een kleine flavor, met de databases van `srdp-setup` | Daarbij de ODS en de database van Gravitee, in dezelfde instantie |
| OBS-buckets | 1 voor DuckLake en 1 voor de OpenTofu-state | Gelijk |
| IAM-gebruikers | `srdp-hhs-tofu`, de schrijver en de lezer | Gelijk |
| DNS | A-records in de zone bij OVHcloud | Gelijk |
| Looptijd | Enkele uren per run, daarna afbreken | Gelijk |

## Samenvatting en advies

Op OTC past het lakehouse op papier zonder wijziging aan `src/srdp/`.
OBS heeft een S3-API met V4 en virtual-hosted adressering, en RDS levert PostgreSQL 18 met SSL.
De integratielaag past met Strimzi in CCE, omdat DMS for Kafka geen ACL op een consumentengroep documenteert en op Kafka 3 staat.
External Secrets heeft geen provider voor OTC, en dat is het grootste verschil met OVHcloud en Scaleway.

### Advies per onderdeel

1. De opslag is OBS met `url_style` `vhost`, een bucket zonder punt en een bucket policy per rol. Garage in CCE is de terugvaloptie.
2. De broker is Strimzi in CCE met Kafka 4.4 en een eigen Kafka Connect. DMS for Kafka blijft een vergelijkingspunt voor #351.
3. De catalogus is RDS for PostgreSQL 18 met `root` als `setup.pgUser` en `postgres` als `setup.pgDatabase`.
4. De secrets zijn Kubernetes-Secrets met de vaste namen, zonder `ClusterSecretStore`.
5. De regio is `eu-nl`, in de zone `eu-nl-01`.
6. De chart komt er met Helm, zonder GitOps-leaf.
7. De operator bereikt de API-server via een EIP en een security group met alleen zijn IP, zonder mesh.

### Advies over een testrun

Het advies is nu geen testrun op OTC.

- Op de drie deelscores van "Later: volledig Europees" scoort OTC gelijk aan OVHcloud, met 100 / 60 / 55. Een overstap wint dus niets aan soevereiniteit, en de stack onder CCE komt van Huawei.
- De interfaces die een testrun zou testen, zijn een S3-API met virtual-hosted adressering, een beheerde PostgreSQL zonder superuser en Kafka met Strimzi. Scaleway (#349 en #350) test dezelfde soort interfaces al.
- De twee open punten met het meeste risico zijn de rechten van `root` voor `CREATE DATABASE` en de hostnaam in het certificaat van RDS. Die zijn in een uur op een kleine instantie te controleren, zonder volledige testrun.
- De milestone sluit een testrun op OTC uit, dus een testrun wordt in elk geval een volgende milestone.

Een testrun wordt zinvol als een instelling OTC al gebruikt of vraagt.
Begin dan met het lakehouse, en controleer eerst `srdp-setup` op RDS en DuckDB op OBS.
#351 neemt dit advies mee in de vergelijking.

### Open punten

- Of `root` op RDS for PostgreSQL `CREATE DATABASE` mag, is niet gevonden.
- Welke hostnaam in het servercertificaat van RDS staat, en dus of `verify-full` werkt, is niet gevonden.
- Of DuckDB 2.0.0 (`uv.lock`) met `httpfs` foutloos op OBS schrijft, is niet getest.
- Of Traefik achter een dedicated ELB werkt met alleen de annotaties van CCE, staat niet in een gids.
- Of `src/srdp/setup/local_secrets.py` ook buiten kind mag draaien, is niet nagegaan.
- Of een groeps-ACL op DMS for Kafka met native Kafka-ACL's toch kan, is niet gevonden.

## Bronnen

- [T Cloud Public, nieuwe naam](https://www.t-cloud-public.com/en/blog/product-news/t-cloud-public-new-name-for-open-telekom-cloud) en [facts](https://www.t-cloud-public.com/en/facts)
- [Regio's en endpoints](https://github.com/opentelekomcloud-docs/regions-and-endpoints/blob/main/doc/source/index.rst)
- [EU Sovereignty Score voor T Cloud Public](https://eusovereigntyscore.eu/nl/vendors/open-telekom-cloud)
- Herkomst van de stack: [Huawei 2016](https://www.huawei.com/en/news/2016/7/openstack-based-public-cloud-insights), [T Cloud Public-blog](https://www.t-cloud-public.com/en/blog/benefits/the-secure-cloud-made-in-europe), [Light Reading 2025](https://www.lightreading.com/cloud/huawei-meets-us-tech-in-deutsche-telekom-s-sovereign-cloud), [Light Reading 2026](https://www.lightreading.com/ai-machine-learning/deutsche-telekom-breaks-with-huawei-and-us-big-tech-in-new-clouds), [Qovery](https://www.qovery.com/blog/kubernetes-platform-stackit-ionos-open-telekom-cloud-comparison) en [CNCF-conformiteit](https://github.com/cncf/k8s-conformance/blob/master/v1.36/huawei-cce/PRODUCT.yaml)
- [Documentatie van CCE](https://github.com/opentelekomcloud-docs/cloud-container-engine), [OBS](https://github.com/opentelekomcloud-docs/object-storage-service), [RDS](https://github.com/opentelekomcloud-docs/relational-database-service), [DMS](https://github.com/opentelekomcloud-docs/distributed-message-service), [IAM](https://github.com/opentelekomcloud-docs/identity-access-management), [KMS en CSMS](https://github.com/opentelekomcloud-docs/key-management-service) en [NAT Gateway](https://github.com/opentelekomcloud-docs/nat-gateway)
- [OpenTofu-provider `opentelekomcloud`](https://github.com/opentelekomcloud/terraform-provider-opentelekomcloud) en de [gids voor backends](https://github.com/opentelekomcloud/terraform-provider-opentelekomcloud/blob/master/docs/guides/backends.md)
- [Webhook voor external-dns](https://github.com/opentelekomcloud/external-dns-t-cloud-public-webhook) en [webhook voor cert-manager](https://github.com/akyriako/cert-manager-webhook-opentelekomcloud)
- [Providers van External Secrets](https://github.com/external-secrets/external-secrets/tree/main/providers/v1)
- [Strimzi 1.4.0](https://github.com/strimzi/strimzi-kafka-operator/releases/tag/1.4.0)
- [DuckDB httpfs met de S3-API](https://duckdb.org/docs/2.0/core_extensions/httpfs/s3api.html)
