# Ontwerp: één Compose-stack op de Beelink delen (#72)

Issue: #72.
Status: goedgekeurd door de maintainer op 2026-12-22.
De richting ligt vast door het besluit van de maintainer op #72: een vaste stack-eigenaar (optie 4) met een lock (optie 2).

## 1. Doel en afbakening

Controller-runs en interactieve sessies gebruiken om de beurt dezelfde Compose-stack `srdp` op de Beelink.
Wie aan de beurt is, test de code van de eigen branch op een stack die niemand anders ondertussen wijzigt.
Wie moet wachten, ziet wie de stack heeft en tot wanneer.

Drie begrippen komen steeds terug.

- De **eigenaar** is één vaste clone op de Beelink, waaruit alle images en bind mounts van de stack komen.
- De **lease** is het recht om de stack te gebruiken, met een houder en een verlooptijd.
- De **houder** is de worktree die de lease heeft.

Buiten deze spec vallen de stack op de Mac, de Kubernetes-chart en twee stacks naast elkaar.
Deze spec bevat geen implementatie en geen plan.

## 2. Huidige situatie

De regels hieronder zijn op 2026-12-22 gemeten op de Beelink, alleen lezend, of gelezen in de repo op `71a71fd`.

### 2.1 De stack is nu al gemengd

- De stack telt 20 containers. Het label `com.docker.compose.project.working_dir` van 19 containers wijst naar de hoofdcheckout `~/repositories/srdp-hhs-demo`.
- Container `srdp-dagster-code-hhs` draagt de map van de forge-worktree van #24. Die worktree bestaat niet meer. Het image is van vóór de merge van #80.
- De handoff van #24 vroeg om `dagster-code-hhs` na de merge opnieuw te bouwen vanaf `main`. Dat is niet gebeurd.

Niemand ziet dit zonder de labels te lezen.
De vaste eigenaar en de controle uit §4.6 lossen dit op.

### 2.2 Een worktree kan de stack niet goed starten

- Compose leest de projectnaam `srdp` uit het bestand (`deploy/docker/docker-compose.yml:1`), dus elke worktree wijzigt hetzelfde project.
- Images krijgen in elke worktree dezelfde tag `dev` (`Justfile:143`).
- De bind mounts zijn relatief aan de checkout, zoals `../../config/traefik/traefik.yml` en `./certs/selfsigned.key` (`deploy/docker/docker-compose.beelink.yml:25-30`) en `.:/current-dir` (`deploy/docker/docker-compose.beelink.yml:94`).
- `.env`, `certs/`, `login-client.pat` en `zitadel-admin/` staan in `.gitignore` en ontbreken dus in een nieuwe worktree. De vier forge-worktrees die nu bestaan, hebben geen van alle een `.env`.
- `just docker-up` hangt af van `docker-secrets` (`Justfile:142`), en dat maakt een ontbrekende `.env` aan met nieuwe wachtwoorden (`src/srdp/setup/local_secrets.py:167-184`). De volumes hebben vaste namen (`deploy/docker/docker-compose.yml:600-608`) en houden de oude wachtwoorden.
- `hhs-seed` en `hhs-check-orchestration` draaien `docker compose exec` in de eigen checkout (`Justfile:175-180`). Zonder `.env` stopt Compose op `required variable HR_SOURCE_PASSWORD is missing a value`.

### 2.3 Wat een controller-run mag

- Een run in het infra-profiel ziet `/home` en `/run/user/1000` als schrijfbaar. Dat staat in `/proc/<pid>/mountinfo` van de lopende unit van #25.
- `XDG_RUNTIME_DIR` staat expliciet in `ReadWritePaths` van die unit. `/home` is schrijfbaar omdat het profiel `ProtectSystem=strict` zonder `ProtectHome` gebruikt.
- `~/.config` is in de unit read-only, op enkele teruggebonden mappen na. `/tmp` is privé per unit.
- `DOCKER_HOST` is in de unit gezet en wijst naar de Podman-socket.
- De unit stopt na 8 uur (`RuntimeMaxSec`) en neemt dan al zijn processen mee (`KillMode=control-group`).

