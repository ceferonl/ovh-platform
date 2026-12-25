# Ontwerp: een S3-gebruiker per dienst op pad C, en een runbook voor een gelekte sleutel (#388)

Issue: #388.
Basis: `main` op `bc352330`.
Status: goedgekeurd door de maintainer op 2026-12-24, en aangepast bij het plan op 2026-12-25.

## Aanpassingen na de goedkeuring

De paden zijn sinds PR #490 anders: `deploy/opentofu/ovhcloud/pad-c/` heet nu `deploy/opentofu/ovhcloud/lakehouse/`.
Het plan van 2026-12-25 noemt de actuele paden en regels.

- **`hr` krijgt ook `main`.**
  Het lake-onderhoud van #450 kwam na de goedkeuring en draait elke nacht in de code location `hr` (`projects/hr/src/etl/definitions.py:100`).
  Het voegt bestanden samen en verwijdert bestanden in alle schema's, ook in `main` van `cbs-example` (`src/srdp/io/ducklake.py:449-551`).
  Zonder recht op `main` faalt die job op pad C.
  Een eigen gebruiker voor het onderhoud beschermt niets extra, want de job draait met de omgeving van `hr`.
  De sleutel van `hr` opent dus alle zes lagen, en criterium 1 blijft gelden: `cbs-example` leest geen `silver`.
- **De sleutelcontrole herhaalt.**
  Spike #369 mat dat een gewijzigde policy minutenlang wisselende antwoorden gaf (`docs/research/2026-12-24-iceberg-s3-ovhcloud.md`).
  De controle slaagt pas na een reeks goede rondes achter elkaar.
- **Eén voorvoegsel bewaakt beide modules.**
  De nieuwe module heet `module.storage_per_service`, en de bewaking gebruikt `module.storage` zonder punt.
- **De richting van 2026-12-25 in #388 noemt een secret per laag en een instelling in `srdp.toml`.**
  Dat is aanpak B, en de maintainer koos op 2026-12-24 aanpak A.
  De titel en de criteria van #388 en de Definition of Done van de milestone zeggen ook "per dienst", dus aanpak A blijft staan.
  De andere punten van die richting zijn overgenomen: vraag opnieuw vlak voor de eerste live stap, en wacht op #493 en #105.
