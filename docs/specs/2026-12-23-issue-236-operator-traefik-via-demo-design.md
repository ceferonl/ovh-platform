# Ontwerp: operator-Traefik van dev via een load balancer in demo (#236)

Issue: #236 (milestone Pad C).
Basis: §7 van `docs/specs/2026-12-22-pad-c-ovhcloud-productie-design.md`, hieronder "de spec van pad C", en `docs/adr/0023-dev-integration-cluster-in-demo-project.md` (ADR 0023).
De live run wacht op #192, #275 en #246.

## Doel en reden

Een operator opent de read-write Dagster van dev over de mesh, met een geldig certificaat en een login.
Vanaf internet is die Dagster niet bereikbaar.

Het ontwerp van #132 geeft de tweede Traefik een eigen load balancer in het project van dev.
Dev heeft een quotum van 1 load balancer, en de publieke Traefik gebruikt die.
De load balancer komt daarom tijdelijk in `srdp-hhs-demo`.
#278 zet het ontwerp van #132 neer zodra OVHcloud het quotum verhoogt (#264).

**Grenzen.**

- Alleen dev verandert. Stage en prod houden het ontwerp van #132.
- De load balancer krijgt geen Floating IP.
- Alles wat tijdelijk is, staat apart, zodat #278 het kan verwijderen zonder de rest te raken.

## Afgewogen aanpakken

| | A. Load balancer in demo | B. Mesh-router stuurt zelf door |
|---|---|---|
| Wie bereikt de load balancer of router | Alleen de mesh-router | Alleen operators op de mesh |
| Wie bereikt de NodePort | De load balancer en hosts in het adresbereik van demo | Alleen de mesh-router |
| Nieuwe node | Twee keer `tofu apply` | De router-VM opnieuw opbouwen, met een nieuwe mesh-key |
| Extra rechten in demo | Ja | Nee |
| Past bij ADR 0023 | Ja | Nee, wel blijft de load balancer vrij voor #105 |

