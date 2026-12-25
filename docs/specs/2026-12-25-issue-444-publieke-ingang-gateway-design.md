# Ontwerp: publieke ingang voor de API-gateway en de portal van dev (#444)

Issue: #444.
Basis: `main` op `5db36606`.
Dit ontwerp vervangt keuze D9-9 van #105 (`docs/specs/2026-12-23-issue-105-integratielaag-dev-design.md:32`).
Stage en prod vallen erbuiten en staan in #280.

## Kern

De publieke Traefik van dev ontvangt `gateway.dev.hhs.demo-platform.eu` en `portal.dev.hhs.demo-platform.eu` met een certificaat van Let's Encrypt.
Hij stuurt beide hostnamen over mutual TLS (mTLS) naar NodePort 30445 op de nodes van het integratiecluster.
Daar draait een kleine Traefik met de naam `gateway-edge`, die alleen de gateway, de portal en het pad `/portal/` kent.
De edge draait als DaemonSet, leest zijn routes uit een bestand en heeft geen toegang tot de Kubernetes-API.
OpenTofu maakt de certificaten en geeft de node-adressen door, en Flux rolt de rest uit git uit.

Nu hebben de drie onderdelen van Gravitee alleen een `ClusterIP`, zonder Ingress (`deploy/gitops/integration/base/helmrelease-gravitee.yaml:89-95`, `:164-167`, `:245-248`).

## Besluiten

De wakende agent koos route 2 namens de maintainer, in de reactie met de richting op #444.
De andere besluiten werken die route uit.

| # | Besluit | Reden |
|---|---|---|
| G1 | Route 2: de publieke Traefik van dev stuurt door naar het integratiecluster | Er is geen tweede load balancer nodig. Route 1 is een eigen load balancer in het project van demo, en die wacht op #278 en op support van OVHcloud |
| G2 | Een Traefik op het integratiecluster ontvangt het verkeer. Gravitee krijgt zelf geen NodePort | `/portal` en `/management` delen de Service `gravitee-apim-api` op poort 83. `gravitee-setup` roept `/management` op die Service aan (`deploy/gitops/clusters/ovhcloud/integration-dev/apps/integration-values.yaml:22`, `scripts/gravitee_setup.py:319-320`). De gedeelde Service staat in de render van chart `apim` 4.14.17 met de standaardwaarden. Een NodePort op die Service zet `/management` op het netwerk |
| G3 | mTLS tussen de clusters, met een eigen CA uit OpenTofu | De NetworkPolicy werkt per adresbereik, en node-adressen wisselen. Het clientcertificaat beperkt de toegang tot de publieke Traefik |
| G4 | De NetworkPolicy van de edge laat `DATA_SUBNET_CIDR` zonder `INTEGRATION_SUBNET_CIDR` toe, alleen op poort 8443. De Service van de edge heeft `externalTrafficPolicy: Local` | Het integratiebereik is het bovenste kwart van het gedeelde subnet (`deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf:9`), dus deze regel is smaller dan het hele subnet. De Postgres en de publieke load balancer van dev staan ook in dit subnet (`:84` en `:113` in hetzelfde bestand). G3 vangt dat op. `Local` houdt het bronadres van de aanroeper, en de NetworkPolicy heeft dat adres nodig |
| G5 | De edge haalt `Authorization` en `Cookie` weg op de portalhost, en `Cookie` op de gatewayhost | Internet mag niet op het wachtwoord van `admin` kunnen raden (`deploy/gitops/integration/base/helmrelease-gravitee.yaml:67-75`). Gravitee mag ook de SSO-cookie van `.dev.hhs.demo-platform.eu` niet krijgen (`deploy/gitops/clusters/ovhcloud/dev/apps/srdp-values.yaml:42`) |
| G6 | De publieke Traefik begrenst per client-IP. De gateway krijgt 120 aanroepen per minuut met burst 60, en de portal 20 per seconde met burst 100 | Deze limiet geldt ook zonder token. Hij komt boven op de 60 per minuut per abonnement (`scripts/gravitee_setup.py:33`, `:215-222`). Traefik ziet het client-IP door de PROXY-header van de load balancer (`deploy/gitops/srdp/base/helmrelease.yaml:102-110`) |
| G7 | De node-adressen gaan van OpenTofu via Secret Manager naar een EndpointSlice op het datacluster | `module.public_lb` leest de node-adressen op dezelfde manier en heeft dezelfde grens (`deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf:65-86`). Na een nodewissel op het integratiecluster is `just padd-apply dev` nodig |