- **De uitrol heeft een andere volgorde dan stap 3 tot en met 6 van [Uitrol op dev](#uitrol-op-dev).**
  De HelmRelease `srdp` van dev staat vanaf vlak vóór PR 2 op `suspend`.
  Het stilzetten van de schrijvers, de kopie en de controle van de paden gebeuren na de merge van PR 2, vlak voor de wissel.
  Zo ligt dev niet stil tijdens CI en de merge.
  De voorwaarden blijven gelijk: geen schrijver actief tijdens de kopie, en geen wissel zonder gelijke checksums en relatieve paden.

## Doel en reden

Een gelekte S3-sleutel op dev opent nu het hele lakehouse.
De opslagmodule maakt één schrijfsleutel en één leessleutel, allebei op de hele bucket (`deploy/opentofu/ovhcloud/pad-c/modules/storage/main.tf:38-72`).
Na deze wijziging opent een gelekte sleutel alleen de lagen van de dienst die hem heeft.
Een runbook beschrijft wat de operator doet als een sleutel lekt.
OVHcloud geeft geen tijdelijke sleutels, en een ingetrokken credential las in spike #164 nog ongeveer 1540 s (`docs/research/2026-12-23-toegang-opslag-ovhcloud.md`).

## Aanpakken

| Aanpak | Afweging |
|---|---|
| **A. Eén sleutel per dienst, met een policy op de lagen van die dienst** (keuze van de maintainer, 2026-12-24) | Elk proces houdt één sleutel, dus `src/srdp/io/ducklake.py` en dlt veranderen niet. Een gelekte sleutel van `hr` opent alle zes lagen, want dat ene proces leest en schrijft ze allemaal |
| B. Een sleutel per laag en per dienst | Eén losse sleutel opent één laag. Een gelekte pod van `hr` geeft nog steeds alle vijf sleutels. Dit vraagt een DuckDB-secret per laag, een aparte sleutel voor dlt en andere wachtcontainers |
| C. B met een code location per laag | De sterkste scheiding. De keten van `hr` moet dan in vijf processen worden gesplitst, en dat past niet in dit issue |

De tekst van #388 en de Definition of Done van de milestone vragen "per laag".
Beide teksten veranderen na goedkeuring van deze spec, zie [Teksten op GitHub](#teksten-op-github).

## Afbakening

In dit issue:

- de opslag, de secrets, de chart en de ExternalSecrets van pad C,
- een controle die live toont welke sleutel welke laag opent,
- een recept en een runbook om een gelekte sleutel te vervangen.

Niet in dit issue:

- Compose (pad A), pad B, Scaleway, Azure en kind.
  Daar blijven één writer en één reader de standaard, en `srdp.toml` krijgt geen nieuwe instelling.
- Een splitsing van de code location `hr`.
- Rechten in de catalogus.
  De Postgres-rollen `ducklake_writer` en `ducklake_reader` blijven gedeeld, dus elke dienst ziet nog steeds de namen, de kolommen en de statistieken van alle tabellen.
  Kleine tabellen staan als ingelijnde rijen in de catalogus, want SRDP zet bij `ATTACH` geen limiet daarvoor (`src/srdp/io/ducklake.py:479-484`).
  In een lokale proef met DuckDB 2.0.0 gaf een tabel van 10 rijen geen bestand, en een tabel van 11 rijen wel.
  Die rijen vallen buiten het S3-beleid.
- Een nette foutmelding van de API voor een laag die zij niet mag lezen.

## Rechten per dienst

| Dienst | Secret | Recht | Lagen | Reden |
|---|---|---|---|---|
| Dagster `hr` | `srdp-ducklake-s3-hr` | lezen en schrijven | alle zes | de vijf schema's van `projects/hr/src/seed/lakehouse.py:15`, en `main` voor het lake-onderhoud (`projects/hr/src/etl/definitions.py:100`) |
| Dagster `cbs-example` | `srdp-ducklake-s3-cbs-example` | lezen en schrijven | `main` | asset keys van één segment komen in `main` |
| API | `srdp-ducklake-s3-api` | lezen | `main`, `gold`, `platinum` | het draaiboek gebruikt de preview van `platinum` als terugval (`docs/demo/draaiboek.md:316`) |
| DuckDB UI | `srdp-ducklake-s3-duckdb-ui` | lezen | alle zes | de queries van het draaiboek lezen `bronze` tot en met `platinum` (`docs/demo/draaiboek.md:285-305`) |
| Streamlit | `srdp-ducklake-s3-streamlit` | lezen | `platinum` | op pad C draait hier het HR-dashboard (`deploy/kubernetes/srdp-chart/values-hr.yaml:2-5`), en dat leest `platinum.fte_per_ou` (`projects/hr/src/report/data.py:15`) *(r1-f1)* |
| Marimo | `srdp-ducklake-s3-marimo` | lezen | `main` | `projects/cbs-example/notebooks/app.py` |
| Eigenaar van de bucket | geen | eigenaar | alles | alleen voor `padc-down` en de sleutelcontrole |

De indeling van de API en de DuckDB UI is een voorstel.
De API kan de databestanden van `bronze`, `silver` en `quarantine` niet lezen, en een preview van een tabel met bestanden in die lagen geeft op pad C een fout.
Een kleine tabel blijft leesbaar, want haar rijen staan in de catalogus.
Dat geldt in de demo voor `quarantine.hr_employment`, met drie rijen.
Een gelekte S3-sleutel van de API opent die rijen niet, en de API zelf of haar catalogus-login wel. *(r1-f6)*
Zij heeft de afgekeurde HR-rijen niet nodig, want de Dagster-check `no_rejected_rows` geeft al het signaal en het aantal (`projects/hr/src/etl/quarantine.py:33-47`).
Alleen de terugval van stap DP-5 in het draaiboek gebruikt nu de preview van `quarantine`, en die terugval verandert.
De DuckDB UI houdt alle lagen, omdat het een hulpmiddel voor beheerders is en het draaiboek haar zo gebruikt.
Haar gelekte sleutel opent dus nog steeds alles, alleen om te lezen.

## Ontwerp

### Opslagmodule

- De nieuwe indeling komt in een eigen module naast `modules/storage`.
  De bestaande module blijft ongewijzigd tot dev is overgezet, want een nieuwe eigenaar in die module vervangt de live bucket.
  Stage en prod gaan direct naar de nieuwe module, nadat de uitvoerder in de state heeft gezien dat ze geen opslag hebben.
- De bewaking tegen verwijderen dekt beide moduleadressen, in `Justfile:1364` en in `deploy/opentofu/ovhcloud/pad-c/hub/templates/padc-tofu.sh.tftpl:123`.
  Het script op de Atlantis-VM verandert alleen met een hub-apply, en een test dekt beide adressen.
- Een vaste map `services` in de module noemt per dienst de lagen en of hij mag schrijven.
  Dev, stage en prod krijgen zo dezelfde indeling.
- `for_each` over die map maakt per dienst een gebruiker, een credential en een policy, zoals `deploy/opentofu/ovhcloud/storage-access-spike/main.tf:57-111` dat per laag doet.
- Een nieuwe verplichte variabele `lake_prefix` geeft de map van de omgeving, zoals `dev`.
  DuckLake legt een tabel onder `<bucket>/<lake_prefix>/<schema>/<tabel>/`.
  Een test vergelijkt de waarde in elke root met `ducklakeStorage.s3.prefix` in de GitOps-leaf.
- De policy van een dienst heeft drie delen.
  - Objectacties gelden op `<lake_prefix>/<laag>/*` voor elke laag van de dienst.
    Een lezer krijgt alleen `s3:GetObject`.
    Een schrijver krijgt de objectacties van de spike.
  - `s3:ListBucket` geldt op de bucket, met een `Condition` op `s3:prefix` voor `<lake_prefix>/<laag>/` en `<lake_prefix>/<laag>/*`.
    De exacte waarde `<lake_prefix>/` staat er ook in.
  - `s3:GetBucketLocation` geldt op de bucket.
- Een aparte gebruiker is eigenaar van de bucket.
  Volgens de IAM-gids van OVHcloud geldt een impliciete weigering niet voor de eigenaar, en daarom mag een dienst geen eigenaar zijn.
- De module geeft één gevoelige output met de sleutels per dienst, en twee gevoelige outputs met de sleutel van de eigenaar.
  De outputs voor writer en reader vervallen, op dev pas bij het opruimen.
  `_padc-destroy` leest dan de sleutel van de eigenaar in plaats van die van de writer (`Justfile:2941-2942`).

De exacte waarde `<lake_prefix>/` is nodig voor de wachtcontainer, die de hele map van de omgeving opvraagt (`deploy/kubernetes/srdp-chart/values-padc.yaml:244-300`).
Daardoor kan elke sleutel de bestandsnamen van alle lagen zien, en de inhoud alleen van zijn eigen lagen.
Dat houdt de wachtcontainer in alle waardenbestanden gelijk.
De spike testte deze exacte waarde niet, dus de sleutelcontrole meet haar.

### Secrets

- Elke root krijgt een eigen gevoelige output met zes paden `srdp/srdp-ducklake-s3-<dienst>`, elk met `key-id` en `secret`.
  Die output hangt alleen van de nieuwe opslagmodule af, en de paden staan niet in `okms_secrets`.
  `padc-secrets` leest beide outputs en voegt ze samen (nu alleen `okms_secrets`, `Justfile:1489`).
  Een apply met `-target` werkt `okms_secrets` namelijk niet bij, omdat die output ook van Postgres, het netwerk en de load balancer afhangt (`deploy/opentofu/ovhcloud/pad-c/envs/dev/main.tf:124-149`). *(r2-f1)*
  De paden voor writer en reader blijven in de module `secrets` tot het opruimen van dev.
- De sleutel van de eigenaar gaat niet naar Secret Manager.
  Hij staat alleen in de OpenTofu-state en in de outputs van de root.
- `deploy/gitops/srdp/ovhcloud/externalsecrets.yaml` krijgt zes ExternalSecrets, en verliest die voor writer en reader pas bij het opruimen.
  Flux past dit bestand direct na een merge toe, en de chart op dev verandert pas met de pin.
  Haalt een PR ze eerder weg, dan start de oude chart zonder sleutel. *(r1-f2)*
- Het kopcommentaar van `deploy/secrets.toml` noemt de zes Secrets met hun sleutels, zoals het nu `postgres-ca` en `srdp-entra` noemt.
  Ze krijgen geen `[[secret]]`-regel, want zo'n regel laat Compose, kind, Scaleway en Azure een sleutel maken die niemand daar gebruikt.
- `srdp-ducklake-s3-writer` en `srdp-ducklake-s3-reader` blijven in `deploy/secrets.toml` voor de andere omgevingen.
  `padc-secrets` slaat ze over, en `REQUIRED_TOFU_PATHS` in `src/srdp/setup/okms_secrets.py:42-50` noemt de zes nieuwe paden.

### Chart

- `values.yaml` krijgt `ducklakeStorage.s3.keySecrets`, een map met de sleutels `api`, `duckdbUi`, `marimo` en `streamlit`.
  De standaardwaarde is overal `srdp-ducklake-s3-reader`, dus een deploy zonder eigen waarde verandert niet.
- De templates van de vier apps gebruiken die waarde voor de env en voor de wachtcontainer.
  Nu staat de naam vast in `templates/_helpers.tpl:172` en in elke template.
- `values-padc.yaml` zet de vier namen, en geeft `cbs-example` en `hr` hun eigen Secret.
  De code location `hr` deelt haar wachtcontainer nu via een YAML-anker met `cbs-example` (`values-padc.yaml:244` en `:401`), en krijgt een eigen kopie.
- Compose krijgt geen tegenhanger, want het gedrag van de standaard blijft gelijk.
  De milestone sluit een wijziging aan pad A uit.

### Sleutelcontrole

`just padc-s3-key-check <env>` toont live wat elke sleutel mag.
`tofu test` gebruikt een mock-provider en bewijst alleen de tekst van de policy.

- De eigenaar legt een klein testobject in elke laag en ruimt het na afloop op, ook na een fout.
- Elke dienstsleutel probeert lezen, opvragen en schrijven op elke laag.
- Het recept toont per combinatie toegestaan of geweigerd.
  Het slaagt als alle uitkomsten vijf minuten lang gelijk zijn aan de tabel hierboven, en faalt als dat na twintig minuten niet lukt.
- Met een oude sleutel in de omgeving meldt het recept of S3 die sleutel nog aanneemt.
  Alleen HTTP 403 `SignatureDoesNotMatch` telt als geweigerd, want een 404 betekent in de spike dat S3 de sleutel nog aanneemt.
- Geen sleutel komt in de uitvoer of in argv.

### Een gelekte sleutel vervangen

`padc-apply` kan een gebruiker niet vervangen.
`plan_guard` stopt elk plan dat iets in de opslag verwijdert (`src/srdp/setup/plan_guard.py`, `find_false_recreates`).
Die regel blijft gelden voor `padc-apply` en Atlantis.

`just padc-s3-key-replace <env> <dienst>` doet daarom deze stappen.

1. Het bewaart de huidige sleutel van de dienst in een bestand met mode 600 in `~/.config/platform/`.
   Een herhaalde run overschrijft dat bestand niet. *(r1-f7)*
2. Het maakt een plan met `-replace` op de gebruiker van die ene dienst, en met `-target` op de gebruiker, de credential en de policy van die dienst.
   Zo houdt ander openstaand werk, zoals een gewijzigde node, het vervangen niet tegen. *(r1-f4)*
3. Een eigen controle accepteert alleen wijzigingen op die drie adressen.
   Elke wijziging op een ander adres stopt het recept.
   Op de drie adressen mag het plan vervangen of aanmaken, ook na een halve apply met een tainted gebruiker.
   Een herhaalde run maakt het werk zo af. *(r1-f3)*
4. Het past het opgeslagen plan toe.
   OpenTofu verwijdert de oude gebruiker eerst.
5. Het controleert dat de output met de zes paden een andere sleutel geeft dan het bewaarde bestand.
   Dit is dezelfde output die `padc-secrets` leest.
6. Het draait `just padc-secrets <env>`, ververst de ExternalSecret en herstart de pods van de dienst.

In een lokale proef met OpenTofu 1.13.13 en `terraform_data` werkte een apply met `-target` de output bij die alleen van de opslagmodule afhangt.
Een output die ook van een andere module afhangt, hield de oude waarde. *(r2-f1)*
De controle staat in een eigen module, want Atlantis gebruikt `plan_guard.py` ook en mag deze uitzondering niet krijgen.
De dienst werkt niet tussen stap 4 en het einde van stap 6.

### Runbook

`docs/12-leaked-s3-key.md` komt in de navigatie naast `docs/11-operator-mesh.md`, in het Engels en in de stijl voor procedures.
Het bevat:

- hoe de operator bepaalt van welke dienst de sleutel is, en welke lagen dus open lagen,
- het vervangen met `just padc-s3-key-replace`, en wat de operator doet als het halverwege stopt,
- het meten van de weigering met de bewaarde oude sleutel, en daarna het verwijderen van dat bestand,
- de rijen van kleine tabellen, die in de catalogus staan en die een S3-sleutel dus niet opent of afschermt,
- de waarschuwing dat alleen een credential intrekken geen noodrem is, met de gemeten tijden en het aantal metingen,
- de grens van dit middel, namelijk dat de weigering in de spike pas na 34 s tot 177 s kwam,
- de sleutel van de eigenaar.
  Zijn gebruiker vervangen vervangt ook de bucket, want `owner_user_id` wijzigen maakt de bucket opnieuw volgens de documentatie van de provider.
  Bij een lek van deze sleutel bouwt de operator de omgeving opnieuw op met `padc-down` en `padc-up`, volgens "Destroy through Atlantis" in `docs/06-deployment.md`. *(r1-f5)*

### Uitrol op dev

De nieuwe eigenaar vraagt een nieuwe bucket.
#356 wilde de lakehouse-bucket van dev al vervangen vanwege de naam.
De maintainer koos op 2026-12-24 voor één bucketwissel, en die gebeurt in #388.
Dev blijft staan, en de data gaat mee. *(r1-f2, r1-f5)*

De wissel begint pas als #356 klaar is met de namen en de upgrade van de chart.
Dan kent `deploy/gitops/srdp/base/helmchart.yaml` de nieuwe `valuesFiles` en de nieuwe cosign-regex.
#356 hernoemt ook de map `pad-c`, dus de paden en regelnummers in deze spec gelden voor `main` op `bc352330`.
De stappen komen uit sectie 5.4 van het ontwerp van #356, aangevuld met de sleutels per dienst.

1. PR 1 zet de nieuwe module op dev naast `module.storage`, met zes nieuwe paden en ExternalSecrets, de bewaking op beide adressen en de chart met `keySecrets`.
   De naam van de bucket volgt uit `local.name`, dus zonder `hhs`.
   Na de merge volgen een hub-apply, `just padc-apply dev` en `just padc-secrets dev`.
   Het platform schrijft nog naar de oude bucket.
2. Een release van de chart bevat `keySecrets`.
   Geen ander issue pint dev tussen PR 1 en PR 2 op een nieuwere chart, want `values-padc.yaml` noemt dan al de nieuwe Secrets.
   De pin op dev verandert nog niet, want de nieuwe sleutels openen de oude bucket niet.
3. Alles wat schrijft, staat stil: de schedules, de sensoren en de lopende runs.
   De uitvoerder legt het aantal rijen per tabel vast.
4. De uitvoerder kopieert alle objecten met de sleutel van de nieuwe eigenaar en een leessleutel van de oude bucket, en vergelijkt aantal, grootte en checksum.
5. De uitvoerder controleert in de catalogus dat elk bestandspad relatief is.
   Bij een absoluut pad stopt de wissel.
6. PR 2 wijst de chartwaarden naar de nieuwe bucket en zet de pin op de nieuwe chart, in één merge.
   Vlak daarna volgen `just padc-apply dev` en `just padc-secrets dev`, en de uitvoerder zet het bewaarde basispad in de catalogus op de nieuwe bucket.
   Dat basispad is nodig voor dlt, dat zonder `OVERRIDE_DATA_PATH` koppelt (`projects/hr/src/etl/ingest.py:65-76`).
7. Het aantal rijen per tabel is gelijk aan stap 3, en de sleutelcontrole slaagt.
8. De schrijvers starten.
   Eén load via dlt en één run van de keten van `hr` slagen.
9. De uitvoerder vervangt als oefening de sleutel van één app, en meet de weigering van de oude sleutel.
10. PR 3 ruimt op.
    De oude module en de paden voor writer en reader gaan uit de state met `removed` en `destroy = false`, zoals in `deploy/opentofu/ovhcloud/pad-c/envs/dev/main.tf:108-122`.
    De ExternalSecrets en de outputs voor writer en reader verdwijnen.
11. De oude bucket en zijn twee gebruikers verdwijnen, en de eigenaar van het account verwijdert de oude paden uit Secret Manager.
    Zolang ze bestaan, opent een gelekte oude sleutel nog een kopie van alle data.

Tot stap 8 is de terugweg het terugdraaien van PR 2 en van het basispad, want de oude bucket is niet gewijzigd.
Vanaf stap 8 vraagt de terugweg eerst een kopie van de nieuwe bestanden naar de oude bucket, met de schrijvers weer stil.
Stap 3 tot en met 8 leggen dev stil voor andere sessies, dus de uitvoerder controleert eerst dat niemand dev gebruikt.
Tot stap 11 klaar is, blijft #388 open, en elke PR zegt wat niet getest is.

## Tests

- `tofu test` op de opslagmodule controleert per dienst de policy, de eigenaar en de outputs.
  Eén run toont dat geen enkele `Resource` of `Condition` van `cbs-example` naar een andere laag dan `main` wijst.
- De bestaande tests in `tests/deploy/test_pad_c.py`, `tests/deploy/test_gitops.py` en `tests/setup/test_okms_secrets.py` volgen de nieuwe namen.
- Een charttest toont dat een render zonder `keySecrets` gelijk blijft, en dat pad C elke dienst zijn eigen Secret geeft.
- Een test vergelijkt de namen in de module, de ExternalSecrets, de chart en het commentaar in `deploy/secrets.toml`.
- Een charttest legt voor pad C de image van elke app naast de lagen in de map `services`, zodat een andere app achter dezelfde dienst opvalt.
- De twee recepten krijgen offline tests met een nagemaakte S3-client en nagemaakte plannen.
  Eén plan raakt ook de bucket, en de controle weigert het.
  Eén plan komt na een halve apply, en de controle accepteert het.
- Een test toont dat de output met de zes paden alleen naar de opslagmodule verwijst, en dat `padc-secrets` beide outputs leest.

## Documentatie

- `docs/reference/keuzes-nu-en-later.md`, rij "Toegang tot de opslag", noemt pad C met een sleutel per dienst.
- `docs/demo/draaiboek.md:651` noemt de nieuwe stand.
- De terugval van DP-5 (`docs/demo/draaiboek.md:356`) wordt de check in Dagster als de DuckDB UI ontbreekt, en anders het stapbeeld.
- `docs/06-deployment.md` en `docs/specs/2026-12-22-pad-c-ovhcloud-productie-design.md` noemen de sleutels per dienst.
- `.github/instructions/deploy.instructions.md` noemt de Secrets van pad C.
- `DEMO-CHANGES.md` en `CHANGELOG.md` krijgen een regel.

## Teksten op GitHub

Na goedkeuring van deze spec zijn deze teksten veranderd.
Daarnaast krijgt #388 #356 als blokkade, en verhuist de bucketwissel in de spec van #356 naar #388.

- **Titel van #388:** "S3-gebruiker per dienst en runbook voor een gelekte sleutel in pad C".
- **Criterium 1:** de opslagmodule maakt per dienst een S3-gebruiker met een policy op zijn lagen.
  `tofu test` toont de policy, en `just padc-s3-key-check dev` toont dat de sleutel van `cbs-example` geen `silver/` kan lezen.
- **Criterium 3:** `deploy/secrets.toml` noemt elk Secret en elke sleutel per dienst.
- **Criterium 4:** de keten van `hr` draait op dev met de sleutels per dienst.
- **Definition of Done van de milestone:** "per laag" wordt "per dienst".

## Risico's

- De exacte waarde `<lake_prefix>/` in de `Condition` is niet getest op OVHcloud.
  Weigert OVHcloud haar, dan krijgt de wachtcontainer een prefix per dienst.
- Het is onbekend of OVHcloud een grens stelt aan het aantal S3-gebruikers per project.
  Dit ontwerp maakt er zeven in plaats van twee.
- De tijd tot een weigering berust op één meting per sleutel.
  De oefening op dev voegt een meting toe.

## Over aan de uitvoerder

- De namen van variabelen, outputs en testbestanden.
- De vorm van de uitvoer van de sleutelcontrole.
- De manier waarop het recept de ExternalSecret ververst en de pods herstart.