De lease kan dus in `$XDG_RUNTIME_DIR` staan, en een run kan de clone van de eigenaar bijwerken.
Er is geen wijziging aan het infra-profiel nodig.
Een echte schrijfactie vanuit een run is nog niet gedaan, dus vervolgissue 2 bewijst die (§9).

### 2.4 De controller leest de hoofdcheckout

`~/.config/lighthouse/host.toml` noemt `~/repositories/srdp-hhs-demo` onder `[dispatch] repos`.
De controller leest daar het `lighthouse.toml` van deze repo.
De hoofdcheckout moet daarom op `main` blijven staan.

## 3. Vergelijking van de opties

| Optie | Isolatie | Doorlooptijd | Onderhoud | Impact op de SRDP-diff |
|---|---|---|---|---|
| 1. Oormerk in de controller | Matig. Runs wachten op elkaar, maar een interactieve sessie valt erbuiten. | Matig. Een run houdt de resource vast van start tot eind, ook tijdens plannen en coderen. | Hoog. De regel komt in lighthouse, en elk issue vraagt een label. | Geen |
| 2. Lease op de stack | Goed in de tijd. De bind mounts en images komen nog steeds uit wisselende worktrees. | Goed. Alleen de live test wacht. | Laag. Eén script met tests. | Geen, alleen demo-recepten |
| 3. Project per worktree | Het best, ook voor data. | Het best, want niemand wacht. | Hoog. Zie hieronder. | Groot |
| 4. Vaste eigenaar | Goed voor code en bind mounts. Twee gebruikers kunnen elkaar nog onderbreken. | Goed, zolang er één gebruiker is. | Laag. Eén clone op één host. | Geen, alleen demo-recepten |
| **4 plus 2 (gekozen)** | Goed. Eén gebruiker tegelijk en één commit op de hele stack. De data in de volumes blijft gedeeld. | Goed. Codewerk loopt parallel, alleen live tests gaan om de beurt. | Laag. Eén script, één clone en geen wijziging in lighthouse. | Geen SRDP-bestand buiten de demo-recepten in `Justfile` |

De reden voor de keuze is dat de twee opties elkaars gat vullen.
De eigenaar zorgt dat de stack uit één bron komt, en de lease zorgt dat één gebruiker tegelijk die bron bepaalt.

Optie 3 vraagt meer dan een andere `COMPOSE_PROJECT_NAME`.
Elke dienst heeft een vaste `container_name`, zoals `srdp-postgres` (`deploy/docker/docker-compose.yml:54`), en de volumes hebben vaste namen (`deploy/docker/docker-compose.yml:600-608`).
Traefik bindt poort 80 en 443 (`deploy/docker/docker-compose.beelink.yml:21-23`) en Zitadel gaat uit van poort 443 (`deploy/docker/docker-compose.yml:164`).
Elke stack zou eigen poorten of hosts, een eigen Zitadel-instantie en eigen redirect-URI's nodig hebben.
Geheugen is geen bezwaar, want de stack gebruikt in rust ongeveer 1,7 GiB op een host met 124 GiB.

## 4. Ontwerp

### 4.1 De eigenaar is een aparte clone

De eigenaar is `~/repositories/srdp-hhs-demo-stack`, een gewone clone van de repo.
Niemand werkt in deze map.
Alleen het script uit §4.4 wijzigt haar.

De hoofdcheckout valt af als eigenaar.
De eigenaar wisselt van commit, en de controller en nieuwe sessies lezen hun instellingen uit de hoofdcheckout (§2.4).

`.env`, `certs/`, `login-client.pat` en `deploy/zitadel-admin/` staan alleen nog bij de eigenaar.
Git negeert deze paden, dus ze overleven elke wissel van commit.

Een variabele in `Justfile` wijst de eigenaar aan, met `SRDP_STACK_OWNER` als overschrijving en het pad hierboven als standaard.

