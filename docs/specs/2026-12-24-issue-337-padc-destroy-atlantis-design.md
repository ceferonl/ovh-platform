# Destroy van een pad-C-omgeving via Atlantis (#337)

Status: ontwerp, 2026-12-24.
Issue: #337, voortgekomen uit #237.
De keuzes staan onder "Gekozen opzet" in het issue; de wakende agent legde ze vast namens de maintainer.
Deze spec werkt ze uit tot een ontwerp dat een plan kan volgen.

## Probleem

`just padc-down <env>` maakt de omgeving leeg en roept als laatste stap `just _padc-destroy "$env"` aan (`Justfile:2627`).
`_padc-destroy` is een stub: het drukt een melding af en stopt met `exit 1` (`Justfile:2629-2636`).
Daarna draaien het cluster, de gateway, de publieke load balancer met Floating IP en Postgres door, en die kosten geld.
De rest van de destroy staat als handmatige procedure in `docs/06-deployment.md:456-486`, met het apply-account op de machine van de operator.
`DEMO-CHANGES.md:299` noemt die procedure "tot #337".

Sinds #237 draait Atlantis `nonprod` live voor `envs/dev` (`docs/06-deployment.md:390-393`).
Atlantis kent per omgeving alleen een workflow met `plan` en `apply` (`hub/templates/atlantis-repos.yaml.tftpl:30-49`).
`padc-tofu` draait bij `plan` altijd `tofu plan`, nooit `tofu plan -destroy` (`hub/templates/padc-tofu.sh.tftpl:92-96`).
Bij `apply` stopt de plan guard elk plan dat iets onder `module.storage.` verwijdert (`padc-tofu.sh.tftpl:109-116`, `src/srdp/setup/plan_guard.py:69`).
Een destroy verwijdert die opslag wel, dus de guard houdt hem nu tegen.

## Doel

