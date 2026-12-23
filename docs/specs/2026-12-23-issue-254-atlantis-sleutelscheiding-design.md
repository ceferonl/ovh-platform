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
| `plan.secrets` | 0600 | `padc-<env>-plan` | de regels `OVH_PLAN_*`, `PADC_PLAN_*` en `TF_VAR_*` |
| `apply.secrets` | 0600 | `padc-<env>-apply` | de regels `OVH_APPLY_*`, `PADC_APPLY_*` en `TF_VAR_*` |
| `backend.hcl` | 0640 | `root:padc-<env>` | de backend-config |

De groep `padc-<env>` bevat alleen de twee gebruikers van die omgeving.
`atlantis` zit in geen enkele `padc-`-groep.

De operator houdt `~/.config/srdp-hhs/ovhcloud-<env>.secrets` met beide accounts, zoals nu.
Dat bestand bevat ook de `TF_VAR_*`-regels die elke plan en apply nodig heeft, zoals `TF_VAR_service_name`, `TF_VAR_vrack_id` en `TF_VAR_eso_okms_token` (`docs/06-deployment.md:292-302`, `Justfile:549`, `:575`).
De provisioner kopieert het bestand naar de privémap `/home/debian/padc-upload-<env>` en splitst het op de VM als root, per regel *(eigen keuze na spec-review, r1-f1, #268)*.

| Regel (na een optionele `export `) | Gaat naar |
|---|---|
| `OVH_PLAN_*=` of `PADC_PLAN_*=` | `plan.secrets` |
| `OVH_APPLY_*=` of `PADC_APPLY_*=` | `apply.secrets` |
| `TF_VAR_*=` | beide |
| `OKMS_ID=` of `OKMS_REST_ENDPOINT=` | geen van beide, want `tofu` leest ze niet *(r2-f1)* |
| leeg of `#` | geen van beide |
| elke andere regel | de splitsing faalt |

De splitsing faalt ook als het plan- of het apply-deel geen `OVH_`-regel heeft.
Een `trap` haalt de privémap `/home/debian/padc-upload-<env>` weg bij elke afloop, ook bij een fout *(eigen keuze na spec-review, r1-f9, #268)*.

De provisioner van elke server maakt de gebruikers, de groepen, hun home-mappen onder `/var/lib/padc/`, de mappen `/etc/padc/<env>/` en `/etc/sudoers.d/padc` alleen voor de omgevingen van die server *(eigen keuze na spec-review, r1-f6)*.
Cloud-init is één template voor beide servers en wordt na het aanmaken genegeerd (`hub/atlantis.tf:150-158`, `:238`, `:246`), dus daar komen ze niet.

De map `/etc/atlantis/env` vervalt.
De pem, `atlantis.env` en `.git-credentials` blijven alleen leesbaar voor `atlantis`.

### 3. `padc-run` en `padc-tofu`

Er komen twee scripts, elk aan één kant van de grens.

`padc-run <env> <plan|apply>` draait als `atlantis` en leest geen geheim.

- Het controleert `REPO_REL_DIR` tegen `deploy/opentofu/ovhcloud/pad-c/envs/<env>`, zoals `padc-tofu` nu doet (`hub/templates/padc-tofu.sh.tftpl:22-25`).
- Het maakt een tar van de map `deploy/opentofu/ovhcloud/pad-c/` van de checkout, zonder `.git`, `.terraform` en planbestanden. Bij apply komt het planbestand `$PLANFILE` erbij.
- Het stuurt de tar op stdin naar `sudo -n -u padc-<env>-<account> /usr/local/bin/padc-tofu <env> <account>`.
- Alles wat terugkomt, komt van de plan-gebruiker en dus van de PR-code. `padc-run` pakt daarom niets uit en volgt geen pad uit de stroom *(eigen keuze na spec-review, r1-f4)*.
- Bij plan schrijft het stdout ongewijzigd naar `$PLANFILE`, met een grens op de grootte.
- Het vangt stderr op in een eigen tijdelijk bestand. Alleen regels die precies `Plan: <n> to add, <n> to change, <n> to destroy.` of `No changes. Your infrastructure matches the configuration.` zijn, gaan naar `padc-summary.txt` in de projectmap.

`padc-tofu <env> <plan|apply>` draait als de gebruiker van die omgeving en dat account.

- Het pakt de tar uit in een nieuwe map onder de eigen home-map, met `umask 077`.
- Het laadt alleen `/etc/padc/<env>/<account>.secrets` en zet `OVH_*` en `AWS_*` zoals nu (`hub/templates/padc-tofu.sh.tftpl:45-48`).
- Het controleert `REPO_REL_DIR` niet meer, want `env_reset` haalt die variabele weg. Die controle zit in `padc-run`, en de argumenten van sudo liggen vast.
- `HOME`, `TF_DATA_DIR` en `TF_PLUGIN_CACHE_DIR` liggen in de map van de run onder de eigen home-map, die na elke run weggaat, en `TF_CLI_CONFIG_FILE` is `/dev/null`.
  De plan-gebruiker kan daardoor de providers van de apply-gebruiker niet vervangen.
  Bij de start en bij elke afloop stopt `padc-tofu` elk ander proces van zijn gebruiker.
  De provisioner zet elke `padc-`-gebruiker in `/etc/cron.deny` en `/etc/at.deny`.
  Zo houdt een run geen staat of proces over voor een latere run *(eigen keuze na de review van de branch)*.
- Een eigen fout van `padc-tofu` vóór `tofu` heeft een vaste exitcode, en `padc-run` meldt die code *(eigen keuze na de review van de branch)*.
- Bij plan draait het `init`, `plan -out` en `show`. Het schrijft alleen de bytes van het planbestand naar stdout, en alle andere uitvoer naar stderr.
- Bij apply draait het `init` en `apply` op het meegestuurde planbestand.
- De map gaat na afloop weg, ook bij een fout.

De workflows in `hub/templates/atlantis-repos.yaml.tftpl` roepen alleen `padc-run` aan.
Geen stap roept nog `tofu` direct aan als `atlantis`.
De stap met `padc-run` houdt `output: hide`.
Een tweede, zichtbare plan-stap doet alleen `cat padc-summary.txt` *(eigen keuze na spec-review, r1-f3)*.

Atlantis vult een stage die een workflow niet noemt met zijn ingebouwde stappen, zoals `[init, import]` voor `import` en `[init, state_rm]` voor `state_rm`.
Die stappen draaien `tofu` als `atlantis` in de checkout, en de server staat `import` toe (`hub/templates/atlantis-repos.yaml.tftpl:7`).
Elke workflow, ook `default`, definieert daarom de stages `plan`, `apply`, `import` en `state_rm`.
`import` en `state_rm` bestaan alleen uit een stap die met een melding faalt *(eigen keuze na spec-review, r1-f2)*.
Wie een import nodig heeft, doet die als operator lokaal.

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
- PR-code tijdens plan leest de state van haar omgeving, met de admin-kubeconfig van het cluster (`envs/dev/main.tf:4-16`, `envs/dev/outputs.tf:36-38`) en `TF_VAR_eso_okms_token`. Tijdens een autoplan heeft die code dus admin op het cluster van die omgeving, ook op prod *(eigen keuze na spec-review, r1-f5)*. De scheiding beschermt de OVHcloud-apply-sleutel en de Apps, en niet de workloads in het cluster.
- Wie het proces `atlantis` overneemt, kan via sudo een apply starten in de omgevingen van die server. Een lek in Atlantis zelf blijft dus net zo zwaar als nu.
- Een gelekte pem van de nonprod-App geeft reacties en statussen op de repo, en geen commando aan prod.
- De samenvatting in de PR komt uit PR-code, en die code kan haar vervalsen.
  Een besluit over apply rust daarom op de review van de code.
- Een mislukte plan of apply toont alleen de omgeving en de exitcode van `padc-tofu`.
  De operator zoekt de oorzaak door de run lokaal te herhalen.

### Tijdens de provisioning

De uploads gaan naar `/home/debian/padc-upload` en `/home/debian/padc-upload-<env>`.
Die mappen hebben mode 0700 en zijn van `debian`.
Alleen `debian` en `root` lezen ze.
De voorbereiding stopt bij een symlink of een map van een andere gebruiker.
Een `trap` haalt de map weg na elke afloop van de install.
Een mislukte upload loopt door naar die install, die op de sha256-controle faalt.
Als de SSH-verbinding zelf wegvalt, draait de `trap` niet.
De map blijft dan staan tot de volgende apply, die hem eerst weghaalt.
`remote-exec` zet zijn eigen script in `/home/debian/.ssh/`.
Dat is een map met mode 0700 van `debian`, dus geen andere gebruiker kan het script lezen of wijzigen voor het draait.
Het script bevat alleen commando's en sha256-waarden.
Het bevat dus geen geheim.
De provisioners van Headscale (`hub/headscale.tf:90-113`) gebruiken `/tmp` nog.
Ze sturen alleen configuratie zonder geheimen.

## Wijzigingen in de documentatie

- De spec van pad C, §5.3: de bullet over de App, de bullet over de sleutels en de verwijzing naar #254 beschrijven de grens hierboven.
- De spec van pad C, §5.3: de sub-bullet over het voorvoegsel `run` en `@<gebruiker>` gaf als reden dat beide servers dezelfde App gebruiken. Met een App per server bereikt `@<app>` alleen die ene server *(r1-f8)*.
- De spec van pad C, §4.3: de zin over de sleutels op de VM noemt `/etc/padc/<env>/` en de twee gebruikers.
- De spec van pad C, C5 en C19: C5 meldt dat de splitsing van de OVHcloud-sleutels op de VM standhoudt, en dat plan wel de state met de admin-kubeconfig leest. C19 meldt dat de pem van de agent de machine van de operator niet verlaat.
- `docs/adr/0021-ovhcloud-production-deployment.md`: C5 en C19 volgen de spec.
- `docs/06-deployment.md:369`: de bestanden heten `github-app-srdp-hhs-atlantis-{nonprod,prod}.pem`, en de variabele heet `TF_VAR_github_apps`.
- `DEMO-CHANGES.md`: de twee nieuwe pem-bestanden en de vervallen repo-webhooks.

## Testen

`hub/tests/atlantis.tftest.hcl` toetst de gerenderde config offline.
De runs `atlantis_server_flags`, `atlantis_workflows_per_server`, `atlantis_env_files_per_server` en `atlantis_vm_paths_match` gaan mee met de nieuwe paden. De laatste toetst ook de installatie-opdrachten (`:576-579`).
De run `atlantis_padc_tofu_checks_dir` (`:600-616`) en de controles op `REPO_REL_DIR` in `tests/deploy/test_atlantis_repo_config.py` gaan over naar `padc-run` *(r1-f7)*.

Nieuwe runs:

- elke server leest alleen de pem van zijn eigen App, en geen provisioner noemt `github-app-srdp-hhs-agent.pem`;
- `var.github_apps` zonder een server laat de apply falen;
- de sudoers-regels zijn precies één per omgeving en account, met vaste argumenten, `env_reset` en geen `SETENV`;
- `plan.secrets` en `apply.secrets` hebben de eigenaar en mode uit de tabel, en `atlantis` zit in geen `padc-`-groep;
- de pem, `atlantis.env` en `.git-credentials` hebben als enige eigenaar `atlantis`;
- geen workflow-stap roept `tofu` aan buiten `padc-run`;
- elke workflow, ook `default`, heeft de stages `plan`, `apply`, `import` en `state_rm`, en `import` en `state_rm` falen;
- de gebruikers, groepen en sudo-regels van een server noemen alleen zijn eigen omgevingen;
- de splitsing van de secrets haalt de privémap `/home/debian/padc-upload-<env>` weg met een `trap` (#268);
- `atlantis.service` bevat geen `NoNewPrivileges`.

Een pytest in `tests/deploy/` draait de gerenderde `padc-run`, `padc-tofu` en de splitsing met een nep-`tofu` en een nep-`sudo`.
Die toont de volgende punten:

- de tar bevat geen `.git`;
- `padc-tofu` laadt alleen het bestand van zijn eigen account;
- het planbestand gaat heen en terug;
- `padc-run` schrijft van een kwaadaardige stdout en stderr alleen `$PLANFILE` en de toegestane samenvattingsregels, en maakt geen ander bestand;
- de splitsing zet elke soort regel uit de tabel in het juiste bestand en faalt op een onbekende regel. De test gebruikt de sleutels van `ACCESS_KEYS`, `BOOTSTRAP_KEYS` en `PLAN_S3_KEYS` uit `tests/deploy/test_pad_c.py:218-230`, zodat een nieuwe sleutel van `just padc-access` de test rood maakt.

De offline tests tonen de config, en geen echte bestandsrechten op een VM.
#237 toont live dat `sudo -u padc-dev-plan cat /etc/padc/dev/apply.secrets` en het lezen van de pem als `padc-dev-plan` falen.

## Gevolgen voor #237

- #237 maakt de twee Apps aan en installeert ze op de repo, met webhook-URL en secret per App.
- #237 maakt geen repo-webhooks meer aan.
- #237 voegt de live controle van de grens toe aan zijn bewijs.
- Een verplichte check in branch protection die van Atlantis komt, is vastgezet op de App van de server die hem zet. Anders kan de nonprod-App een status van prod nadoen.

## Wat aan de bouwer is

- De exacte rechtenlijst van de Apps, binnen de regels van ontwerp 1.
- De grens op de grootte van het planbestand.
- Of `backend.hcl` geheimen bevat. Als dat zo is, krijgt elk account een eigen kopie met mode 0600.
- Of Atlantis v0.50.0 het token ook in `.git/config` van de checkout zet. Ontwerp 3 hangt daar niet van af, want de gebruikers lezen de checkout niet.