### 4.2 Hoe de code van een branch op de stack komt

`just beelink-up` draait in de worktree van de gebruiker en doet deze stappen.

1. Het weigert als de worktree gewijzigde, niet gecommitte bestanden heeft die git volgt. De stack draait altijd een commit die een naam heeft.
2. Het neemt de lease of verlengt die (§4.3).
3. Het haalt de commit rechtstreeks uit de worktree en zet de eigenaar erop:

   ```bash
   git -C <eigenaar> fetch <worktree> HEAD
   git -C <eigenaar> checkout --detach FETCH_HEAD
   ```

4. Het draait in de map van de eigenaar het private recept `_beelink-up`, met de argumenten `--force-recreate --remove-orphans`.
5. Het schrijft de commit in de lease als de start slaagt, en drukt die commit af.

De fetch leest de worktree als lokale repository, dus de branch hoeft niet op GitHub te staan.
Een proef met een gewone clone en een gekoppelde worktree bevestigde dit: de clone kreeg de commit van de worktree en een genegeerde `.env` bleef staan.

`--force-recreate` is nodig door de bind mounts van losse bestanden.
Een git-checkout vervangt een gewijzigd bestand door een nieuw bestand met een andere inode, zoals dezelfde proef liet zien.
Een draaiende container houdt dan het oude bestand.
Compose merkt dat niet, omdat de inhoud van een gemount bestand buiten de config-hash valt waarop `up` beslist.
Het raakt de Traefik-configuratie, `marquez.yml` en `srdp.toml` (`deploy/docker/docker-compose.beelink.yml:25-30`, `:85`, `:88`).

`--remove-orphans` ruimt een dienst op die alleen in de vorige branch bestond.

`beelink-up` start altijd de hele stack.
Een losse dienst bijwerken gaf de gemengde stack uit §2.1.

### 4.3 De lease

Een kale `flock` past niet, omdat elk commando van een agent een eigen proces is.
De lock valt dan weg tussen `beelink-up` en de test erna.
Een achtergrondproces dat de `flock` vasthoudt, kan een interactieve sessie overleven en de stack onbeperkt bezet houden.
De lease is daarom een bestand met een verlooptijd, en een korte `flock` beschermt het schrijven.

| Bestand | Inhoud |
|---|---|
| `$XDG_RUNTIME_DIR/srdp-stack/lease.json` | `worktree`, `branch`, `deployed_commit`, `since`, `expires` |
| `$XDG_RUNTIME_DIR/srdp-stack/lock` | leeg, alleen voor `flock` |

- **Houder.** De houder is het absolute pad van de worktree. Opeenvolgende sessies van één controller-issue delen hun worktree, dus de lease overleeft een handoff.
- **Duur.** De lease duurt 60 minuten vanaf het laatste stack-commando van de houder. Elk commando zet de verlooptijd op minstens 60 minuten vanaf nu en maakt een langere claim nooit korter. De schedule van `hhs-hr` loopt elke tien minuten (`projects/hhs-hr/src/etl/orchestration.py:24`), dus een test kan op meerdere ticks wachten zonder commando.
- **Langer vasthouden.** `just beelink-claim 180` zet de verlooptijd op 180 minuten vanaf nu. Het maximum is 480 minuten, gelijk aan de levensduur van een controller-run.
- **Schrijven.** Een commando dat de stack of de lease wijzigt, houdt de `flock` vast tot het klaar is. Een overname kan dus nooit halverwege een `up` of een seed gebeuren. Het leasebestand wordt in één stap vervangen, zodat `beelink-status` zonder lock kan lezen.
- **Herstart van de host.** `$XDG_RUNTIME_DIR` is een tmpfs, dus de lease verdwijnt samen met alle houders.

### 4.4 Recepten

De logica staat in `scripts/beelink_stack.py`, met alleen de standaardbibliotheek, zoals `local_secrets.py`.
De recepten roepen het script aan met `uv run --no-project python`, het patroon van `Justfile:137`.

