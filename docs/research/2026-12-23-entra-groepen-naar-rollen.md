# Spike: rollen in Zitadel uit groepen in Entra ID (#167)

Gemeten op een Mac op 2026-12-23, met een losse teststack en met een echte Entra-testtenant.
De stack van pad A is niet aangeraakt.
De code staat in `spikes/entra-groepen/`, de test in `tests/spikes/test_entra_groepen.py`.

## Conclusie

Zitadel kan de rol `hr-reader` afleiden uit een groep in Entra ID, maar heeft daar een eigen webhook voor nodig.
Zitadel bewaart het ID-token van Entra bij een login en zet er zelf geen rol van op.
Een webhook op het aanmaken van een sessie leest de groepen en kent de rol toe of trekt hem in.
Een groepslid krijgt de rol bij de eerste login, zonder handwerk.

Intrekken werkt alleen bij een nieuwe login via Entra.
Met de standaardinstellingen houdt iemand die uit de groep gaat of wordt uitgeschakeld de rol nog dagen.
Pad C heeft daarom kortere levensduren nodig, zie [Advies voor pad C](#advies-voor-pad-c).

## Versies

| Onderdeel | Versie |
|---|---|
| Zitadel en Login V2 | v4.11.1, dezelfde images als de demo |
| Entra ID | Free, testtenant, app-registratie met één tenant |
| Groups-claim | *Security groups*, met het groep-ID in het ID-token |
| HR-API | `projects/hhs-hr`, met synthetische data |

## Opzet

De webhook hangt met Actions v2 aan `/zitadel.session.v2.SessionService/CreateSession`, als `request`-execution.
Login V2 roept die methode aan bij elke login via een externe provider, ook bij de eerste.
De webhook haalt met de `idpIntent` uit de aanroep het ID-token van Entra op, leest `groups` en past de toekenning in Zitadel aan.

Vier keuzes volgen uit de metingen:

- De webhook draait vóór `CreateSession`. Die aanroep verbruikt de intent, en daarna geeft Zitadel `Intent has not succeeded`.
- De webhook controleert of de intent bij de gebruiker van de sessie hoort. Een intent van iemand anders geeft geen rol.
- De webhook maakt een echte toekenning. Een action kan geen claim zetten die begint met `urn:zitadel:iam`, en de rolclaim begint zo.
- De webhook heeft in Zitadel de rol `ORG_USER_PERMISSION_EDITOR`. `PROJECT_OWNER` geeft meer rechten, en was toch te weinig om de koppeling met Entra te lezen.

Een nagebootste provider maakt dezelfde scenario's herhaalbaar zonder Entra.
Een persoon logde zelf in bij Microsoft voor de metingen met Entra.

## Resultaten met Entra

| Situatie | Login | Rol | `GET /persons` |
|---|---|---|---:|
| Lid van de groep | eerste login | `hr-reader` | 200 |
| Geen lid van de groep | eerste login | geen | 403 |
| Uit de groep gehaald | stil, met de lopende sessie | `hr-reader` | 200 |
| Uit de groep gehaald | opnieuw via Entra | geen | 403 |
| Uit de groep gehaald | geen, token van vóór de nieuwe login | `hr-reader` | 200 |
| Lid van 199 groepen | opnieuw via Entra | `hr-reader` | 200 |
| Lid van 200 groepen | opnieuw via Entra | geen | 403 |
| Lid van 202 groepen | opnieuw via Entra | geen | 403 |
| Account uitgeschakeld | stil, met de lopende sessie | `hr-reader` | 200 |
| Account uitgeschakeld | opnieuw via Entra | Entra weigert de login | niet van toepassing |

Elke telling bevat ook de groep voor `hr-reader`.
De nagebootste provider gaf dezelfde uitkomsten, maar testte de limiet alleen met 201 groepen.

## De vijf vragen

### 1. Komt de groups-claim aan, en wordt het een rol?

Ja, met de webhook.
De provider *Microsoft* van Zitadel leest het profiel uit Microsoft Graph en neemt de groepen niet over.
Zitadel bewaart het ID-token wel, zolang de provider een vast tenant-ID heeft.

### 2. Wat gebeurt er na verwijdering uit de groep?

De rol verdwijnt bij de eerstvolgende login via Entra.
In de meting zat er hooguit 40 seconden tussen de laatste login met de rol en de eerste zonder.
Een stille login gebruikt de lopende sessie van Zitadel, vraagt Entra niets en houdt de rol.

Een bestaand token werkt tot zijn `exp`, standaard 12 uur na uitgifte.
De HR-API controleert het token zelf en vraagt Zitadel niet of het nog geldig is.
Een test met een token van 20 seconden gaf 200 tot `exp` en daarna 401.

### 3. Wat gebeurt er als het Entra-account wordt uitgeschakeld?

De lopende sessie van Zitadel blijft werken en geeft nieuwe tokens met de rol.
Zitadel krijgt geen bericht van Entra.
Pas een nieuwe login via Entra mislukt, met de melding dat het account is geblokkeerd.

De instelling `externalLoginCheckLifetime` bepaalt hoe lang zo'n sessie meegaat, standaard 10 dagen.
Die 10 dagen komen uit de instellingen en zijn niet uitgezeten.
Met de waarde op 8 seconden weigerde Zitadel een stille login na 10 seconden, en haalde de login via de nagebootste provider de rol weg.

### 4. Wat gebeurt er bij heel veel groepen?

Entra laat de lijst weg en zet `_claim_names` en `_claim_sources` in het token.
Microsoft noemt een [limiet van 200 groepen](https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/how-to-connect-fed-group-claims) voor een JWT, met geneste groepen erbij.
In de meting ontbrak de lijst al bij precies 200 groepen, en was hij er bij 199.

De webhook geeft dan geen rol, ook niet aan een echt lid.
Dat is veilig, maar de gebruiker ziet alleen een 403.

### 5. Waar staat de koppeling tussen groep en rol?

In de instellingen van de webhook, als lijst van groep-ID naar rol.
Elke omgeving heeft een eigen webhook en dus eigen groepen.
Een rol buiten die lijst laat de webhook staan, zodat een beheerder nog steeds met de hand rollen kan toekennen.

## Advies voor pad C

Gebruik deze aanpak in pad C, met deze voorwaarden:

1. Zet `externalLoginCheckLifetime` op de duur van een werkdag of korter. Dit bepaalt hoe lang een vertrokken medewerker nog nieuwe tokens krijgt.
2. Zet de levensduur van het access token op maximaal een uur. Tel beide duren op voor de langste tijd dat iemand toegang houdt. Refresh tokens zijn niet getest, omdat de testclient ze niet aanvroeg.
3. Draai de webhook met meer dan één replica en bewaak hem. Zitadel breekt de login via Entra af als de webhook faalt.
4. Laat de instelling bij veel groepen kiezen voor *Groups assigned to the application*. Die keuze vraagt [Entra ID P1 of P2](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/assign-user-or-group-access-portal) en telt geneste groepen niet mee.
5. Trek de toegang bij spoed in Zitadel in: deactiveer de gebruiker en beëindig de sessies. Deze route is niet getest. Een al uitgegeven token blijft geldig tot `exp`, omdat de HR-API Zitadel niet raadpleegt.

Voor een instelling zonder P1 is er een alternatief dat niet is getest.
De webhook kan bij een ontbrekende lijst Microsoft Graph vragen of de gebruiker in de groep zit, met [`checkMemberGroups`](https://learn.microsoft.com/en-us/graph/api/directoryobject-checkmembergroups).
Volgens Microsoft volstaat daarvoor `User.Read`, en die scope vraagt Zitadel al.

## Aandachtspunten

- De header met de handtekening heet `ZITADEL-Signature`, zonder `X-`.
- Entra stuurde geen voor- en achternaam mee. Login V2 vraagt die daarom bij de eerste login.
- Bij een fout van de webhook heeft Zitadel de gebruiker al aangemaakt. Een nieuwe poging gaf in de test `User already exists`. Test in pad C hoe een gebruiker na zo'n storing weer kan inloggen.
- De webhook ziet bij elke login het ID-token van een gebruiker. Log dat token niet.
