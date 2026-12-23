# Ontwerp: sleutelscheiding op de Atlantis-VM's (#254)

Issue: #254 (milestone Pad C).
Basis: de Atlantis-code van #133 op PR #256, en §4.3, §5.3, C5 en C19 van `docs/specs/2026-12-22-pad-c-ovhcloud-productie-design.md`, hieronder "de spec van pad C".
Deze branch staat op de branch van #256, want die PR is nog open.

## Doel en reden

Atlantis draait tijdens `plan` code uit de PR, zoals een `data "external"`, een provider of een module.
In #133 draait die code als gebruiker `atlantis`, en die gebruiker kan alle geheimen op zijn VM lezen.
Daardoor gelden twee beloftes van de spec van pad C niet.

- C5 scheidt de plan-sleutel van de apply-sleutel, maar `plan` kan de apply-sleutel lezen.
- §5.3 zegt dat de server van `nonprod` geen sleutel van prod heeft. De pem van de agent-App `srdp-hhs-agent` staat wel op die server, en die App staat op de allowlist van prod.

De route is een supply-chain-aanval of prompt-injectie in een PR van de agent.
Een buitenstaander komt niet zo ver, want `team_authz` houdt ook autoplan tegen voor wie niet op de allowlist staat.

De maintainer koos op 2026-12-23 richting 3 van het issue, dus beide maatregelen samen.
Elke maatregel dicht een ander gat, en de ene vangt de andere niet op.

## Hoe het nu werkt (PR #256)

- `padc-tofu` leest `/etc/atlantis/env/<env>.secrets`, met de PLAN- en de APPLY-sleutel in één bestand (`hub/templates/padc-tofu.sh.tftpl:26-44`).
- Dat bestand is mode 0600 en eigendom van `atlantis` (`hub/atlantis.tf:162`).
- Beide servers krijgen dezelfde pem `github-app-srdp-hhs-agent.pem`, als `/etc/atlantis/github-app.pem` met eigenaar `atlantis` (`hub/atlantis.tf:111`, `:352-353`).
- `var.github_app` is één object met `app_id` en `installation_id` voor beide servers (`hub/atlantis.tf:25-32`).
- De plan-workflow heeft een tweede stap `tofu show "$PLANFILE"`, en die draait als `atlantis` (`hub/templates/atlantis-repos.yaml.tftpl:30`). `tofu show` start de providers uit de PR, dus ook die stap draait PR-code.
- `atlantis.service` zet `NoNewPrivileges=true` (`hub/templates/atlantis-cloud-init.yaml.tftpl:48`). Daarmee werkt `sudo` niet vanuit Atlantis.

Paden zonder map staan onder `deploy/opentofu/ovhcloud/pad-c/`.

## Approaches

Drie manieren om de PR-code van de geheimen te scheiden zijn bekeken.

1. **Eigen gebruiker, gedeelde checkout.** De plan- en apply-gebruiker krijgen via een groep lees- en schrijfrecht op de checkout van Atlantis. Dat is het eenvoudigst. De PR-code kan dan wel een git-hook in `.git/hooks` zetten, en die draait bij de volgende git-actie als `atlantis`. Ook `.git/config` of `.git-credentials` kan een token bevatten. Dit laat dus een route naar de pem open.
2. **Eigen gebruiker, bron via een pipe.** Atlantis stuurt alleen de map `pad-c/` als tar naar de gebruiker, zonder `.git`. De gebruiker pakt die uit in een eigen map en leest niets van `atlantis`. Dit vraagt een klein script aan elke kant.
3. **Een aparte VM per account.** Dit geeft de sterkste grens, maar kost twee VM's extra per server en een tweede pad voor de planbestanden.

De maintainer koos aanpak 2.

## Ontwerp

### 1. Een eigen GitHub App per server

- Elke Atlantis-server krijgt een eigen App, `srdp-hhs-atlantis-nonprod` en `srdp-hhs-atlantis-prod`.
- De pem van de agent-App verlaat de machine van de operator niet meer. Geen enkele provisioner leest `github-app-srdp-hhs-agent.pem` nog.
- De pem van een server staat in `~/.config/srdp-hhs/github-app-srdp-hhs-atlantis-<server>.pem` (mode 600). De provisioner van die server kopieert alleen zijn eigen pem.
- `var.github_app` wordt `var.github_apps`, een map met per server `app_id` en `installation_id`. Een server zonder vermelding laat de apply falen met een precondition.
- De Apps van Atlantis staan niet op `var.atlantis_command_users`. Een App van Atlantis kan dus geen commando geven aan een van beide servers.
- De rechten van de App zijn de kleinste set die Atlantis v0.50.0 nodig heeft voor plan, apply, statussen en reacties. `Contents` is alleen lezen. Daardoor kan de App geen branch pushen en geen PR mergen. `Administration` en `Workflows` krijgen geen schrijfrecht.
- Elke App heeft een eigen webhook-URL en een eigen webhook-secret, naar `https://atlantis.<zone>/events` van zijn server. Een repo-webhook per server is dan niet meer nodig.
- Omdat de agent en Atlantis nu elk een eigen account hebben, vervalt de regel uit §5.3 over commando's van het eigen account van Atlantis.