| Recept | Lease | Wat het doet |
|---|---|---|
| `beelink-up wait='0'` | neemt of verlengt | zet de commit van deze worktree op de stack (§4.2) |
| `beelink-run recipe *args` | moet er zijn | draait een `hhs-*`-recept in de map van de eigenaar, behalve `hhs-up` en `hhs-down` |
| `beelink-oidc` | moet er zijn | draait `_beelink-oidc` bij de eigenaar |
| `beelink-down` | neemt of verlengt | draait `_beelink-down` bij de eigenaar en maakt `deployed_commit` leeg |
| `beelink-claim minutes='60'` | neemt of verlengt | wijzigt de stack niet |
| `beelink-release` | geeft terug | wijzigt de stack niet |
| `beelink-status` | leest alleen | toont houder, tijden, commit en afwijkende containers |

De huidige inhoud van `beelink-up`, `beelink-oidc` en `beelink-down` (`Justfile:185-194`) verhuist naar `_beelink-up`, `_beelink-oidc` en `_beelink-down`.
Just toont recepten met een liggend streepje vooraan niet in `just --list`.

`beelink-run` en `beelink-oidc` eisen een geslaagde `beelink-up` binnen dezelfde lease.
Zonder die eis kan een check de code van iemand anders meten.
`hhs-demo` is het demoscript uit #29. Het duurt langer dan de andere recepten, en de `flock` (§4.3) houdt de stack vast tot beide doorlopen klaar zijn.
`beelink-run` drukt eerst de commit af die op de stack staat, zodat het bewijs in een pull request de geteste versie noemt.

Een normale live test ziet er zo uit.

```bash
just beelink-up
just beelink-run hhs-seed reset
just beelink-run hhs-check-orchestration
just beelink-release
```

`beelink-release` zet de stack niet terug op `main`.
Elke volgende gebruiker zet met `beelink-up` de eigen commit neer, dus een extra build levert niets op.
Wie `main` nodig heeft, zoals een close-check of de demo, draait `beelink-up` vanuit een worktree op `origin/main`.

Lezen mag altijd en zonder lease, bijvoorbeeld met `docker ps` of `docker logs`.
Een recept dat een log blijft volgen, zoals `hhs-events` uit #30, draait daarom buiten `beelink-run`, want anders houdt het de `flock` vast.
De houder mag voor een storingstest een container stoppen en weer starten met `docker stop` en `docker start`, omdat de container en zijn image dan gelijk blijven.

### 4.5 Als de stack bezet is

Een commando dat de lease niet krijgt, wijzigt niets en eindigt met exitcode 75.
Die code staat voor een tijdelijke fout.
De melding noemt de houder, de branch, de starttijd en de verlooptijd.

```text
stack in use by issue-25-p10-lineage-naar-marquez
  worktree  /home/<user>/.kenn/forge/worktrees/.../work-issue-25-...
  since     2026-12-22 07:10
  expires   2026-12-22 08:25
retry with: just beelink-up 9
```

De gebruiker doet dan het volgende.

1. Rond eerst al het werk af dat geen stack nodig heeft, zoals code, unittests en documentatie.
2. Wacht met `just beelink-up 9`. Het recept probeert het 9 minuten lang elke 15 seconden. Een Bash-commando van Claude Code stopt op de voorgrond na 10 minuten.
3. Herhaal stap 2 zolang de lease bezet is, met een maximum van een uur.
4. Is de stack dan nog bezet, dan plaatst een controller-run een `🤖 Handoff` met de live test als eerste stap. Een interactieve sessie meldt de houder aan de gebruiker.

Er is geen wachtrij.
Wie het eerst probeert na het vrijkomen, krijgt de stack.

### 4.6 Als de houder crasht of te lang wacht

