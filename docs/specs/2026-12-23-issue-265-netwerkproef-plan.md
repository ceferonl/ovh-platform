# Netwerkproef dev en demo in één vRack: implementatieplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Meten of het project `srdp-hhs-demo` via de vRack van `srdp-hhs-dev` dezelfde omgeving kan delen, zonder dev te hinderen.

**Architecture:** Twee kleine OpenTofu-roots met lokale state buiten de checkout.
`netproef/access` maakt met het admin-account één tijdelijke OAuth2-client met drie policies.
`netproef` maakt met die client in demo het netwerk op VLAN 10 en zet per stage één resource erbij: VM, load balancer, gateway en DHCP.
De VM heeft geen publiek IP en schrijft elke minuut één regel `NETPROEF` met alle testuitkomsten naar zijn seriële console.

**Tech Stack:** OpenTofu 1.10 (container `ghcr.io/opentofu/opentofu:1.10.7`, want `tofu` staat niet op de Beelink), provider `ovh/ovh ~> 2.27`, cloud-init op Ubuntu 24.04, `just`, `curl` en `jq`, `uvx --from python-openstackclient openstack` voor de consolelog, pytest.

**Spec:** issue #265 (ceferonl/srdp-hhs-demo).
Achtergrond: `deploy/opentofu/ovhcloud/pad-c/envs/dev/main.tf`, `deploy/opentofu/ovhcloud/pad-c/modules/network/main.tf` en `deploy/opentofu/ovhcloud/pad-c/access/main.tf`.

## Global Constraints

- Verander niets aan dev: geen resource, geen policy en geen wijziging aan de vRack-koppeling van het project `srdp-hhs-dev`.
- Het live deel begint pas na het akkoord van de maintainer op de IAM-rechten, en als #131 gesloten is of de maintainer parallel werken toestaat.
- vRack van dev: `pn-1407403`. vRack van demo vóór de proef: `pn-1407245`. Regio `RBX-A`, VLAN 10, subnet `10.10.0.0/20`.
- Begin zonder DHCP en met vaste adressen. DHCP gaat pas aan in stage 4.
- Geen publiek IP op de VM en geen floating IP op de load balancer, want de default security group laat al het inkomende verkeer toe en een eigen groep geeft 403.
- Kleinste formaten: VM `d2-2`, load balancer `SMALL`, gateway `S`.
- Elke secret staat in `~/.config/srdp-hhs/ovhcloud-netproef.secrets` (mode 600). Elke state staat in `~/.config/srdp-hhs/` (mode 600). Geen waarde komt in de chat, een commit, een log of een issue.
- Adressen die de proef live afleest (Postgres van dev, de doelnode) komen als `TF_VAR_*` uit het secrets-bestand, niet uit de repo.
- Globaal stopcriterium: een node van dev is niet meer `Ready`, krijgt een ander `INTERNAL-IP`, of het aantal pods in `srdp` dat niet `Running` of `Completed` is, stijgt ten opzichte van de nulmeting. Dan direct Task 9 (opruimen) en daarna Task 10 als demo terug moet.

## Adresplan in demo

| Wat | Adres |
|:---|:---|
| Subnet | `10.10.0.0/20`, gelijk aan dev |
| `gateway_ip` van het subnet van demo | `10.10.15.1` (dev gebruikt `10.10.0.1`) |
| Adrespool van demo (`allocation_pools`) | `10.10.15.10` tot en met `10.10.15.60` |
| VM | `10.10.15.10` |
| VIP van de load balancer | `10.10.15.20` |

De pool van dev loopt van `10.10.0.2` tot `10.10.15.254`, dus de IPAM van dev kan in theorie ook een adres uit de pool van demo uitdelen.
Bekende adressen van dev op 2026-12-23: `10.10.0.1` en `10.10.3.200` (gateway), `10.10.1.195` (VIP van `srdp-hhs-dev-public`), `10.10.1.199` en `10.10.3.152` (nodes), en `10.10.0.19` (managed Postgres, alleen zichtbaar via DNS in een pod van dev).
Poorten van dev die de OVHcloud-API niet toont, zoals DHCP-poorten en amphora's, controleert de ARP-check van de VM.

