# Ontwerp: `padc-up` en `padc-down` (#134)

Issue: #134 (C12, milestone Pad C).
Basis: §6.2 en §6.5 van `docs/specs/2026-12-22-pad-c-ovhcloud-productie-design.md`, hieronder "de spec van pad C".

## Doel en reden

`just padc-up <env>` bouwt een omgeving van pad C op, en `just padc-down <env>` breekt haar af.
Stage en prod kosten geld zolang ze draaien, dus ze gaan na hun verificatie weg en komen met dezelfde recepten terug (C14).

De maintainer besloot op 2026-12-23 dat de recepten er komen vóór #132 en #133 klaar zijn.
De eerste PR levert dit ontwerp, de recepten en offline tests.
De live uitrol van stage en prod volgt later op hetzelfde issue.

## `just padc-up <env>`

| Stap | Wat | Waarom hier |
|---|---|---|
| 1 | `just padc-apply` | Maakt het netwerk, het cluster, Postgres en Flux |
| 2 | `just padc-use-kubeconfig` | Een herbouwd cluster heeft een nieuw adres en nieuwe certificaten |
| 3 | `just padc-secrets` | De waarden van de nieuwe Postgres moeten in Secret Manager staan voordat ESO ze ververst (besluit bij #229) |
| 4 | Met een mesh-router: `just padc-hub-plan` | De hub leest `mesh/routes`, en die waarde volgt uit stap 1 en 3 |
| 5 | Wachten op Flux en de secrets verversen | Zie hieronder |
| 6 | `just padc-oidc` | Een herbouwde Zitadel kent de oude client niet meer (§6.4 van de spec van pad C). Het recept komt uit #131 |
| 7 | `just padc-openmetadata-setup`, als de HelmRelease `openmetadata` bestaat | Wens van #117. Het recept komt uit #117 |

**Stap 4 stopt bij een wijziging.**
Het runbook vraagt om een hub-plan na te lezen vóór de apply (`docs/11-operator-mesh.md`, "Bootstrap order for a new environment").
`padc-up` toont daarom het plan en stopt.
Na `just padc-hub-apply` draait de operator `just padc-up <env>` opnieuw.
Elke stap mag opnieuw draaien, dus de tweede run gaat door waar de eerste stopte.

**Stap 5 heeft een vaste volgorde.**

1. Hervat `infra` en `apps`, want een afgebroken `padc-down` laat ze geschorst achter.
2. Reconcile `infra` en daarna `apps`, en wacht tot elk Ready is.
3. Ververs elke ExternalSecret, en wacht tot ESO die verversing heeft verwerkt. Op `srdp-oauth2-proxy` wacht het recept niet.
4. Reconcile elke HelmRelease, zet de teller van mislukte pogingen terug, en wacht tot elk Ready is.
5. Wacht tot de Deployment `srdp-zitadel` klaar is.

Punt 4 is nodig bij een herbouw.
Flux kan SRDP installeren voordat stap 3 klaar is, en leest dan de oude Postgres-host uit `srdp-chart-values`.
helm-controller leest een gewijzigd Secret pas bij de volgende reconcile.

`srdp-oauth2-proxy` mist bij de eerste opbouw `client-id` en `client-secret`, want `padc-oidc` maakt die pas in stap 6.
Wachten op dat Secret zou het recept dus laten vastlopen.
`padc-oidc` wacht er zelf op.

Een conditie `Ready` kan nog van vóór het verzoek zijn.
Het recept vergelijkt daarom `status.lastHandledReconcileAt` met het eigen verzoek, zoals de `flux`-CLI doet.
Bij een ExternalSecret vergelijkt het `status.syncedResourceVersion` met de waarde van ervoor.
De `flux`-CLI staat niet op de Beelink (PR #231), dus het recept gebruikt alleen `kubectl`.

## `just padc-down <env>`

| Stap | Wat | Waarom |
|---|---|---|
| 1 | Lees de zone met de DNS-sleutel van de omgeving | Een kapotte sleutel stopt het recept voordat er iets verdwijnt |
| 2 | Schors `apps` en `infra` | Flux zet dan niets terug. De HelmReleases blijven actief, anders draait helm-controller geen uninstall (§6.5, r2-f1) |
| 3 | Verwijder de HelmReleases `openmetadata`, `openmetadata-search`, `srdp` en `srdp-traefik-private` | helm-controller ruimt de Services en de Ingresses op |
| 4 | Wacht tot het cluster geen Service van het type `LoadBalancer` meer heeft | Kubernetes houdt zo'n Service vast tot de cloud de load balancer heeft verwijderd |
| 5 | Wacht tot de zone geen record van external-dns meer heeft | external-dns moet dan nog draaien |
| 6 | Verwijder `external-dns-ingress` en `external-dns-traefik` | Hun werk is klaar |
| 7 | Verwijder elke PersistentVolumeClaim, en wacht tot elk volume weg is | Een volume dat het cluster overleeft, blijft geld kosten |
| 8 | `just _padc-destroy <env>` | Het enige deel dat van #133 afhangt |

Een HelmRelease die niet bestaat, slaat het recept over.
Het zoekt een HelmRelease op naam in alle namespaces, omdat #132 de namespace van de tweede Traefik nog kiest.

external-dns markeert elk record met een TXT-record met `heritage=external-dns`.
De zone hoort bij één omgeving (§7 van de spec van pad C), dus elk zo'n record is van deze omgeving.
Zonder die TXT-records heeft external-dns zijn records opgeruimd.

`padc-down` verwijdert geen pad in Secret Manager.
Een herbouwde omgeving houdt zo dezelfde Zitadel-masterkey.

**`_padc-destroy` faalt tot #133 klaar is.**
Het meldt dat het cluster, de gateway en Postgres nog draaien en geld kosten.
`padc-down` geeft dan dus een foutcode, en `just padc-up <env>` brengt de omgeving terug.

## Code

De stappen in het cluster staan in `src/srdp/setup/padc_env.py`, met de opdrachten `sync` en `drain`.
De module gebruikt alleen de stdlib en `srdp.setup.okms_secrets`, omdat het recept draait met `uv run --no-project`, zoals `padc-secrets`.
De recepten in de `Justfile` bepalen alleen de volgorde.

## Testen

- Offline: pytest op `sync` en `drain` met een cluster in het geheugen, dat de volgorde van de aanroepen vastlegt.
- Offline: pytest op de recepten met een stub voor `just`, `uv` en `kubectl`. `padc-oidc` is daar ook een stub.
- Live: niets in de eerste PR.

## Nog te bewijzen in de live run

- Of een Service van het type `LoadBalancer` op MKS pas verdwijnt als OVHcloud de load balancer heeft verwijderd.
- Of external-dns met de OVH-provider ook zijn TXT-records verwijdert.
- Of `tofu destroy` de DuckLake-bucket verwijdert zolang er objecten in staan. Bij `prod-destroy` moest de bucket eerst leeg (`docs/06-deployment.md`, "Clean up").
- Of MKS een gateway of netwerk `k8s-cluster-<cluster ID>` achterlaat, zoals bij `prod-destroy`.
- Hoe lang elke wachtstap duurt. De grens is nu 15 minuten per stap.
- Of `srdp-zitadel` klaar is voordat `padc-oidc` Zitadel op zijn publieke naam aanspreekt. Het record en het certificaat kunnen later komen.

## Buiten deze PR

- De aanroep van `tofu destroy` via Atlantis (#133).
- De controle dat `pad-d/envs/<env>` leeg is vóór `padc-down`, een wens van #104. Die root bestaat nog niet.
- De oude node van de mesh-router in Headscale. Een herbouwde router meldt zich als nieuwe node, en het runbook beschrijft het verwijderen van de oude.
- De promotie-PR's, de `okmsid` van stage en prod, en de checks uit §9.2 van de spec van pad C.
