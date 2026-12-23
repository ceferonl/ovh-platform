# Subnetproef: eigen subnet voor srdp-hhs-demo op het netwerk van dev

Issue: #274.
Spec: `docs/specs/2026-12-23-issue-274-subnetproef-design.md`.
Vervolg op: #265, notitie [netwerkproef](2026-12-23-netwerkproef-vrack.md).
Datum: 2026-12-23, live op OVHcloud, regio `RBX-A`, van 18:08 tot 18:21 UTC.
Doel: meten of een VM in een eigen subnet `10.10.16.0/20` in `srdp-hhs-demo` de Postgres en de Traefik van dev bereikt, en een netwerkindeling kiezen voor het integratiecluster.

## Samenvatting

OVHcloud staat een tweede subnet met een eigen gateway op VLAN 10 toe, naast het subnet en de gateway van dev.
Een VM in `10.10.16.0/20` krijgt een adres via DHCP en komt via de gateway van demo op internet.
Die VM bereikt de Traefik van dev niet, ook niet met een extra poort van de demo-gateway in het subnet van dev.
De Postgres van dev was ook niet bereikbaar, maar die meting zegt niets over de route.
De Postgres laat `10.10.16.0/20` op dit moment niet toe, hoewel de code van dev dat wel vraagt.

`tofu plan` toont een kleinere `allocation_pools` op het subnet van dev als een update in place, zonder herbouw van dev.

De keuze is één subnet `10.10.0.0/20` met gescheiden adrespools.

| Uitkomst | Wat |
|:---|:---|
| Werkt | tweede subnet en tweede gateway op VLAN 10, DHCP in dat subnet, uitgaand verkeer via de gateway van demo, een tweede poort op de demo-gateway als update in place |
| Vraagt een omweg | gescheiden pools in één subnet, met een kleinere pool voor dev |
| Faalt | verkeer van `10.10.16.0/20` naar de NodePort van dev, met en zonder extra poort in demo |

## Opzet

| Onderdeel | Waarde |
|:---|:---|
| Code | `deploy/opentofu/ovhcloud/netproef/` en `deploy/opentofu/ovhcloud/netproef/access/`, recepten `netproef-*` in de `Justfile` |
| Versies | OpenTofu 1.13.13, provider `ovh/ovh` 2.27.0, image `Ubuntu 24.04` |
| Account | tijdelijke OAuth2-client `srdp-hhs-netproef`, met één policy op alleen `srdp-hhs-demo` en zonder rechten op een vRack |
| Subnet van demo | `10.10.16.0/20`, DHCP aan, gateway `10.10.16.1`, pool `10.10.16.10` tot en met `10.10.16.60` |
| Gateway | model `S` op `10.10.16.1` |
| VM | `d2-2`, adres via DHCP, geen publiek IP, SSH uit |
| Extra poort (stage 3) | `10.10.15.1` in `10.10.0.0/20`, op de gateway van demo, DHCP uit, pool `10.10.15.10` tot en met `10.10.15.60` |

De VM schrijft regels `NETPROEF` naar zijn seriële console.
`just netproef-log` leest die regels.
`just netproef-watch` vergelijkt dev met de nulmeting, en liep na elke stage.

## Toestand vooraf

Nulmeting van dev om 18:08 UTC:

```text
node default-l9dmt-n9m4b   True   10.10.1.199
node default-l9dmt-tf4db   True   10.10.3.152
srdp_not_running 0
instance default-l9dmt-n9m4b ACTIVE 10.10.1.199 gw=10.10.0.1
instance default-l9dmt-tf4db ACTIVE 10.10.3.152 gw=10.10.0.1
lb srdp-hhs-dev-public 10.10.1.195 degraded
gateway srdp-hhs-dev active 159.173.140.248
```

De kolom `True` is de status `Ready` van de node.
De load balancer van dev stond al vóór de proef op `degraded`, net als in #265.

`just netproef-dev-read` leest dev met de plan-client:

```text
pg_restriction 10.10.0.0/20 CREATING
pg_endpoint postgresql-c1448cc6-o66a1fc54.database.cloud.ovh.net:20184
subnet 10.10.0.0/20 gw=10.10.0.1 pools=10.10.0.2-10.10.15.254
address 10.10.0.1 gateway srdp-hhs-dev
address 10.10.3.200 gateway srdp-hhs-dev
address 10.10.1.195 lb srdp-hhs-dev-public
address 10.10.1.199 instance default-l9dmt-n9m4b
address 10.10.3.152 instance default-l9dmt-tf4db
```