## Review Focus

- De VM krijgt zonder DHCP geen adres, omdat cloud-init zijn metadata niet bereikt. Verwacht: de consolelog toont dat binnen 10 minuten. Task 4 stopt dan en meldt het, zonder DHCP vroeg aan te zetten.
- Een adres uit de pool van demo is al bezet door een poort van dev die de API niet toont. Verwacht: de ARP-regel van de VM meldt het, en de proef stopt voordat een load balancer of gateway dat adres neemt.
- De DHCP-server van demo antwoordt op een DHCPDISCOVER van een nieuwe node van dev. Verwacht: Neutron antwoordt alleen bekende MAC-adressen. Task 7 meet dat met de nodes van dev en met een herstart van de VM.
- De load balancer van demo weigert een lid op een adres van een ander project, of wil een gateway. Verwacht: de foutmelding komt letterlijk in de notitie, en Task 5 probeert opnieuw na stage 3.
- De rollback koppelt dev per ongeluk los van zijn vRack. Verwacht: de tijdelijke client heeft standaard geen `cloudProject/detach` op `pn-1407403`, de rollback-policy staat standaard uit, en elk recept weigert het project-ID van dev. Task 1 test dat offline.

---

### Task 1: OpenTofu-roots, recepten en offline tests

**Files:**
- Create: `deploy/opentofu/ovhcloud/netproef/access/{main.tf,variables.tf,outputs.tf,versions.tf}`
- Create: `deploy/opentofu/ovhcloud/netproef/{main.tf,variables.tf,outputs.tf,versions.tf,cloud-init.yaml.tftpl}`
- Create: `deploy/opentofu/ovhcloud/netproef/tests/netproef.tftest.hcl`, `deploy/opentofu/ovhcloud/netproef/access/tests/access.tftest.hcl`
- Create: `tests/deploy/test_netproef.py`
- Modify: `Justfile` (blok "Netwerkproef (#265)" na de iceberg-recepten)
- Modify: `DEMO-CHANGES.md`

**Interfaces:**
- Produces, root `netproef/access` (admin-account, state `~/.config/srdp-hhs/ovhcloud-netproef-access.tfstate`):
  - variabelen `demo_service_name`, `dev_vrack_id` (default geen), `demo_vrack_id`.
  - `ovh_me_api_oauth2_client.netproef` met naam `srdp-hhs-netproef`, flow `CLIENT_CREDENTIALS`.
  - `ovh_iam_policy.demo_project`: resources `[project-URN van demo]`, allow `["publicCloudProject:apiovh:*"]`.
  - `ovh_iam_policy.demo_vrack`: resources `[URN van pn-1407245]`, allow `vrack:apiovh:get`, `vrack:apiovh:task/get`, `vrack:apiovh:cloudProject/get`, `vrack:apiovh:cloudProject/attach`, `vrack:apiovh:cloudProject/detach`.
  - `ovh_iam_policy.dev_vrack`: resources `[URN van pn-1407403]`, allow `vrack:apiovh:get`, `vrack:apiovh:task/get`, `vrack:apiovh:cloudProject/get`, `vrack:apiovh:cloudProject/attach`.
  - outputs `client_id`, `client_secret` (sensitive).
