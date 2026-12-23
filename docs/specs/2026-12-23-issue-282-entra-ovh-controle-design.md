# Entra-login en client secret controleren op OVHcloud (#282)

Dit ontwerp wacht op #284 en op #287.

## Doel

Vlak voor een demo op OVHcloud moet vaststaan dat de Entra-login op een omgeving van pad C werkt.
Het client secret van de Entra-app die Zitadel daar gebruikt, mag niet vóór of tijdens de demo verlopen.
#89 doet dezelfde controle voor de Beelink.
#284 bouwt het `just`-recept dat de login met headless Chrome test.

## Wat er nu is

- `padc-up` roept `padc-oidc` aan ([Justfile:1356](../../Justfile)).
  `padc-oidc` draait `srdp.setup.padc_oidc`, dat `ensure_hhs_project` aanroept ([padc_oidc.py:87](../../src/srdp/setup/padc_oidc.py)).
  Die functie zet het HHs-project, de rol `hr-reader`, de rollen in het token en de service accounts via `provision_hhs` ([local_secrets.py:921](../../src/srdp/setup/local_secrets.py)).
- `ensure_hhs_project` geeft `provision_hhs` geen Entra-gebruiker mee (`None`, [local_secrets.py:921](../../src/srdp/setup/local_secrets.py)).
  Pad C geeft `hr-demo` dus geen rol `hr-reader`.
- `provision_hhs` kan die rol pas geven als `hr-demo` in Zitadel bestaat ([local_secrets.py:676-680](../../src/srdp/setup/local_secrets.py)).
  De gebruiker ontstaat pas bij een eerste login met Microsoft, omdat de IdP `isAutoCreation: False` heeft ([local_secrets.py:711-712](../../src/srdp/setup/local_secrets.py)).
- `ensure_entra_idp` ([local_secrets.py:688](../../src/srdp/setup/local_secrets.py)) draait alleen in de Compose-route `ensure_compose_hhs` ([local_secrets.py:788](../../src/srdp/setup/local_secrets.py)).
  Pad C heeft dus geen IdP `Microsoft`.
- `ensure_entra_idp` wijzigt een bestaande IdP niet ([local_secrets.py:691-700](../../src/srdp/setup/local_secrets.py)).
  Een nieuw secret in `entra.secrets` komt dus niet vanzelf in Zitadel.
- De app-registratie `srdp-hhs-demo-zitadel` heeft alleen redirect-URI's voor `auth.srdp.localhost` ([zitadel-entra.md:159-161](../reference/zitadel-entra.md)).
- Een omgeving van pad C heeft het domein `<env>.hhs.<padc_zone>` ([Justfile:848](../../Justfile)).
  De `padc-*`-recepten accepteren alleen `dev`, `stage` en `prod` ([Justfile:584](../../Justfile)).
- Op OVHcloud draait nu geen cluster ([draaiboek.md:32-33](../demo/draaiboek.md)).

## Aanpakken

1. **Een eigen issue van pad C richt Entra en `hr-demo` in, en #282 blijft een controle.**
   De maintainer koos deze aanpak.
   De milestone Demo sluit bouwwerk uit, en het inrichten hoort bij pad C.
   Na elke `padc-down` en `padc-up` staat de IdP er weer.
2. #282 doet ook het inrichten.
   Deze aanpak valt af, omdat #282 dan bouwwerk in de milestone Demo zet.
3. Iemand richt Zitadel met de hand in via de console.
   Deze aanpak valt af, omdat het na elke herbouw opnieuw moet en de milestone herhaalbare controles vraagt.

## Besluiten van de maintainer (2026-12-23)

- #287 in de milestone van pad C zet de IdP `Microsoft` en de rol `hr-reader` voor `hr-demo` in Zitadel van pad C.
  #282 wacht op dat issue.
