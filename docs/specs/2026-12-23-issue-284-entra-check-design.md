# Ontwerp: `just`-recept dat de Entra-login van de demo test (#284)

Issue: #284.
Basis: `main` op `c266e12`.

## Doel en reden

Vlak voor de demo moet de Entra-login opnieuw slagen op de omgeving van de demo (#89, later #282 voor OVHcloud).
Nu is dat een handmatige procedure in `docs/reference/zitadel-entra.md` (regels 194-223) of een wegwerpscript.
Een `just`-recept maakt de controle herhaalbaar en geeft een uitkomst die je in een comment kunt zetten.

Succes betekent dat één commando op de Beelink zegt of drie stappen slagen.
Die stappen zijn de login van `hr-demo` via de knop Microsoft, de rol `hr-reader` in het token en status 200 op `GET /catalog/tables`.
Faalt een stap, dan eindigt het recept met een exitcode anders dan 0.

## Wat er al is

- De test van 2026-12-22 op de Beelink was volledig automatisch, met Playwright en het wachtwoord uit `~/.config/srdp-hhs/entra-user.secrets`.
  Microsoft vroeg geen MFA.
  Het script klikte "Stay signed in?" weg (`#idBtn_Back`) en accepteerde de consent (`#idSIButton9`).
  Dat script was een wegwerpscript buiten de repo.
- `hhs-record` start Playwright Chromium headless uit de groep `recording` (`Justfile:371-372`, `pyproject.toml:101-104`).
- `trusted_ca_home` in `e2e/record.py:351` maakt een tijdelijke HOME met een NSS-database die het mkcert-CA vertrouwt.
- `RecordSettings` in `e2e/record.py:155-170` leest de instellingen met `env_prefix="SRDP_"`, en het CA uit `SSL_CERT_FILE`.
- `DemoSettings` in `e2e/oeapi.py:166-170` leest `SRDP_PROJECT_ID` uit `deploy/docker/.env` als de omgeving het niet zet.
- De rol staat in de claim `urn:zitadel:iam:org:project:<project-id>:roles`, als object met de rol als sleutel (`docs/reference/zitadel-entra.md:112-114`).
- `/catalog/tables` heeft geen rolcontrole (`docs/reference/zitadel-entra.md:228`).
  Stap 3 bewijst dus dat de API het token accepteert, en zegt niets over de rol.
- `beelink-run <recipe>` draait een recept van de clone die de stack bezit, op de gedeelde stack (`Justfile:419`).
- De Justfile-variabele `domain` komt uit `srdp.toml` `[deploy] domain` (`Justfile:21`).
- `e2e/conftest.py:13` meldt dat de Entra-login een handmatige test is (#28).

## Aanpakken

| Aanpak | Afweging |
|---|---|
| **A. Eigen script `e2e/entra_check.py` met recept `hhs-entra-check`** (keuze van de maintainer, 2026-12-23) | Los van de demorun, getypeerd en te testen, en het hergebruikt de bouwstenen van `hhs-record` |
| B. Een pytest-test in `e2e/` | Die zou ook in `hhs-demo` meedraaien, en dan hangt de dubbele demorun af van de Entra-tenant |
| C. Een shellrecept rond het wegwerpscript | Ongetypeerd en zonder tests, wat niet past bij de Python-regels van het project |

## Ontwerp

**Recept.** `hhs-entra-check` in de Justfile, naast `hhs-record`.
Het draait met `uv run --group recording` en de extras die het script nodig heeft, installeert Chromium met `playwright install chromium` en geeft alleen Python het CA via `SSL_CERT_FILE`, net als `hhs-record`.
Het zet `SRDP_DOMAIN` op `{{domain}}`.
Op de Beelink draait het als `just beelink-run hhs-entra-check`.

**Script.** `e2e/entra_check.py` doet drie stappen, in deze volgorde.

De logica zonder browser staat in een eigen module zonder import van `playwright` of `e2e/record.py`, zoals `e2e/record_session.py` naast `e2e/record.py` staat.
Die logica is het token van de pagina lezen, de rol uit de JWT halen, de uitvoer en de exitcode maken, en de instellingen lezen.
Alleen `e2e/entra_check.py` importeert `playwright`.
CI en de commit-gate installeren de groep `recording` niet (`.github/workflows/ci.yml:100`, `lighthouse.toml:30`), en `e2e/record.py:19` importeert `playwright` bovenaan.
*(eigen keuze na spec-review, r1-f1)*

1. `login`: open `https://api.<domain>/oauth2/sign_out` en daarna `https://api.<domain>/token`.
   Klik in Zitadel op *Microsoft*.
   Vul bij Microsoft de gebruiker en het wachtwoord in, kies *No* bij "Stay signed in?" en accepteer een consent.
   De stap slaagt als de pagina `/token` "Signed in as" met de Entra-gebruiker toont en een JWT bevat.
   De vergelijking met `ENTRA_USER_HR_DEMO` negeert hoofdletters, want de pagina toont het e-mailadres uit `x-auth-request-email` (`src/srdp/api/main.py:120`). *(eigen keuze na spec-review, r1-f3)*
2. `role`: decodeer het middelste deel van de JWT en controleer dat de claim `urn:zitadel:iam:org:project:<project-id>:roles` de sleutel `hr-reader` heeft.
3. `catalog`: `GET https://api.<domain>/catalog/tables` met `Authorization: Bearer <token>` geeft 200.

Faalt een stap, dan slaan de volgende stappen over.

**Instellingen.** Een `BaseSettings` met `env_prefix="SRDP_"` en `hide_input_in_errors=True`, naar het voorbeeld van `RecordSettings`.
De velden zijn het domein, het CA uit `SSL_CERT_FILE`, het pad van `entra-user.secrets` met standaard `~/.config/srdp-hhs/entra-user.secrets`, en het project-id.
Het project-id komt uit `SRDP_PROJECT_ID` of uit `deploy/docker/.env`, zoals in `DemoSettings`.
De gebruiker komt uit de key `ENTRA_USER_HR_DEMO` en het wachtwoord uit `ENTRA_PASSWORD_HR_DEMO`, als `SecretStr`.

**Uitvoer.** Eén regel per stap, met `ok` of `FAIL` en een korte reden, bijvoorbeeld `role: FAIL - hr-reader missing from roles`.
Een overgeslagen stap krijgt `SKIP`.
De laatste regel noemt het domein en de exitcode.
De uitvoer bevat geen token, geen wachtwoord, geen cookie en geen screenshot.
De Entra-gebruiker mag in de uitvoer staan, zoals in de comment van 2026-12-22.

**Exitcodes.** 0 als alle stappen slagen, 1 als een stap faalt.
Een fout in de instellingen, zoals een ontbrekend secretsbestand, geeft 2.
Via `beelink-run` betekenen 1 en 2 ook een weigering of een gebruiksfout van `scripts/beelink_stack.py` (regels 826-828).
Het oordeel is daarom de laatste regel van de uitvoer, met het domein en de exitcode, en die regel drukt een weigering nooit af. *(eigen keuze na spec-review, r1-f2)*

**Eerste login.** Het script vult *Complete your data* niet in en maakt geen gebruiker aan.
Toont Zitadel dat formulier, dan faalt `login` met een verwijzing naar "Inloggen met Entra" in `docs/reference/zitadel-entra.md`.
Een nieuwe gebruiker heeft de rol toch nog niet, want die kent een mens toe via *Authorizations*.

**Onbekende pagina.** Toont Microsoft of Zitadel een pagina die het script niet kent, zoals een MFA-vraag, dan faalt `login` binnen een vaste tijd.
De reden noemt de host en de titel van de pagina, zonder de inhoud.

**Docs.** `docs/reference/zitadel-entra.md` noemt het recept onder "Het token van de Entra-gebruiker controleren", als herhaalbare vorm van de stappen daar.
De sectie "Controleren met de API" verandert niet, want `tests/docs/test_reference.py` legt die vast.

**Tests.** Unit-tests onder `tests/e2e/test_entra_check.py`, offline en met synthetische waarden:

- het token en de regel "Signed in as" uit de tekst van de pagina `/token` halen;
- de rol uit een synthetische JWT lezen, met en zonder `hr-reader`, en met een ontbrekende claim;
- de exitcode en de regels van de uitvoer uit de uitkomsten van de stappen;
- de instellingen lezen uit een synthetisch secretsbestand en een synthetische `.env`.

De browser en het netwerk testen alleen een echte run op de Beelink (AC 3 van #284).

## Buiten dit ontwerp

- De controle tegen de demodatum en de vervaldatum van het client secret (#89).
  #284 zet alleen de vervaldatum als comment op #89, opgezocht in de Entra-portal.
- Een omgeving op OVHcloud (#282).
  Die hoeft alleen een ander domein en CA mee te geven, en misschien een ander secretsbestand.
- De negatieve controles op `/persons` (401 en 403).
- De melding in `e2e/conftest.py:13` blijft staan, want `hhs-demo` test de Entra-login nog steeds niet.

## Voor de bouwer

- De selectors komen uit de test van 2026-12-22: `input[name=loginfmt]`, `#idSIButton9`, `#idBtn_Back` en de knop met de tekst *Microsoft*.
  Het wachtwoordveld vond dat script met de placeholder *Password*, en Microsoft noemt het veld `input[name=passwd]`.
  `#idSIButton9` is achtereenvolgens *Next*, *Sign in* en *Accept*.
  De volgorde was de knop *Microsoft* in Zitadel, de gebruiker met *Next*, het wachtwoord met *Sign in*, "Stay signed in?" met *No* (`#idBtn_Back`), de consent met *Accept* als Microsoft die toont, en dan `/token`. *(eigen keuze na spec-review, r1-f4)*
  Microsoft verandert die soms, dus houd ze bij elkaar in constanten.
- De vaste tijd voor `login` en voor elke pagina kiest de bouwer.
- Of `trusted_ca_home` uit `e2e/record.py` geïmporteerd wordt of naar een gedeelde module gaat, kiest de bouwer, zolang er geen kopie ontstaat.
