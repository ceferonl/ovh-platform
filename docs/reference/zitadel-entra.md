# Zitadel: rollen in het access token en Entra als IdP

De OEAPI-API leest de rollen van een aanroeper uit het access token van Zitadel.
SRDP zet de rolinstellingen niet zelf, want `_ensure_app` in `src/srdp/setup/local_secrets.py` maakt de app zonder role assertion.
Deze pagina geeft de scopes en de claim die de API valideert, en de console-stappen als uitleg.
Daarna volgt Entra ID als upstream-IdP van Zitadel.

Getest op 2026-12-21 met Docker Compose, Zitadel `v4.11.1` en SRDP `0.4.0-rc.2`, op een bestaand project `srdp`.

## Automatisch instellen

Het recept `just demo-accounts` zet alle instellingen van deze pagina in één keer.
Op de Beelink heet het recept `just beelink-zitadel`.
Draai eerst `just docker-oidc` of `just beelink-oidc`, zodat project `srdp` en app `oauth2-proxy` bestaan.

Het recept doet het volgende:

- Het zet de instellingen uit [Project en app instellen](#project-en-app-instellen).
- Het maakt de service accounts uit [Service accounts voor de API-test](#service-accounts-voor-de-api-test) en geeft `demo-client` de rol `hr-reader`.
- Het zet `SRDP_PROJECT_ID` in `deploy/docker/.env` en maakt oauth2-proxy opnieuw aan.
- Met `entra.secrets` zet het de IdP uit [De IdP in Zitadel toevoegen](#de-idp-in-zitadel-toevoegen).
- Met `entra-user.secrets` geeft het de Entra-gebruiker de rol `hr-reader`, zodra die één keer heeft ingelogd.

Een omgeving van pad C krijgt dezelfde Entra-instellingen met twee recepten.
`just padc-secrets <env>` zet de waarden uit `entra.secrets` en `entra-user.secrets` op `srdp/srdp-entra` in Secret Manager.
Het recept stopt als een bestand of een key ontbreekt.
`just padc-oidc <env>` (en dus `just padc-up <env>`) leest die waarden daar.
Het zet de IdP `Microsoft` en geeft de Entra-gebruiker `demo-user` de rol `hr-reader`, zodra die één keer heeft ingelogd.
De rol komt bij de eerstvolgende run van `just padc-oidc <env>` na die eerste Microsoft-login, dus de operator draait het recept dan opnieuw.

Getest op 2026-12-23 op dev van pad C, met Kubernetes `v1.35.11`, als upgrade van een bestaande omgeving (#292).
De testgebruiker logde in via de knop Microsoft, en `just entra-check dev` vond de rol `hr-reader` in het token.

De secrets van de service accounts komen in `~/.config/platform/zitadel-service-accounts.secrets`, met mode 600.
De keys zijn `CLIENT_ID_WITH_ROLE`, `CLIENT_SECRET_WITH_ROLE`, `CLIENT_ID_NO_ROLE` en `CLIENT_SECRET_NO_ROLE`.
Een andere map geef je mee als argument, bijvoorbeeld `just demo-accounts /pad/naar/map`.

Het recept verandert alleen wat ontbreekt.
Een tweede run schrijft niets.
Het recept verwijdert een account waarvan het secrets-bestand nog de oude naam met een voorvoegsel noemt.
Zonder dat bestand blijft het oude account staan.
Verwijder het dan in de console onder *Users*.
Een service account krijgt alleen een nieuw secret als het account nieuw is of als het secret niet in het bestand staat.
Een bestaande IdP `Microsoft` houdt zijn instellingen.

Na de eerste Entra-login draai je het recept nog een keer, zodat de nieuwe gebruiker de rol krijgt.
Log daarna opnieuw in, want het token krijgt de rol pas bij een nieuwe login.

Getest op 2026-12-22 op de Beelink, met rootless Podman en Zitadel `v4.11.1`.

Een testrun op Azure heeft geen Secret Manager van OVHcloud nodig.
`just azure-up` leest `entra.secrets` uit `~/.config/platform/` en zet de IdP `Microsoft`.
Het recept geeft de rol `hr-reader` niet aan de Entra-gebruiker.
De secrets van de service accounts komen op Azure in `~/.config/platform/azure/`.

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
2. Maak `demo-client` met **Access Token Type** `JWT`.
3. Maak `demo-norole` met **Access Token Type** `JWT`.
4. Kies per account ⋮ rechtsboven en dan **Generate Client Secret**.
5. Kopieer de client secret meteen, want Zitadel toont hem één keer.
6. Open *Authorizations*, klik op *New* en geef `demo-client` de rol `hr-reader` op `srdp`.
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

oauth2-proxy vraagt dezelfde scopes met `OAUTH2_PROXY_SCOPE` in `deploy/docker/docker-compose.platform.yml`.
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

## Entra ID als upstream-IdP

Zitadel laat gebruikers inloggen met hun Entra-account.
Zitadel maakt bij de eerste login een eigen gebruiker aan.
Je kent de rol `hr-reader` daarna met de hand toe in Zitadel.

Getest op 2026-12-21 met Docker Compose, Zitadel `v4.11.1`, Login V2 en een Entra-test-tenant.
Opnieuw getest op 2026-12-22 op de Beelink met rootless Podman, de stack `docker-compose.{yml,override,platform,hr,beelink}.yml`, Zitadel `v4.11.1` en Login V2.
De login heeft de https-fix van #56 nodig.

### Gegevens van de app-registratie

Bewaar de waarden in `~/.config/platform/entra.secrets`, met mode 600.

| Key | Waarde |
|:---|:---|
| `ENTRA_TENANT_ID` | *Directory (tenant) ID* van de app-registratie |
| `ENTRA_CLIENT_ID_ZITADEL` | *Application (client) ID* van `platform-zitadel` |
| `ENTRA_CLIENT_SECRET_ZITADEL` | de *Value* van het client secret |

Gebruik de kolom *Value* van het client secret.
De kolom *Secret ID* is een id en werkt niet als secret.
Entra toont de *Value* één keer, direct na het aanmaken.

### Entra instellen

1. Log in in het Entra admin center met een beheerder van de tenant.
2. Open *App registrations* en kies `platform-zitadel`.
3. Open *Authentication* en voeg het platform *Web* toe.
4. Voeg deze twee redirect-URI's toe:
   - `https://auth.srdp.localhost/idps/callback` (Login V2)
   - `https://auth.srdp.localhost/ui/login/login/externalidp/callback` (Login V1)
5. Open *Token configuration*, klik op *Add groups claim* en kies *Security groups*.

Een omgeving van pad C gebruikt dezelfde app-registratie.
Voeg per omgeving twee eigen redirect-URI's toe.
`<domein>` is de waarde van `global.domain` in `deploy/gitops/clusters/ovhcloud/<env>/apps/srdp-values.yaml`.

- `https://auth.<domein>/idps/callback` (Login V2)
- `https://auth.<domein>/ui/login/login/externalidp/callback` (Login V1)

Een testrun op Azure gebruikt dezelfde app-registratie.
Voeg dezelfde twee redirect-URI's toe met het domein van die testrun.
De stappen staan in [Inloggen via Entra ID aanzetten](../research/2026-12-24-testrun-azure-lakehouse.md#inloggen-via-entra-id-aanzetten).

Het recept `just local-oidc` op kind zet geen Entra-IdP.
Login V2 stuurt de browser op `srdp.localhost` terug naar `http`.
De https-fix van #56 zit alleen in Compose.

De demo gebruikt de groups-claim nog niet.
Een automatische omzetting van groepen naar rollen heeft hem nodig.
[Rollen uit groepen in Entra](#rollen-uit-groepen-in-entra) laat zien hoe dat werkt.

Een testgebruiker kan de app-registratie niet wijzigen.
Log daarom in als beheerder.

### De IdP in Zitadel toevoegen

1. Open in de console *Default settings* en dan *Identity Providers*.
2. Kies onder *Add provider* de optie *Microsoft*.
3. Vul in:
   - *Name*: `Microsoft`
   - *Client ID*: `ENTRA_CLIENT_ID_ZITADEL`
   - *Client Secret*: `ENTRA_CLIENT_SECRET_ZITADEL`
4. Open *optional* en zet *Tenant Type* op `Tenant ID`.
5. Vul bij *Tenant ID* de waarde `ENTRA_TENANT_ID` in.
6. Zet *Email verified* aan, want de demo heeft geen SMTP om e-mail te verifiëren.
7. Laat *Automatic creation* uit.
8. Klik op *Create*.
9. Ga terug naar *Identity Providers*.
10. Wijs de rij `Microsoft` aan en klik op het vinkje *set as available*.

Een IdP zonder stap 10 staat niet op het loginscherm.

Met *Automatic creation* aan faalt de eerste login als het Entra-account geen voornaam heeft.
Login V2 toont dan "Login failed" en toont geen naamformulier.
De log van `srdp-zitadel-login` geeft dan `invalid SetHumanProfile.GivenName: value length must be between 1 and 200 runes`.
Zonder *Automatic creation* toont Zitadel het formulier *Complete your data*.

### Het client secret vervangen

Entra geeft een client secret een vervaldatum.
Na die datum mislukt de login via Entra.
Alle omgevingen delen één app-registratie, `platform-zitadel`, en dus één secret.
Verwijder het oude secret daarom pas als elke omgeving het nieuwe heeft.
Verwijder een gelekt secret wel meteen, en accepteer dat de login via Entra mislukt tot elke omgeving het nieuwe heeft.
Deze stappen zijn niet als geheel getest.

1. Log in in het Entra admin center en open *App registrations*, `platform-zitadel`, *Certificates & secrets*.
2. Zoek het secret waarvan de hint gelijk is aan het begin van `ENTRA_CLIENT_SECRET_ZITADEL`, en lees de vervaldatum.
   De hint staat in de kolom *Value* en toont de eerste tekens van het secret.
3. Klik op *New client secret* en kopieer de *Value* meteen.
4. Zet de *Value* op `ENTRA_CLIENT_SECRET_ZITADEL` in `~/.config/platform/entra.secrets`.
   Doe dit op elke machine die recepten draait, ook op de demo-host.
   Een machine met het oude bestand zet met `just padc-secrets` de oude waarde terug.
5. Start elke stilstaande stack met een bestaande Zitadel-database, want die houdt het oude secret.
   Doe daarna stap 6 tot en met 8 voor elke omgeving met een bestaande Zitadel-database.
6. Open `https://auth.<domein>/ui/console` en log in als beheerder.
   Voor pad C is `<domein>` de waarde van `global.domain` in `deploy/gitops/clusters/ovhcloud/<env>/apps/srdp-values.yaml`.
7. Open daar *Default settings*, *Identity Providers*, `Microsoft`.
8. Vervang het *Client Secret* door de nieuwe *Value* en sla de provider op.
   Geen recept doet dit, want `ensure_entra_idp` in `src/srdp/setup/local_secrets.py` wijzigt een bestaande IdP niet.
9. Draai `just padc-secrets <env>` voor elke opgebouwde omgeving van pad C, met `dev`, `stage` of `prod` als `<env>`.
   Het recept zet de nieuwe waarde op `srdp/srdp-entra` in Secret Manager.
   `just padc-oidc <env>` leest het secret daar als Zitadel nog geen IdP `Microsoft` heeft.
   Voor een omgeving die je later opbouwt, draait `just padc-up <env>` het recept `padc-secrets` zelf.
10. Controleer de login op de demo-host met `just beelink-run entra-check`.
11. Controleer de login op pad C met `SRDP_PROJECT_ID=<project-id> just entra-check <env>`.
    [Het token van de Entra-gebruiker controleren](#het-token-van-de-entra-gebruiker-controleren) zegt waar het project-id staat.
12. Log in elke andere omgeving met de hand in via de knop *Microsoft*.
13. Verwijder daarna het oude secret in Entra.

### Inloggen met Entra

1. Open `https://auth.srdp.localhost/ui/v2/login/loginname`.
2. Klik op *Microsoft* en kies het Entra-account, bijvoorbeeld `demo-user@<tenant>`.
3. Accepteer bij de eerste login de gevraagde rechten van `platform-zitadel`.
4. Vul bij de eerste login in *Complete your data* de voornaam en de achternaam in.
5. Klik op *Continue*.

Zitadel maakt de gebruiker aan na stap 5.
Bij een volgende login toont Zitadel het formulier niet meer.

### De rol toekennen

1. Open *Authorizations* en klik op *New*.
2. Kies de nieuwe gebruiker en het project `srdp`.
3. Vink `hr-reader` aan en klik op *Save*.

### Het token van de Entra-gebruiker controleren

1. Open `https://api.srdp.localhost/oauth2/sign_out`.
2. Open `https://api.srdp.localhost/token`.
3. Controleer dat de pagina "Signed in as" met het Entra-account toont.
4. Zet het token als `USER_TOKEN` in de shell en voer `claims "$USER_TOKEN"` uit.

De functie `claims` staat in [Controleren](#controleren).
`roles` bevat `hr-reader`, en `aud` bevat het project-id.
Met dit token geeft `GET https://api.srdp.localhost/catalog/tables` status 200 (getest op 2026-12-22 op de Beelink).

oauth2-proxy logt opnieuw in met de nieuwste Zitadel-sessie.
Toont de pagina een andere gebruiker, log dan eerst in met Entra volgens de stappen hierboven.

Het recept `entra-check` doet deze stappen automatisch en controleert ook `GET /catalog/tables`.
Het recept `entra-check` heeft een argument `env` met de waarden `beelink`, `dev`, `stage` en `prod`.
De standaard is `beelink`.
Draai het op de Beelink met `just beelink-run entra-check`.
Draai het voor een omgeving van pad C met `just entra-check dev` (of `stage` of `prod`).
Het domein is dan de waarde van `global.domain` in `deploy/gitops/clusters/ovhcloud/<env>/apps/srdp-values.yaml`, en het recept zet geen eigen CA.
Zet voor pad C `SRDP_PROJECT_ID` op het Zitadel-project-ID van die omgeving.
Dat ID staat in de ConfigMap `srdp-oeapi` in namespace `srdp`, onder de key `project-id`.
Anders leest de check het ID uit `deploy/docker/.env`.
Een andere waarde van `env` stopt het recept met exitcode 1.
Het recept leest de gebruiker en het wachtwoord uit `~/.config/platform/entra-user.secrets`, met de keys `ENTRA_USER_DEMO` en `ENTRA_PASSWORD_DEMO`.
Het geeft één regel per stap en eindigt met het domein en de exitcode.
Exitcode 0 betekent dat alle stappen slagen en 1 dat een stap faalt.
Exitcode 2 betekent dat een instelling ontbreekt of niet klopt.
Dat geldt ook voor een secretsbestand zonder mode 600, een bestand van de CA dat ontbreekt en een gezette variabele `DEBUG` of `PWDEBUG`.
Via `beelink-run` geven 1 en 2 ook een weigering van de stack, dus lees de laatste regel van de uitvoer.
Het recept vult *Complete your data* niet in, dus log de eerste keer zelf in volgens [Inloggen met Entra](#inloggen-met-entra).
Het recept kan ook geen MFA-vraag beantwoorden, dus gebruik een testaccount zonder MFA.

## Rollen uit groepen in Entra

Spike #167 heeft dit op 23 december 2026 gemeten, en het is niet gebouwd.
Een spike is een proef met testcode.
De meting liep op een Mac, met een losse teststack en een echte Entra-testtenant.
De versies waren Zitadel en Login V2 `v4.11.1` en Entra ID Free.
De testcode staat in `spikes/entra-groepen/`, en de test in `tests/spikes/test_entra_groepen.py`.

Zitadel kan de rol `hr-reader` afleiden uit een groep in Entra ID, maar heeft daar een eigen webhook voor nodig.
Een webhook is een eigen HTTP-dienst die Zitadel bij een gebeurtenis aanroept.
De provider *Microsoft* van Zitadel leest het profiel uit Microsoft Graph en neemt de groepen niet over.
Zitadel bewaart bij een login wel het ID-token van Entra, zolang de provider een vast tenant-ID heeft.
Het ID-token is het token dat de gebruiker en diens groepen beschrijft.
Zitadel zet zelf geen rol op grond van dat token.

### Opzet

De webhook hangt met Actions v2, de uitbreidingen van Zitadel, aan `/zitadel.session.v2.SessionService/CreateSession`.
Hij is een `request`-execution, dus Zitadel roept hem aan voordat het die methode uitvoert.
Login V2 roept de methode aan bij elke login via een externe provider, ook bij de eerste.
De webhook haalt het ID-token op met de `idpIntent`, de verwijzing in de aanroep naar de login bij Entra.
Hij leest de claim `groups` uit dat token en maakt of verwijdert de toekenning van de rol.
De koppeling van groep-ID naar rol staat in de instellingen van de webhook, per omgeving.
Een rol buiten die lijst laat de webhook staan.

Vier keuzes volgen uit de metingen:

- De webhook draait vóór `CreateSession`, want die aanroep verbruikt de intent en daarna geeft Zitadel `Intent has not succeeded`.
- De webhook controleert of de intent bij de gebruiker van de sessie hoort, zodat de intent van iemand anders geen rol geeft.
- De webhook maakt een echte toekenning, want een action kan geen claim zetten die met `urn:zitadel:iam` begint, zoals de rolclaim.
- De webhook heeft de Zitadel-rol `ORG_USER_PERMISSION_EDITOR`, want `PROJECT_OWNER` geeft meer rechten en kon de koppeling met Entra toch niet lezen.

### Resultaten

| Situatie | Login | Rol | `GET /persons` |
|:---|:---|:---|---:|
| Lid van de groep | eerste login | `hr-reader` | 200 |
| Geen lid van de groep | eerste login | geen | 403 |
| Uit de groep gehaald | stil, met de lopende sessie | `hr-reader` | 200 |
| Uit de groep gehaald | opnieuw via Entra | geen | 403 |
| Lid van 199 groepen | opnieuw via Entra | `hr-reader` | 200 |
| Lid van 200 groepen | opnieuw via Entra | geen | 403 |
| Account uitgeschakeld | stil, met de lopende sessie | `hr-reader` | 200 |
| Account uitgeschakeld | opnieuw via Entra | Entra weigert de login | niet van toepassing |

Elke telling van groepen bevat ook de groep voor `hr-reader`.
Microsoft noemt een [limiet van 200 groepen](https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/how-to-connect-fed-group-claims) voor een JWT, met geneste groepen erbij.
Bij 200 groepen laat Entra de lijst weg en zet het `_claim_names` en `_claim_sources` in het token.
De webhook geeft dan geen rol, ook niet aan een echt lid, en de gebruiker ziet alleen een 403.

### Hoe lang toegang blijft

Intrekken werkt alleen bij een nieuwe login via Entra.
Na verwijdering uit de groep verdwijnt de rol bij de eerstvolgende login via Entra.
In de meting zat tussen de laatste login met de rol en de eerste zonder hooguit 40 seconden.
Een bestaand token werkt tot zijn `exp`, het vervalmoment in het token, standaard 12 uur na uitgifte.
De OEAPI-API controleert het token zelf en vraagt Zitadel niet of het nog geldig is.
Een lopende sessie van Zitadel geeft ook na het uitschakelen van het Entra-account nieuwe tokens met de rol.
De sessie gaat standaard 10 dagen mee, volgens de instelling `externalLoginCheckLifetime`.
Die 10 dagen komen uit de instellingen en zijn niet uitgezeten.
Met de instelling op 8 seconden weigerde Zitadel na 10 seconden een stille login.

De apps achter oauth2-proxy hebben daarnaast een derde vorm van toegang, de eigen sessie van oauth2-proxy in een cookie.
In de chart duurt die sessie 168 uur, met `cookie-expire` in `deploy/kubernetes/srdp-chart/values.yaml`.
Compose stelt geen duur in, en de [standaard van oauth2-proxy `v7.13.0`](https://github.com/oauth2-proxy/oauth2-proxy/blob/v7.13.0/docs/docs/configuration/overview.md) is ook 168 uur.
Geen van beide zet `cookie-refresh`, en zonder die instelling controleert oauth2-proxy een lopende sessie niet opnieuw bij Zitadel.
Een gebruiker die in Entra of Zitadel is uitgeschakeld, kan de apps daarom waarschijnlijk blijven openen tot de cookie verloopt.
Een nieuw cookiesecret en een herstart van oauth2-proxy met dat secret horen alle sessies te beëindigen, ook die van andere gebruikers.
Het gedrag van deze sessie en het vervangen van het cookiesecret zijn niet getest.

### Voorwaarden voor pad C

Het verslag van de spike raadt deze aanpak aan voor pad C, met deze voorwaarden:

1. Zet `externalLoginCheckLifetime` op de duur van een werkdag of korter.
2. Zet de levensduur van het access token op maximaal een uur.
   Tel beide duren op voor de langste tijd dat iemand toegang tot de OEAPI-API houdt.
   De sessie van oauth2-proxy telt hierin niet mee.
   Refresh tokens zijn niet getest, omdat de testclient ze niet aanvroeg.
3. Draai de webhook met meer dan één replica (kopie) en bewaak hem, want Zitadel breekt de login via Entra af als de webhook faalt.
4. Kies bij veel groepen in Entra voor *Groups assigned to the application*.
   Die keuze vraagt [Entra ID P1 of P2](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/assign-user-or-group-access-portal) en telt geneste groepen niet mee.
5. Deactiveer bij spoed de gebruiker in Zitadel en beëindig diens sessies.
   Deze route is niet getest.
   Een al uitgegeven token blijft geldig tot `exp`.
   De sessie van oauth2-proxy eindigt hier niet mee, dus de apps kunnen open blijven tot de cookie verloopt.
   Vervang daarom daarna ook het cookiesecret en herstart oauth2-proxy, zoals [Hoe lang toegang blijft](#hoe-lang-toegang-blijft) beschrijft.

Voor een instelling zonder P1 is er een alternatief dat niet is getest.
De webhook kan bij een ontbrekende lijst aan Microsoft Graph vragen of de gebruiker in de groep zit, met [`checkMemberGroups`](https://learn.microsoft.com/en-us/graph/api/directoryobject-checkmembergroups).
Volgens Microsoft volstaat daarvoor `User.Read`, en die scope vraagt Zitadel al.

### Aandachtspunten

- Entra stuurde in de meting geen voor- en achternaam mee, dus Login V2 vraagt die bij de eerste login.
  Een groepslid krijgt de rol dus zonder handwerk van een beheerder, maar vult zelf het formulier *Complete your data* in.
  Laat daarom ook hier [*Automatic creation* uit](#de-idp-in-zitadel-toevoegen).
- De header met de handtekening van de webhook heet `ZITADEL-Signature`, zonder `X-`.
- Bij een fout van de webhook heeft Zitadel de gebruiker al aangemaakt, en in de test gaf een nieuwe poging `User already exists`.
  Test in pad C hoe een gebruiker na zo'n storing weer kan inloggen.
- De webhook ziet bij elke login het ID-token van een gebruiker, dus log dat token niet.

## Controleren met de API

De OEAPI-route `/persons` controleert de JWT en de rol.
`/catalog/tables` heeft geen rolcontrole.

Bewaar de waarden van de service accounts in `~/.config/platform/zitadel-service-accounts.secrets`, met mode 600.
De keys zijn `CLIENT_ID_WITH_ROLE`, `CLIENT_SECRET_WITH_ROLE`, `CLIENT_ID_NO_ROLE` en `CLIENT_SECRET_NO_ROLE`.
Gebruik de functies `token` en `claims` uit [Controleren](#controleren).
Zet het token van de Entra-gebruiker als `USER_TOKEN`, zoals hierboven staat.

```bash
set -a; . ~/.config/platform/zitadel-service-accounts.secrets; set +a
API=https://api.srdp.localhost
call() {
  curl -4 -s -o /dev/null -w '%{http_code}\n' --cacert "$(mkcert -CAROOT)/rootCA.pem" "$@"
}
NOROLE_TOKEN="$(token "$CLIENT_ID_NO_ROLE" "$CLIENT_SECRET_NO_ROLE")"
call "$API/persons"
call -H "Authorization: Bearer $NOROLE_TOKEN" "$API/persons"
call -H "Authorization: Bearer $USER_TOKEN" "$API/persons"
call -H "Authorization: Bearer $USER_TOKEN" "$API/catalog/tables"
```

| Aanroep | Verwacht |
|:---|:---|
| Zonder token | 401 met een OEAPI-foutbody |
| Met het token van `demo-norole` | 403 met een OEAPI-foutbody |
| Met `USER_TOKEN` van de Entra-gebruiker met `hr-reader` | 200 |
| Met `USER_TOKEN` op `/catalog/tables` | 200, nu, zonder rolcontrole |

De aanroep op `/catalog/tables` gaf 200 op 2026-12-22 op de Beelink.
De aanroepen op `/persons` gaven op 2026-12-22 op de Beelink 401 zonder token, 403 met het token van `demo-norole` en 200 met `USER_TOKEN` van de Entra-gebruiker.
Het account `demo-norole` had op 2026-12-22 nog een voorvoegsel in zijn naam.