- Zitadel op OVHcloud gebruikt dezelfde app-registratie `srdp-hhs-demo-zitadel` als de Beelink.
  De registratie krijgt per omgeving van pad C de twee redirect-URI's van Zitadel (Login V2 en Login V1).
  Er blijft één client secret, `ENTRA_CLIENT_SECRET_ZITADEL` in `~/.config/srdp-hhs/entra.secrets`, met één vervaldatum.
  #89 en #282 controleren dus hetzelfde secret.
  Een nieuw secret moet daarna in Zitadel op de Beelink en op elke draaiende omgeving van pad C komen.

## Ontwerp voor #282

### Omgevingsparameter in het recept van #284

Het recept van #284 krijgt een argument `env`.

- `env=beelink` is de standaard en houdt het gedrag van #284.
  Het domein is het domein van de Beelink, en de CA is de mkcert-CA, zoals in `hhs-zitadel` ([Justfile:405](../../Justfile)).
- `dev`, `stage` en `prod` zijn omgevingen van pad C, zoals bij de `padc-*`-recepten.
  Het domein is `<env>.hhs.<padc_zone>`.
  Het recept zet geen eigen CA, omdat pad C ACME-certificaten gebruikt.
- Elke andere waarde stopt het recept direct met een exitcode anders dan 0. *(eigen keuze na spec-review, r1-f5)*
- Het recept test `https://auth.<domein>` voor de login en `https://api.<domein>/catalog/tables` voor de API.

De naam van het recept en de vorm van zijn uitvoer volgen #284.
Een offline test in `tests/deploy/` controleert per waarde van `env` het domein, en dat een onbekende waarde faalt.

### De controle vlak voor de demo

1. Controleer de app-registratie `srdp-hhs-demo-zitadel` in het Entra admin center.
   - Lees de vervaldatum van het client secret waarvan de hint gelijk is aan het begin van `ENTRA_CLIENT_SECRET_ZITADEL`. *(eigen keuze na spec-review, r1-f8)*
   - Controleer dat de twee redirect-URI's van de omgeving van de demo erin staan. Voeg ze toe als ze ontbreken.
   - Zet de registratie, de vervaldatum en de redirect-URI's in een comment op #282.
2. Valt de vervaldatum op of vóór de demodatum, vervang het secret dan op alle plaatsen.
   - Maak een nieuw secret in Entra en zet het in `entra.secrets`.
   - Zet het nieuwe secret in de IdP `Microsoft` van Zitadel op de Beelink en op elke draaiende omgeving van pad C, via de Zitadel-console. *(eigen keuze na spec-review, r1-f3)* `ensure_entra_idp` wijzigt een bestaande IdP niet.
3. Is Zitadel van de omgeving nieuw sinds de laatste controle, log dan eerst één keer met de hand in als `hr-demo` via de knop Microsoft. *(eigen keuze na spec-review, r1-f2)*
   - Vul het formulier *Complete your data* in.
   - Draai daarna de stap van #287 die `hr-demo` de rol `hr-reader` geeft opnieuw.
4. Draai het recept met `env=<omgeving van de demo>`, uiterlijk twee dagen voor de demo.
5. Zet een comment op #282 met de datum, de omgeving, de rol `hr-reader` in het token, de status van `GET /catalog/tables` en de exitcode.

### Documentatie

- `docs/reference/zitadel-entra.md` noemt het argument `env` van het recept.
  De redirect-URI's van pad C zet #287 in dat bestand. *(eigen keuze na spec-review, r1-f7)*

## Niet in dit ontwerp

- Het inrichten van de IdP en de rol voor `hr-demo` op pad C.
  Dat doet #287.
- Een tweede app-registratie of een tweede secret.
- Een update van een bestaande IdP in `ensure_entra_idp`.
- Wijzigingen aan de API of aan `/catalog/tables`.

## Nog open

- De datum van de demo op OVHcloud en de omgeving van pad C waarop hij draait.
  Dat hangt af van de open vraag van de milestone Demo.

## Open voor het plan

- Als #287 `hr-demo` vooraf met zijn IdP-koppeling aanmaakt, vervalt stap 3 van de controle.
