# Netwerkproef: srdp-hhs-dev en srdp-hhs-demo in één vRack

Issue: #265.
Plan: `docs/specs/2026-12-23-issue-265-netwerkproef-plan.md`.
Datum: 2026-12-23, live op OVHcloud, regio `RBX-A`.
Doel: meten of het lege project `srdp-hhs-demo` via de vRack van `srdp-hhs-dev` hetzelfde netwerk kan delen, zonder dev te hinderen.

## Samenvatting

De proef is geslaagd.
Na de verhuizing naar `pn-1407403` deelt demo het netwerk `pn-1407403_10` (VLAN 10) met dev.
Vanuit demo zijn de Postgres van dev en de NodePort van de publieke Traefik van dev bereikbaar.
Een load balancer en een gateway in demo werken op hetzelfde VLAN, elk met een adres uit de eigen pool van demo.
DHCP in demo liep 30 minuten naast de DHCP van dev, en de nodes van dev bleven `Ready` met hun eigen adres.

Eén stap uit het plan lukte niet.
Een VM met een vast adres zonder DHCP krijgt bij OVHcloud geen adres, want cloud-init bereikt zonder DHCP de metadata niet en de OVHcloud-API kent geen config drive.
De tests van de VM liepen daarom pas na stage 4, met DHCP aan.

## Opzet

| Onderdeel | Waarde |
|:---|:---|
| Code | `deploy/opentofu/ovhcloud/netproef/` en `deploy/opentofu/ovhcloud/netproef/access/`, recepten `netproef-*` in de `Justfile` |
| Account | tijdelijke OAuth2-client `srdp-hhs-netproef` met drie policies, zie de comment op #265 |
| Subnet van demo | `10.10.0.0/20`, gateway `10.10.15.1`, pool `10.10.15.10` tot en met `10.10.15.60` |
| VM | `d2-2`, Ubuntu 24.04, `10.10.15.10`, geen publiek IP, SSH uit |
| Load balancer | `SMALL`, VIP `10.10.15.20`, geen floating IP, één lid `10.10.1.199:30080` |
| Gateway | model `S` op `10.10.15.1` |

De VM schrijft elke minuut een regel `NETPROEF` naar zijn seriële console.
`just netproef-log` leest die regels met een OpenStack-gebruiker van demo met de rol `compute_operator`.
`just netproef-watch` vergelijkt de nodes, de ongezonde pods in `srdp`, de instances, de load balancer en de gateway van dev met de nulmeting.

## Toestand vooraf

vRack van dev: `pn-1407403`, met alleen `srdp-hhs-dev`.
vRack van demo: `pn-1407245`, met alleen `srdp-hhs-demo`.

Subnet van dev: `10.10.0.0/20`, DHCP aan, gateway `10.10.0.1`, pool `10.10.0.2` tot en met `10.10.15.254`.
De pool van dev beslaat dus de hele `/20`, ook de pool die demo in deze proef gebruikte.

Bekende adressen van dev:

| Adres | Wat |
|:---|:---|
| `10.10.0.1`, `10.10.3.200` | gateway `srdp-hhs-dev` |
| `10.10.0.19` | managed Postgres, alleen te vinden via DNS in een pod van dev |
| `10.10.1.195` | VIP van `srdp-hhs-dev-public` |
| `10.10.1.199`, `10.10.3.152` | nodes |

Nulmeting van dev om 15:50 UTC, vlak voor de verhuizing:

```text
node default-l9dmt-n9m4b   True   10.10.1.199
node default-l9dmt-tf4db   True   10.10.3.152
srdp_not_running 0
instance default-l9dmt-n9m4b ACTIVE 10.10.1.199 gw=10.10.0.1
instance default-l9dmt-tf4db ACTIVE 10.10.3.152 gw=10.10.0.1
lb srdp-hhs-dev-public 10.10.1.195 degraded
gateway srdp-hhs-dev active 159.173.140.248
```

De load balancer van dev stond al vóór de proef op `degraded`.

## Resultaten per stap

### Verhuizing naar de vRack van dev

`just netproef-vrack-move` liep van 15:51 tot 15:56 UTC:

```text
pn-1407245: []
pn-1407403: ["srdp-hhs-dev","srdp-hhs-demo"]
```

`netproef-watch` gaf daarna `dev unchanged`.

### Netwerk zonder DHCP (stage 0)

Het netwerk van demo kreeg dezelfde ID als dat van dev, met een eigen OpenStack-ID:

