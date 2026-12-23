# Subnetproef: eigen subnet voor srdp-hhs-demo op het netwerk van dev

Issue: #274.
Milestone: pad D (6).
Vervolg op: #265, notitie `docs/research/2026-12-23-netwerkproef-vrack.md`.
Datum: 2026-12-23.

## 1. Doel en reden

Het integratiecluster van dev komt in `srdp-hhs-demo`, op het netwerk `pn-1407403_10` (VLAN 10) van dev.
In #265 deelden dev en demo één subnet `10.10.0.0/20`.
De pool van dev beslaat de hele `/20` (notitie #265, regel 40), dus dev kan een adres uitdelen dat demo al gebruikt.
Dat is niet geschikt om te houden.

Het ontwerp kiest een eigen subnet voor het integratiecluster, `10.10.16.0/20` (D8-4, `docs/specs/2026-12-22-issue-104-integratiecluster-design.md:24`).
Dat CIDR staat al in de code van dev als `integration_subnet_cidr` (`deploy/opentofu/ovhcloud/pad-c/envs/dev/main.tf:23-33`), en in de toelating van de Postgres van dev als dev `postgres_allow_integration_subnet` aan heeft (`pad-c/envs/dev/main.tf:94-97`, standaard `true` in `pad-c/envs/dev/variables.tf:51-55`).
Of verkeer tussen `10.10.16.0/20` en `10.10.0.0/20` werkt, is nooit gemeten.
De spec van #104 noemt twee gateways in één privé-netwerk als nog te verifiëren (`docs/specs/2026-12-22-issue-104-integratiecluster-design.md:245`).

Deze proef meet dat met een VM van een paar euro, voordat er een betaald cluster komt (#246).
De uitkomst kiest de netwerkindeling voor #275 (de code) en #246 (het cluster).

## 2. Doelen, niet-doelen en anti-doelen

Doelen:

- Meten of een VM in `10.10.16.0/20` de Postgres en de Traefik-NodePort van dev bereikt.
- Meten of een extra poort van de demo-gateway in `10.10.0.0/20` daarbij helpt, en waar het verkeer dan stopt.
- Met `tofu plan`, zonder apply, lezen wat twee wijzigingen aan het subnet van dev doen: een kleinere `allocation_pools` en een terugroute in `host_routes`.
- Een netwerkindeling kiezen, met de reden.

Niet-doelen:

- Geen Managed Kubernetes-cluster. Dat is #246.
- Geen load balancer. Het issue vraagt er niet naar, en #265 heeft een load balancer in demo al gemeten.
- Geen wijziging van de code van dev in git. Het plan op dev draait op een tijdelijke kopie.
- #265 hoeft niet herhaalbaar te blijven met de code van na deze proef. Zijn uitvoer staat in de notitie en in git.

Anti-doelen, die de proef mislukt maken ook als hij technisch slaagt:

- Een live wijziging aan dev, ook een tijdelijke.
- Een apply op de state van dev.
- Rechten op een vRack voor de tijdelijke client. Het akkoord dekt alleen rechten in `srdp-hhs-demo` (comment van de maintainer op #274, 2026-12-23).
- Iets dat na de proef blijft draaien of geld kost.
- Demo uit de vRack van dev halen.

## 3. Randvoorwaarden

- Het subnet in demo heeft DHCP aan vanaf de eerste stage. Een VM zonder DHCP krijgt bij OVHcloud geen adres (notitie #265, regels 17 en 92-105).
- Geen publiek IP en geen floating IP op de proefresources (`tests/deploy/test_netproef.py:135-139`).
- De state blijft lokaal in `~/.config/srdp-hhs/ovhcloud-netproef.tfstate` en `~/.config/srdp-hhs/ovhcloud-netproef-access.tfstate`, mode 600 (`Justfile` `netproef-access`, `_netproef-tofu`).
- De prelude weigert het dev-project als proefproject (`Justfile`, `_netproef_prelude`, regel `if [ -z "$dev_project" ] ...`). Die weigering blijft.
- `just netproef-watch` vergelijkt dev voor en na elke stap met de nulmeting (`Justfile` `_netproef-snapshot`, `netproef-watch`). Een verschil stopt de proef, en dan volgt eerst opruimen.
- De proef draait op de Beelink, want daar staan de state, de sleutels en de kubeconfig van dev.
- Elke sleutel komt uit `~/.config/srdp-hhs/`. Geen sleutel in git, de chat, een log, het issue of de PR.

## 4. Aanpakken

| Aanpak | Wat | Afweging |
|:---|:---|:---|
| **A. De root `netproef/` ombouwen naar #274** (gekozen) | nieuwe `locals` en stages in dezelfde root, tests mee | Er blijft één root met weinig code. #265 blijft na te lezen in de notitie en in git |
| B. Een variabele `layout = "shared" \| "own"` | beide proeven in één root | Dubbele asserts en vertakkingen voor een proef die niemand herhaalt |
| C. Een nieuwe root `netproef-subnet/` | kopie van prelude, cloud-init en tests | Dubbele code die na één run blijft liggen |

De maintainer koos A in de brainstorm van 2026-12-23.

Voor het plan op dev is één manier gekozen: een recept dat `pad-c/` naar een tijdelijke map kopieert, daar een override-bestand op het subnet van dev zet en `tofu plan` draait met het PLAN-account.
Een tijdelijke edit in de worktree valt af, omdat die per ongeluk in een commit kan komen.
Een variabele met een lege standaard in de module van dev valt af, omdat die de code van dev verandert vóór #275 dat besluit.

## 5. Ontwerp

### 5.1 Toegang

De access-root `deploy/opentofu/ovhcloud/netproef/access/` houdt alleen de client `srdp-hhs-netproef` en de policy `demo_project` (`access/main.tf:10-23`).
De policies `demo_vrack`, `dev_vrack` en `dev_vrack_rollback` (`access/main.tf:26-63`) gaan eruit, met hun variabelen `demo_vrack_id`, `dev_vrack_id` en `rollback` (`access/variables.tf:6-35`).
Het recept `netproef-access` verliest zijn parameter `rollback` en de controle op `TF_VAR_*_vrack_id`.
De recepten `netproef-vrack-move` en `netproef-vrack-back` en de functies `wait_task` en `move` in de prelude gaan eruit, omdat de client geen vRack-rechten meer heeft en demo in de vRack van dev blijft.

De beschrijvingen in de access-root noemen #274.

### 5.2 Proef-root

De adressen in `netproef/main.tf:5-12` worden:

| Local | Waarde |
|:---|:---|
| `subnet_cidr` | `10.10.16.0/20` |
| `gateway_ip` | `10.10.16.1` |
| `pool` | `10.10.16.10` tot en met `10.10.16.60` |
| `link_cidr` | `10.10.0.0/20`, het subnet van dev |
| `link_gateway_ip` | `10.10.15.1`, de extra poort van de demo-gateway |
| `link_pool` | `10.10.15.10` tot en met `10.10.15.60` |

`link_pool` is dezelfde pool als in #265.

De VM krijgt geen vast adres en neemt een adres uit `pool` via DHCP *(eigen keuze na spec-review, r1-f1)*.
In #265 had de VM `10.10.15.10` voordat DHCP en de gateway kwamen, en de DHCP-poorten en de SNAT-poort kregen daarna andere adressen uit de pool (notitie #265, regels 153-158).
In deze proef staan DHCP en de gateway er vóór de VM, dus een vast adres aan het begin van de pool kan al bezet zijn.
De probe meldt zijn adres zelf in `addr=`.
`vm_ip` vervalt daarom.
`lb_vip` en `arp_targets` vervallen.

Stages, met `var.stage` 0 tot en met 3:

| Stage | Wat erbij komt | Wat het meet |
|:---|:---|:---|
| 0 | netwerk op VLAN 10 en subnet `10.10.16.0/20` met DHCP aan | dat OVHcloud een tweede subnet op het gedeelde VLAN toestaat |
| 1 | `ovh_cloud_gateway` model `S` op `10.10.16.1` | dat een tweede gateway naast die van dev werkt |
| 2 | VM `d2-2`, Ubuntu 24.04, adres uit `pool` via DHCP, geen publiek IP, en de console-gebruiker | of de VM zonder hulp de Postgres en de NodePort van dev bereikt |
| 3 | een tweede subnet `10.10.0.0/20` in het netwerk van demo, met `link_pool`, DHCP uit, gateway-IP `10.10.15.1`, en die poort op de demo-gateway | of een extra poort die alleen in demo staat de route levert |

Een lagere stage verwijdert de resources van de hogere, zoals in #265 (`netproef/variables.tf:1-10`).
Stage 3 laat de VM staan, zodat de probe na een minuut de nieuwe route meet.

De VM ligt in stage 2 en de gateway in stage 1, omdat de VM zonder gateway geen uitgaand verkeer heeft en cloud-init dan `egress=fail` meldt.

In stage 3 staat een tweede demo-poort in het subnet van dev, net als in #265.
De IPAM van dev weet niets van die poort, dus dev kan `10.10.15.1` of een adres uit `link_pool` uitdelen zolang stage 3 staat.
Dat risico is gelijk aan #265 en duurt alleen zolang stage 3 staat.

### 5.3 Probe

De cloud-init in `netproef/cloud-init.yaml.tftpl` houdt de regel `NETPROEF` met `addr`, `pg`, `pgtls`, `traefik` en `egress` (regels 9-16).
`lb=` vervalt.
Er komt geen veld bij *(eigen keuze na spec-review, r1-f2)*.
Een ping naar `10.10.15.1` zou de router van demo zelf beantwoorden, ook als er geen pakket op VLAN 10 komt, dus zo'n veld meet de heenweg niet.
De ARP-check (`netproef-arp`, regels 17-27 en de bijbehorende service) vervalt, omdat de VM geen adres meer in het subnet van dev heeft.

### 5.4 Verwachting

De router van demo heeft in stage 2 geen poort in `10.10.0.0/20`, dus de VM stuurt `10.10.0.19` naar zijn standaardroute en de gateway stuurt het via SNAT naar buiten.
Verwacht in stage 2 is `pg=fail` en `traefik=fail`.

In stage 3 kent de router van demo `10.10.0.0/20`, dus de heenweg werkt waarschijnlijk.
Het antwoord van de Postgres en van de node van dev gaat naar hun eigen gateway `10.10.0.1`.
De router van dev kent `10.10.16.0/20` niet.
Verwacht in stage 3 is daarom `pg=fail` en `traefik=fail`.
De probe kan een fail in stage 3 niet toewijzen aan de heenweg of de terugweg.
De notitie meldt dat als niet gemeten.
Een `ok` in stage 3 weerlegt die verwachting, en is dan de belangrijkste uitkomst.

De IP-restricties van de Postgres van dev worden apart gelezen met de plan-client van dev, zodat een `pg=fail` door de toelating te onderscheiden is van een `pg=fail` door de route.

### 5.5 Plan op dev

Een nieuw recept `netproef-dev-plan` doet het volgende:

1. Het kopieert `deploy/opentofu/ovhcloud/pad-c/` naar een map uit `mktemp -d`, met een `trap` die de map verwijdert.
2. Het draait `tofu plan -lock=false` op `envs/dev` van die kopie, met de sleutels van het PLAN-account en de backend van dev, zoals `_ovhcloud-tofu` dat doet (`Justfile:673-692`).
   Het plan schrijft niets, en zonder lock blijft er geen lock op de state van dev achter als de run hard stopt *(eigen keuze na spec-review, r1-f6)*.
3. Het draait vier plannen, elk met `-out` in de tijdelijke map:
   - `base`: zonder override, als nulmeting van de drift op dev;
   - `pool`: met een override die `allocation_pools = [{ start = "10.10.0.2", end = "10.10.11.254" }]` zet op `ovh_cloud_network_private_vrack_subnet.this` (`pad-c/modules/network/main.tf:19-27`);
   - `route`: met een override die `host_routes = [{ destination = "10.10.16.0/20", next_hop = "10.10.15.1" }]` op hetzelfde subnet zet;
   - `both`: met `pool` en `route` samen in één override.
4. Per plan toont het met `tofu show -json` alleen de wijzigingen op `module.network.*`, met de acties (`update`, `delete/create`) en de `replace_paths`.

Het plan `both` is de wijziging die #275 echt zou maken.
De terugroute wijst naar `10.10.15.1`, en dat adres ligt in de huidige pool van dev, dus een terugroute zonder kleinere pool houdt het conflict uit §5.2.
Twee losse plannen die elk in place zijn, bewijzen niet dat de combinatie in place is.

Het override-bestand heet `zz_netproef_override.tf` en staat in `modules/network/` van de tijdelijke kopie.
Een override in `envs/dev` kan een resource binnen een module niet wijzigen.
De pool loopt tot `10.10.11.254`, zodat `10.10.12.0` tot en met `10.10.15.254` vrij komt voor demo in de terugvaloptie.
De bekende adressen van dev (`10.10.0.19`, `10.10.1.195`, `10.10.1.199`, `10.10.3.152`, `10.10.3.200`, notitie #265, regels 42-50) liggen in die pool, en de gateway `10.10.0.1` ligt ervoor.
Die lijst is niet volledig, want hij mist de DHCP-poorten en de poorten van Octavia.
De notitie leest daarom eerst alle poorten van het subnet van dev met de plan-client, en noemt het vrije bereik pas als daar geen poort in ligt *(eigen keuze na spec-review, r1-f4)*.

Het recept doet nooit een apply.
Een plan dat `delete` of `replace` laat zien op het subnet van dev, betekent een herbouw van dev, en dat is de uitkomst die de notitie meldt.

`host_routes` gaan via DHCP naar de instances van het subnet.
De nodes van dev krijgen ze dus pas na een DHCP-renew, en de managed Postgres waarschijnlijk nooit.
Het plan meet daarom wat de terugroute in de code kost, en bewijst niet dat de Postgres terug kan antwoorden.

### 5.6 Keuze

De notitie kiest op basis van de metingen:

| Uitkomst | Keuze |
|:---|:---|
| `pg=ok` en `traefik=ok` in stage 2 of 3 | eigen subnet `10.10.16.0/20`, met wat stage 3 nodig had |
| `pg=fail` of `traefik=fail` in stage 3 | terugvaloptie: één subnet `10.10.0.0/20` met gescheiden pools, als `pool` een update in place is. De notitie noemt wat een eigen subnet nog zou vragen: een statische route op de router van dev, het plan `both`, en een meting die heenweg en terugweg scheidt |
| `pool` vraagt een vervanging | de notitie meldt dat elke gescheiden indeling een herbouw van dev vraagt, en legt de keuze voor aan de maintainer |

Het integratiecluster heeft de Postgres van dev nodig, voor de lezersrol van `ods` en de database `uc3` (D8-3 en D8-14, `docs/specs/2026-12-22-issue-104-integratiecluster-design.md:23`, `:34`).
Het koppelt ook via de API op de Traefik van dev (`docs/specs/2026-12-22-issue-104-integratiecluster-design.md:14`).
Een eigen subnet telt daarom alleen als `pg=ok` en `traefik=ok` allebei gemeten zijn, en elke andere combinatie leidt tot de terugvaloptie *(eigen keuze na spec-review, r1-f5)*.
Een terugroute via `host_routes` bereikt alleen de nodes van dev, en `ovh_cloud_gateway` in provider 2.27 heeft geen argument voor een statische route op de router.
Een route op de router van dev buiten OpenTofu om zou een live wijziging aan dev zijn, en valt buiten deze proef.

### 5.7 Volgorde van de live run

1. `just netproef-access`.
2. `just netproef-baseline`.
3. Lees de IP-restricties van de Postgres van dev.
4. `just netproef-apply 0`, `1`, `2` en `3`, met na elke stap `just netproef-watch`.
   Weigert de API in stage 0 het netwerk op VLAN 10 omdat de client geen vRack-recht heeft, dan stopt de run.
   De maintainer beslist dan over een leesrecht `vrack:apiovh:get` op de vRack van dev, want dat valt buiten het akkoord.
5. Na stage 2 en na stage 3 twee keer `just netproef-log`, met een minuut ertussen.
6. `just netproef-dev-plan`.
7. `just netproef-destroy`, `just netproef-access-destroy` en een laatste `just netproef-watch`.
8. Controleer met de API van demo dat er geen instances, netwerken en gateways meer zijn.

Geeft `netproef-watch` een verschil, dan stopt de run en volgt meteen stap 7.

### 5.8 Notitie en comment

De notitie `docs/research/2026-12-23-subnetproef.md` volgt de indeling van de notitie van #265: samenvatting, opzet, toestand vooraf, resultaten per stap, plan op dev, toestand na, wat niet gemeten, keuze en opruimen.
Ze noemt de versies (OpenTofu, provider `ovh/ovh`, image), de uitvoer per stage en per plan, en wat werkt, wat een omweg vraagt en wat faalt.
Ze toont de nodes van dev voor en na de proef, met `Ready` en hun adres.

Na het opruimen komt een comment op #274 met wat blijft draaien en de kosten per maand.

### 5.9 Tests

- `netproef/tests/netproef.tftest.hcl` volgt de nieuwe stages: DHCP aan in stage 0, de gateway in stage 1, de VM zonder vast adres in stage 2, het tweede subnet en de tweede poort in stage 3, stage 4 geweigerd, en `link_gateway_ip` binnen `link_cidr` en buiten `link_pool`.
- `netproef/access/tests/access.tftest.hcl` toetst dat de access-root alleen de policy `demo_project` heeft, op alleen de URN van demo.
- `tests/deploy/test_netproef.py` verliest `test_dev_vrack_policy_cannot_detach`, `test_demo_vrack_policy_can_move_demo`, `test_each_vrack_policy_has_one_vrack` en `test_rollback_policy_is_detach_only` (regels 66-73 en 83-96), en krijgt een test dat de access-root geen `vrack:` actie bevat *(eigen keuze na spec-review, r1-f3)*.
- `test_demo_project_policy_is_demo_only` (regels 76-80) blijft.
- `test_policies_bind_only_netproef_client` (regels 101-106) verwacht één identiteit.
- `test_vrack_back_refuses_dev_project` (regels 109-121) wordt een test die `netproef-apply 0` met gelijke project-ID's laat weigeren met exitcode 1, want dat is de enige test van de weigering in de prelude.
- Het aantal in `test_netproef_tofu_tests_pass` (regels 142-149) volgt de nieuwe runs.
- Een test leest het recept `netproef-dev-plan` met `just --show` en toetst drie dingen: er staat geen `apply` in, er staat een `cp -r` naar de map uit `mktemp -d` in, en elke `tofu`-aanroep heeft `-chdir` naar die map *(eigen keuze na spec-review, r1-f7)*.

### 5.10 Documentatie

`DEMO-CHANGES.md` (regels 82-84) noemt de wijziging van de proef en de nieuwe notitie.

## 6. Aan de bouwer

- Of de tweede poort in stage 3 komt via een tweede element in `subnet_ids` van `ovh_cloud_gateway` of via `ovh_cloud_project_gateway_interface`. Kies de variant die `tofu plan` als update in place toont. De keuze is aan de bouwer.
- Hoe de IP-restricties van de Postgres van dev gelezen worden, met de plan-client van dev uit `ovhcloud-dev.secrets`.
- De exacte uitvoer van het recept `netproef-dev-plan`, zolang de acties en `replace_paths` per resource erin staan.