De maintainer koos A op 2026-12-23 ([keuze en akkoord](https://github.com/ceferonl/srdp-hhs-demo/issues/236#issuecomment-8006632729)).

## Route

```text
laptop ──mesh──> mesh-router ──:443──> load balancer in demo ──:30444──> node van dev ──> srdp-traefik-private ──> oauth2-proxy ──> Dagster
                 (SNAT)                10.10.15.253                      met de Traefik-pod
```

De mesh-router vervangt het bronadres door zijn eigen adres (`--snat-subnet-routes=true`, `deploy/opentofu/ovhcloud/pad-c/modules/mesh-router/templates/cloud-init.yaml.tftpl:46`).
Dev en demo delen het subnet `10.10.0.0/20` op VLAN 10, dus er is geen router tussen (ADR 0023).
De netwerkproef #265 toonde deze weg met een pod van dev als client en NodePort 30080 als doel (`docs/research/2026-12-23-netwerkproef-vrack.md`).

Alleen poort 443 gaat open.
De ACL van de mesh laat ook alleen 443 door (`deploy/opentofu/ovhcloud/pad-c/hub/headscale.tf:39-44`), dus een redirect vanaf poort 80 heeft geen nut.

## Wie mag waarbij

Stap 5 van het issue laat op de NodePort alleen verkeer van de load balancer toe.
Dat is zo niet te bouwen.
De load balancer verbindt vanaf het adres van zijn amphora, en de OVHcloud-API en de state geven dat adres niet (`docs/06-deployment.md:550-551`).
Het adres kan ook wijzigen.
Drie lagen vervangen die eis.

| Laag | Regel | Wie komt erdoor |
|---|---|---|
| Load balancer | `allowed_cidrs` op de listener, met het `/32` van de mesh-router | Alleen de mesh-router |
| NodePort | een NetworkPolicy op de pods van `srdp-traefik-private`, met het adresbereik van demo (`10.10.12.0/22`) en alleen poort `websecure` | De load balancer en hosts in dat bereik, zoals de nodes van het integratiecluster |
| Traefik | `oauth2-proxy` voor elke operator-route (`deploy/gitops/srdp/ovhcloud/traefik-private/ops-ingress.yaml:39,66`) | Iedereen die kan inloggen |

**Restrisico.**
Een node van het integratiecluster, of een andere host in het adresbereik van demo, bereikt de loginpagina van de operator-Traefik.
Zonder login komt hij niet verder.
De login controleert geen rol, want `oauth2-proxy` laat elk account door dat kan inloggen (`email-domain: "*"`, `deploy/kubernetes/srdp-chart/values.yaml:300`).
Dat alleen operators bij de read-write Dagster komen, rust dus op de mesh en de load balancer.
Wie een host in het adresbereik van demo heeft en ook een account, zoals `hr-demo`, komt er wel in.
De pods in de namespace `integration` komen ook daar niet, want hun eigen egress-regels sluiten het subnet van dev af, behalve voor Postgres.
`just padd-netcheck dev` controleert dat.

**De bron moet zichtbaar blijven.**
De NetworkPolicy werkt alleen als de node het bronadres niet vervangt.
De Service krijgt daarom `externalTrafficPolicy: Local`, net als de publieke Traefik.
Op dev zag Traefik met die instelling het adres van de amphora (uitkomst #131 in §12 van de spec van pad C).
Alleen de node met de Traefik-pod is dan gezond in de load balancer.
De andere leden staan op `ERROR`, en dat is normaal.

**Pods van dev** hebben voor Cilium een eigen identiteit, en een `ipBlock` geldt daar niet voor ([Cilium-docs](https://docs.cilium.io/en/stable/network/kubernetes/policy/)).
Zij komen dus niet op de NodePort en niet rechtstreeks bij de pod.
Of Cilium in MKS een gewone NetworkPolicy afdwingt, is nog open (§12 van de spec van pad C).
De live run meet dat.
Dwingt MKS de regel niet af, dan komt er een `CiliumNetworkPolicy` met dezelfde regel.

Er komt geen PROXY-header.
Achter de SNAT van de mesh-router is het clientadres altijd dat van de router, dus de header voegt niets toe.

## Het adres

De load balancer krijgt het vaste adres `10.10.15.253`.

`ops_lb_ip` is nu het laatste host-adres van het subnet, `10.10.15.254` (`deploy/opentofu/ovhcloud/pad-c/envs/dev/mesh.tf:24`).
De provider eist dat een vast adres in de adrespool van het subnet ligt ([provider-docs](https://github.com/ovh/terraform-provider-ovh/blob/master/docs/resources/cloud_loadbalancer.md)).
De pool van demo loopt volgens het plan van #275 van `10.10.12.2` tot en met `10.10.15.253`.
In dev wordt `ops_lb_ip` daarom `cidrhost(module.network.subnet_cidr, -3)`.

Het adres stroomt vanzelf door naar de output, de secret `srdp/srdp-chart-values` en `mesh/routes` (`pad-c/envs/dev/outputs.tf:86-89,127-136`, `main.tf:139`).
De hub leest zijn records uit `mesh/routes` (`pad-c/hub/headscale.tf:47-55`), dus zijn code verandert niet.
De route `10.10.0.0/20` dekt het adres al.

Een andere poort in demo kan `10.10.15.253` al hebben, want de pool is gedeeld met het integratiecluster.
De apply faalt dan.
De operator kiest in dat geval een vrij adres in de pool en past `ops_lb_ip` aan.

## OpenTofu

**Nieuwe root `deploy/opentofu/ovhcloud/ops-lb/envs/dev`.**
De state staat in de bucket van dev, met key `ops-lb/dev.tfstate`.
De mapvorm volgt `pad-c` en `pad-d`, zodat `_ovhcloud-tofu` en `_ovhcloud-guarded-apply` (`Justfile:738,764`) hem met één extra naam in hun lijst aankunnen.

De root staat niet in `pad-c/envs/dev`, want hij heeft het subnet van `pad-d/envs/dev` nodig, en die root leest zelf de state van pad C.
Hij staat niet in `pad-d/envs/dev`, want dan raakt een nodewissel van dev de state van het integratiecluster.

| Resource | Waarde |
|---|---|
| `ovh_cloud_loadbalancer` | project demo, `SMALL`, netwerk en subnet van demo, `ip = ops_lb_ip` |
| `ovh_cloud_loadbalancer_pool` | `TCP`, `ROUND_ROBIN`, health monitor `TCP`, met `max_retries_down = 3` |
| `ovh_cloud_loadbalancer_listener` | `TCP` op 443, `allowed_cidrs` met het `/32` van de mesh-router, `tls_versions` zoals in `pad-c/modules/public-lb/main.tf:63-64` |
| `ovh_cloud_loadbalancer_pool_member` | één per node van dev, op poort `30444` |

`max_retries_down = 3` voorkomt een blijvend verschil in het plan, zoals #246 bij de publieke load balancer zag.
De root heeft een eigen precondition die een apply stopt als `mesh_router_private_ip` ontbreekt.
Zonder dat adres zou de listener open staan voor het hele netwerk.
OpenTofu bewaart een output met waarde `null` niet in de state, dus de root leest hem met `try(..., null)`.
`ops-lb-down` werkt ook zonder mesh-router, want anders blokkeert een uitgezette router het afbreken *(eigen keuze na spec-review, r1-f6)*.

**Invoer uit de state van andere roots.**

| Bron | Output | Status |
|---|---|---|
| `pad-c/envs/dev` | `region`, `ops_lb_ip`, `mesh_router_private_ip` | bestaat (`outputs.tf:6,86,91`) |
| `pad-c/envs/dev` | `node_addresses` | nieuw, dezelfde lijst als de publieke load balancer (`main.tf:69-73`) |
| `pad-c/envs/dev` | `integration_range` | komt uit #275 |
| `pad-d/envs/dev` | `network_id`, `subnet_id` | nieuw, van het netwerk in demo uit #275 |

Het project-ID van demo komt uit `TF_VAR_integration_service_name`, de key die #275 toevoegt.

**Recepten.**

- `just ops-lb-apply dev` past een gecontroleerd plan toe, via `_ovhcloud-guarded-apply`.
- `just ops-lb-down dev` verwijdert de load balancer.
- `just padd-down dev` stopt vóór elke wijziging zolang de state `ops-lb/dev.tfstate` resources heeft. De load balancer staat op het netwerk van demo, en die run breekt dat netwerk af. De controle leest de state met het APPLY-account, want de S3-sleutel van het plan-account mag alleen bij de state van pad C en pad D (`deploy/opentofu/ovhcloud/pad-c/access/main.tf:76-104`). Zij draait alleen voor een omgeving met een root in `ops-lb/envs/`, en een ontbrekende of lege state telt als geen load balancer *(eigen keuze na spec-review, r1-f4)*. `just padc-down dev` stopt al zolang pad D resources heeft, dus die volgorde volgt vanzelf.
- `just padd-netcheck dev` zoekt de NodePort nu bij een Service van type `LoadBalancer` (`Justfile:975`). Dat wordt de Service `srdp-traefik-private`, ongeacht het type. Een ontbrekende NodePort wordt een fout zodra de namespace `traefik-private` bestaat, en blijft tot dan een overgeslagen controle. Zo blijft het recept groen voor #246, dat vóór deze live run draait, en voor stage en prod *(eigen keuze na spec-review, r1-f2)*. Het recept test ook de node waarop de Traefik-pod draait. Nu neemt het de eerste node (`Justfile:972`), en die geeft met `Local` ook zonder NetworkPolicy een time-out.

## Rechten

`pad-c/access` krijgt een aparte policy `srdp-hhs-dev-apply-ops-lb`.
Zij geeft het apply-account van dev in `srdp-hhs-demo` alleen de acties voor load balancers, listeners, pools en leden.
Zij heeft een eigen schakelaar, `TF_VAR_ops_lb_access=true` in `~/.config/srdp-hhs/ovhcloud-dev.secrets`, die standaard uit staat en ook `integration_service_name` uit #275 vraagt.
Zo gaat het recht weg zonder de rechten van het integratiecluster te raken *(eigen keuze na spec-review, r1-f3)*.

De bouwer stelt de lijst vast zoals #275 dat doet, uit de IAM-referentie van OVHcloud en de API-paden in de broncode van de provider.
Een actie zonder bron komt er niet in, en `publicCloudProject:apiovh:*` ook niet.

Het plan-account krijgt niets extra.
Er is dus geen `just ops-lb-plan`, en `ops-lb-apply` toont het plan zelf.

`just padc-access dev` zet de policy, met het tijdelijk uitgebreide account `srdp-hhs-admin-tijdelijk`.
Dat account verloopt op 2026-12-29 om 22:47 UTC.
Zetten of weghalen na die datum vraagt een nieuw akkoord van de maintainer op een admin-account.
De ADR-tabel "Access to demo" krijgt een regel voor dit recht.

## GitOps

De gedeelde map `deploy/gitops/srdp/ovhcloud/traefik-private/` blijft het ontwerp van #132 beschrijven, met een privé load balancer uit de cluster zelf.
De leaf van dev past de HelmRelease aan met één patch in `deploy/gitops/clusters/ovhcloud/dev/apps/ops/`.

| Waarde | In dev |
|---|---|
| `service.type` | `NodePort` |
| `service.annotations` | de annotatie voor de interne load balancer verdwijnt |
| `service.spec.externalTrafficPolicy` | `Local` |
| `ports.websecure.nodePort` | `30444`. De publieke Traefik heeft 30080 en 30443 (`deploy/kubernetes/srdp-chart/values.yaml:51,53`) |
| `ports.web.expose.default` | `false` |
| `extraObjects` | de NetworkPolicy uit "Wie mag waarbij", met `cidr: "{{ .Values.global.opsLbSourceCidr }}"` |
| `valuesFrom` | alleen `ops-lb-source-cidr`, met `targetPath: global.opsLbSourceCidr`. De regels voor `loadBalancerIP` en `loadBalancerSourceRanges` verdwijnen |

De key `ops-lb-source-cidr` in `srdp/srdp-chart-values` krijgt in dev de waarde van `integration_range`.
Zo staat er geen IP-adres in git.
De Traefik-chart 37.4.0 vult de waarde in bij `extraObjects`, zoals een `helm template` op 2026-12-23 liet zien.
Ontbreekt de waarde, dan is het CIDR leeg en ongeldig, dus de API-server weigert de NetworkPolicy en Flux meldt de fout.

De leaf krijgt ook `ops` in `apps/kustomization.yaml`, na de vier stappen onder "Pad C: private Traefik for operator routes" in `docs/06-deployment.md`.

## Een nodewissel

De leden van de load balancer volgen de nodes alleen bij een apply.
Na elke wijziging van de nodes van dev draait de operator twee recepten.

1. `just padc-apply dev` werkt de publieke load balancer bij, en de output `node_addresses`.
2. `just ops-lb-apply dev` werkt de leden in demo bij.

Stap 1 is nu al verplicht na een nodewissel (`docs/06-deployment.md`).
De publieke route is hersteld na stap 1, en de operator-route na stap 2.
Na een MKS-upgrade zijn alle oude nodes weg, en dan liggen beide routes plat tot die stappen.
Een nieuwe mesh-router heeft een ander adres, en vraagt dezelfde twee stappen.

## Volgorde van de live run

De code staat dan op `main`, behalve de regel `ops` in de leaf van dev.

1. Zet de kosten per maand van een load balancer `SMALL` op het issue.
2. `just padc-access dev`, met het uitgebreide admin-account. Zet het account daarna terug en toon de lijst van voor en na.
3. `just padc-apply dev`, voor `ops_lb_ip`, `node_addresses` en de nieuwe key.
4. `just padd-apply dev`, voor de nieuwe outputs. Het plan toont alleen outputs.
5. `just ops-lb-apply dev`.
6. `just padc-secrets dev`, en daarna het hub-plan. Toont dat een ander adres, dan volgt `just padc-hub-apply` met het tijdelijke hub-account, tot en met 29 december.
7. Breng een chart uit met de klassenfilters van #297. De nieuwste tag, `hhs-v0.1.0-rc.6`, bevat ze niet, en dev staat nog op rc.5 (`deploy/gitops/clusters/ovhcloud/dev/apps/srdp-values.yaml:7`).
8. Merge alleen de nieuwe chart-pin. Controleer dat de publieke Traefik en de API met de nieuwe versie draaien, en dat de argumenten van Traefik het klassenfilter `srdp-traefik` bevatten.
9. Merge daarna pas `ops` in de leaf, en draai `just padc-oidc dev`.
10. Verzamel het bewijs hieronder.

Stap 8 en 9 zijn aparte merges *(eigen keuze na spec-review, r1-f1)*.
Komt `ops` tegelijk met de pin, dan kan de publieke Traefik de read-write Dagster op internet tonen zolang de oude versie nog draait.
Flux beschermt daar niet tegen, want de HelmRelease wacht niet op de pods (`deploy/gitops/srdp/base/helmrelease.yaml:18,22`).

**Afwijking van stap 7 en 8 (2026-12-24).**
Dev houdt chart `0.1.0-rc.5`, en de patch `srdp-operator-split.yaml` in de leaf van dev zet het klassenfilter en de read-only Dagster-URL van de API.
De enige release met die filters is `platform-v0.1.0-rc.7`, en die hernoemt ook de dlt-pipelines en de ConfigMap van de API.
Het ontwerp van #356 regelt die upgrade, met maatregelen tegen dubbele rijen, en #356 wacht op dit issue.
De volgorde blijft gelijk: eerst de patch mergen en controleren, daarna pas `ops`.

De PR's met de code en met de pin hebben `Refs #236`, en de PR met `ops` en het bewijs sluit het issue.

## Bewijs

De hostnamen gebruiken `demo-platform.eu` tot de overstap in #171.

| Wat | Verwacht |
|---|---|
| `curl --resolve dagster.ops.dev.hhs.demo-platform.eu:443:<publiek LB-IP>` | 404 |
| Dagster over de mesh, na de login | de read-write UI, met een certificaat van Let's Encrypt |
| De login op `auth.dev.hhs.demo-platform.eu` | werkt |
| Een pod van dev naar `10.10.15.253:443` | time-out, door `allowed_cidrs` |
| Een pod van dev naar poort 30444 op de node met Traefik | time-out, door de NetworkPolicy |
| `just padd-netcheck dev` | groen, met de NodePort-controle erbij |
| Een node van dev vervangen, dan de twee stappen | de leden van de pool zijn gelijk aan de adressen van de nodes, en Dagster opent over de mesh met de Traefik-pod op de nieuwe node |

De twee tests vanaf een pod van dev meten elk één laag.
Slaagt de verbinding daar, dan is die laag niet dicht, ook als de login werkt.
Bij de nodewissel moet de Traefik-pod op de nieuwe node staan.
Dev heeft twee nodes, dus anders werkt de route al via de overgebleven node en bewijst de test niets *(eigen keuze na spec-review, r1-f5)*.

**Offline, per PR.**

- `tofu test` op de nieuwe root dekt het project, het adres, de poort, `allowed_cidrs`, de fout zonder mesh-router en een destroy zonder mesh-router.
- `tofu test` op `pad-c/access` dekt de letterlijke actielijst, en geen policy zonder `ops_lb_access`, terwijl de policies van #275 dan blijven staan.
- `tests/deploy/test_gitops.py` rendert de dev-variant van de Service en de NetworkPolicy. Stage en prod houden de bestaande tests, en `test_leaf_apps_without_ops` geldt daarna alleen nog voor stage en prod.
- Een test op de recepten toont dat `padd-down dev` stopt zolang de load balancer bestaat, dat de controle het APPLY-account gebruikt, en dat `padd-down stage` geen controle doet.

## Terugdraaien

1. Haal `ops` uit de leaf.
2. Draai `just ops-lb-down dev`.
3. Zet `TF_VAR_ops_lb_access` uit en draai `just padc-access dev`. Het plan toont dan alleen de verwijderde policy.

De publieke Traefik en het integratiecluster merken daar niets van.
#278 volgt dezelfde weg, en verwijdert ook de root, de recepten, de patch in de leaf en de key `ops-lb-source-cidr`.

## Documentatie

- §7 van de spec van pad C beschrijft de tijdelijke route via demo en noemt #278 als vervolg. §12 krijgt de uitkomsten van de live run.
- `docs/06-deployment.md` krijgt de route, de recepten en de extra stap na een nodewissel.
- `docs/11-operator-mesh.md` meldt dat de route in dev live is.
- ADR 0023 krijgt de regel in "Access to demo".
- `DEMO-CHANGES.md` krijgt een rij.

## Aan de bouwer

- De namen van de Terraform-lokalen, de patchvorm in Kustomize en de indeling van de tests.
- Hoe de recepten de regio en het endpoint van de state-bucket delen met `_padd-tofu` (`Justfile:819`).

## Nog te verifiëren

De live run van 2026-12-24 op dev beantwoordde deze vragen.
De uitkomsten staan ook in §12 van de spec van pad C.

- Of MKS een gewone NetworkPolicy afdwingt. Ja, dus er komt geen `CiliumNetworkPolicy`.
- Of de listener van OVHcloud `allowed_cidrs` toepast op een privé load balancer. Ja.
- Of `10.10.15.253` vrij is na de run van #246. Ja.
- Welke acties het apply-account precies nodig heeft. De 16 acties volstaan voor create en read, en voor create en delete van een lid. Een update of delete van de load balancer en de listener is niet live getest.
