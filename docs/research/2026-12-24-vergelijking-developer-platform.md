# Vergelijking: SRDP-HHs naast een gedeeld developer platform (#343)

Deze notitie vergelijkt SRDP-HHs op OVHcloud met een gedeeld developer platform.
Zo'n platform is één Kubernetes-cluster waarop veel teams hun applicaties draaien, met databases, opslag en Kafka als dienst.
De notitie geeft een indruk en een vergelijking op papier.
Er komt geen testrun op zo'n platform, en deze notitie bereidt er ook geen voor.

De beschrijving van het platform is algemeen, en noemt geen aanbieder.
Een bewering met een link steunt op openbare documentatie, en een bewering met een bestandsnaam op deze repo.
De overige uitspraken over het platform zijn onze eigen samenvatting van hoe zo'n platform werkt.
Alle bronnen zijn gelezen op 24 december 2026.

De notitie hoort bij de milestone "Verkenning: SRDP-HHs op andere clouds", en voedt de vergelijking in #351.

## Kern

- Een developer platform levert een namespace in een gedeeld cluster. Wij geven elke omgeving een eigen cluster. Dat verschil weegt zwaarder dan elk los onderdeel.
- Het lakehouse kan er draaien met dezelfde code, ook DuckLake. Het vraagt dan een PostgreSQL met een superuser, en een bucket met een aparte schrijver en lezer.
- De chart gaat nu uit van een eigen cluster. Dat blijkt bij de ingang en bij de limieten voor CPU en geheugen.
- De bouwblokken lijken sterk op wat wij op OVHcloud al hebben.

## Toegang

Een team krijgt meestal toegang in drie stappen.

1. Het team vraagt een tenant aan bij de beheerder van het platform.
2. De beheerder maakt de namespace, het quotum en de rechten.
3. De beheerder levert databases, buckets en topics op aanvraag.

Een eigen project bij OVHcloud vraagt die stappen niet, maar daar beheren wij zelf meer.

## Rechten in het cluster

[ADR-0017](../adr/0017-core-platform-and-reference-deployments.md) belooft dat de kern alleen standaardinterfaces vraagt: het Postgres-protocol, de S3-API en credentials met vaste namen.
Een developer platform levert die drie.
De belofte zegt niets over rechten in het cluster, en daar zit het verschil.

| Recht | Eigen cluster op OVHcloud | Tenant op een developer platform |
|:---|:---|:---|
| Omvang | een heel cluster | één namespace met een quotum |
| CRD's, ClusterRoles en een IngressClass | ja | nee |
| Service van type `LoadBalancer` | ja | vaak niet, de ingang is gedeeld |
| Uitgaand verkeer | open | vaak dicht, met een regel per bestemming |
| Pod Security | instelbaar | vaak `restricted` |

De chart is voor deze notitie gerenderd met `helm template` en `values-hhs.yaml`, op commit `fb2624c`.