- Produces, root `netproef` (tijdelijke client, state `~/.config/srdp-hhs/ovhcloud-netproef.tfstate`):
  - variabele `stage` (number, 0 tot en met 4, default 0) en variabelen zonder default `service_name`, `postgres_ip`, `postgres_port`, `target_node_ip`, `traefik_host`.
  - stage 0: `ovh_cloud_network_private_vrack.netproef` (VLAN 10, `RBX-A`), `ovh_cloud_network_private_vrack_subnet.netproef` met `dhcp_enabled = var.stage >= 4`, `gateway_ip = "10.10.15.1"`, `allocation_pools = [{ start = "10.10.15.10", end = "10.10.15.60" }]`.
  - stage 1: `ovh_cloud_instance.probe` (`d2-2`, Ubuntu 24.04, één `networks`-regel met `network_id`, `subnet_id` en `ip = "10.10.15.10"`) en `ovh_cloud_project_user.console` met rol `compute_operator`.
  - stage 2: `ovh_cloud_loadbalancer.netproef` (`SMALL`, `network.ip = "10.10.15.20"`), pool `HTTP`, listener poort 80, één lid `var.target_node_ip` op poort `30080`.
  - stage 3: `ovh_cloud_gateway.netproef` (model `S`) op het subnet.
  - outputs `vm_id`, `console_user` (sensitive), `gateway_external_ip`.
- Produces, recepten in de `Justfile` (elk met `umask 077`, tofu via de container):
  - `netproef-access`: apply van `netproef/access` met `ovhcloud-admin.secrets`, schrijft `NETPROEF_CLIENT_ID` en `NETPROEF_CLIENT_SECRET` naar `ovhcloud-netproef.secrets`.
  - `netproef-baseline`: schrijft `kubectl get nodes -o wide` (naam, status, adres), de pods in `srdp` en de adressen uit de OVHcloud-API van dev naar `~/.config/srdp-hhs/netproef-baseline.txt`. Leest dev alleen met `kubeconfig-padc-dev.yaml` en de bestaande plan-client van dev.
  - `netproef-watch`: vergelijkt de huidige toestand met de nulmeting en eindigt met exitcode 1 bij een verschil.
  - `netproef-vrack-move`: koppelt demo los van `pn-1407245`, wacht tot de taak klaar is, en koppelt demo aan `pn-1407403`. Gebruikt de tijdelijke client.
  - `netproef-apply stage`: `tofu apply -var stage=<stage>`; een lagere stage ruimt de hogere resources op.
  - `netproef-log`: haalt met de console-gebruiker `openstack console log show` op en toont alleen de regels `NETPROEF`.
  - `netproef-destroy`: `tofu destroy` op `netproef`.
  - `netproef-vrack-back`: koppelt demo los van `pn-1407403` en weer aan `pn-1407245`, met de tijdelijke client na `just netproef-access rollback=true`. Elk recept stopt met exitcode 1 als het project-ID gelijk is aan `TF_VAR_service_name` uit `ovhcloud-dev.secrets`.
  - `netproef-access-destroy`: `tofu destroy` op `netproef/access`.

- [ ] **Step 1: Schrijf de falende tests**

`tests/deploy/test_netproef.py`, als platte functies met `pytestmark = pytest.mark.xdist_group("tofu")`, met de helpers `run_tofu` en `run_just` naar het voorbeeld van `tests/deploy/test_pad_c.py` en `tests/deploy/test_ovhcloud_padc_hub.py`:

```python
def test_dev_vrack_policy_cannot_detach() -> None:
    """The policy on the dev vRack allows attach and read, and no detach."""
    # parse ovh_iam_policy.dev_vrack in netproef/access/main.tf
    assert actions == {"vrack:apiovh:get", "vrack:apiovh:task/get",
                       "vrack:apiovh:cloudProject/get", "vrack:apiovh:cloudProject/attach"}

def test_demo_project_policy_is_demo_only() -> None:
    """The project policy names one resource: the project URN of demo."""

def test_no_policy_names_dev_project() -> None:
    """No resource list in netproef/access mentions the dev project."""

def test_vrack_back_refuses_dev_project() -> None:
    """netproef-vrack-back exits 1 when the project ID equals the dev ID."""
    # run the guard with a temp secrets dir and fake IDs, both equal

def test_netproef_state_is_private() -> None:
    """Both roots keep their state under ~/.config/srdp-hhs with umask 077."""

def test_netproef_has_no_public_address() -> None:
    """No floating IP, no auto_assign_public_ip and no LB ip outside the subnet."""

def test_netproef_tofu_tests_pass() -> None:
    """tofu test passes on netproef and on netproef/access."""
```