- Na een crash verloopt de lease vanzelf, uiterlijk 60 minuten na het laatste commando of na de tijd uit `beelink-claim`.
- Bestaat de worktree van de houder niet meer, dan geldt de lease meteen als verlopen.
- De volgende gebruiker hoeft niets op te ruimen. `beelink-up` zet alle containers op één commit, ook na een halve start van de vorige houder.
- Een verlopen lease die niemand overnam, blijft bruikbaar voor de oude houder.
- Heeft iemand anders de lease overgenomen, dan krijgt de oude houder exitcode 75 bij het volgende commando. Het bewijs van de afgebroken test telt niet, en de test begint opnieuw met `beelink-up`.
- De maintainer kan een lease eerder vrijgeven door `lease.json` te verwijderen. Het runbook noemt die stap, met de controle dat de houder niet meer draait.

Mislukt `beelink-up` halverwege, dan houdt de houder de lease en blijft `deployed_commit` leeg.
`beelink-run` weigert dan tot een nieuwe `beelink-up` slaagt.

### 4.7 Directe Compose-commando's

Volledig afdwingen kan niet, omdat elk proces van de gebruiker bij de Podman-socket kan.
Drie maatregelen maken een omweg moeilijk en zichtbaar.

- **Weigeren.** `hhs-up` en `hhs-down` stoppen met een verwijzing naar `beelink-up` als de map van de eigenaar op de host bestaat. Het plan van #24 noemde `just hhs-up -d` voor de gedeelde stack, dus deze fout komt echt voor. Op de Mac bestaat de map niet en verandert er niets.
- **Tonen.** `beelink-status` en `beelink-run` vergelijken het label `com.docker.compose.project.working_dir` van elke container in project `srdp` met de map van de eigenaar. `beelink-status` noemt elke afwijkende container en `beelink-run` weigert dan. Deze controle had de container uit §2.1 gevonden.
- **Voorschrijven.** `AGENTS.md:16` krijgt de regel dat de Beelink-stack alleen via de `beelink-*`-recepten wijzigt. De regel verbiedt daar ook `docker compose up`, `docker restart` en de `docker-*`-recepten.

Een directe `docker restart` of een `docker compose up` in de map van de eigenaar blijft onzichtbaar.

## 5. Wat verandert in bestaande documenten en code

| Plek | Aanname nu | Wijziging |
|---|---|---|
| `docs/demo/beelink-runbook.md:49` | de gebruiker start in "de checkout" | starten gebeurt vanuit een worktree, en de stack draait uit de eigenaar |
| `docs/demo/beelink-runbook.md:54-58` | de status komt uit `deploy/docker` van de eigen checkout | `just beelink-status`, en `docker compose ps` alleen in de map van de eigenaar |
| `docs/demo/beelink-runbook.md:67` | `SRDP_BIND_ADDRESS` staat in `deploy/docker/.env` | dat is de `.env` van de eigenaar |
| `docs/demo/beelink-runbook.md:76-89` | het Zitadel-herstel wist tokens in `deploy/docker` | eerst een lease nemen, dan wissen in de map van de eigenaar |
| `docs/specs/2026-12-21-issue-50-beelink-compose-design.md:15` | één clone waar bouwen en `just` samenkomen | de eigenaar bouwt, en de worktree geeft de opdracht |
| `docs/specs/2026-12-21-issue-50-beelink-compose-design.md:52` | `.env` en certificaten ontstaan in de checkout | ze verhuizen één keer naar de eigenaar |
| `docs/specs/2026-12-21-issue-50-beelink-compose-design.md:95-99` | de drie recepten roepen `docker-*` direct aan | de private recepten doen dat |
| `tests/deploy/test_compose_beelink.py:19` | `RECIPES` noemt de publieke recepten | de lijst noemt de private recepten |
| `docs/reference/hr-model.md:423` | `just hhs-up` en `just hhs-seed` | de tekst noemt voor de Beelink `beelink-up` en `beelink-run` |
| plan van #25, Task 5 | `beelink-up` met één dienst en `hhs-check-lineage` uit de worktree | de vier commando's uit §4.4 |