### 2. Een plan- en een apply-gebruiker per omgeving

Elke omgeving van een server krijgt twee systeemgebruikers zonder shell: `padc-<env>-plan` en `padc-<env>-apply`.
Op `nonprod` zijn dat er vier, op `prod` twee.
Met één plan- en één apply-gebruiker per server zou de apply-code van dev de apply-sleutels van stage kunnen lezen.

De bestanden per omgeving staan in `/etc/padc/<env>/`.

| Bestand | Mode | Eigenaar | Inhoud |
|---|---|---|---|
| `/etc/padc/<env>/` | 0750 | `root:padc-<env>` | map |
| `plan.secrets` | 0600 | `padc-<env>-plan` | de regels `OVH_PLAN_*` en `PADC_PLAN_*` |
| `apply.secrets` | 0600 | `padc-<env>-apply` | de regels `OVH_APPLY_*` en `PADC_APPLY_*` |
| `backend.hcl` | 0640 | `root:padc-<env>` | de backend-config |

De groep `padc-<env>` bevat alleen de twee gebruikers van die omgeving.
`atlantis` zit in geen enkele `padc-`-groep.

De operator houdt `~/.config/srdp-hhs/ovhcloud-<env>.secrets` met beide accounts, zoals nu.
De provisioner kopieert het bestand naar `/tmp` en splitst het op de VM als root, op het voorvoegsel `PLAN` of `APPLY`.
Een regel mag met `export ` beginnen.
De splitsing faalt als een van de twee helften leeg is, en het bestand in `/tmp` gaat altijd weg.

De map `/etc/atlantis/env` vervalt.
De pem, `atlantis.env` en `.git-credentials` blijven alleen leesbaar voor `atlantis`.

### 3. `padc-run` en `padc-tofu`

Er komen twee scripts, elk aan één kant van de grens.

`padc-run <env> <plan|apply>` draait als `atlantis` en leest geen geheim.

- Het controleert `REPO_REL_DIR` tegen `deploy/opentofu/ovhcloud/pad-c/envs/<env>`, zoals `padc-tofu` nu doet (`hub/templates/padc-tofu.sh.tftpl:22-25`).
- Het maakt een tar van de map `deploy/opentofu/ovhcloud/pad-c/` van de checkout, zonder `.git`, `.terraform` en planbestanden. Bij apply komt het planbestand `$PLANFILE` erbij.
- Het stuurt de tar op stdin naar `sudo -n -u padc-<env>-<account> /usr/local/bin/padc-tofu <env> <account>`.
- Bij plan ontvangt het op stdout een tar met het planbestand en één samenvattingsregel. Het schrijft het planbestand naar `$PLANFILE` en drukt de samenvatting af.

`padc-tofu <env> <plan|apply>` draait als de gebruiker van die omgeving en dat account.

- Het pakt de tar uit in een nieuwe map onder de eigen home-map, met `umask 077`.
- Het laadt alleen `/etc/padc/<env>/<account>.secrets` en zet `OVH_*` en `AWS_*` zoals nu (`hub/templates/padc-tofu.sh.tftpl:45-48`).
- `TF_DATA_DIR` en `TF_PLUGIN_CACHE_DIR` liggen in de eigen home-map. De plan-gebruiker kan daardoor de providers van de apply-gebruiker niet vervangen.
- Bij plan draait het `init`, `plan -out` en `show`, en het schrijft het planbestand en de samenvatting als tar naar stdout. Alle andere uitvoer gaat naar stderr.
- Bij apply draait het `init` en `apply` op het meegestuurde planbestand.
- De map gaat na afloop weg, ook bij een fout.

De workflows in `hub/templates/atlantis-repos.yaml.tftpl` roepen alleen `padc-run` aan.
Geen stap roept nog `tofu` direct aan als `atlantis`.
De stap met `padc-run` houdt `output: hide`.

### 4. sudo

`/etc/sudoers.d/padc` staat per omgeving en account precies één opdracht toe, met vaste argumenten.

```text
Defaults!/usr/local/bin/padc-tofu env_reset
atlantis ALL=(padc-dev-plan) NOPASSWD: /usr/local/bin/padc-tofu dev plan
atlantis ALL=(padc-dev-apply) NOPASSWD: /usr/local/bin/padc-tofu dev apply
```

- `env_reset` staat expliciet aan, zodat geen variabele van Atlantis of de PR de grens over gaat. Geen regel zet `SETENV`.
- Het bestand is mode 0440, eigendom van `root`, en `visudo -cf` keurt het goed voordat het op zijn plek komt.
- `padc-tofu` is mode 0755 en eigendom van `root`, zodat geen van de gebruikers het kan wijzigen.
- `NoNewPrivileges=true` gaat uit `atlantis.service`, want anders weigert `sudo`. `ProtectSystem=full` en `PrivateTmp=true` blijven.

