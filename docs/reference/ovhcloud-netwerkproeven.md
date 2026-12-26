# Netwerkproeven op OVHcloud: dev en demo in één vRack

Twee proeven op OVHcloud hebben gemeten of een tweede Public Cloud-project via de vRack van dev hetzelfde netwerk kan delen.
Dit document bewaart de metingen, de gekozen netwerkindeling en de valkuilen.
[ADR 0023](../adr/0023-dev-integration-cluster-in-demo-project.md) legt vast waarom het integratiecluster van dev in het demo-project draait.

## Uitkomst

Demo kan het VLAN van dev delen zonder dat dev er in de proef hinder van had.
Een eigen subnet voor demo bereikte de Traefik van dev niet.
Dev en demo delen daarom één subnet `/20` met gescheiden adrespools.

| | Proef 1 ([#265](https://github.com/ceferonl/polder/issues/265)) | Proef 2 ([#274](https://github.com/ceferonl/polder/issues/274)) |
|---|---|---|
| Vraag | Kan demo het subnet van dev delen? | Kan demo een eigen subnet op hetzelfde VLAN gebruiken? |
| Datum | 23 december 2026, 15:51 tot 16:42 UTC | 23 december 2026, 18:08 tot 18:21 UTC |
| Regio | `RBX-A` | `RBX-A` |
| Versies | niet in het verslag | OpenTofu 1.13.13, provider `ovh/ovh` 2.27.0, image Ubuntu 24.04 |
| Resources in demo | VM `d2-2`, load balancer `SMALL`, gateway `S`, VLAN 10 | VM `d2-2`, gateway `S`, VLAN 10 |

In beide proeven had de VM geen publiek IP-adres en stond SSH uit.
De proefresources bleven privé, omdat het account een eigen security group weigert (zie `security_groups_enabled` in `lakehouse/hub/mesh.tf`).
De VM schreef regels `NETPROEF` met de testuitkomsten naar zijn seriële console, en `just netproef-log` las die.
`just netproef-watch` vergeleek na elke stap de nodes, pods, instances, load balancers en gateway van dev met een nulmeting.
Na beide proeven waren de nodes van dev `Ready` met hetzelfde adres en waren alle proefresources verwijderd.

## Proef 1: één gedeeld subnet

Demo ging uit zijn eigen vRack en in de vRack van dev.
Dat duurde vijf minuten en veranderde niets aan dev.
Het netwerk van demo op VLAN 10 kreeg dezelfde netwerk-ID als dat van dev.
Demo kreeg hetzelfde CIDR als dev, met een eigen gateway-adres en een eigen kleine adrespool.

| Meting vanuit demo | Uitkomst |
|---|---|
| TCP en TLS naar de managed Postgres van dev | werkt, met het certificaat van die Postgres |
| NodePort van de publieke Traefik van dev | werkt, Traefik antwoordt met 404 op een onbekende host |
| Load balancer in demo met een node van dev als lid | `ACTIVE` en gezond, ook zonder gateway in demo |
| Gateway in demo op hetzelfde VLAN | werkt, de VM ging naar buiten met een eigen uitgaand IP-adres |
| Uitgaand verkeer van dev na de komst van die gateway | ging nog steeds via de gateway van dev |
| DHCP in demo naast de DHCP van dev | liep 30 minuten zonder wijziging aan de nodes van dev |
| Herstart van de VM | de VM kreeg van de DHCP van demo hetzelfde adres |

### Een vast adres zonder DHCP werkt niet

Een VM met een vast adres in een subnet zonder DHCP krijgt bij OVHcloud geen adres.
De VM had alleen een IPv6-link-local-adres, want cloud-init bereikt zonder DHCP de metadata niet.
`ovh_cloud_instance` heeft geen argument voor een config drive en de OVHcloud-API kent er geen.
Via de OpenStack-CLI lukte het ook niet met de rol `compute_operator`.
`openstack port create --fixed-ip` gaf een 403 op `create_port:fixed_ips:ip_address`.
`openstack server create` eindigde in `Error` zonder `fault`, met en zonder config drive.
Een ruimere rol is niet geprobeerd.

## Proef 2: een eigen subnet

Demo kreeg een eigen subnet `/20` op VLAN 10, naast het subnet van dev.
De proefclient had geen recht op een vRack en kon toch het netwerk op VLAN 10 maken.

| Stap | Uitkomst |
|---|---|
| Tweede subnet met DHCP | toegestaan, de VM kreeg een adres uit de eigen pool |
| Tweede gateway | toegestaan, de VM ging via die gateway naar buiten |
| VM naar de Traefik en de Postgres van dev | geen antwoord |
| Extra poort van de demo-gateway in het subnet van dev | update ter plekke van de gateway, nog steeds geen antwoord |

De Traefik van dev was in geen enkele stap bereikbaar, ook niet met de extra poort.
De verwachte oorzaak is dat de node van dev zijn antwoord naar zijn eigen gateway stuurt, die het tweede subnet niet kent.
Dat is niet gemeten.

De meting naar Postgres zegt niets over de route, want de toelating voor het tweede subnet ontbrak op de Postgres van dat moment.
Een ontbrekende toelating en een ontbrekende route geven hetzelfde beeld.

### Plan op de state van dev

`just netproef-dev-plan` plant varianten van het subnet van dev op een tijdelijke kopie van `lakehouse/`, zonder apply en zonder lock.
Een kleinere `allocation_pools`, een route in `host_routes` en beide samen waren elk een update ter plekke van alleen het subnet.
Volgens het plan vroeg geen variant een herbouw van dev.

## Keuze

Een eigen subnet telde alleen als de Postgres en de Traefik van dev allebei bereikbaar waren.
Het integratiecluster heeft de Postgres nodig voor de lezersrol van `ods` en de database `uc3`, en het koppelt via de Traefik van dev aan de API.
De Traefik was niet bereikbaar, dus de keuze is één gedeeld subnet met gescheiden adrespools.

De indeling staat in de code, in `deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf` en `outputs.tf`.

| Project | Adrespool | Gateway |
|---|---|---|
| dev | de onderste drie kwart van het subnet | het eerste adres van het subnet |
| demo (`integration_pool`) | het bovenste kwart, een `/22` | het eerste adres van dat kwart |

Het vaste adres van de private operations-load-balancer (`ops_lb_ip`) is het laatste adres van de pool van demo.
De provider eist dat het adres van de load balancer in demo binnen de pool ligt (`lakehouse/envs/dev/mesh.tf`).
`deploy/opentofu/ovhcloud/integration/envs/dev/main.tf` maakt het subnet van demo met deze waarden.

De kleinere pool van dev staat live.
Hij kwam er met de herbouw van dev voor [#230](https://github.com/ceferonl/polder/issues/230), zoals een [comment op #246](https://github.com/ceferonl/polder/issues/246#issuecomment-8025926767) vastlegt.
Het [runbook van pad D](../06-deployment.md#pad-d-integration-cluster-per-environment) beschrijft de volgorde van de apply.

Een eigen subnet vraagt nog drie dingen:

- Dev heeft naar verwachting een route naar dat subnet nodig.
  `ovh_cloud_gateway` in provider 2.27 heeft geen argument voor een route op de router.
  Een route in `host_routes` bereikt de instances via DHCP, dus de nodes krijgen haar pas bij een nieuwe lease en de managed Postgres waarschijnlijk nooit.
- De Postgres van dev moet het tweede subnet toelaten.
- Een meting moet de heenweg en de terugweg apart tonen.

Voor stage en prod reserveert de code nog een eigen subnet voor het integratiecluster (`integration_subnet_cidr` in `lakehouse/envs/<env>/main.tf`).
De proeven gebruikten twee projecten.
Of twee subnetten binnen één project wel routeren, staat open in [ADR 0022](../adr/0022-integratiecluster-per-omgeving.md).

### Valkuilen

- De pool van dev besloeg eerst het hele subnet, dus de IPAM van dev kon elk adres van demo ook uitdelen.
  De IPAM van dev kent de poorten van demo niet.
- Een kleinere pool verplaatst geen poort die al een adres heeft.
- De OVHcloud-API heeft geen route die alle poorten van een subnet opsomt.
  De managed Postgres stond niet in de lijst en zijn adres kwam uit de DNS in een pod van dev.
- DHCP-poorten, de SNAT-poort van de gateway en de load balancer nemen zelf adressen uit de pool.
  Een vast adres voor een VM kan daardoor al bezet zijn.
- Een ping vanuit demo naar de poort van de demo-gateway zou de router van demo zelf beantwoorden, dus die ping meet de weg over het VLAN niet.
- De IP-restrictie van de Postgres van dev stond bij twee lezingen op `CREATING`, terwijl dev de Postgres wel bereikte.
  De oorzaak is niet onderzocht.
- De code van de tweede proef staat nog in `deploy/opentofu/ovhcloud/netproef/`.
  Stage 3 zet daar een poort en een pool in het bereik dat nu van het integratiecluster is.
  Pas het adresplan aan voordat je de proef opnieuw draait.
  De recepten die in de eerste proef de vRack verhuisden, bestaan niet meer.
- Een project naar een andere vRack verhuizen vraagt de rechten `cloudProject/detach` op de oude en `cloudProject/attach` op de nieuwe vRack.
  De weg terug voor demo ([#277](https://github.com/ceferonl/polder/issues/277)) vraagt daarom tijdelijke rechten op beide vRacks.

## Niet gemeten

Een Managed Kubernetes-cluster in demo viel buiten beide proeven.
De live run van [#246](https://github.com/ceferonl/polder/issues/246) heeft dat later gemeten, zie [ADR 0022](../adr/0022-integratiecluster-per-omgeving.md).

De volgende punten hebben de proeven niet gemeten:

- Of een nieuwe node van dev het juiste adres krijgt terwijl de DHCP van demo in hetzelfde subnet draait.
  In proef 1 is er in de 30 minuten geen node bij gekomen en is geen DHCPDISCOVER van een nieuwe node afgedwongen.
- Of het verkeer vanuit het tweede subnet op de heenweg of op de terugweg strandde.
- Of een filter op de nodes van dev verkeer uit het tweede subnet weigert, los van de route.
- Of de Postgres vanuit een tweede subnet werkt als de toelating er wel staat.
- Of de managed Postgres de `host_routes` van het subnet overneemt.
- Welke DHCP-, SNAT- en Octavia-poorten dev in zijn subnet heeft.
- Of OVHcloud een kleinere `allocation_pools` als update ter plekke accepteert.
  De pool kwam er met een herbouw.