De spec van #50 blijft als verslag van dat moment staan en krijgt één verwijzing naar deze spec.
De wijzigingen in `Justfile`, het script, de test en het runbook krijgen elk een rij in `DEMO-CHANGES.md`.
Kubernetes verandert niet, omdat dit alleen de demo-overlay raakt (`AGENTS.md:32`).

Voor #64 past het ontwerp zonder extra werk.
`beelink-oidc` draait bij de eigenaar, dus `set_env` schrijft `SRDP_PROJECT_ID` in de `.env` die de stack gebruikt.

## 6. De seriële keten van pad A

Ja, de seriële keten kan vervallen zodra vervolgissue 2 klaar is.
De lease vervangt de blokkades die alleen de stack beschermen.
De inhoudelijke blokkades blijven.

| Blokkade nu | Oordeel | Reden |
|---|---|---|
| #26 wacht op #25 | vervalt | de API heeft de lineage niet nodig, en de body van #26 noemt #25 niet |
| #64 wacht op #25 | vervalt | de Zitadel-stap staat los van de lineage |
| #27 wacht op #26 | vervalt | de body van #27 noemt alleen #24, en die is klaar |
| #39 wacht op #27 | vervalt | de contracttests draaien zonder Docker of Compose |
| #39 wacht op #26 | blijft | de test controleert de router uit #26 |
| #26 wacht op #64 | blijft | de API-test heeft tokens met en zonder de rol `hr-reader` nodig |
| #28 wacht op #26 | blijft | het acceptatiecriterium vraagt een antwoord van de API |
| #29 wacht op #25, #26, #27 en #64 | blijft | het demoscript loopt de hele keten door |

De vier vervallen blokkades zijn op 2026-12-22 van GitHub gehaald in #85.
De vier blijvende blokkades uit de tabel staan er nog, samen zeven relaties op GitHub.
Het enige open plan dat de stack raakt, is dat van #29.
Het mist de stap `just beelink-release`, en een comment op #29 vraagt die toe te voegen.

De issues #19 tot en met #24 zijn al gesloten.
Parallelle branches raken vaker dezelfde regels in `Justfile` en `DEMO-CHANGES.md`.
Dat geeft gewone mergeconflicten en geen conflict op de stack.

## 7. Testen en bewijs

`tests/deploy/test_beelink_stack.py` test het script offline, met tijdelijke git-repositories en een nagebootste aanroep van `just` en `docker`.

- Een tweede worktree krijgt exitcode 75 en de melding met de houder.
- Een verlopen lease en een lease van een verdwenen worktree zijn over te nemen.
- Een stack-commando van de houder verlengt de lease, en maakt een langere claim nooit korter.
- `beelink-up` zet de eigenaar op de commit van de worktree en laat `.env` staan.
- `beelink-up` weigert bij niet gecommitte wijzigingen.
- `beelink-run` weigert zonder lease, zonder geslaagde `up`, bij een afwijkende container en bij `hhs-up`, `hhs-down` en elk recept dat niet met `hhs-` begint.
- Een mislukte `up` laat `deployed_commit` leeg.
- Twee processen die tegelijk claimen, geven precies één houder.

Het live bewijs komt uit vervolgissue 2, met een controller-run en een interactieve sessie.

## 8. Risico's

- **Gedeelde data.** De volumes blijven staan tussen twee gebruikers. `hhs-seed reset` wist de brontabellen, de dlt-staat en de lakehouse-schema's (`projects/hhs-hr/src/seed/__main__.py:35-38`, `:51-52`). Zitadel, Dagster en Marquez houden hun staat. Wie een versie van zo'n dienst verhoogt, kan de database voorgoed migreren en meldt dat in de pull request.
- **Duur van een start.** Hoelang een volledige `up --force-recreate` duurt, is niet gemeten. Vervolgissue 2 meet het. Duurt het te lang, dan is de eerste aanpassing om alleen diensten met een bind mount te forceren.
- **Lopende Dagster-run.** Elke `beelink-up` breekt een geplande run van dat moment af. De schedule start daarna een nieuwe.
- **Oude branch.** Een branch zonder deze recepten kan de stack niet starten. `git merge origin/main` lost dat op.
- **Automatische controle.** Hooks of de auto-modus kunnen in een controller-run een commando weigeren dat buiten de worktree schrijft. Dat is niet gemeten en hoort bij het bewijs van vervolgissue 2.

