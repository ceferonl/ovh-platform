# Zitadel: rollen in het access token

De HHs-API leest de rollen van een aanroeper uit het access token van Zitadel.
SRDP zet de rolinstellingen niet zelf, want `_ensure_app` in `src/srdp/setup/local_secrets.py` maakt de app zonder role assertion.
Deze pagina geeft de handmatige stappen, de scopes en de claim die de API valideert.

Getest op 2026-12-21 met Docker Compose, Zitadel `v4.11.1` en SRDP `0.4.0-rc.2`, op een bestaand project `srdp`.

## Inloggen in de console

1. Open `https://auth.srdp.localhost/ui/console`.
2. Log in met de volledige loginnaam `zitadel-admin@zitadel.auth.srdp.localhost`.
3. Gebruik het wachtwoord uit `ZITADEL_ADMIN_PASSWORD`.

Alleen `zitadel-admin` geeft de fout "User not found in the system".

## Project en app instellen

1. Open *Projects* en kies het project `srdp`.
2. Zet onder *General* de optie **Return user roles during authentication** aan en klik op *Save*.
3. Open *Roles* en voeg de rol toe met key `hr-reader`.
4. Open de app `oauth2-proxy` en kies *Token Settings*.
5. Zet **Add user roles to the access token** aan en klik op *Save*.
6. Laat het tokentype op `JWT` staan.

Oudere Zitadel-documentatie noemt de optie in stap 2 "Assert Roles on Authentication".
De optie in stap 5 heet daar "User roles inside Access Token".

## Service accounts voor de API-test

1. Open *Users*, tab *Service Accounts*, en klik op *New*.
2. Maak `hhs-demo-client` met **Access Token Type** `JWT`.
3. Maak `hhs-demo-norole` met **Access Token Type** `JWT`.
4. Kies per account ⋮ rechtsboven en dan **Generate Client Secret**.
5. Kopieer de client secret meteen, want Zitadel toont hem één keer.
6. Open *Authorizations*, klik op *New* en geef `hhs-demo-client` de rol `hr-reader` op `srdp`.
7. Controleer in de kolom *Roles* dat `hr-reader` staat.

De client-id van een service account is zijn gebruikersnaam.
Een nieuwe secret maakt de vorige ongeldig.
Bewaar de secrets in je kluis of in een lokaal bestand buiten de repo, nooit in `deploy/docker/.env`.

## Het project-id in `.env`

Het project-id staat in de console bij het project `srdp` als *Resource Id*.
Zet het in `deploy/docker/.env`:

```bash
echo "SRDP_PROJECT_ID=<project-id>" >> deploy/docker/.env
```

## Scopes en claim

Een token met rollen vraagt deze twee scopes naast `openid`:

| Scope | Effect |
|:---|:---|
| `urn:zitadel:iam:org:project:id:<project-id>:aud` | Zet het project-id in `aud`. |
| `urn:zitadel:iam:org:projects:roles` | Zet de rollen in het token, voor elk project in `aud`. |

De API valideert deze waarden:

| Claim | Waarde |
|:---|:---|
| `iss` | `https://auth.srdp.localhost` |
| `aud` | bevat het project-id |
| `urn:zitadel:iam:org:project:<project-id>:roles` | object met `hr-reader` als key |

oauth2-proxy vraagt dezelfde scopes met `OAUTH2_PROXY_SCOPE` in `deploy/docker/docker-compose.hhs.yml`.
Een gebruiker krijgt de nieuwe scopes pas na opnieuw inloggen.

## Controleren

Zet de vier waarden van de service accounts in de shell en voer dit uit:

```bash
token() {
  curl -4 -s --cacert "$(mkcert -CAROOT)/rootCA.pem" https://auth.srdp.localhost/oauth/v2/token \
    -u "$1:$2" -d grant_type=client_credentials \
    --data-urlencode "scope=openid urn:zitadel:iam:org:project:id:$SRDP_PROJECT_ID:aud urn:zitadel:iam:org:projects:roles" |
    jq -r .access_token
}
claims() {
  cut -d. -f2 <<<"$1" | tr '_-' '/+' | base64 -d 2>/dev/null |
    jq "{aud, iss, roles: .[\"urn:zitadel:iam:org:project:$SRDP_PROJECT_ID:roles\"]}"
}
claims "$(token "$CLIENT_ID_WITH_ROLE" "$CLIENT_SECRET_WITH_ROLE")"
claims "$(token "$CLIENT_ID_NO_ROLE" "$CLIENT_SECRET_NO_ROLE")"
```

Het eerste token heeft `hr-reader` in `roles`.
Bij het tweede token is `roles` `null`.
Geeft `base64 -d` een fout, voeg dan `==` toe aan het middelste deel van het token.

`curl -4` voorkomt een reset op `[::1]:443`, die op een Mac met Tailscale voorkomt.

Open voor een gebruiker `https://api.srdp.localhost/token` na opnieuw inloggen.
Die pagina toont het access token van de sessie.
Geef de gebruiker eerst de rol `hr-reader` op `srdp` onder *Authorizations*.
