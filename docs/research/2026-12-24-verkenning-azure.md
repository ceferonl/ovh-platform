# Verkenning: SRDP-HHs op Microsoft Azure (#342)

Deze notitie is een verkenning op papier, zonder account en zonder resources in de cloud.
De bronnen zijn openbare documentatie, opgehaald op 24 december 2026, met een link per bewering.
Een bewering zonder link komt uit deze repo en noemt het bestand.
Een eigen schatting of afleiding staat er als zodanig bij.
Tarieven en klantnamen staan niet in deze notitie.

De notitie hoort bij milestone 10 (Verkenning: SRDP-HHs op andere clouds) en bepaalt wat de testruns #345 (lakehouse) en #346 (integratielaag) bouwen.
Beide testruns vinken af met de testset van #341.
Het advies staat aan het einde, in [Samenvatting en advies](#samenvatting-en-advies).

## Uitgangspunt

[ADR-0017](../adr/0017-core-platform-and-reference-deployments.md) belooft dat de kern van de operator alleen standaardinterfaces vraagt: het Postgres-protocol, de S3-API en credentials met vaste namen.
Op Azure staat die belofte op één punt onder druk.
Blob Storage en Data Lake Storage Gen2 bieden REST, de SDK's, AzCopy, BlobFuse, SFTP, NFS 3.0 en de ABFS-driver, en geen van beide pagina's noemt een S3-API ([Blob Storage](https://learn.microsoft.com/en-us/azure/storage/blobs/storage-blobs-introduction), [Data Lake Storage](https://learn.microsoft.com/en-us/azure/storage/blobs/data-lake-storage-introduction)).
Microsoft schrijft nergens letterlijk dat er geen S3-API is.
De documentatie beschrijft er ook geen.

`DuckLakeSettings.storage_backend` kent alleen `local` en `s3` (`src/srdp/io/ducklake.py:69`).
`get_storage_backend()` bouwt bij `s3` een `S3StorageBackend` en anders een `LocalStorageBackend` (`src/srdp/io/ducklake.py:259-261`).
Een derde backend is dus een wijziging aan `src/srdp/`, en die vraagt volgens de milestone een eigen issue en een regel in `DEMO-CHANGES.md`.

De testruns bouwen één omgeving, zonder hub, Atlantis, stage of prod (No-Gos van de milestone).
De vergelijking hieronder gaat daarom over de omgeving van #66 en pad C op OVHcloud, en niet over een productie-inrichting.

## Regio

Azure heeft in de EU onder meer West Europe (Nederland), North Europe (Ierland), Sweden Central, Germany West Central, France Central, Italy North, Poland Central, Spain Central, Austria East, Belgium Central en Denmark East, elk met drie availability zones ([regiolijst](https://learn.microsoft.com/en-us/azure/reliability/regions-list)).
Norway East en Switzerland North liggen in de EVA en niet in de EU.
De EU Data Boundary houdt klantdata, persoonsgegevens en data van professionele diensten binnen de EU en de EVA, met een aantal beschreven uitzonderingen ([EU Data Boundary](https://learn.microsoft.com/en-us/privacy/eudb/eu-data-boundary-learn)).
Regionale diensten in een EU-regio vallen eronder, en niet-regionale diensten vragen extra instellingen.

Het advies is West Europe, omdat die regio in Nederland ligt en de instellingen daar vaak al hun omgeving hebben.
De testrun gebruikt één zone, net als Gravelines op OVHcloud (`docs/reference/keuzes-nu-en-later.md`, rij "Regio").
De testrun controleert of elke gekozen dienst in West Europe beschikbaar is, voordat OpenTofu iets aanmaakt.

## Score in "Later: volledig Europees"

[EU Sovereignty Score](https://eusovereigntyscore.eu/nl/vendors/azure) geeft Microsoft Azure een totaal van 27 van 100, laatst nagekeken op 1 oktober 2026.
In de termen van de tabel ["Later: volledig Europees"](../reference/keuzes-nu-en-later.md#later-volledig-europees) is dat J 10, L 40 en B 15.
De site noemt voor J het hoofdkantoor in de VS, de CLOUD Act en FISA 702.
Azure past dus niet, want de grens van die tabel is J 100 en L en B elk minstens 80.
OVHcloud staat in dezelfde tabel op 100 / 60 / 55 en past ook niet.
Een instelling die Azure kiest, wint aan aansluiting op haar huidige omgeving en verliest op alle drie de deelscores.
Open software op AKS houdt een overstap mogelijk, zoals de tabel ook voor OVHcloud zegt.
De rij voor Azure in `docs/reference/keuzes-nu-en-later.md` volgt met de vergelijking van #351.

## Onderdelen

De kolom "Beheerd of zelf" zegt wie het onderdeel op Azure draait.
"Zelf" betekent een pod of Job in AKS uit de chart van SRDP.

| Onderdeel van SRDP-HHs | Dienst van Azure | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kubernetes | AKS, met de tier Free (geen financieel gedekte SLA) of Standard (SLA van 99,95 procent met zones) ([tiers](https://learn.microsoft.com/en-us/azure/aks/free-standard-pricing-tiers)). AKS ondersteunt drie minors, nu 1.35 tot en met 1.37 ([versies](https://learn.microsoft.com/en-us/azure/aks/supported-kubernetes-versions)) | Beheerd | Ja, AKS in plaats van MKS | Een nieuwe OpenTofu-root `deploy/opentofu/azure/` met provider `azurerm`. De tier Free is genoeg voor een testrun. Kies een versie die MKS ook draait, zodat de vergelijking eerlijk blijft |
| Netwerk en network policy | Azure CNI Powered by Cilium, aanbevolen door Microsoft ([network policies](https://learn.microsoft.com/en-us/azure/aks/use-network-policies)) | Beheerd | Ja, andere CNI dan MKS | Kies Cilium bij het aanmaken. Azure NPM op Linux en kubenet gaan in 2028 met pensioen, dus die vallen af. De NetworkPolicies van de chart blijven gelijk |
| PostgreSQL (Zitadel, Dagster, Marquez, DuckLake-catalogus, ODS, HR-bron) | Azure Database for PostgreSQL Flexible Server, versie 14 tot en met 18 ([versies](https://learn.microsoft.com/en-us/azure/postgresql/configure-maintain/concepts-supported-versions)) | Beheerd, of de container `zitadel-db` | Nee in de basis, want pad C plant ook managed Postgres (#126) | Zet `zitadel-db.enabled: false` met `values-external-postgres.example.yaml`, dat al `sslmode: verify-full` zet. Elke extensie moet eerst in de serverparameter `azure.extensions` staan ([extensies](https://learn.microsoft.com/en-us/azure/postgresql/extensions/how-to-allow-extensions)). `setup.pgUser` en `setup.pgDatabase` krijgen de namen van de server. Privétoegang vraagt een gedelegeerd subnet van minstens /28 en een privé DNS-zone, en de server kan daarna niet naar een ander subnet ([netwerk](https://learn.microsoft.com/en-us/azure/postgresql/network/concepts-networking-private)) |
| Objectopslag voor DuckLake | Blob Storage of Data Lake Storage Gen2, zonder S3-API (zie [Uitgangspunt](#uitgangspunt)) | Beheerd, of Garage zelf in AKS | Ja, dit is de grootste afwijking | Zie [Advies voor de opslag](#advies-voor-de-opslag) |
| DuckLake-catalogus | Een database op de Flexible Server | Beheerd | Nee | De rollen `ducklake_writer` en `ducklake_reader` komen uit `srdp-setup`, zoals nu. Alleen de opslag achter `DATA_PATH` verandert |
| Dagster, dlt, Marquez, OEAPI-API, Streamlit | Geen eigen dienst, pods in AKS | Zelf | Nee | Niets, behalve de opslaginstellingen van de DuckLake-backend |
| Zitadel met oauth2-proxy | Geen. Entra ID is de eigen IdP van Azure | Zelf | Nee | Zitadel blijft, met Entra als upstream-IdP zoals in #15 en #28. Zie [Inloggen](#inloggen-zitadel-blijft) |
| Traefik en load balancer | Een Service van type `LoadBalancer` krijgt een Azure Load Balancer met publiek IP | Traefik zelf, de LB beheerd | Klein | De chart blijft gelijk. De annotaties van de Service zijn anders dan op MKS |
| DNS | Azure DNS, of de bestaande zone bij OVHcloud | Beheerd | Nee, als de zone bij OVHcloud blijft | Traefik haalt certificaten met de TLS-ALPN-challenge (`values-padc.yaml:514`), dus een A-record naar het IP van de LB is genoeg. Een zone in Azure DNS is pas nodig voor DNS-01 met cert-manager, en dat werkt met workload identity ([cert-manager](https://cert-manager.io/docs/configuration/acme/dns01/azuredns/)) |
| Certificaten | Geen eigen dienst nodig | Zelf, via ACME | Nee | Niets |
| Secrets | Key Vault met External Secrets Operator, met `authType: WorkloadIdentity` als aanbevolen methode ([ESO](https://external-secrets.io/latest/provider/azure-key-vault/)) | Beheerd | Ja, een andere provider in de ClusterSecretStore | Een ClusterSecretStore `azure-key-vault` naast `ovh-secret-manager` (`deploy/gitops/clusters/ovhcloud/dev/apps/clustersecretstore.yaml`). De ExternalSecrets houden de vaste namen van `deploy/secrets.toml`. Workload identity vraagt een federated credential per ServiceAccount ([workload identity](https://learn.microsoft.com/en-us/azure/aks/workload-identity-overview)) |
| Egress | Het uitgaande verkeer van AKS via de load balancer, of een NAT-gateway | Beheerd | Klein, OVHcloud gebruikt een gateway in het vRack (pad C) | Voor een testrun is de standaard egress genoeg. Een vast egress-IP telt alleen als een bron of de Kubernetes-API op een allowlist staat |
| Operator-toegang | `kubectl` met de kubeconfig van AKS. De publieke API is te beperken met authorized IP ranges ([authorized IP ranges](https://learn.microsoft.com/en-us/azure/aks/api-server-authorized-ip-ranges)). Een privé-cluster werkt met een VM in het VNet, Bastion of `az aks command invoke` ([privé-cluster](https://learn.microsoft.com/en-us/azure/aks/private-clusters)) | Beheerd | Ja, pad C gebruikt een Headscale-mesh (spec pad C, C4) | De testrun gebruikt een publieke API met authorized IP ranges op het IP van de operator. Dat volgt [ADR-0015](../adr/0015-operator-access.md), want `kubectl port-forward` blijft werken en niets hangt van Zitadel af. Een mesh-router in het VNet is werk voor een productie en is niet nagegaan |
| OpenTofu | Provider `azurerm`, met Azure CLI, een service principal, een managed identity of OIDC ([provider-docs](https://raw.githubusercontent.com/hashicorp/terraform-provider-azurerm/main/website/docs/index.html.markdown), [registry](https://search.opentofu.org/provider/hashicorp/azurerm/latest)) | Niet van toepassing | Ja, provider `ovh` | Een eigen root met eigen state. De state kan in een storage account of lokaal blijven, zoals de bootstrap-state van OVHcloud in `~/.config/srdp-hhs/` |
| GitOps-leaf | Flux op AKS, uit dezelfde repo | Zelf | Ja, een tweede leaf | `deploy/gitops/clusters/azure/` faalt op `test_no_scaleway_gitops_leaf_is_left` in `tests/deploy/test_ovhcloud.py:27-29`, die alleen `ovhcloud` toestaat. De testrun past die test aan, of installeert de chart met Helm zonder leaf. Het advies is Helm zonder leaf, omdat er geen blijvende omgeving buiten OVHcloud komt |
| Kafka | Event Hubs met een Kafka-endpoint in Standard, Premium of Dedicated, of Strimzi in AKS | Beheerd of zelf | Ja, OVHcloud heeft echte Kafka als beheerde dienst (#165) | Zie [Advies voor de broker](#advies-voor-de-broker) |
| Kafka Connect met Debezium | Geen beheerde dienst. Kafka Connect draait zelf tegen Event Hubs ([Kafka Connect](https://learn.microsoft.com/en-us/azure/event-hubs/event-hubs-kafka-connect-tutorial)) of tegen Strimzi | Zelf | Klein, ook op OVHcloud draait Connect zelf (#165) | Niets aan de connector. Wel de bootstrap-server en de SASL-instellingen |
| Camel | Geen eigen dienst, pods in AKS | Zelf | Nee | Alleen de Kafka-instellingen, als Kafka Event Hubs wordt |
| Gateway (Gravitee) | Geen eigen dienst. Azure API Management is niet onderzocht, omdat pad D Gravitee kiest | Zelf | Nee | Niets |
| Gold-ODS | Een database op de Flexible Server | Beheerd | Nee | Niets, behalve TLS met `verify-full` |
| Monitoring van pad D | Prometheus en Grafana als pods. Azure Monitor is niet onderzocht | Zelf | Nee | Niets |

## Koppelingen

| Koppeling | Op Compose en OVHcloud | Op Azure | Wat moet anders |
|:---|:---|:---|:---|
| DuckLake-catalogus en opslag | De catalogus in Postgres bewaart `DATA_PATH` `s3://…`, en DuckDB schrijft met een S3-sleutel (`src/srdp/io/ducklake.py:224-230`) | Met Garage blijft het `s3://`. Met Blob wordt het `az://…` of `abfss://…`. DuckLake noemt Azure Blob als opslag ([DuckLake](https://ducklake.select/docs/stable/duckdb/usage/choosing_storage)), en DuckDB schrijft naar Azure met `COPY` sinds 1.4.3 ([azure-extensie](https://duckdb.org/docs/2.0/core_extensions/azure.html), [1.4.3](https://duckdb.org/2025/12/09/announcing-duckdb-143)) | Met Garage niets. Met Blob een nieuwe backend, zie [Advies voor de opslag](#advies-voor-de-opslag). De catalogus bewaart het pad waarmee hij is gemaakt (`src/srdp/io/ducklake.py:385-390`), dus een wissel van backend vraagt een nieuwe catalogus |
| dlt en catalogus met opslag | dlt schrijft brons via de `ducklake`-destination in dezelfde catalogus en dezelfde `DATA_PATH` (`dlt_destination` in `src/srdp/io/lake_dlt.py`) | De `ducklake`-destination van dlt noemt voor Azure alleen `abfss://`, via de fallback op fsspec ([dlt ducklake](https://dlthub.com/docs/dlt-ecosystem/destinations/ducklake)) | Met Blob moet `DATA_PATH` dus `abfss://` zijn, zodat DuckDB en dlt hetzelfde pad lezen. `abfss://` vraagt een account met hiërarchische namespace, want zonder die namespace faalt het DFS-endpoint ([soft delete](https://learn.microsoft.com/en-us/azure/storage/blobs/soft-delete-blob-overview)). Dat is een afleiding, en de testrun moet het bevestigen |
| Lees- en schrijfrol op de opslag | Een S3-schrijfsleutel voor Dagster en een leessleutel voor de apps, als de Secrets `srdp-ducklake-s3-writer` en `srdp-ducklake-s3-reader` | Met Garage gelijk. Met Blob de rollen Storage Blob Data Contributor en Storage Blob Data Reader, of een service principal per rol. DuckDB kent `credential_chain` met `workload_identity` en `service_principal` ([azure-extensie](https://duckdb.org/docs/2.0/core_extensions/azure.html)) | Met Blob en workload identity is er geen Secret met een vaste naam. Dat wijkt af van `deploy/secrets.toml`, dus een backend voor Azure moet kiezen tussen een service principal in een Secret en workload identity |
| Dagster, apps en Postgres | TLS met `verify-full` op managed Postgres (`values-external-postgres.example.yaml:17`) | Gelijk, met het CA van de Flexible Server | De CA-bundel van Azure in het Secret of de ConfigMap van het CA |
| Debezium en de HR-bron | Logische replicatie op de bron-Postgres (#102) | Microsoft heeft een tutorial voor Debezium met Azure Database for PostgreSQL ([Debezium](https://learn.microsoft.com/en-us/azure/event-hubs/event-hubs-kafka-connect-debezium)) | De HR-bron mag in de testrun een pod blijven. Als hij op de Flexible Server staat, moet logische replicatie daar aan |
| Debezium (Kafka Connect) en Kafka | SASL met een eigen gebruiker `cdc-connect` en ACL's op prefix `hr-cdc.` (`deploy/docker/hhs-kafka-init.sh`) | Event Hubs: SAS of Entra met RBAC, zonder Kafka-ACL's ([overzicht](https://learn.microsoft.com/en-us/azure/event-hubs/azure-event-hubs-apache-kafka-overview)). De interne topics van Connect moeten compacted zijn ([Kafka Connect](https://learn.microsoft.com/en-us/azure/event-hubs/event-hubs-kafka-connect-tutorial)), en compaction kent Basic niet ([log compaction](https://learn.microsoft.com/en-us/azure/event-hubs/log-compaction)). Strimzi: gelijk aan nu | Met Event Hubs worden de topics event hubs uit OpenTofu, omdat topicbeheer via de AdminClient niet beschikbaar is ([client-configuratie](https://learn.microsoft.com/en-us/azure/event-hubs/apache-kafka-configurations)). Een compacted event hub heeft in Standard een grens van 1 GB per partitie ([quota](https://learn.microsoft.com/en-us/azure/event-hubs/event-hubs-quotas)) |
| Camel en Kafka | SASL met de gebruiker `camel-soap` en eigen ACL's | Event Hubs: SAS of een rol per event hub. Strimzi: gelijk aan nu | Met Event Hubs een connection string per client in plaats van gebruiker en wachtwoord |
| Camel en de ODS | JDBC naar Postgres op het interne netwerk | JDBC naar de Flexible Server | Alleen host, CA en wachtwoord uit het Secret |
| Dagster (gold-event-listener) en Kafka | `confluent-kafka` met de gebruiker `subscriber`. `just hhs-check-kafka-access` controleert dat `subscriber` niet mag produceren en dat een andere consumer group wordt geweigerd (`projects/hhs-hr/src/etl/event_access_check.py`) | Event Hubs maakt Kafka-consumer groups vanzelf aan ([FAQ](https://learn.microsoft.com/en-us/azure/event-hubs/apache-kafka-frequently-asked-questions)), en een rol geldt per event hub of per namespace ([Entra](https://learn.microsoft.com/en-us/azure/event-hubs/authorize-access-azure-active-directory)) | Met Event Hubs faalt naar verwachting de controle op een vreemde consumer group, omdat er geen ACL op een groep bestaat. Dat is een afleiding uit de documentatie, en een testrun moet het bevestigen |
| Gateway en OEAPI-API | Gravitee routeert intern naar de API | Gelijk | Niets |
| Zitadel en Entra ID | Entra is upstream-IdP van Zitadel (#15, #28), met rollen uit groepen via een webhook (#167) | Zitadel heeft een sjabloon "Microsoft" voor OIDC ([Zitadel](https://zitadel.com/docs/guides/integrate/identity-providers/azure-ad-oidc)) | Niets. Een tenant in het eigen account van de testrun kan dezelfde app-registratie krijgen als de testtenant van #167 |
| oauth2-proxy en Zitadel | OIDC tegen Zitadel | Gelijk | Niets |
| ESO en de secret store | ClusterSecretStore `ovh-secret-manager` met een token | ClusterSecretStore op Key Vault met workload identity | Een federated credential voor de ServiceAccount van ESO, en een rol op de Key Vault |
| Traefik en Let's Encrypt | TLS-ALPN-challenge op poort 443 | Gelijk, via de Azure Load Balancer | Niets, zolang de LB poort 443 rechtstreeks naar Traefik stuurt |
| Operator en Kubernetes-API | Publieke API in #66, een mesh in pad C | Publieke API met authorized IP ranges | Het IP van de operator in OpenTofu |

## Advies voor de opslag

Er zijn twee opties.

| | Garage in AKS | Een `azure`-backend in SRDP |
|:---|:---|:---|
| Wijziging aan `src/srdp/` | Geen. De chart heeft `garage.enabled`, en de setup-Job maakt de bucket en de schrijf- en leessleutel uit de Secrets `srdp-ducklake-s3-*` (`deploy/kubernetes/srdp-chart/values.yaml:687-698`) | Een nieuwe waarde in `storage_backend`, een `AzureStorageBackend` met eigen instellingen, en tests. Dat vraagt een eigen issue en een regel in `DEMO-CHANGES.md` |
| Belofte van ADR-0017 | Getest zoals hij is, want de kern ziet een S3-API | De kern vraagt dan een tweede opslag-API, en dat is een wijziging van de belofte |
| dlt | Gelijk aan nu, met `s3://` | Alleen `abfss://` via fsspec, dus een account met hiërarchische namespace |
| Lees- en schrijfrol | Gelijk aan nu, met twee sleutels | Rollen op het account of een service principal per rol, met een nieuwe regel in `deploy/secrets.toml` |
| Duurzaamheid en back-up | Garage draait met één replica op één PVC (`templates/garage.yaml:47`), en de chart noemt het "Not for production" | Beheerd door Azure, met soft delete van 1 tot 365 dagen ([soft delete](https://learn.microsoft.com/en-us/azure/storage/blobs/soft-delete-blob-overview)). Met hiërarchische namespace beschermt soft delete alleen tegen verwijderen en niet tegen overschrijven, en versiebeheer werkt niet ([feature support](https://learn.microsoft.com/en-us/azure/storage/blobs/storage-feature-support-in-storage-accounts)) |
| Score | Garage scoort 100 / 95 / 100 (`docs/reference/keuzes-nu-en-later.md`) | Azure scoort 10 / 40 / 15 |

Het advies voor de testrun #345 is Garage in AKS, op een PVC van een Azure Disk.
De reden is dat de testrun dan de belofte van ADR-0017 test zonder de kern te wijzigen, en dat de controles van de lees- en schrijfrol in de testset gelijk blijven aan OVHcloud.
De testrun noemt Garage als afwijking, omdat OVHcloud de opslag beheerd levert en Garage op Azure zelf draait.

Voor een productie op Azure past Garage met één replica niet.
Een instelling die op Azure wil draaien, krijgt beter een `azure`-backend op Blob met hiërarchische namespace, of Garage met meerdere nodes.
Dat besluit hoort bij #351, en een `azure`-backend krijgt dan een eigen issue.

## Advies voor de broker

Er zijn twee opties.

| | Event Hubs met Kafka-endpoint | Strimzi in AKS |
|:---|:---|:---|
| Protocol | Het Kafka-protocol op een eigen dienst. Kafka Streams en transacties staan in preview en alleen in Premium en Dedicated, en de pagina over clientinstellingen noemt transacties niet ondersteund ([overzicht](https://learn.microsoft.com/en-us/azure/event-hubs/azure-event-hubs-apache-kafka-overview), [client-configuratie](https://learn.microsoft.com/en-us/azure/event-hubs/apache-kafka-configurations)). Microsoft raadt Premium of Dedicated aan voor volledige compatibiliteit ([migratiegids](https://learn.microsoft.com/en-us/azure/event-hubs/apache-kafka-migration-guide)) | Apache Kafka zelf. Strimzi werkt volgens zijn documentatie op elke Kubernetes, en AKS wordt niet apart genoemd ([Strimzi](https://strimzi.io/docs/operators/latest/deploying)) |
| Toegang | SAS of Entra met RBAC, zonder Kafka-ACL's | SASL-gebruikers en ACL's, zoals nu in `hhs-kafka-init.sh` |
| Topics | Event hubs uit OpenTofu, zonder AdminClient | Topics met de Topic Operator of met het init-script |
| Compacted topics | Niet in Basic, en 1 GB per partitie in Standard ([quota](https://learn.microsoft.com/en-us/azure/event-hubs/event-hubs-quotas)) | Zonder eigen grens |
| Retentie | Ten hoogste 7 dagen in Standard en 90 dagen in Premium ([quota](https://learn.microsoft.com/en-us/azure/event-hubs/event-hubs-quotas)) | Zelf in te stellen |
| Beheer | Door Azure | Door het team, met upgrades van Strimzi en Kafka, zoals [#165](2026-12-23-managed-kafka-ovhcloud.md#vraag-5-eigen-cluster) beschrijft |

Het advies voor de testrun #346 is Strimzi in AKS.
De reden is dat het profiel `integratie` van de testset `just hhs-check-kafka-access` draait, en die controleert ACL's per gebruiker en per consumer group.
Event Hubs kent geen Kafka-ACL's, dus die controle faalt daar naar verwachting door het ontwerp van de dienst.
Strimzi houdt ook de topics en ACL's van `hhs-kafka-init.sh` gelijk, zodat de vergelijking met Compose en OVHcloud over de omgeving gaat.

Event Hubs blijft een optie voor een instelling die geen Kafka wil beheren.
Dan vraagt de integratielaag Premium, topics uit OpenTofu, een connection string of rol per client, en een andere vorm van de toegangscontrole.
Dat vraagt een aparte proef buiten #346.

## Inloggen: Zitadel blijft

Het advies is dat Zitadel op Azure blijft, met Entra ID als upstream-IdP.
De demo werkt zo al sinds #15 en #28, en #167 leidt de rollen in Zitadel af uit groepen in Entra.
Direct inloggen met Entra kan met de provider `entra-id` van oauth2-proxy ([oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/configuration/providers/ms_entra_id)).
Maar de OEAPI-router valideert het token zelf ([OEAPI](../architecture/api.md#oeapi)), en dan veranderen de issuer, de audience en de claim met de rollen.
Dat vraagt een wijziging aan de API.
Zitadel scoort bovendien 100 / 100 / 90, en Entra ID 10 / 40 / 15 (`docs/reference/keuzes-nu-en-later.md`), dus Zitadel houdt de login los van de cloud.

## Wat een testrun nodig heeft

### Account en budget

- Een Azure-subscription voor alleen de testruns van milestone 10, met één resourcegroep per testrun.
- Een budget met een alert op de subscription of de resourcegroep, ingesteld voordat OpenTofu iets aanmaakt. Een alert stopt geen resources ([budgetten](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-acm-create-budgets)), dus de operator breekt de omgeving direct na de run af.
- Een Entra-tenant waarin de operator een app-registratie mag maken voor de federatie met Zitadel. De testtenant van #167 kan dat zijn.
- Uit welk account en budget de runs draaien, legt de maintainer vast (milestone, "Nog niet vastgelegd").

### Rechten

- Voor OpenTofu een service principal of de Azure CLI van de operator, met Contributor op de resourcegroep.
- Daarnaast Role Based Access Control Administrator op de resourcegroep, omdat Contributor geen rollen mag toewijzen ([rollen](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/privileged)). OpenTofu wijst rollen toe voor workload identity, Key Vault en eventueel de opslag.
- In Entra het recht om een app-registratie te maken, voor Zitadel en voor de service principal van OpenTofu.
- Geen recht op subscription-niveau buiten het budget, en geen rol in de tenant van een instelling.

### Resources

Dit is een eigen schatting, afgeleid van de omgeving van #66 (twee nodes `b3-8`, `deploy/opentofu/ovhcloud/cluster.tf:13-14`) en van #165 en #176.

| Resource | Lakehouse (#345) | Met integratielaag (#346) |
|:---|:---|:---|
| Resourcegroep, VNet en subnetten | 1, met een gedelegeerd subnet voor de Flexible Server | Gelijk |
| AKS, tier Free | 2 nodes met elk ongeveer 2 tot 4 vCPU en 8 tot 16 GiB | Daarbij 3 nodes voor de brokers van Strimzi, of grotere nodes |
| Azure Disk als PVC | Voor Garage, Traefik (ACME) en de Dagster-data | Daarbij een disk per broker |
| PostgreSQL Flexible Server | 1 server, een kleine reeks, met de databases van `srdp-setup` | Daarbij de ODS en de database van Gravitee, op dezelfde server |
| Key Vault | 1 | Gelijk |
| Publiek IP met load balancer | 1, voor Traefik | Gelijk, de gateway wordt eerst intern getest zoals in #105 |
| DNS | A-records in de zone bij OVHcloud | Gelijk |
| Looptijd | Enkele uren per run, daarna afbreken | Gelijk |

## Samenvatting en advies

Op Azure verandert vooral de opslag, omdat Blob geen S3-API heeft.
De rest van het lakehouse past op AKS en de Flexible Server zonder wijziging aan `src/srdp/`.
De integratielaag verandert alleen als Kafka Event Hubs wordt.

### Advies

1. De testrun #345 zet de opslag op Garage in AKS via `garage.enabled`. Dat test de S3-belofte van ADR-0017 zonder de kern te wijzigen. Een `azure`-backend op Blob komt pas bij een productie op Azure, met een eigen issue.
2. De testrun #346 draait Kafka met Strimzi in AKS. Event Hubs kent geen Kafka-ACL's, en dan faalt de toegangscontrole van de testset door het ontwerp van de dienst.
3. Zitadel blijft, met Entra ID als upstream-IdP. Direct inloggen met Entra verandert de tokenvalidatie van de API.
4. De testruns draaien in West Europe, in één zone.
5. De secrets komen uit Key Vault via External Secrets met workload identity, onder de vaste namen van `deploy/secrets.toml`.
6. De chart komt er met Helm, zonder GitOps-leaf. Zo blijft `tests/deploy/test_ovhcloud.py` gelijk, en komt er geen blijvende omgeving buiten OVHcloud.
7. De operator bereikt een publieke API met authorized IP ranges, zonder mesh.

### Open punten voor de testruns

- Of DuckDB 2.0.1 met DuckLake een `abfss://`-pad goed schrijft, is niet getest. Dat telt pas bij een `azure`-backend.
- Of de interne topics van Kafka Connect op Event Hubs Standard passen in 1 GB per partitie, is niet getest. Dat telt pas bij een proef met Event Hubs.
- Of een Headscale-router in het VNet werkt, is niet nagegaan.
- Welke versie van Strimzi Kafka 4.4 ondersteunt, zoals de demo draait, kiest #346.