## 9. Vervolgissues

Alle drie horen in deze repo.
Er is geen issue in de lighthouse-repo nodig, omdat optie 1 afvalt.

### 9.1 "Beelink-stack: vaste eigenaar en lease in de `beelink-*`-recepten"

- [ ] `scripts/beelink_stack.py` en de recepten uit §4.4 bestaan, en de tests uit §7 zijn groen.
- [ ] `tests/deploy/test_compose_beelink.py` is groen met de private recepten.
- [ ] `hhs-up` en `hhs-down` weigeren als de map van de eigenaar bestaat; een test toont beide gevallen.
- [ ] `AGENTS.md`, het runbook, `docs/reference/hr-model.md`, de spec van #50 en `DEMO-CHANGES.md` volgen §5.

### 9.2 "Beelink-stack overzetten naar de clone van de eigenaar"

Geblokkeerd door 9.1.
Voer dit uit als geen run of sessie de stack gebruikt.

- [ ] De stack is gestopt met het oude `just beelink-down` in de hoofdcheckout, zonder `-v`.
- [ ] De clone `~/repositories/srdp-hhs-demo-stack` bestaat, en `.env`, `certs/`, `login-client.pat` en `deploy/zitadel-admin/` zijn ernaartoe gekopieerd zonder de inhoud te tonen.
- [ ] Na `just beelink-up` vanuit een worktree op `origin/main` toont `just beelink-status` geen afwijkende container, en inloggen via Zitadel werkt met de bestaande gebruiker.
- [ ] De vier paden zijn daarna weg uit de hoofdcheckout.
- [ ] Een controller-run in het infra-profiel doorloopt de vier commando's uit §4.4 met exitcode 0.
- [ ] Een interactieve sessie krijgt tijdens die run exitcode 75 met de juiste houder, en krijgt de stack na `beelink-release`.
- [ ] De pull request of het issue noemt de duur van `beelink-up` op een warme buildcache.

### 9.3 "Seriële blokkades van pad A opheffen"

Geblokkeerd door 9.2.

- [ ] De blokkades die volgens §6 vervallen, zijn weg op GitHub, en de blokkades die blijven, staan er nog.
- [ ] Een open plan dat de stack raakt, gebruikt de commando's uit §4.4.

## 10. Zelf gekozen

| Keuze | Reden |
|---|---|
| Een aparte clone als eigenaar | de controller leest de hoofdcheckout, dus die moet op `main` blijven |
| Een clone in plaats van een extra worktree | opruimtools voor worktrees raken hem niet, en hij heeft een eigen `HEAD` en objecten |
| `fetch` uit de lokale worktree | testen kan vóór de push |
| Alleen gecommitte code | het bewijs noemt een commit die iedereen kan ophalen na de push |
| Altijd de hele stack met `--force-recreate` | één regel die ook na een halve start klopt, zonder lijst van diensten |
| Lease als bestand met een korte `flock` | de lease leeft over meerdere commando's en verloopt na een crash |
| Lease in `$XDG_RUNTIME_DIR` | schrijfbaar in het infra-profiel, en leeg na een herstart |
| Worktree als houder | overleeft een handoff en vraagt geen extra invoer |
| 60 minuten, verlengd per commando, met een maximum van 480 | ruimte voor meerdere schedule-ticks, en een crash kost hooguit een uur |
| Geen wachtrij | hooguit zes runs tegelijk (`slots = 6` in `host.toml`), dus opnieuw proberen volstaat |
| Stack blijft na `release` op de laatste commit | scheelt een build per gebruiker |
| Vergelijking in deze spec, zonder ADR | `docs/adr/` beschrijft SRDP zelf, en dit raakt alleen de demo-host |

## 11. Open vragen

Geen.