Door G5 kan niemand van buiten inloggen op de portal.
De catalogus blijft leesbaar, omdat beide API's de zichtbaarheid `PUBLIC` hebben (`scripts/gravitee_setup.py:261-267`).
Op 25 december 2026 gaf de edge op dev de catalogus zonder login, met `OEAPI` en `OEAPI v2`.
Die meting liep via een proefpod op het datacluster en niet via de publieke Traefik.
De tweede uitrol van die dag gaf via het publieke adres dezelfde catalogus.

Het verkeer van de edge naar Gravitee blijft binnen het integratiecluster en gebruikt HTTP.

## Toets aan de ADR's

**ADR 0022** staat de route toe.

- Geen regel verbiedt verkeer van het datacluster naar het integratiecluster.
  Het datacluster bereikt nu al de API van het integratiecluster (`docs/adr/0022-integratiecluster-per-omgeving.md`, "Consequences").
- De grens op het integratiecluster is een allowlist voor uitgaand verkeer (`:68-69` in die ADR).
  De bestaande regels van de namespace `integration` veranderen niet.
  De nieuwe namespace `gateway-edge` krijgt ook default-deny, met alleen DNS en de drie Services van Gravitee als uitzondering.
- Het integratiecluster krijgt dus geen nieuw pad naar het datacluster, de Dagster-UI of de DuckLake-catalogus.
- Het integratiecluster krijgt alleen de serverkant van de certificaten, in zijn eigen OKMS-domein.
  Het clientcertificaat staat in het domein van het dataplatform, dat het token van het integratiecluster niet kan lezen (`:64-66`).

**ADR 0023** staat de route toe, met één aandachtspunt.

- De route gebruikt de load balancer van dev, en laat de enige load balancer van demo bij de tweede Traefik (`docs/adr/0023-dev-integration-cluster-in-demo-project.md:54`).
- Rechten in demo gelden als rechten op het netwerk van dev (`:64-65`).
  De NodePort is dus zichtbaar voor de accounts uit de tabel in die ADR.
  Zonder clientcertificaat weigert de edge hun verbinding (G3).

## Netwerkproef

Op 25 december 2026 bereikte een tijdelijke pod in de namespace `default` van het datacluster de kubelet-poort 10250 op de node van het integratiecluster.
De verbinding slaagde bij de eerste poging, zonder wijziging aan het netwerk.
De pod is daarna verwijderd.

De proef toont alleen dat de nodes over TCP bereikbaar zijn.
NodePort 30445 bestond toen nog niet en is dus in deze proef niet getest.
Ook het bronadres dat de node ziet was niet gemeten, en de NetworkPolicy van G4 hing daarvan af.

Later op 25 december 2026 riep een proefpod op het datacluster de edge op NodePort 30445 aan.
Het verkeer kwam aan, dus de regel van G4 laat de nodes van het datacluster door.
Volgens de node-adressen liggen die in het databereik en buiten het integratiebereik.
Het bronadres zelf is niet gelogd.
Deze meting liep via de proefpod en niet via de publieke Traefik.

Daarna bevestigde de uitrol op dev dat de publieke Traefik NodePort 30445 ook bereikt.
Het bronadres is ook toen niet gelogd.
De [notitie van de uitrol](../research/2026-12-25-issue-444-publieke-ingang-dev.md) noemt alle metingen.

## Kosten per maand

De prijzen komen uit de publieke catalogus van OVHcloud, gelezen op 25 december 2026, zonder btw en met 730 uur per maand.

| Route | Onderdeel | Per maand |
|---|---|---|
| 1 | Load balancer, flavor SMALL, € 0,0083 per uur | € 6,06 |
| 1 | Publiek IP-adres, € 0,0027 per uur | € 1,97 |
| 1 | **Totaal** | **€ 8,03** |
| 2 | Load balancer, IP-adres en nodes | € 0 extra |

Route 2 voegt wel twee secrets toe aan Secret Manager.
De catalogus noemt € 0,03 per secret per maand, dus samen € 0,06.
De edge gebruikt geheugen op de bestaande node, die met Kafka aan op 67 % zat (`docs/research/2026-12-25-issue-105-verificatie-dev.md:77`).
De uitrol meet het geheugen opnieuw, want een tweede node kost € 37,38 per maand (`:91` in die notitie).

## Gevolgen

- De publieke ingang van de gateway hangt af van het datacluster.
  Ligt de publieke Traefik van dev stil, dan is de gateway van buiten niet bereikbaar.
  UC3 merkt daar niets van, want dat gebruikt de interne Service (`deploy/gitops/clusters/ovhcloud/integration-dev/apps/integration-values.yaml:20`).
- Verhuist het integratiecluster naar het project van dev (#277), dan wisselt het adresbereik en blijft de opzet gelijk.
  De netwerkproef moet dan opnieuw, want de route tussen twee subnetten in één project is nog een open punt van ADR 0022 ("Confirmation").
