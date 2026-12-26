# Testrun: het lakehouse op Scaleway (#405)

Deze notitie beschrijft de eerste live run van het lakehouse op Scaleway, op 24 december 2026.
De code komt uit #349 en het draaiboek is [testrun-scaleway.md](../demo/testrun-scaleway.md).
De papieren vergelijking staat in [de verkenning](2026-12-24-scaleway-verkenning.md) (#344).
Tarieven, adressen en ID's van het account staan niet in deze notitie.

## De run in feiten

| Onderwerp | Waarde |
|:---|:---|
| Provider en regio | Scaleway, regio `nl-ams`, zone `nl-ams-1` |
| Soort installatie | Verse installatie, geen upgrade |
| Kubernetes | Kapsule 1.37.4 met Cilium |
| Nodes | Drie keer `DEV1-L` (4 vCPU, 8 GiB), zonder publiek IP |
| PostgreSQL | Managed Database for PostgreSQL 17, alleen op het Private Network |
| Chart | `srdp-chart` 0.1.0-rc.7, met een geldige cosign-handtekening |
| Commit die Flux las | `12b8f0ac` |
| Testset | Profiel `lakehouse`, target `kubernetes`: 14 geslaagd, 0 mislukt, in 11 minuten |
| Data | Alleen synthetisch |

De omgeving kwam in vijf pogingen tot stand.
Elke stop leverde een aanpassing op, en die staan hieronder.

| Poging | Stop | Aanpassing |
|:---|:---|:---|
| 1 | De sleutel mocht geen Private Network maken. | De permission set `PrivateNetworksFullAccess` staat nu in het draaiboek. |
| 2 | Het quotum voor `PRO2-S` is 0 zonder geverifieerde identiteit. | Het quotum staat nu in het draaiboek. |
| 3 | Het quotum voor `BASIC3-X8C-32G` is ook 0. | De stack gebruikt drie nodes `DEV1-L`, binnen het quotum van 5. |
| 4 | De setup-job mocht geen database maken met een andere eigenaar. | De leaf zet `createrole_self_grant` voor de setup-job. |
| 5 | De pods kregen HTTP 403 op de bucket, na een tweede `tofu apply`. | De stack negeert de einddatum die Scaleway zelf op een API-sleutel zet. |

## Afwijkingen van OVHcloud per onderdeel

| Onderdeel | Op OVHcloud | Op Scaleway in deze run |
|:---|:---|:---|
| Kubernetes-cluster | Managed Kubernetes van OVHcloud | Kapsule, met een ACL op de API voor het IP van de operator en van de gateway |
| Nodes | De stukken in deze repo noemen geen stop op een quotum | Quotum per type node, en 0 voor de meeste types tot de identiteit geverifieerd is |
| Processor van de nodes | x86_64 | x86_64 is nodig, want `BASIC2` heeft wel quotum maar is arm64, en de image van Marquez bestaat alleen voor amd64 |
| Netwerk | vRack of publiek netwerk | VPC met één Private Network en een Public Gateway voor uitgaand verkeer |
| Ingress | Traefik op een NodePort met een Floating IP | Traefik als Service van type `LoadBalancer`, met een vooraf gereserveerd IP |
| DNS | Gedelegeerde zone met external-dns | Domein van `sslip.io`, zonder external-dns |
| Certificaten | TLS-ALPN-01 via Traefik | Gelijk, en het certificaat was er binnen drie minuten na de start van Traefik |
| PostgreSQL | Beheerrol `avnadmin`, database `defaultdb` | Beheerrol `srdp_admin`, database `rdb`, en die rol is geen superuser |
| Objectopslag | Een S3-policy per gebruiker | Een IAM-policy en een bucket policy die beide moeten toestaan |
| API-sleutels van de rollen | S3-gebruikers van het project, zonder IAM-sleutel van Scaleway | Krijgen vanzelf een einddatum van een jaar, wat de provider als afwijking ziet |
| Secrets | OKMS met een token, alle secrets | Secret Manager met een IAM-applicatie, vijf ExternalSecrets |
| Operator-toegang | Mesh met een eigen Traefik | Alleen de ACL op de Kubernetes-API |
| GitOps, images en apps in het cluster | Flux, ghcr.io en de chart | Gelijk |

### PostgreSQL zonder superuser

`srdp-setup` maakt per database een rol en daarna `CREATE DATABASE … OWNER <rol>`.
Sinds PostgreSQL 16 mag de maker van een rol die rol niet vanzelf aannemen, tenzij hij superuser is.
De job stopte daarom met `must be able to SET ROLE "zitadel"`.
De leaf geeft de job nu `PGOPTIONS` met `createrole_self_grant=set,inherit`, via een `postRenderer` van Flux.
Scaleway biedt deze instelling niet aan op de database zelf.
De testrun op Azure (#401) liep op dezelfde fout, en de chart op `main` heeft daarvoor nu de waarde `setup.pgOptions`.
De gepinde chart 0.1.0-rc.7 heeft die waarde nog niet.
Zodra de leaf een nieuwere platformversie pint, vervangt `setup.pgOptions` de `postRenderer`.
De extra stap van Azure voor het schema `public` was op Scaleway niet nodig.

### API-sleutels met een einddatum

Scaleway zet op elke nieuwe API-sleutel zonder datum een einddatum van een jaar.
De stack geeft geen datum op, dus elke volgende `tofu apply` verving de drie sleutels.
External Secrets ververst elk uur, dus het cluster gebruikte tot die tijd sleutels die niet meer bestonden.
Scaleway antwoordt dan met `AccessDenied`, en dat lijkt op een fout in de bucket policy.
De stack negeert de einddatum nu.
Een omgeving die langer dan een jaar draait, moet de sleutels zelf op tijd vervangen.

### ExternalSecrets bij de afbraak

External Secrets zet een finalizer op elke ExternalSecret en haalt die bij het verwijderen zelf weg.
`tofu destroy` verwijderde de controller terwijl de vijf ExternalSecrets nog bestonden.
De namespaces `srdp` en `external-secrets` bleven daardoor op `Terminating` staan.
In de run is de finalizer van die vijf objecten met de hand verwijderd, waarna de afbraak vanzelf verderging.
`just scaleway-down` verwijdert de ExternalSecrets nu zelf, vóór `tofu destroy`.
Een test bewaakt die volgorde, maar deze versie van het recept heeft nog niet op een echt cluster gedraaid.

### Een ander IP-adres van de operator

De ACL op de Kubernetes-API laat alleen het IP van de operator en van de gateway toe.
Tijdens de run kreeg de Mac van de operator een ander publiek IP-adres.
De API verbrak daarna elke verbinding met `connection reset by peer`, zonder melding over de ACL.
De omgeving zelf draaide door.
De stap die de ACL bijwerkt, zit in `just scaleway-up` en `just scaleway-down`, en die stap herstelde de toegang.

## Afwijkingen van OVHcloud per koppeling

| Koppeling | Uitkomst in deze run |
|:---|:---|
| Internet naar Traefik | Werkt via de load balancer, met het gereserveerde IP |
| Let's Encrypt naar Traefik | Werkt, zonder verschil met OVHcloud |
| Nodes naar internet | Werkt via de Public Gateway |
| Operator en nodes naar de Kubernetes-API | Werkt via de ACL |
| Flux naar GitHub | Werkt, zonder verschil met OVHcloud |
| External Secrets naar Secret Manager | Werkt met de provider `scaleway` en een verwijzing als `name:<naam>`, wat in de verkenning nog open stond |
| `srdp-setup`, Dagster, Marquez en Zitadel naar PostgreSQL | Werkt met `verify-full`, na de aanpassing voor de rol zonder superuser |
| Dagster naar de bucket (schrijven) | Werkt met de sleutel van de schrijfapplicatie |
| Apps naar de bucket (lezen) | Werkt met de sleutel van de leesapplicatie, en schrijven is geweigerd volgens de testset |
| Apps naar de catalogus | Werkt met de rol `ducklake_reader`, zonder verschil met OVHcloud |
| Dagster naar Marquez, oauth2-proxy naar Zitadel | Werkt, zonder verschil met OVHcloud |

## Open punten uit de verkenning

- External Secrets neemt een naam aan, in de vorm `name:<naam>`.
- De beheerdatabase heet `rdb`, en de naam van de beheerrol kiest de stack zelf.
- Scaleway bood op de dag van de run Kubernetes 1.37.4 en PostgreSQL 17 aan.
- Alle gebruikte diensten waren beschikbaar in `nl-ams`.

## Voor de volgende run

- De testrun met de integratielaag (#350) rekent op drie nodes `PRO2-S`. Dat kan pas nadat de maintainer zijn identiteit in de console heeft geverifieerd. Het quotum wordt dan 4.
- De nodes gebruikten in rust rond 15% van hun geheugen. Het ophalen van de grootste images duurde op `DEV1-L` tot twee minuten, en een run van de HR-keten rond tweeënhalve minuut.
- De gedeelde map `deploy/gitops/srdp/base` is niet gewijzigd. De leaf overschrijft de versie van de chart tot #356 dat voor alle clouds doet.

## Testset, video en afbraak

### Testset

Alle 14 controles van het profiel `lakehouse` slaagden, zonder afwijking.

| Controles | Uitslag |
|:---|:---|
| Stap 0 tot en met 5 van het demoscript, van reset tot en met de toegang | geslaagd |
| Geldig certificaat op `api`, `auth`, `dagster` en `marquez` | geslaagd |
| Login gaat naar Zitadel, en de issuer is de host van `auth` | geslaagd |
| Een app kan niet schrijven naar de bucket en de catalogus | geslaagd |
| Lineage staat in Marquez | geslaagd |

### Demo-video

De video heet `demo_final.mp4` en duurt 1 minuut en 49 seconden.
De ondertitels staan los in `demo_final.srt`.
Beide bestanden staan buiten git, op de machine van de maintainer.
De video heeft geen stem, en de timing laat ruimte voor een stem die later komt.

![Beelden uit het begin, het midden en het einde van de demo-video](2026-12-24-testrun-scaleway-lakehouse/demo-video.jpg)

### Afbraak

`just scaleway-down` eindigde met code 0.
OpenTofu verwijderde 39 onderdelen van de stack en 3 van de bootstrap.
De telling na afloop gaf 0 voor clusters, databases, netwerken, load balancers, volumes, gateways, IP-adressen en buckets.
Een losse controle vond ook geen servers en geen secrets meer.
In IAM staat alleen nog de applicatie `platform-tofu` met haar sleutel, voor de volgende run (#350).