- `just padc-down <env>` stopt niet meer met een fout, maar start de destroy via Atlantis.
- Een destroy loopt als pull request: Atlantis plant hem, toont het plan in de PR en past hem toe.
- Een destroy van `nonprod` (dev en stage) volgt dezelfde regel als een apply: geen review, wel groene checks.
- Een destroy van `prod` vraagt de maintainer, ook zolang #178 de review van prod nog niet terugzet.
- De lokale stappen die Atlantis niet kan doen, doet `padc-down` zelf, met een kopie van de lake-bucket vóór het leegmaken (#230).

Buiten scope:

- de herbouw zelf, die blijft `just padc-up <env>` (`docs/06-deployment.md:360-375`);
- pad D, dat al vóór de drain stopt (`Justfile:2610-2622`);
- de hub, die de operator lokaal past (ADR 0021, C18);
- stage en prod live; alleen dev draait (milestone, no-gos).

## Ontwerp

### 1. Het markeerbestand `DESTROY`

Een destroy van `<env>` is een PR die het bestand `deploy/opentofu/ovhcloud/pad-c/envs/<env>/DESTROY` toevoegt.
De inhoud is één regel tekst met de reden en het issue; de code leest alleen of het bestand bestaat.
Het bestand staat in de map van het project, dus de tar van `padc-run` neemt het mee (`padc-run.sh.tftpl:60-61`, `:77-78`).

Atlantis start een autoplan alleen bij een wijziging die `when_modified` dekt.
`atlantis-nonprod.yaml:10` en `:14` en `atlantis-prod.yaml:9` dekken nu alleen `*.tf`.
Het ontwerp voegt `DESTROY` toe aan `when_modified` van elk project, zodat zowel de PR die het bestand toevoegt als de PR die het weghaalt een plan krijgt.

Afwijking van de opzet in het issue: er komt geen aparte destroy-workflow.
Een project in `atlantis-nonprod.yaml` heeft één vaste workflow (`workflow: dev`), en Atlantis kan niet op een bestand van workflow wisselen.
Een tweede workflow zou de PR dus ook `atlantis-nonprod.yaml` laten wijzigen, en dat geeft twee signalen voor één bedoeling.
De bestaande workflow `<env>` blijft; `padc-tofu` leest het markeerbestand en kiest zelf `plan -destroy`.
Het markeerbestand blijft het enige signaal, zoals de opzet vraagt.

### 2. Plan: `padc-tofu` draait `plan -destroy`

`padc-tofu <env> plan` draait `tofu plan -destroy` als `$project/DESTROY` bestaat, en anders `tofu plan` zoals nu (`padc-tofu.sh.tftpl:92-96`).
De rest van de plan-stap blijft gelijk: het planbestand gaat naar stdout, de samenvatting naar `padc-summary.txt` (`padc-run.sh.tftpl:80-90`).
De regex van de samenvatting dekt `Plan: 0 to add, 0 to change, N to destroy.` al (`padc-run.sh.tftpl:90`).
Zo toont de PR het plan van de destroy, net als bij een gewone plan.

Het markeerbestand geeft PR-code geen nieuwe macht bij het plannen.
Een PR die alle `.tf`-bestanden van `envs/dev` weghaalt, plant nu al een destroy van alles.

### 3. Apply: de plan guard kent een destroy-modus

Bij `apply` roept `padc-tofu` de plan guard nu aan met het prefix `module.storage.` (`padc-tofu.sh.tftpl:111`).
Met het markeerbestand in de tar roept `padc-tofu` de guard in een destroy-modus aan.
De destroy-modus keurt een plan alleen goed als het aan beide regels voldoet.

1. Elke wijziging in `resource_changes` is `["delete"]` of `["no-op"]`, of `["read"]` voor een data source.
   Een plan dat iets maakt of wijzigt, is geen destroy en stopt.
2. Geen enkele wijziging verwijdert een resource van het type `ovh_okms_secret`.
   Het apply-account mag niets in Secret Manager verwijderen (`docs/06-deployment.md:483-484`).
   Dit is de controle van stap 4 van de handmatige procedure (`docs/06-deployment.md:471-473`).

Opslag onder `module.storage.` mag de destroy-modus wel verwijderen, want de lake-bucket is dan al gekopieerd en leeg (§5).
Zonder markeerbestand werkt de guard zoals nu, met de bescherming van `module.storage.`.
Een PR die opslag verwijdert zonder markeerbestand, stopt dus nog steeds met rc 5 (`padc-run.sh.tftpl:65-67`, `padc-tofu.sh.tftpl:112-113`).

De guard is `src/srdp/setup/plan_guard.py`.
Hij krijgt nu vier argumenten (`plan_guard.py:21`, `:129`).
De destroy-modus wordt een eigen pure functie naast `find_false_recreates` (`plan_guard.py:52-73`), met eigen tests in `tests/setup/`.
Hoe `padc-tofu` de modus doorgeeft (een vijfde argument of een eigen woord als prefix), kiest het plan.
`padc-tofu` leest het markeerbestand uit de uitgepakte tar, dus uit dezelfde commit als het plan.

### 4. Goedkeuring

**Nonprod (dev en stage).**
De regel van #237 blijft: `apply_requirements: [mergeable]` (`atlantis-repos.yaml.tftpl:6`) en geen review (ADR 0021, C13).
De agent-App `srdp-hhs-agent` mag `atlantis apply` geven, want hij staat in `team_authz` (`hub/atlantis.tf:53`).

**Prod.**
Een destroy van prod vraagt altijd de maintainer.
Atlantis kent `approved` alleen per repo (`atlantis-repos.yaml.tftpl:5-7`), en dat zou elke apply van prod een review laten vragen; dat komt pas met #178.
Daarom controleert `padc-run` het zelf, vóór de `sudo` naar `padc-tofu`.
Bij `padc-run prod apply` met `$DIR/DESTROY` moet de gebruiker die `atlantis-prod apply` gaf, in een vaste lijst van goedkeurders staan.
Atlantis zet die gebruiker in `USER_NAME` van elke run-stap.
De lijst komt uit een hub-variabele `atlantis_destroy_approvers`, standaard alleen de maintainer `CorneeldH`, en staat als vaste waarde in het gerenderde script.
De agent-App staat niet in die lijst.
Het commentaar `atlantis-prod apply` van de maintainer op de PR is zo de goedkeuring.

De controle zit in `padc-run`, omdat `sudoers` de omgeving van `padc-tofu` leegmaakt (`hub/templates/padc-sudoers.tftpl:2`) en `padc-tofu` `USER_NAME` dus niet ziet.
`padc-run` draait als `atlantis`, en PR-code kan `USER_NAME` niet zetten, want `allow_custom_workflows` staat uit (`atlantis-repos.yaml.tftpl:9`).
Prod draait in pad C niet; tests van de hub en van `padc-run` dekken dit pad, een live run niet.

### 5. `just padc-down <env>`

`padc-down` houdt zijn huidige stappen 1 tot 7 (`docs/06-deployment.md:434-443`).
Daarna doet `_padc-destroy <env>` deze stappen, in deze volgorde.

1. Het controleert dat `origin/main` nog geen `envs/<env>/DESTROY` heeft.
   Staat het er al, dan stopt het recept: een vorige destroy is nog niet afgerond.
2. Het kopieert de lake-bucket naar een lokale map onder `~/.local/share/srdp-hhs/lake-<env>-<UTC-tijd>/`.
   De sleutel komt uit de gevoelige outputs `ducklake_writer_access_key_id` en `ducklake_writer_secret_access_key` (`envs/dev/outputs.tf:75-86`), de bucket uit `ducklake_bucket` (`:70`).
   Het recept drukt de sleutel nooit af.
   Mislukt de kopie, dan stopt het recept vóór het leegmaken (#230).
3. Het maakt de lake-bucket leeg met dezelfde sleutel.
4. Het wist `finalizers.fluxcd.io` op de Flux-objecten `HelmChart` en `HelmRepository` die de drain laat staan.
   Zonder deze stap loopt de uninstall van flux2 in de destroy uit de tijd (`docs/06-deployment.md:466-469`).
5. Het opent als de App `srdp-hhs-agent` een PR van een nieuwe branch met alleen het markeerbestand.
   Het token is kortlevend en komt uit de pem en de ids in `~/.config/srdp-hhs/github-app-srdp-hhs-agent.*` (ADR 0021, C19).
6. Het drukt de URL van de PR af, met de volgende stap: wacht op het plan van Atlantis en geef `atlantis apply -p <env>`.

Het recept geeft het apply-commando niet zelf.
Een mens of de agent leest eerst het plan in de PR; dat is de controle die de handmatige procedure in stap 4 deed.
Een fout in stap 2 tot 5 stopt het recept met een melding die de stap noemt; `padc-down` mag daarna opnieuw draaien. Het plan toetst dat stap 1 tot 7 van `padc-down` herhaalbaar zijn op een lege omgeving, en stap 1 hierboven ziet een al gemergede destroy.

De kopie in stap 2 en het leegmaken in stap 3 worden een Python-module in `src/srdp/setup/`, naast `padc_env.py`.
Het wissen van de finalizers in stap 4 past in `padc_env.py`, dat de drain al doet (`src/srdp/setup/padc_env.py:289`).
Het maken van het App-token en het openen van de PR worden ook Python in `src/srdp/setup/`; `pyjwt[crypto]` staat al in de extra `api` (`pyproject.toml:42`).

### 6. Na de destroy

De destroy-PR wordt na de apply gemerged.
Op `main` staat dan `envs/<env>/DESTROY`.
Elke latere autoplan van die omgeving plant een destroy van een lege state, dus `No changes.`.

Een tweede PR haalt het markeerbestand weg.
Atlantis plant die PR als een gewone plan, dus met de herbouw.
Die PR wordt gemerged zonder `atlantis apply`; de herbouw loopt via `just padc-up <env>` zoals nu.
`padc-up <env>` stopt zolang `origin/main` `envs/<env>/DESTROY` heeft.
Zonder die stop kan een latere PR op die omgeving de verse herbouw weer als destroy plannen.

Of `mergeable` een merge zonder apply toelaat, hangt af van de verplichte checks op `main`.
Het plan controleert dat en kiest zo nodig een apply van de tweede PR in plaats van `padc-up` voor de eerste pass.

Lukt de destroy maar half, dan blijft de herstelregel met `-target=module.network` (`docs/06-deployment.md:478-480`) als handmatige stap in de docs.

## Wat verandert

| Bestand | Wijziging |
|---|---|
| `deploy/opentofu/ovhcloud/pad-c/hub/templates/padc-tofu.sh.tftpl` | `plan -destroy` en de destroy-modus van de guard bij `DESTROY` |
| `deploy/opentofu/ovhcloud/pad-c/hub/templates/padc-run.sh.tftpl` | de controle op `USER_NAME` bij een destroy van prod |
| `deploy/opentofu/ovhcloud/pad-c/hub/atlantis.tf` | variabele `atlantis_destroy_approvers`, doorgegeven aan `padc-run` |
| `deploy/opentofu/ovhcloud/pad-c/atlantis-nonprod.yaml`, `atlantis-prod.yaml` | `DESTROY` in `when_modified` |
| `src/srdp/setup/plan_guard.py` | de destroy-modus |
| `src/srdp/setup/` (nieuw) | kopie en leegmaken van de bucket, App-token en PR |
| `src/srdp/setup/padc_env.py` | wissen van de Flux-finalizers |
| `Justfile` | `_padc-destroy` voert §5 uit; `padc-up` stopt bij `DESTROY` op `origin/main` |
| `tests/deploy/test_padc_rollout.py` | `test_destroy_fails_until_atlantis` toetst het nieuwe gedrag |
| `tests/deploy/test_atlantis_repo_config.py`, `hub/tests/atlantis.tftest.hcl` | `when_modified`, `plan -destroy`, de controle van prod |
| `docs/06-deployment.md` | stap 8 en de handmatige procedure wijzen naar de destroy via Atlantis |
| `DEMO-CHANGES.md` | de regel van `:299` wijst naar de nieuwe stap |

De hub-wijziging komt pas op de VM na `just padc-hub-apply` door de operator (ADR 0021, C18).
De live destroy van dev wacht daarop.

## Toetsing

- Unittests van de destroy-modus van `plan_guard.py`: een zuiver destroy-plan gaat door, een create of update stopt, een delete van `ovh_okms_secret` stopt, een delete onder `module.storage.` gaat door.
- `tests/deploy/test_padc_rollout.py`: `_padc-destroy` doet de stappen van §5 in volgorde, met stubs, en stopt niet meer met de melding van #337. `test_down_order` (`:128-137`) en `test_unknown_env_runs_nothing` (`:208-214`) blijven groen.
- `tests/deploy/test_pad_d.py:464-518` blijft groen; die tests stubben `just`.
- `hub/tests/atlantis.tftest.hcl` (`:629-646`) toetst de workflow en de nieuwe controle in het gerenderde `padc-run`.
- Een live run op dev, als fresh state na `padc-up`: `just padc-down dev` opent de PR, Atlantis toont `Plan: 0 to add, 0 to change, N to destroy.`, en `atlantis apply -p dev` laat het cluster, de gateway, de load balancer en Postgres verdwijnen.
  Daarna haalt een tweede PR het markeerbestand weg en bouwt `just padc-up dev` de omgeving weer op.
  Vóór de destroy controleert `lighthouse runs` dat geen andere run dev gebruikt, vooral #246 en #338.
  `just padc-secret-paths dev` vóór en na de destroy toont dezelfde versies.

## Risico's

- Een destroy in Atlantis die halverwege stopt, laat een state achter met een weg cluster; dan faalt elk plan op `data.kubernetes_nodes.all` (`docs/06-deployment.md:478-479`). Het herstel blijft handmatig.
- De Helm-destroys in de destroy hebben de cluster-API nodig. Atlantis bereikt die API nu al voor de gewone apply, dus dat verandert niet.
- `when_modified` met een bestand zonder extensie is in `atlantis-nonprod.yaml` nog niet gebruikt. Het plan toetst dat met de autoplan van de destroy-PR.
- `USER_NAME` is bij een autoplan de API-gebruiker van Atlantis. De controle van prod geldt alleen bij `apply`, dus dat raakt haar niet.
