# API-gateway en developer portal (pad D)

Pad D zet Gravitee APIM CE vóór de OEAPI-router.
De gateway valideert het JWT van Zitadel en past rate limiting toe.
De portal toont de OEAPI-specificatie van de router.
Het ontwerp en de proef staan in `docs/specs/2026-12-22-issue-97-api-gateway-design.md`.

## Hosts

| Host | Wat |
|---|---|
| `https://gateway.<domein>/oeapi/persons` | de OEAPI via de gateway, versie 1 (uitgefaseerd) |
| `https://gateway.<domein>/v2/oeapi/persons` | de OEAPI via de gateway, versie 2 |
| `https://portal.<domein>/` | de developer portal, openbaar en alleen-lezen |
| `https://api.<domein>/persons` | de router direct, zoals in pad A |

Het commando `just --evaluate domain` toont het domein.

## Starten

1. Start op de Beelink de stack met `just beelink-up`.
   De Beelink laadt de overlay `deploy/docker/docker-compose.pad-d.yml` altijd.
2. Start op een laptop de stack met `just pad-d-up -d`.
   `just hhs-up` blijft pad A, zonder gateway.
3. Wacht tot de dienst `gravitee-setup` stopt met exitcode 0.
   De dienst publiceert elke API-versie met een JWT-plan en een specificatie.
   Daarna maakt de dienst het abonnement van `hhs-demo-client` op elke versie.

`just docker-secrets` maakt `GRAVITEE_DB_PASSWORD`, `GRAVITEE_ADMIN_PASSWORD` en `GRAVITEE_JWT_SECRET` in `deploy/docker/.env`.

## Een aanroep via de gateway

Haal een token op zoals `docs/reference/zitadel-entra.md` beschrijft, met het serviceaccount `hhs-demo-client`.
Roep daarna de gateway aan.
Gebruik `/v2/oeapi/persons` in plaats van `/oeapi/persons` voor versie 2.

```bash
curl -s -H "Authorization: Bearer $TOKEN" "https://gateway.$(just --evaluate domain)/oeapi/persons"
```

| Aanroep | Antwoord |
|---|---|
| zonder token | 401 van de gateway |
| met een token van `hhs-demo-norole` | 401 van de gateway, want dit account heeft geen abonnement |
| met een token van `hhs-demo-client` | hetzelfde antwoord als `https://api.<domein>/persons` |
| een pad buiten `/persons` en `/organisations` | 403 van de gateway |
| meer dan 60 aanroepen per minuut | 429 van de gateway |

De gateway geeft het token door, dus de router controleert de rol `hr-reader` ook zelf.

## Beheer

De beheer-API van Gravitee heeft geen route via Traefik.
Gebruik voor beheer de gebruiker `admin` met `GRAVITEE_ADMIN_PASSWORD`, vanuit het Docker-netwerk.
Elke `just pad-d-up` of `just beelink-up` draait `gravitee-setup` opnieuw.
De dienst werkt dan het plan en de specificatie van elke versie bij.

## Versies

`VERSIONS` in `scripts/gravitee_setup.py` bepaalt welke versies de gateway publiceert.

| Versie | Pad | Status | Headers |
|---|---|---|---|
| 1 | `/oeapi` | uitgefaseerd | `Deprecation: @1797897600`, `Sunset: Wed, 30 Jun 2027 23:59:59 GMT` |
| 2 | `/v2/oeapi` | actueel | geen |

De header `Deprecation` volgt RFC 9745 en de header `Sunset` volgt RFC 8594.

## Een nieuwe versie publiceren

1. Open `scripts/gravitee_setup.py`.
2. Voeg een `ApiVersion` toe aan `VERSIONS`.
3. Geef de versie een eigen naam, een eigen paginanaam en een `apiVersion`.
4. Kies een contextpad dat geen prefix is van een bestaand pad.
   Gravitee weigert paden die elkaars prefix zijn, dus `/oeapi/v3` mag niet.
5. Start de stack opnieuw met `just pad-d-up -d` of `just beelink-up`.
6. Open de portal en controleer dat de nieuwe versie met haar specificatie in de lijst staat.

## Een versie uitfaseren

1. Geef de versie in `scripts/gravitee_setup.py` een `Retirement` met `deprecated_at` en `sunset_at`.
2. Draai de setup opnieuw met `just pad-d-up -d` of `just beelink-up`.
3. Controleer de headers met `curl -sI -H "Authorization: Bearer $TOKEN" "https://gateway.$(just --evaluate domain)/oeapi/persons"`.
   Het antwoord bevat `Deprecation` en `Sunset`.
4. Wacht tot de sunset-datum is verstreken.
5. Haal de versie uit `VERSIONS`.
6. Meld je aan bij de beheer-API als de gebruiker `admin`, vanuit het Docker-netwerk.
   De basis is `/management/v2/environments/DEFAULT`.
7. Stop de API met `POST /apis/<api-id>/_stop`.
8. Sluit het plan met `POST /apis/<api-id>/plans/<plan-id>/_close`.
9. Verwijder de API met `DELETE /apis/<api-id>`.

De aanroepen in stap 7 tot en met 9 zijn nog niet op de stack gecontroleerd.