`deploy/opentofu/ovhcloud/netproef/tests/netproef.tftest.hcl` met `mock_provider "ovh"` en `command = plan`:
- run `stage_0_has_no_dhcp`: `ovh_cloud_network_private_vrack_subnet.netproef.dhcp_enabled == false`, `gateway_ip == "10.10.15.1"`, pool `10.10.15.10`–`10.10.15.60`, geen instance, load balancer of gateway.
- run `stage_1_pins_vm_address`: precies één instance, `flavor` `d2-2`, `networks[0].ip == "10.10.15.10"`, geen `auto_assign_public_ip`.
- run `stage_2_lb_targets_dev_nodeport`: VIP `10.10.15.20`, lid `var.target_node_ip`, poort `30080`.
- run `stage_3_adds_gateway`: één `ovh_cloud_gateway` met model `S`.
- run `stage_4_turns_dhcp_on`: `dhcp_enabled == true` en de pool is ongewijzigd.
- run `stage_5_is_rejected`: `expect_failures = [var.stage]`.
- run `vm_and_vip_inside_pool`: beide vaste adressen liggen in de pool en verschillen van `10.10.15.1`.

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `uv run pytest tests/deploy/test_netproef.py -v`
Expected: FAIL, omdat `deploy/opentofu/ovhcloud/netproef` niet bestaat.

- [ ] **Step 3: Schrijf de twee roots, de cloud-init en de recepten**

De cloud-init (`cloud-init.yaml.tftpl`, via `templatefile`) zet `ssh` uit, legt een systemd-timer aan die elke 60 seconden één regel naar `/dev/ttyS0` schrijft, en draait bij de start één ARP-check:

```text
NETPROEF ts=<iso> addr=<ipv4 van de vRack-interface> pg=<ok|fail> pgtls=<ok|fail> traefik=<httpcode|fail> lb=<httpcode|fail> egress=<ip|fail>
NETPROEF arp taken=<adressen uit 10.10.15.1 en 10.10.15.10-60 met een buur in `ip neigh`, behalve het eigen adres>
```

- `pg`: `timeout 5 bash -c '</dev/tcp/${postgres_ip}/${postgres_port}'`.
- `pgtls`: `openssl s_client -starttls postgres -connect ${postgres_ip}:${postgres_port}` binnen 5 seconden, `ok` bij een certificaat.
- `traefik`: `curl -s -o /dev/null -w '%%{http_code}' -m 5 -H 'Host: ${traefik_host}' http://${target_node_ip}:30080/`.
- `lb`: dezelfde `curl` naar `http://10.10.15.20/`.
- `egress`: `curl -s -m 5 https://api.ipify.org`.

