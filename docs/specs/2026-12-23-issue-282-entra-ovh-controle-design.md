# Entra-login en client secret controleren op OVHcloud (#282)

Dit ontwerp wacht op #284 en op een nieuw issue van pad C.

## Doel

Vlak voor een demo op OVHcloud moet vaststaan dat de Entra-login op een omgeving van pad C werkt.
Het client secret van de Entra-app die Zitadel daar gebruikt, mag niet vóór of tijdens de demo verlopen.
#89 doet dezelfde controle voor de Beelink.
#284 bouwt het `just`-recept dat de login met headless Chrome test.

## Wat er nu is

- `padc-up` maakt alleen de oauth2-proxy-client met `padc-oidc` ([Justfile:1337-1360](../../Justfile)).
  Het zet geen HHs-rollen, geen `hr-demo` en geen Entra-IdP in Zitadel.
- `ensure_entra_idp` ([local_secrets.py:688](../../src/srdp/setup/local_secrets.py)) draait alleen in de Compose-route `ensure_compose_hhs` ([local_secrets.py:788](../../src/srdp/setup/local_secrets.py)).
  De Kubernetes-route `ensure_kind_hhs` ([local_secrets.py:945](../../src/srdp/setup/local_secrets.py)) roept hem niet aan.
- De app-registratie `srdp-hhs-demo-zitadel` heeft alleen redirect-URI's voor `auth.srdp.localhost` ([zitadel-entra.md:159-161](../reference/zitadel-entra.md)).
- Een omgeving van pad C heeft het domein `<env>.hhs.<padc_zone>` ([Justfile:848](../../Justfile)).
- Op OVHcloud draait nu geen cluster ([draaiboek.md:32-33](../demo/draaiboek.md)).

## Aanpakken

1. **Een eigen issue van pad C richt Entra en de HHs-rollen in, en #282 blijft een controle.**
   De maintainer koos deze aanpak.
   De milestone Demo sluit bouwwerk uit, en het inrichten hoort bij pad C.
   Na elke `padc-down` en `padc-up` staat de inrichting er weer.
2. #282 doet ook het inrichten.
   Deze aanpak valt af, omdat #282 dan bouwwerk in de milestone Demo zet.
3. Iemand richt Zitadel met de hand in via de console.
   Deze aanpak valt af, omdat het na elke herbouw opnieuw moet en de milestone herhaalbare controles vraagt.

## Besluiten van de maintainer (2026-12-23)

- Een nieuw issue in de milestone van pad C richt de HHs-rollen, `hr-demo` en de Entra-IdP in Zitadel van pad C in.
  #282 wacht op dat issue.
- Zitadel op OVHcloud gebruikt dezelfde app-registratie `srdp-hhs-demo-zitadel` als de Beelink.
  De registratie krijgt per omgeving van pad C de twee redirect-URI's van Zitadel (Login V2 en Login V1).
  Er blijft één client secret, `ENTRA_CLIENT_SECRET_ZITADEL` in `~/.config/srdp-hhs/entra.secrets`, met één vervaldatum.
  #89 en #282 controleren dus hetzelfde secret.
  Een nieuw secret moet daarna in Zitadel op de Beelink en op elke omgeving van pad C komen.

## Ontwerp voor #282

### Omgevingsparameter in het recept van #284

Het recept van #284 krijgt een argument `env`, zoals de `padc-*`-recepten.

- `env=beelink` is de standaard en houdt het gedrag van #284.
  Het domein is het domein van de Beelink, en de CA is de mkcert-CA, zoals in `hhs-zitadel` ([Justfile:405](../../Justfile)).
- Elke andere waarde is een omgeving van pad C, zoals `dev`.
  Het domein is `<env>.hhs.<padc_zone>`.
  Het recept zet geen eigen CA, omdat pad C ACME-certificaten gebruikt.
- Het recept test `https://auth.<domein>` voor de login en `https://api.<domein>/catalog/tables` voor de API.

De naam van het recept en de vorm van zijn uitvoer volgen #284.
Een offline test in `tests/deploy/` controleert dat het recept het argument `env` heeft en per waarde het juiste domein kiest.

### De controle vlak voor de demo

1. Lees de vervaldatum van het client secret van `srdp-hhs-demo-zitadel` in het Entra admin center.
   Zet de registratie en de datum in een comment op #282.
   Valt de datum op of vóór de demodatum, maak dan een nieuw secret, zet het in `entra.secrets` en in Zitadel van de omgeving.
2. Draai het recept met `env=<omgeving van de demo>`, uiterlijk twee dagen voor de demo.
3. Zet een comment op #282 met de datum, de omgeving, de rol `hr-reader` in het token, de status van `GET /catalog/tables` en de exitcode.

### Documentatie

- `docs/reference/zitadel-entra.md` noemt de redirect-URI's van pad C en het argument `env` van het recept.

## Niet in dit ontwerp

- Het inrichten van Entra en de HHs-rollen op pad C.
  Dat doet het nieuwe issue van pad C.
- Een tweede app-registratie of een tweede secret.
- Wijzigingen aan de API of aan `/catalog/tables`.

## Nog open

- De datum van de demo op OVHcloud en de omgeving van pad C waarop hij draait.
  Dat hangt af van de open vraag van de milestone Demo.