```text
{"id":"pn-1407403_10","name":"srdp-hhs-netproef","vlanId":10,"regions":[{"region":"RBX-A","status":"ACTIVE",...}]}
{"cidr":"10.10.0.0/20","ipPools":[{"start":"10.10.15.10","end":"10.10.15.60","dhcp":false,...}],"gatewayIp":"10.10.15.1","dhcpEnabled":false}
```

### VM met een vast adres zonder DHCP (stage 1)

De VM startte, maar `ens3` kreeg alleen een IPv6-link-local-adres:

```text
cloud-init[594]: Cloud-init v. 26.1-0ubuntu1~24.04.1 running 'init-local' at Wed, 23 Dec 2026 15:58:25 +0000. Up 6.12 seconds.
cloud-init[594]: 2026-12-23 15:58:56,039 - log_util.py[WARNING]:
ci-info: |  ens3  | True | fe80::f816:3eff:fe4b:29a1/64 |     .     |  link | fa:16:3e:4b:29:a1 |
```

Zonder adres haalt cloud-init de user_data niet op, dus er kwam geen regel `NETPROEF`.
`ovh_cloud_instance` heeft geen argument voor een config drive.
Een tweede probe via de OpenStack-CLI met `--config-drive true` lukte niet:

- `openstack port create --fixed-ip ...` gaf `ForbiddenException: 403 ... rule:create_port:fixed_ips:ip_address ... is disallowed by policy` voor de rol `compute_operator`.
- `openstack server create` faalde in `conductor_schedule_and_build_instances` met `Error`, met en zonder config drive, en zonder `fault` voor deze rol.

Een ruimere OpenStack-rol voor de console-gebruiker is niet geprobeerd, omdat dat buiten de goedgekeurde opzet valt.

### Load balancer in demo naar de NodePort van dev (stage 2)

De load balancer werd `ACTIVE` zonder gateway in demo, en zijn lid op de node van dev werd gezond:

```text
{"name":"srdp-hhs-netproef","operatingStatus":"online","provisioningStatus":"active","vipAddress":"10.10.15.20","floatingIp":null}
```

Een request vanuit een bestaande pod van dev gaf via de load balancer van demo hetzelfde antwoord van Traefik als direct op de node:

```text
2026-12-23T16:09:48Z direct http://10.10.1.199:30080/ 404
2026-12-23T16:09:48Z lb http://10.10.15.20/ 404
```

Na de start van de VM in stage 4 gaf de VM zelf ook `lb=404`.

### Gateway in demo (stage 3)

De gateway kreeg `10.10.15.1` en een tweede poort uit de pool van demo:

```text
{"name":"srdp-hhs-netproef","status":"active","interfaces":[{"ip":"10.10.15.1",...},{"ip":"10.10.15.28",...}],"externalInformation":{"ips":[{"ip":"159.173.140.58"}],"snatEnabled":true},"model":"s"}
```

Een pod van dev ging daarna nog steeds via de gateway van dev naar buiten, drie keer `159.173.140.248`.
De VM van demo ging via de gateway van demo naar buiten, met `egress=159.173.140.58`.

### DHCP aan met alleen de pool van demo (stage 4)

`dhcp_enabled` ging om 16:11 UTC aan, met dezelfde pool.
De VM is daarna vervangen, zodat hij met DHCP opstartte:

```text
NETPROEF ts=2026-12-23T16:12:58Z addr=10.10.15.10 pg=ok pgtls=ok traefik=404 lb=404 egress=159.173.140.58
NETPROEF arp ts=2026-12-23T16:13:34Z self=10.10.15.10 taken=10.10.15.1,10.10.15.11,10.10.15.12,10.10.15.20,10.10.15.28,10.10.15.33,10.10.15.51
```

- `pg=ok`: TCP naar `10.10.0.19:20184`.
- `pgtls=ok`: `openssl s_client -starttls postgres` kreeg het certificaat van de Postgres van dev.
- `traefik=404` en `lb=404`: Traefik van dev antwoordt direct en via de load balancer van demo.
- `egress=159.173.140.58`: de VM gaat via de gateway van demo naar buiten.

Elk bezet adres uit de ARP-check hoort bij een poort van demo:

```text
10.10.15.1  network:router_interface_distributed
10.10.15.10 compute:nova
10.10.15.11 network:dhcp
10.10.15.12 network:dhcp
10.10.15.20 Octavia
10.10.15.28 network:router_centralized_snat
10.10.15.33 compute:nova
10.10.15.51 compute:nova
```

Na een soft reboot om 16:15 UTC kreeg de VM weer `10.10.15.10` van de DHCP van demo, en alle tests bleven `ok`.

`netproef-watch` liep in stage 4 zeven keer, elke 5 minuten van 16:11 tot 16:41 UTC, en gaf elke keer exitcode 0.
De laatste regels van de VM, om 16:40 en 16:41 UTC, waren gelijk aan de eerste:

```text
NETPROEF ts=2026-12-23T16:41:39Z addr=10.10.15.10 pg=ok pgtls=ok traefik=404 lb=404 egress=159.173.140.58
```

## Toestand na de proef

Nameting van dev om 16:42 UTC, gelijk aan de nulmeting:

```text
node default-l9dmt-n9m4b   True   10.10.1.199
node default-l9dmt-tf4db   True   10.10.3.152
srdp_not_running 0
instance default-l9dmt-n9m4b ACTIVE 10.10.1.199 gw=10.10.0.1
instance default-l9dmt-tf4db ACTIVE 10.10.3.152 gw=10.10.0.1
lb srdp-hhs-dev-public 10.10.1.195 degraded
gateway srdp-hhs-dev active 159.173.140.248
```

Flux op dev volgde tijdens de proef de branch van #131. Er kwam geen uitrol, want het aantal ongezonde pods bleef 0.

## Wat de proef niet meet

- Een Managed Kubernetes-cluster in demo valt buiten deze proef.
- De proef dwong geen DHCPDISCOVER van een nieuwe node van dev af. Er kwam in de 30 minuten geen node bij.
- De IPAM van dev weet niets van de poorten van demo. Dev kan elk adres uit `10.10.15.10` tot en met `10.10.15.60` uitdelen, want de pool van dev beslaat de hele `/20`.

## Advies

Het integratiecluster (#246) en de tweede Traefik (#236) kunnen technisch in demo, op het netwerk van dev.
Dat lost het tekort aan gateways en load balancers in dev op (#264), want demo heeft een eigen quotum.
Voor een blijvende opzet zijn drie dingen nodig:

1. **Gescheiden adresruimte.** Geef demo een eigen subnet op VLAN 10, zoals het gereserveerde `integration_subnet_cidr` `10.10.16.0/20` uit `pad-c/envs/dev`. Dan delen dev en demo geen adrespool meer. Dat subnet staat al in de toelating van de Postgres van dev via `postgres_allow_integration_subnet`. De routering tussen `10.10.0.0/20` en `10.10.16.0/20` op hetzelfde VLAN is in deze proef niet gemeten. Dev en demo hebben in deze opzet elk een eigen router (de gateway), en elke router heeft alleen een poort op het subnet van zijn eigen project. Routering tussen de twee subnetten werkt daarom waarschijnlijk niet vanzelf, en vraagt eerst een eigen proef. De terugval is één subnet `10.10.0.0/20` met gescheiden adrespools. Eén gedeeld subnet werkte in deze proef, maar de pool van dev overlapte toen nog die van demo. Dev krijgt daarom via `allocation_pools` een kleinere pool.
2. **Een proef met Managed Kubernetes in demo.** De nodes van MKS gebruiken DHCP, en deze proef liet zien dat DHCP van demo naast die van dev werkt. Een cluster zelf is niet getest.
3. **Een besluit over D8-1.** Wie rechten heeft in demo, zit op het netwerk van dev. Dat wijkt af van D8-1 en van §3.1 van de spec van pad C, en hoort in een ADR.

Een namespace op het cluster van dev blijft eenvoudiger en raakt geen netwerkgrens.
Die route heeft wel gateways en load balancers in dev nodig, en die wachten op OVHcloud (#264).
Mijn advies is daarom het integratiecluster in demo, onder de drie voorwaarden hierboven.

## Opruimen

- `just netproef-destroy` om 16:42 UTC: `Destroy complete! Resources: 9 destroyed.` Daarna toonde de API van demo geen instances, netwerken, load balancers of gateways.
- `just netproef-access-destroy`: `Destroy complete! Resources: 4 destroyed.` Daarna bestond geen policy met een naam die begint met `srdp-hhs-netproef`, en geen OAuth2-client `srdp-hhs-netproef`. De sleutels `NETPROEF_CLIENT_*` zijn uit `~/.config/srdp-hhs/ovhcloud-netproef.secrets` verwijderd.
- `just netproef-watch` gaf daarna `dev unchanged`.
- De proef slaagde, dus demo blijft in de vRack van dev, zoals #265 vraagt: `pn-1407403` bevat `srdp-hhs-dev` en `srdp-hhs-demo`, en `pn-1407245` is leeg.
- Er blijft niets draaien. De kosten per maand na de proef zijn 0 euro.

De state van beide roots staat in `~/.config/srdp-hhs/ovhcloud-netproef.tfstate` en `~/.config/srdp-hhs/ovhcloud-netproef-access.tfstate` (mode 600), allebei leeg.