`netproef-vrack-move` en `netproef-vrack-back` halen een token met `curl` op `https://www.ovh.com/auth/oauth2/token` (`grant_type=client_credentials`, `scope=all`), en roepen `DELETE /v1/vrack/<oud>/cloudProject/<project>`, `GET /v1/vrack/<oud>/task/<id>` tot 404, en `POST /v1/vrack/<nieuw>/cloudProject` aan.
Ze geven het token met `-H @-` via stdin, zodat het niet in een argumentenlijst staat.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `uv run pytest tests/deploy/test_netproef.py tests/deploy/test_compose_beelink.py -v && lighthouse imports check`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add deploy/opentofu/ovhcloud/netproef tests/deploy/test_netproef.py Justfile DEMO-CHANGES.md
git commit -m "feat(netproef): OpenTofu en recepten voor de vRack-proef (#265)"
```

**Opruimen:** geen, want deze task maakt niets live.

---

### Task 2: Tijdelijke rechten en nulmeting (issue-stap 1)

**Voorwaarde:** akkoord van de maintainer op de rechten in #265, en #131 gesloten of parallel toegestaan.

- [ ] **Step 1:** `just netproef-access`. Test: `ovhcloud-netproef.secrets` heeft mode 600 en de sleutels `NETPROEF_CLIENT_ID` en `NETPROEF_CLIENT_SECRET`.
- [ ] **Step 2:** Vul in `ovhcloud-netproef.secrets` de waarden `TF_VAR_service_name` (demo), `TF_VAR_postgres_ip`, `TF_VAR_postgres_port`, `TF_VAR_target_node_ip` (`10.10.1.199`) en `TF_VAR_traefik_host` (`auth.dev.hhs.demo-platform.eu`). Lees het Postgres-adres met `getent hosts` op de host uit de endpoint van de cluster van dev.
- [ ] **Step 3:** `just netproef-baseline`. Test: het bestand toont twee nodes `Ready` met `10.10.1.199` en `10.10.3.152`. Noteer ook de bekende toestand `degraded` van de load balancer van dev.
- [ ] **Step 4:** Noteer in de notitie de vRack van beide projecten (`GET /v1/vrack/<pn>/cloudProject`) en alle bekende adressen van dev.

**Stopcriterium:** een node is vóór de proef al niet `Ready`, of een adres uit het adresplan staat al in de lijst van dev. Dan geen live stap; meld het op #265.
**Opruimen bij stop:** `just netproef-access-destroy`.

---

### Task 3: Demo naar de vRack van dev, netwerk zonder DHCP (issue-stap 2 en 3)

- [ ] **Step 1:** `just netproef-vrack-move`. Test: `GET /v1/vrack/pn-1407403/cloudProject` toont dev en demo, en `GET /v1/vrack/pn-1407245/cloudProject` is leeg.
- [ ] **Step 2:** `just netproef-watch`. Expected: exitcode 0.
- [ ] **Step 3:** `just netproef-apply 0`. Test: de OVHcloud-API van demo toont het netwerk `pn-1407403_10` en een subnet met `dhcpEnabled: false`, gateway `10.10.15.1` en de pool `10.10.15.10`–`10.10.15.60`.
- [ ] **Step 4:** `just netproef-watch`. Expected: exitcode 0.

**Stopcriterium:** het koppelen faalt, of `netproef-watch` geeft exitcode 1.
**Opruimen bij stop:** `just netproef-destroy`, dan Task 10.

---

### Task 4: VM met vast adres en Postgres-test (issue-stap 4)

- [ ] **Step 1:** `just netproef-apply 1`.
- [ ] **Step 2:** Wacht tot 10 minuten en draai `just netproef-log`. Expected: een regel `NETPROEF arp taken=` zonder adressen, en regels met `addr=10.10.15.10`.
- [ ] **Step 3:** Expected: `pg=ok` en `pgtls=ok`, en `traefik=` met een HTTP-code van Traefik.
- [ ] **Step 4:** `just netproef-watch`. Expected: exitcode 0.
- [ ] **Step 5:** Kopieer de regels `NETPROEF` naar de notitie.

**Stopcriterium:** geen regel `NETPROEF` na 10 minuten, of een adres in `arp taken`, of `netproef-watch` geeft exitcode 1.
Bij `pg=fail` meet de proef verder en noteert het resultaat, want de volgende tests hangen er niet van af.
**Opruimen bij stop:** `just netproef-apply 0`. Bij een bezet adres of een fout van watch ook `just netproef-destroy` en Task 10.

---

### Task 5: Load balancer in demo naar de NodePort van dev (issue-stap 5)

- [ ] **Step 1:** `just netproef-apply 2`. Expected: de load balancer wordt `ACTIVE`. Bij een fout noteer je de foutmelding letterlijk en probeer je deze stap opnieuw na Task 6.
- [ ] **Step 2:** `just netproef-log`. Expected: `lb=` toont dezelfde HTTP-code als `traefik=`.
- [ ] **Step 3:** `just netproef-watch`. Expected: exitcode 0.

**Stopcriterium:** `netproef-watch` geeft exitcode 1, of de load balancer van dev verandert van status.
**Opruimen bij stop:** `just netproef-apply 1`.

---

### Task 6: Gateway in demo met een eigen adres (issue-stap 6)

- [ ] **Step 1:** `just netproef-apply 3`. Expected: de gateway staat op `10.10.15.1` en zijn tweede poort ligt in de pool van demo.
- [ ] **Step 2:** `just netproef-log`. Expected: `egress=` is gelijk aan output `gateway_external_ip`, en verschilt van het externe IP van de gateway van dev.
- [ ] **Step 3:** `just netproef-watch`. Expected: exitcode 0, en de nodes van dev gaan nog steeds via `10.10.0.1` naar buiten (`gatewayIp` in de instance-lijst van dev ongewijzigd).

**Stopcriterium:** `netproef-watch` geeft exitcode 1, of het egress-IP van dev verandert.
**Opruimen bij stop:** `just netproef-apply 2`.

---

### Task 7: DHCP aan met alleen de pool van demo (issue-stap 7)

- [ ] **Step 1:** `just netproef-apply 4`. Test: het subnet van demo toont `dhcpEnabled: true` en dezelfde pool.
- [ ] **Step 2:** Herstart de VM via de OVHcloud-API (`reboot-instance`, soft). Expected: `just netproef-log` toont daarna weer `addr=10.10.15.10`.
- [ ] **Step 3:** Draai `just netproef-watch` elke 5 minuten, 30 minuten lang. Expected: elke keer exitcode 0.
- [ ] **Step 4:** Noteer `kubectl get nodes -o wide` in de notitie.

**Stopcriterium:** `netproef-watch` geeft één keer exitcode 1.
**Opruimen bij stop:** direct `just netproef-destroy`, dan Task 10.

---

### Task 8: Notitie en advies

**Files:**
- Create: `docs/research/2026-12-23-netwerkproef-vrack.md`

- [ ] **Step 1:** Schrijf per test (Postgres, load balancer, gateway en DHCP) de uitvoer of de foutmelding, de nodes van dev vóór en na, en de vRack-toestand.
- [ ] **Step 2:** Sluit af met een advies: het integratiecluster in demo, of een namespace op het cluster van dev. Noem ook dat de pool van dev de hele `/20` beslaat en wat dat voor een blijvende opzet vraagt.
- [ ] **Step 3:** Commit, push en open de PR met `/lighthouse-write-pr` (`Refs #265`).