De restrictie voor `10.10.16.0/20` ontbreekt.
De code vraagt haar wel, via `postgres_allow_integration_subnet` in `pad-c/envs/dev`.
Een `tofu plan` op dev na de proef, zonder apply, toont haar als wachtende update in place op de Postgres.
De apply hoort bij stap 2 van #246.
Dit corrigeert het advies in de notitie van #265, dat zegt dat het subnet al in de toelating staat.
De restrictie voor `10.10.0.0/20` stond bij twee lezingen op `CREATING`, terwijl dev de Postgres wel bereikte.
De oorzaak van die status is niet onderzocht.
De proef heeft hier niets aan veranderd.

De lijst met adressen is niet volledig, want de OVHcloud-API heeft geen route die alle poorten van een subnet opsomt.
De Postgres op `10.10.0.19` staat er bijvoorbeeld niet in.
Dat adres komt uit de DNS in een pod van dev.

Een controle vanuit een bestaande pod van dev, om 18:09 en om 18:18 UTC, toont dat beide doelen werkten:

```text
postgres 10.10.0.19
pg ok
traefik 404
```

Traefik antwoordt met 404 op een request zonder bekende host, dus 404 betekent dat Traefik bereikbaar is.

## Resultaten per stap

### Netwerk en subnet (stage 0)

`Apply complete! Resources: 2 added, 0 changed, 0 destroyed.`
De client had geen recht op de vRack nodig om een netwerk op VLAN 10 te maken.

### Gateway (stage 1)

`Apply complete! Resources: 1 added, 0 changed, 0 destroyed.`
De gateway van demo kreeg het externe adres `91.134.68.214`, naast `159.173.140.248` van dev.

### VM zonder hulp (stage 2)

```text
NETPROEF ts=2026-12-23T18:14:44Z addr=10.10.16.51 pg=fail pgtls=fail traefik=fail egress=91.134.68.214
NETPROEF ts=2026-12-23T18:16:17Z addr=10.10.16.51 pg=fail pgtls=fail traefik=fail egress=91.134.68.214
```

- `addr=10.10.16.51`: DHCP van demo geeft een adres uit de eigen pool.
- `egress=91.134.68.214`: de VM gaat via de gateway van demo naar buiten.
- `traefik=fail`: `10.10.1.199:30080` antwoordt niet.
- `pg=fail`: `10.10.0.19:20184` antwoordt niet. De ontbrekende restrictie geeft hetzelfde beeld als een ontbrekende route.

### Extra poort in demo (stage 3)

`tofu plan` toonde vooraf `1 to add, 1 to change, 0 to destroy`, met de gateway als `updated in-place`.
De apply gaf `Apply complete! Resources: 1 added, 1 changed, 0 destroyed.`
De gateway had daarna status `ACTIVE`, met beide subnetten in `current_state`.

De extra poort `10.10.15.1` staat in het project `srdp-hhs-demo`.
Hij hielp niet:

```text
NETPROEF ts=2026-12-23T18:17:37Z addr=10.10.16.51 pg=fail pgtls=fail traefik=fail egress=91.134.68.214
NETPROEF ts=2026-12-23T18:19:07Z addr=10.10.16.51 pg=fail pgtls=fail traefik=fail egress=91.134.68.214
```

Dat past bij de verwachting uit de spec.
De router van demo kent `10.10.0.0/20` nu, maar de node van dev stuurt zijn antwoord naar zijn eigen gateway `10.10.0.1`, en die kent `10.10.16.0/20` niet.

## Plan op dev

`just netproef-dev-plan` plant vier varianten van het subnet van dev op een tijdelijke kopie van `pad-c/`, met het plan-account, zonder lock en zonder apply:

```text
== base
no change on module.network
== pool
module.network.ovh_cloud_network_private_vrack_subnet.this update replace_paths=[]
== route
module.network.ovh_cloud_network_private_vrack_subnet.this update replace_paths=[]
== both
module.network.ovh_cloud_network_private_vrack_subnet.this update replace_paths=[]
```

- `base` is dev zonder wijziging. Er is geen drift op het netwerk.
- `pool` zet `allocation_pools` op `10.10.0.2` tot en met `10.10.11.254`.
- `route` zet in `host_routes` een route naar `10.10.16.0/20` via `10.10.15.1`.
- `both` doet beide.

Elke variant is een update in place van alleen het subnet.
Geen variant vraagt volgens het plan een vervanging, dus geen variant vraagt volgens het plan een herbouw van dev.

