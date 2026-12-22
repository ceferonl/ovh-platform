# API-gateway en developer portal (pad D)

Pad D zet Gravitee APIM CE vóór de OEAPI-router.
De gateway valideert het JWT van Zitadel en past rate limiting toe.
De portal toont de OEAPI-specificatie van de router.
Het ontwerp en de proef staan in `docs/specs/2026-12-22-issue-97-api-gateway-design.md`.

## Hosts

| Host | Wat |
|---|---|
| `https://gateway.<domein>/oeapi/persons` | de OEAPI via de gateway |
| `https://portal.<domein>/` | de developer portal, openbaar en alleen-lezen |
| `https://api.<domein>/persons` | de router direct, zoals in pad A |

Het commando `just --evaluate domain` toont het domein.

## Starten

1. Start op de Beelink de stack met `just beelink-up`.
   De Beelink laadt de overlay `deploy/docker/docker-compose.pad-d.yml` altijd.
2. Start op een laptop de stack met `just pad-d-up -d`.
   `just hhs-up` blijft pad A, zonder gateway.
3. Wacht tot de dienst `gravitee-setup` stopt met exitcode 0.
   De dienst publiceert de API, het JWT-plan, de specificatie en het abonnement van `hhs-demo-client`.

`just docker-secrets` maakt `GRAVITEE_DB_PASSWORD`, `GRAVITEE_ADMIN_PASSWORD` en `GRAVITEE_JWT_SECRET` in `deploy/docker/.env`.

## Een aanroep via de gateway

Haal een token op zoals `docs/reference/zitadel-entra.md` beschrijft, met het serviceaccount `hhs-demo-client`.
Roep daarna de gateway aan.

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
De dienst werkt dan het plan en de specificatie bij.