---

### Task 9: Opruimen (issue-stap 8)

- [ ] **Step 1:** `just netproef-destroy`. Test: de API van demo toont geen instance, load balancer, gateway, netwerk of OpenStack-gebruiker.
- [ ] **Step 2:** `just netproef-access-destroy`. Test: `srdp-hhs-netproef` staat niet meer in de OAuth2-clients en de drie policies zijn weg.
- [ ] **Step 3:** `just netproef-watch`. Expected: exitcode 0.
- [ ] **Step 4:** Zet in de notitie wat weg is, in welke vRack demo staat, en wat blijft draaien (verwacht: niets, dus 0 euro per maand).

### Task 10: Demo terug naar de eigen vRack (alleen als de proef mislukt)

Het admin-account `srdp-hhs-admin-tijdelijk` heeft geen `detach` op `pn-1407403` en geen `attach` op `pn-1407245`.
De rollback loopt daarom via de policy `srdp-hhs-netproef-vrack-dev-rollback`, met alleen `vrack:apiovh:cloudProject/detach` op `pn-1407403`.
Die policy vraagt een nieuw akkoord van de maintainer op #265.

- [ ] **Step 0:** Vraag het akkoord, en draai daarna `just netproef-access rollback=true`.
- [ ] **Step 1:** `just netproef-vrack-back`. Test: `pn-1407245` toont demo, en `pn-1407403` toont alleen dev.
- [ ] **Step 2:** `just netproef-watch`. Expected: exitcode 0.
- [ ] **Step 3:** `just netproef-access-destroy`.

### Task 11: Comments

- [ ] **Step 1:** Comment op #246 en #236 met een verwijzing naar de notitie en het advies.
- [ ] **Step 2:** Comment op #265 met wat blijft draaien en de kosten per maand.
