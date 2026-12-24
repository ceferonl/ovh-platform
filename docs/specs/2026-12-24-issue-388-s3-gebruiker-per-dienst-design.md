# Ontwerp: een S3-gebruiker per dienst op pad C, en een runbook voor een gelekte sleutel (#388)

Issue: #388.
Basis: `main` op `bc352330`.
Status: concept, wacht op goedkeuring van de maintainer.

## Doel en reden

Een gelekte S3-sleutel op dev opent nu het hele lakehouse.
De opslagmodule maakt één schrijfsleutel en één leessleutel, allebei op de hele bucket (`deploy/opentofu/ovhcloud/pad-c/modules/storage/main.tf:38-72`).
Na deze wijziging opent een gelekte sleutel alleen de lagen van de dienst die hem heeft.
Een runbook beschrijft wat de operator doet als een sleutel lekt.
OVHcloud geeft geen tijdelijke sleutels, en een ingetrokken credential las in spike #164 nog ongeveer 1540 s (`docs/research/2026-12-23-toegang-opslag-ovhcloud.md`).

## Aanpakken

| Aanpak | Afweging |
|---|---|
| **A. Eén sleutel per dienst, met een policy op de lagen van die dienst** (keuze van de maintainer, 2026-12-24) | Elk proces houdt één sleutel, dus `src/srdp/io/ducklake.py` en dlt veranderen niet. Een gelekte sleutel van `hr` opent alle vijf lagen, want dat ene proces leest en schrijft ze allemaal |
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
  Kleine tabellen kunnen als ingelijnde rijen in de catalogus staan, want SRDP zet bij `ATTACH` geen limiet daarvoor (`src/srdp/io/ducklake.py:479-484`).
  Die rijen vallen buiten het S3-beleid.
- Een nette foutmelding van de API voor een laag die zij niet mag lezen.

## Rechten per dienst

| Dienst | Secret | Recht | Lagen | Reden |
|---|---|---|---|---|
| Dagster `hr` | `srdp-ducklake-s3-hr` | lezen en schrijven | `bronze`, `silver`, `gold`, `platinum`, `quarantine` | de vijf schema's van `projects/hr/src/seed/lakehouse.py:15` |
| Dagster `cbs-example` | `srdp-ducklake-s3-cbs-example` | lezen en schrijven | `main` | asset keys van één segment komen in `main` |
| API | `srdp-ducklake-s3-api` | lezen | `main`, `gold`, `platinum` | het draaiboek gebruikt de preview van `platinum` als terugval (`docs/demo/draaiboek.md:316`) |
| DuckDB UI | `srdp-ducklake-s3-duckdb-ui` | lezen | alle zes | de queries van het draaiboek lezen `bronze` tot en met `platinum` (`docs/demo/draaiboek.md:285-305`) |
| Streamlit | `srdp-ducklake-s3-streamlit` | lezen | `main` | `projects/cbs-example/streamlit/app.py:26-33` |
| Marimo | `srdp-ducklake-s3-marimo` | lezen | `main` | `projects/cbs-example/notebooks/app.py` |
| Eigenaar van de bucket | geen | eigenaar | alles | alleen voor `padc-down` en de sleutelcontrole |

De indeling van de API en de DuckDB UI is een voorstel.
De API verliest `bronze`, `silver` en `quarantine`, en een preview van die lagen geeft op pad C een fout.
Zij heeft de afgekeurde HR-rijen niet nodig, want de Dagster-check `no_rejected_rows` geeft al het signaal en het aantal (`projects/hr/src/etl/quarantine.py:33-47`).
Alleen de terugval van stap DP-5 in het draaiboek gebruikt nu de preview van `quarantine`, en die terugval verandert.
De DuckDB UI houdt alle lagen, omdat het een hulpmiddel voor beheerders is en het draaiboek haar zo gebruikt.
Haar gelekte sleutel opent dus nog steeds alles, alleen om te lezen.

## Ontwerp

### Opslagmodule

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
  De outputs voor writer en reader vervallen, ook in de drie roots.

De exacte waarde `<lake_prefix>/` is nodig voor de wachtcontainer, die de hele map van de omgeving opvraagt (`deploy/kubernetes/srdp-chart/values-padc.yaml:244-300`).
Daardoor kan elke sleutel de bestandsnamen van alle lagen zien, en de inhoud alleen van zijn eigen lagen.
Dat houdt de wachtcontainer in alle waardenbestanden gelijk.
De spike testte deze exacte waarde niet, dus de sleutelcontrole meet haar.

### Secrets

- De module `secrets` maakt zes paden `srdp/srdp-ducklake-s3-<dienst>` met `key-id` en `secret`, in plaats van de paden voor writer en reader.
- De sleutel van de eigenaar gaat niet naar Secret Manager.
  Hij staat alleen in de OpenTofu-state en in de outputs van de root.
- `deploy/gitops/srdp/ovhcloud/externalsecrets.yaml` krijgt zes ExternalSecrets, en verliest die voor writer en reader.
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
- Het recept toont per combinatie toegestaan of geweigerd, en stopt met een fout als één uitkomst afwijkt van de tabel hierboven.
- Met een oude sleutel in de omgeving meldt het recept of S3 die sleutel nog aanneemt.
  Alleen HTTP 403 `SignatureDoesNotMatch` telt als geweigerd, want een 404 betekent in de spike dat S3 de sleutel nog aanneemt.