Het recept toont alleen `module.network`, dus een verschil op de Postgres staat niet in deze uitvoer.

## Toestand na de proef

Nodes van dev om 18:21 UTC, na het opruimen:

```text
NAME                  STATUS   VERSION    INTERNAL-IP
default-l9dmt-n9m4b   Ready    v1.35.11   10.10.1.199
default-l9dmt-tf4db   Ready    v1.35.11   10.10.3.152
```

`just netproef-watch` gaf na elke stage en na het opruimen `dev unchanged, srdp pods not running: 0 (baseline 0)`.

## Wat de proef niet meet

- Of een fail in stage 3 in de heenweg of in de terugweg zit. De probe ziet alleen dat er geen antwoord komt.
- Of een filter op de nodes van dev verkeer uit `10.10.16.0/20` weigert, los van de route.
- Of de Postgres vanuit `10.10.16.0/20` werkt als de restrictie er wel staat.
- Of de managed Postgres `host_routes` van het subnet overneemt. De nodes van dev krijgen die pas bij een nieuwe DHCP-lease.
- Welke DHCP-, SNAT- en Octavia-poorten dev in zijn subnet heeft.
- Of een nieuwe node van dev het juiste adres krijgt terwijl de DHCP van demo in hetzelfde subnet draait. Ook in #265 kwam er geen node bij.
- Of OVHcloud de update in place van `allocation_pools` accepteert. Het plan toont de bedoeling van de provider, en er was geen apply op dev.

## Keuze

Het integratiecluster krijgt één gedeeld subnet `10.10.0.0/20` met gescheiden adrespools.

Een eigen subnet telt alleen als de Postgres en de Traefik van dev allebei bereikbaar zijn (spec §5.6).
De Traefik was dat in geen enkele stage, dus een extra poort in demo is niet genoeg.
Een gedeeld subnet werkte in #265 wel, voor beide doelen, en het belangrijkste nadeel van toen was de overlap van de pools.
Volgens `tofu plan` verdwijnt die overlap met een update in place op dev, maar die update is nog niet toegepast.

De indeling voor #275:

| Project | Pool | Gateway |
|:---|:---|:---|
| dev | `10.10.0.2` tot en met `10.10.11.254` | `10.10.0.1` |
| demo | binnen `10.10.12.0` tot en met `10.10.15.253` | een adres in dat bereik buiten de pool, zoals `10.10.15.1` in #265 |

Vijf punten horen bij die indeling:

1. De bekende adressen van dev liggen onder `10.10.4.0`. In het bereik van demo ligt geen bekende poort. Dat bewijst niet dat het bereik vrij is, want niet elke poort van dev is leesbaar.
2. Het bereik van demo eindigt op `10.10.15.253`, want dev reserveert `10.10.15.254` als `ops_lb_ip` (`pad-c/envs/dev/mesh.tf`).
3. De kleinere pool van dev moet live staan vóór demo adressen gebruikt. Een kleinere pool verplaatst geen poort die al een adres heeft.
4. De restrictie `10.10.0.0/20` op de Postgres dekt demo al, dus de ontbrekende restrictie voor `10.10.16.0/20` houdt deze indeling niet tegen.
5. `pad-c/modules/network/variables.tf` weigert een `integration_subnet_cidr` die `subnet_cidr` overlapt. Het gedeelde subnet kan dus niet via die variabele, en #275 geeft pad D een andere bron voor het CIDR en de pool.

Een eigen subnet vraagt nog drie dingen:

- een route naar `10.10.16.0/20` op de router van dev, waar `ovh_cloud_gateway` in provider 2.27 geen argument voor heeft, of `host_routes` op het subnet van dev samen met de kleinere pool (het plan `both`);
- de restrictie voor `10.10.16.0/20` op de Postgres van dev;
- een meting die de heenweg en de terugweg scheidt.

## Opruimen

- `just netproef-destroy` om 18:19 UTC: `Destroy complete! Resources: 6 destroyed.`
- `just netproef-empty` om 18:20 en 18:21 UTC: twee keer `srdp-hhs-demo is empty`. Het recept zoekt instances, netwerken, gateways, load balancers en de console-gebruiker.
- `just netproef-access-destroy`: `Destroy complete! Resources: 2 destroyed.` De sleutels `NETPROEF_CLIENT_*` zijn uit `~/.config/srdp-hhs/ovhcloud-netproef.secrets` verwijderd.
- Demo blijft in de vRack van dev.
- Er blijft niets draaien. De kosten per maand na de proef zijn 0 euro.