### 5. De grens die daarna geldt

| Wie | Leest | Leest niet |
|---|---|---|
| `atlantis` (Atlantis zelf) | de pem van zijn eigen App, `atlantis.env`, `.git-credentials`, de checkout | elk `plan.secrets`, `apply.secrets` en `backend.hcl` |
| `padc-<env>-plan` (PR-code tijdens plan) | `plan.secrets` en `backend.hcl` van `<env>` | de pem, `atlantis.env`, `.git-credentials`, de checkout, elk `apply.secrets`, de bestanden van een andere omgeving |
| `padc-<env>-apply` (PR-code tijdens apply) | `apply.secrets` en `backend.hcl` van `<env>` | de pem, `atlantis.env`, `.git-credentials`, de checkout, de bestanden van een andere omgeving |

Wat blijft:

- Apply-code leest de apply-sleutel van haar eigen omgeving. Dat hoort bij apply.
- Het plan-account kan de S3-sleutel van de state-gebruiker lezen en dus de state schrijven (§4.3 van de spec van pad C, besluit 3a op #124). Deze afwijking blijft bestaan.
- Wie het proces `atlantis` overneemt, kan via sudo een apply starten in de omgevingen van die server. Een lek in Atlantis zelf blijft dus net zo zwaar als nu.
- Een gelekte pem van de nonprod-App geeft reacties en statussen op de repo, en geen commando aan prod.

## Wijzigingen in de documentatie

- De spec van pad C, §5.3: de bullet over de App, de bullet over de sleutels en de verwijzing naar #254 beschrijven de grens hierboven.
- De spec van pad C, §4.3: de zin over de sleutels op de VM noemt `/etc/padc/<env>/` en de twee gebruikers.
- De spec van pad C, C5 en C19: C5 meldt dat de splitsing op de VM standhoudt, en C19 meldt dat de pem van de agent de machine van de operator niet verlaat.
- `docs/adr/0021-ovhcloud-production-deployment.md`: C5 en C19 volgen de spec.
- `docs/06-deployment.md:369`: de bestanden heten `github-app-srdp-hhs-atlantis-{nonprod,prod}.pem`, en de variabele heet `TF_VAR_github_apps`.
- `DEMO-CHANGES.md`: de twee nieuwe pem-bestanden en de vervallen repo-webhooks.

## Testen

`hub/tests/atlantis.tftest.hcl` toetst de gerenderde config offline.
De runs `atlantis_server_flags`, `atlantis_workflows_per_server`, `atlantis_env_files_per_server` en `atlantis_vm_paths_match` gaan mee met de nieuwe paden. De laatste toetst ook de installatie-opdrachten (`:576-579`).

Nieuwe runs:

- elke server leest alleen de pem van zijn eigen App, en geen provisioner noemt `github-app-srdp-hhs-agent.pem`;
- `var.github_apps` zonder een server laat de apply falen;
- de sudoers-regels zijn precies één per omgeving en account, met vaste argumenten, `env_reset` en geen `SETENV`;
- `plan.secrets` en `apply.secrets` hebben de eigenaar en mode uit de tabel, en `atlantis` zit in geen `padc-`-groep;
- de pem, `atlantis.env` en `.git-credentials` hebben als enige eigenaar `atlantis`;
- geen workflow-stap roept `tofu` aan buiten `padc-run`;
- `atlantis.service` bevat geen `NoNewPrivileges`.

Een pytest in `tests/deploy/` draait de gerenderde `padc-run` en `padc-tofu` met een nep-`tofu` en een nep-`sudo`.
Die toont dat de tar geen `.git` bevat, dat `padc-tofu` alleen het bestand van zijn eigen account laadt, en dat het planbestand heen en terug gaat.

De offline tests tonen de config, en geen echte bestandsrechten op een VM.
#237 toont live dat `sudo -u padc-dev-plan cat /etc/padc/dev/apply.secrets` en het lezen van de pem als `padc-dev-plan` falen.

## Gevolgen voor #237

- #237 maakt de twee Apps aan en installeert ze op de repo, met webhook-URL en secret per App.
- #237 maakt geen repo-webhooks meer aan.
- #237 voegt de live controle van de grens toe aan zijn bewijs.
- Een verplichte check in branch protection die van Atlantis komt, is vastgezet op de App van de server die hem zet. Anders kan de nonprod-App een status van prod nadoen.

## Wat aan de bouwer is

- De exacte rechtenlijst van de Apps, binnen de regels van ontwerp 1.
- Het formaat van de tar op stdout van `padc-tofu`, zolang alleen het planbestand en de samenvatting erin zitten.
- Of `backend.hcl` geheimen bevat. Als dat zo is, krijgt elk account een eigen kopie met mode 0600.
- Of Atlantis v0.50.0 het token ook in `.git/config` van de checkout zet. Ontwerp 3 hangt daar niet van af, want de gebruikers lezen de checkout niet.