- Geen sleutel komt in de uitvoer of in argv.

### Een gelekte sleutel vervangen

`padc-apply` kan een gebruiker niet vervangen.
`plan_guard` stopt elk plan dat iets onder `module.storage.` verwijdert (`src/srdp/setup/plan_guard.py`, `find_false_recreates`).
Die bewaking blijft zoals zij is.

`just padc-s3-key-replace <env> <dienst>` doet daarom deze stappen.

1. Het maakt een plan met `-replace` op de gebruiker van die ene dienst.
2. Een eigen controle accepteert het plan alleen als het precies de gebruiker, de credential en de policy van die dienst vervangt.
   Elke andere wijziging stopt het recept.
3. Het past het opgeslagen plan toe.
   OpenTofu verwijdert de oude gebruiker eerst.
4. Het draait `just padc-secrets <env>`, ververst de ExternalSecret en herstart de pods van de dienst.

De controle staat in een eigen module, want een wijziging aan `plan_guard.py` vraagt ook een apply van de hub (`deploy/opentofu/ovhcloud/pad-c/hub/atlantis.tf:153`).
De dienst werkt niet tussen stap 3 en het einde van stap 4.

### Runbook

`docs/12-leaked-s3-key.md` komt in de navigatie naast `docs/11-operator-mesh.md`, in het Engels en in de stijl voor procedures.
Het bevat:

- hoe de operator bepaalt van welke dienst de sleutel is, en welke lagen dus open lagen,
- het vervangen met `just padc-s3-key-replace`, en daarna het meten van de weigering met de oude sleutel,
- de waarschuwing dat alleen een credential intrekken geen noodrem is, met de gemeten tijden en het aantal metingen,
- de grens van dit middel, namelijk dat de weigering in de spike pas na 34 s tot 177 s kwam,
- de sleutel van de eigenaar.
  Zijn gebruiker vervangen vervangt ook de bucket, want `owner_user_id` wijzigen maakt de bucket opnieuw volgens de documentatie van de provider.
  Bij een lek van deze sleutel bouwt de operator de omgeving opnieuw op met `padc-down` en `padc-up`.

### Uitrol op dev

De nieuwe eigenaar vervangt de bucket, en `plan_guard` stopt zo'n plan.
Dev krijgt daarom een verse installatie, en de data op dev is synthetisch.

1. Draai `just padc-down dev` vóór de merge.
   Het recept leest nu de outputs van de writer uit de state (`Justfile:2941-2942`), en de nieuwe versie leest die van de eigenaar.
2. Merge, en breng een release van de chart uit, want dev draait een vaste chartversie (`deploy/gitops/clusters/ovhcloud/dev/apps/srdp-values.yaml:7`).
3. Draai `just padc-up dev`.
4. Draai de sleutelcontrole en de keten van `hr`.
5. Vervang als oefening de sleutel van één app, en meet de weigering van de oude sleutel.
6. Laat de eigenaar van het account de oude paden voor writer en reader uit Secret Manager verwijderen.
   Het apply-account heeft daar geen recht op.

Stap 1 raakt andere sessies die dev gebruiken, dus de uitvoerder controleert dat eerst.
Lukt de live run niet in dezelfde PR, dan blijft #388 open en zegt de PR wat niet getest is.

## Tests

- `tofu test` op de opslagmodule controleert per dienst de policy, de eigenaar en de outputs.
  Eén run toont dat geen enkele `Resource` of `Condition` van `cbs-example` naar een laag van `hr` wijst.
- De bestaande tests in `tests/deploy/test_pad_c.py`, `tests/deploy/test_gitops.py` en `tests/setup/test_okms_secrets.py` volgen de nieuwe namen.
- Een charttest toont dat een render zonder `keySecrets` gelijk blijft, en dat pad C elke dienst zijn eigen Secret geeft.
- Een test vergelijkt de namen in de module, de ExternalSecrets, de chart en het commentaar in `deploy/secrets.toml`.
- De twee recepten krijgen offline tests met een nagemaakte S3-client en nagemaakte plannen.
  Eén plan raakt ook de bucket, en de controle weigert het.

## Documentatie

- `docs/reference/keuzes-nu-en-later.md`, rij "Toegang tot de opslag", noemt pad C met een sleutel per dienst.
- `docs/demo/draaiboek.md:651` noemt de nieuwe stand.
- De terugval van DP-5 (`docs/demo/draaiboek.md:356`) wordt de check in Dagster als de DuckDB UI ontbreekt, en anders het stapbeeld.
- `docs/06-deployment.md` en `docs/specs/2026-12-22-pad-c-ovhcloud-productie-design.md` noemen de sleutels per dienst.
- `.github/instructions/deploy.instructions.md` noemt de Secrets van pad C.
- `DEMO-CHANGES.md` en `CHANGELOG.md` krijgen een regel.

## Teksten op GitHub

Na goedkeuring van deze spec veranderen deze teksten.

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