- Met Traefik maakt de chart 29 CRD's, een ClusterRole, een ClusterRoleBinding, een IngressClass en een Service van type `LoadBalancer`.
- Met `traefik.enabled=false` blijft daarvan niets over.
- Geen van de 16 Deployments heeft op al zijn containers een limiet voor CPU en geheugen (#410).

Het laatste punt kan een installatie blokkeren.
Een quotum op CPU en geheugen laat Kubernetes pods zonder die waarden weigeren, tenzij een `LimitRange` een standaard geeft ([ResourceQuota](https://kubernetes.io/docs/concepts/policy/resource-quotas/)).

## Onderdelen

De kolom "Wat moet anders" beschrijft het verschil, en is geen werklijst.

| Onderdeel van SRDP-HHs | Dienst van het platform | Beheerd of zelf | Wijkt af van OVHcloud | Wat moet anders |
|:---|:---|:---|:---|:---|
| Kubernetes-cluster | namespace in een gedeeld cluster | beheerd | ja | Geen OpenTofu voor een cluster. |
| Limieten voor CPU en geheugen | quotum per tenant | beheerd | ja | Elke container krijgt een limiet (#410). De run-pods van Dagster hebben die al (`src/srdp/resources/k8s.py`). |
| Ingang (Traefik) | gedeelde ingang | beheerd | ja | `traefik.enabled: false`. De klasse staat nu vast op `srdp-traefik` in de templates, en wordt een waarde in de chart. |
| Route naar Zitadel | `Ingress` | zelf | ja | De `IngressRoute` wordt een `Ingress`. Traefik kent daarvoor annotaties voor `h2c` en prioriteit ([Traefik](https://doc.traefik.io/traefik/reference/routing-configuration/kubernetes/ingress/)). |
| DNS en certificaten | automatisch | beheerd | ja | Geen external-dns en geen `certResolver` in de chart. |
| PostgreSQL | operator zoals CloudNativePG | beheerd | ja | Zie [DuckLake en PostgreSQL](#ducklake-en-postgresql). |
| Objectopslag | S3-API in het cluster | beheerd | ja | `url_style` wordt `path` (`src/srdp/io/ducklake.py`). De code verandert niet. |
| Secrets | versleuteld in Git, of een secret manager | zelf | deels | De Secrets houden hun vaste naam uit `deploy/secrets.toml`. |
| GitOps | gedeelde Flux of Argo CD | beheerd | deels | Het team levert alleen manifesten. |
| Dagster, dlt, Marquez, Zitadel, oauth2-proxy, API en Streamlit | geen | zelf | nee | De chart draait ze in de namespace. |
| Kafka | gedeeld cluster met rechten per gebruiker | beheerd | deels | Zie [Kafka](#kafka). |
| Kafka Connect met Debezium | meestal geen | zelf | ja | Connect draait als gewone Deployment in de namespace. |
| Camel, SFTP-ontvanger en SOAP-stub | geen | zelf | nee | Limieten en Pod Security `restricted`. |
| Gateway (Gravitee) | meestal alleen een ingang met middlewares | zelf | nee | Gravitee (#97) blijft, voor abonnementen, API-sleutels en een portaal. |
| Metrics en logs | centraal | beheerd | deels | Een eigen stack is dan grotendeels dubbel. |

## Koppelingen

| Koppeling | Op OVHcloud | Op een developer platform | Wat moet anders |
|:---|:---|:---|:---|
| Internet naar de ingang | eigen load balancer of NodePort | gedeelde ingang | Een `Ingress` met de klasse van het platform. |
| Pods naar internet | open | vaak dicht | Een regel per bestemming, zoals Entra ID en GitHub. |
| Operator naar de Kubernetes-API | mesh of publiek endpoint | netwerk en inlog van het platform | Inloggen met OIDC in plaats van een vast certificaat. |
| Dagster en `srdp-setup` naar de catalogus | managed Postgres, `verify-full` | Postgres van het platform | Host, beheerrol en CA. |
| Dagster en dlt naar de opslag | S3-gebruiker met schrijfrecht | S3-gebruiker met schrijfrecht | Secret `srdp-ducklake-s3-writer`. |
| Apps naar de opslag | S3-gebruiker met leesrecht | tweede S3-gebruiker met leesrecht | Secret `srdp-ducklake-s3-reader`. |
| Apps naar de catalogus | rol `ducklake_reader` | dezelfde rol, als er een superuser is | niets |
| Debezium naar de HR-bron | logische replicatie | logische replicatie | CloudNativePG zet `wal_level` standaard op `logical` ([documentatie](https://github.com/cloudnative-pg/cloudnative-pg/blob/main/docs/src/postgresql_conf.md)). De rol voor replicatie vraagt een superuser. |
| Connect, Gold-listener en Camel naar Kafka | mTLS per gebruiker | mTLS per gebruiker | Instellingen uit spike [#165](2026-12-23-managed-kafka-ovhcloud.md). |
| Camel naar SFTP en SOAP, en Gravitee naar de API | in het cluster | in de namespace | niets |

## DuckLake en PostgreSQL

Het is mogelijk om DuckLake op een developer platform te draaien, met een PostgreSQL met superuser als catalogus.
`srdp-setup` maakt de databases en de rollen, en heeft daarvoor die superuser nodig (`src/srdp/setup/bootstrap.py`).
CloudNativePG zet de superuser standaard uit, en een beheerder kan hem aanzetten ([documentatie](https://github.com/cloudnative-pg/cloudnative-pg/blob/main/docs/src/security.md)).

| Route | Voordeel | Nadeel |
|:---|:---|:---|
| Eén PostgreSQL-cluster met een superuser | `srdp-setup` werkt zonder wijziging, en de dienst is beheerd | De beheerder moet de superuser toestaan. |
| Een cluster per database, zonder superuser | Past bij een platform dat elke applicatie een eigen database geeft | Vijf databaseclusters voor één demo. Zonder extra rol ontbreekt `ducklake_reader`, en lezen apps met schrijfrechten. |
| De Postgres uit de chart in de namespace | Geen aanvraag nodig | Toetst ADR-0017 niet, en geeft geen beheerde back-up. |

De eerste route past het best bij SRDP.
Met `manage_databases = false` controleert `srdp-setup` alleen of alles bestaat, en maakt iemand anders de rollen en databases.

## Kafka

Een tenant kan Strimzi niet zelf installeren, want dat vraagt CRD's en ClusterRoles ([Strimzi](https://strimzi.io/docs/operators/latest/deploying)).
De keuze gaat dus tussen de gedeelde Kafka en één losse broker in de namespace.
De gedeelde Kafka heeft de voorkeur, omdat de beschikbaarheid daar al geregeld is.
Drie instellingen verdienen dan aandacht.

1. **De standaard voor `cleanup.policy`.** Een gedeeld cluster kan `compact` als standaard hebben. Compactie bewaart alleen de laatste waarde per sleutel ([Kafka](https://kafka.apache.org/41/configuration/topic-configs/)). Vijf van onze topics zetten nu alleen een bewaartijd (`deploy/docker/hhs-kafka-init.sh`), en zouden dan stil hun geschiedenis verliezen (#409).
2. **Het aantal kopieën van een topic.** De standaard kan één zijn, dus een team kiest dit bewust.
3. **Rechten op een consumentengroep.** `check_foreign_group_is_denied` verwacht dat Kafka een vreemde groep weigert. Dat vraagt een recht per groep.

## Uitrol

Op OVHcloud bouwt OpenTofu eerst een cluster, en daarna installeert Flux de chart.
Een developer platform verdeelt het werk op dezelfde manier.
Terraform of OpenTofu bouwt het netwerk en de machines, en GitOps met Helm doet alles binnen het cluster.
Een tenant ziet alleen het tweede deel.

## Wat we ervan leren

| Keuze die past bij een developer platform | Reden | Voor SRDP |
|:---|:---|:---|
| Eén schakelaar voor hoge beschikbaarheid in de chart | Teams zetten één schakelaar eerder aan dan losse instellingen | Een schakelaar voor de API, de hub en oauth2-proxy (#411). |
| Harde spreiding over zones, met `matchLabelKeys: pod-template-hash` | Zonder die sleutel tellen oude pods mee en kan een uitrol blokkeren | Pas nuttig op een cluster met meer zones. |
| Limieten op elke container | Eén team kan de rest niet verdringen | Nu doen, want het gedrag is dan ook op een eigen cluster voorspelbaar (#410). |
| Nieuw beleid eerst melden en later weigeren | Teams zien wat er breekt voordat het breekt | Bruikbaar als meer instellingen één cluster delen. |

Te zwaar voor één instelling zijn een apart infrastructuurcluster, een portaal voor aanvragen en een zelf gehoste registry.

SRDP-HHs zou op een developer platform een zware tenant zijn, omdat het zelf een platform is.
Een schatting is 8 CPU en 24 GiB voor het lakehouse, en 14 CPU en 40 GiB met de integratielaag.
Die schatting volgt uit de twee nodes `b3-8` van #66 en het aantal pods, en is geen meting.

## Inloggen via een onderwijsfederatie

Een federatie verbindt veel instellingen met veel applicaties, en lijkt op de brokerrol van Zitadel.
Ze vervangt Entra ID niet, want de instelling logt haar eigen gebruikers in.

Zitadel en een federatie zijn te combineren.
Zitadel ziet de federatie dan als één externe identityprovider, via [OIDC of SAML](https://zitadel.com/docs/concepts/features/identity-brokering).
De keten is dan:

1. De applicatie stuurt de gebruiker naar Zitadel.
2. Zitadel stuurt door naar de federatie.
3. De gebruiker kiest zijn instelling, of een gastaccount.
4. De instelling logt de gebruiker in, bijvoorbeeld met Entra ID.

Deze combinatie is niet getest.
Voor één instelling is de huidige keten van Entra ID naar Zitadel het eenvoudigst.
Een federatie wordt nuttig als meer instellingen of gasten inloggen op hetzelfde platform.

## Een klein developer platform op OVHcloud

De meeste bouwblokken zijn open source of als dienst te koop.

| Bouwblok | Developer platform | OVHcloud nu | Verschil |
|:---|:---|:---|:---|
| Kubernetes | beheerd door het platformteam | beheerd (ADR-0020) | klein |
| GitOps | Flux of Argo CD | Flux (`deploy/gitops/`) | geen |
| Ingang, DNS en certificaten | automatisch | Traefik en external-dns | klein |
| PostgreSQL en objectopslag | operators in het cluster | beheerde diensten | OVHcloud neemt meer beheer over |
| Kafka | gedeeld cluster | beheerde dienst, getest in #165 | klein |
| Registry | eigen registry met een cache | nog geen | ontbreekt, zie [Registry](#registry) |
| Metrics en logs | centraal | gepland in #378 | gepland |
| Tenants: namespace, quotum, rechten en netwerkregels uit één sjabloon | ja | nee, elke omgeving heeft een eigen project en cluster | ontbreekt |
| Beleid dat fouten meldt of weigert | bijvoorbeeld Kyverno | nee | ontbreekt |
| Portaal voor aanvragen | bijvoorbeeld Backstage | nee | ontbreekt |

Wat bij ons ontbreekt is de laag die veel teams veilig op één cluster zet.
Die laag loont pas als meer instellingen of teams één cluster delen.
Voor één instelling voegt ze werk toe, en een eigen cluster scheidt sterker.
Een klein developer platform nabouwen is daarom nu niet zinvol.

Onze OpenTofu-modules vervullen dezelfde rol één niveau hoger.
Een tenantsjabloon maakt een namespace in een bestaand cluster, en onze code maakt een project met een eigen netwerk en cluster.

Voor beleid is Kyverno nu ook te zwaar.
Kubernetes heeft zelf [Pod Security Admission](https://kubernetes.io/docs/concepts/security/pod-security-admission/) en [ValidatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/), zonder extra component.
Wij beheren alle manifesten zelf, dus een test op de gerenderde chart vangt dezelfde fouten al in CI.
Kyverno wordt interessant als anderen op ons cluster uitrollen, of als [regels automatisch objecten moeten maken](https://kyverno.io/docs/policy-types/generating-policy/) in elke nieuwe namespace.

## Registry

Een eigen registry met een cache is een gewoon onderdeel van een developer platform.
Wij hoeven die niet zelf te hosten.
De Managed Private Registry van OVHcloud is een beheerde dienst op basis van [Harbor](https://www.ovhcloud.com/en/public-cloud/managed-private-registry/).
De API van OVHcloud noemt voor onze projecten onder meer Gravelines, Frankfurt en Parijs, en Parijs heeft drie zones.
Er staat nog geen registry in een van onze projecten.

- **Cache.** De dienst kan images van onder meer Docker Hub, GitHub Container Registry en Quay [doorgeven en bewaren](https://docs.ovhcloud.com/en/guides/public-cloud/containers-orchestration/managed-private-registry/configure-proxy-cache). Dat maakt ons minder afhankelijk van Docker Hub, dat CI al een keer liet falen (#331).
- **Grens van een cache.** Een nieuw cacheproject bewaart images standaard zeven dagen. Een cache beschermt dus niet als een maker een image weghaalt, zoals bij Quay in #198. Daarvoor is een blijvende kopie van elke gepinde digest nodig.
- **Hardened images.** `dhi.io` is de bron van de geharde basisimages van Docker, en Harbor is een plek om images te bewaren. Harbor vervangt dus `ghcr.io` als opslag, en `dhi.io` blijft de maker. Docker [beschrijft de kopie naar Harbor](https://docs.docker.com/dhi/how-to/mirror/), maar vraagt voor die route een betaald abonnement. Of het zonder abonnement werkt, is niet getest.
- **Scannen.** Het kleinste abonnement heeft geen scan op kwetsbaarheden, volgens de API van OVHcloud.
- **Herkomst.** Een Europese registry verandert de beschikbaarheid en de controle. De makers van de images blijven dezelfde.

Het onderzoek naar [soevereiniteit](2026-12-20-eu-soevereiniteit-srdp-tooling.md) raadde deze stap al aan.

## Samenvatting

1. Een developer platform en SRDP-HHs op OVHcloud lijken op elkaar in bouwblokken, en verschillen in het model.
2. DuckLake kan op een developer platform draaien, met een PostgreSQL met superuser en een bucket.
3. ADR-0017 klopt voor Postgres, S3 en credentials. De ADR zegt niets over rechten in het cluster, quota en uitgaand verkeer.
4. Een klein developer platform nabouwen loont nu niet, want wij delen geen cluster met anderen.
5. Een beheerde Harbor bij OVHcloud volstaat als Europese registry.

Niet nagegaan zijn het werkelijke gebruik van CPU en geheugen, en of alle subcharts onder Pod Security `restricted` starten.
