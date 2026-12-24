# OVHcloud: Startup Program en Partner Program

Deze notitie legt vast wat OVHcloud biedt aan een startup en aan een partner die een platform op OVHcloud bouwt en beheert.
De vraag erachter is hoe wij SRDP later bij HHs en bij andere instellingen op OVHcloud kunnen leveren.
Het onderzoek is gedaan op 23 december 2026, op de openbare pagina's van OVHcloud.
Een aantal pagina's was te lang om helemaal te lezen, en is deels via een samenvatting gelezen.
Controleer daarom een bedrag op de live pagina voordat je het in een aanvraag of offerte gebruikt.

## Conclusie

Vraag het Startup Program aan zodra er een eerste betalende klant is, of bijna.
Op dat moment is er een werkende MVP en een concreet project om het tegoed in 12 maanden aan te besteden.
Wie eerder meedeed, mag niet opnieuw meedoen, dus een aanvraag die te vroeg komt kost het tegoed.

Voor uitrol bij meer instellingen past het Partner Program beter, met het profiel MSP.
Dat profiel gaat over partners die een OVHcloud-platform namens klanten beheren.
Doorverkoop als VAR kan later in hetzelfde contract, omdat dat contract alle bedrijfsmodellen omvat.

## Startup Program

| Niveau | Voor wie | Tegoed | Looptijd | Uren met een engineer |
|---|---|---|---|---|
| Start | startups in pre-seed en seed | € 10.000 | 12 maanden | 6 |
| Scale | startups met een series A of later | tot € 100.000 | 12 maanden | tot 20 |
| Enablers | partner- en communityorganisaties, voor hun leden | tot € 100.000 | niet vermeld | tot 20 |

Een series A is de eerste grote financieringsronde met durfkapitaal, na pre-seed en seed.
Groei uit eigen omzet telt daar niet als, dus zonder zo'n ronde is alleen Start haalbaar.

### Voorwaarden

- De startup heeft minstens een POC of MVP die op OVHcloud kan draaien.
- Een bestaande klant van OVHcloud of een bedrijf met omzet komt volgens de FAQ wel of niet in aanmerking ("may or may not").
- NGO's, verenigingen en eerdere deelnemers (ook van het oude Digital Launch Pad) komen niet in aanmerking.
- OVHcloud kan een aanvraag afwijzen als die beter past bij het Partner Program, zoals bij doorverkoop of consultancy.
- Het programma vraagt geen exclusiviteit, neemt geen aandelen en vraagt geen tegenprestatie.
- Het OVHcloud-account van de aanvraag blijft er voorgoed aan gekoppeld. De FAQ raadt een persoonlijk account af.
- Een aanvraag kan altijd, en het antwoord komt binnen 7 dagen.
- Websites van derden noemen grenzen van 5 jaar, 50 medewerkers en € 10 miljoen omzet. OVHcloud noemt die grenzen zelf niet.

### Wat het tegoed dekt

Volgens [de lijst in de documentatie](https://docs.ovhcloud.com/en/guides/account-and-service-management/startup-program/available-products) (bijgewerkt op 27 januari 2026) dekt het tegoed de stack van pad C.

| Gedekt | Niet gedekt |
|---|---|
| Managed Kubernetes, Managed Rancher, Managed Private Registry | domeinen en DNS, webhosting, e-mail |
| Object Storage, Block Storage, Cold Archive, Backup | VPS en dedicated servers |
| PostgreSQL, MySQL, MongoDB en Valkey als beheerde database | Enterprise support |
| instances, Load Balancer, vRack, Floating IP, Gateway | telecom |
| Premium support, en Business support alleen op niveau Scale | GPU's buiten RTX5000, V100 en V100s |

Wat niet gedekt is, gaat van de betaalmethode op het account af.
Een betaalmethode is dus nodig.
Tegoed dat na 12 maanden over is, vervalt.
De pagina's zeggen niet of de 12 maanden ingaan bij de goedkeuring of bij het eerste gebruik.

## Partner Program

Het [Partner Program](https://partner.ovhcloud.com/nl/) heeft drie paden.
Het General path heeft de profielen MSP en VAR/System Integrator.
Het Referral Advisory path is voor adviesbureaus die klanten doorverwijzen en daarvoor een fee krijgen.
Een web agency-pad staat aangekondigd.

| Profiel | Wat de partner doet | Wie OVHcloud factureert |
|---|---|---|
| MSP | beheert een OVHcloud-platform namens gedeelde klanten | niet vermeld |
| VAR/SI | verkoopt OVHcloud door als deel van een eigen product, en is het enige aanspreekpunt | de VAR factureert de klant |

Voor SRDP past MSP het best, met een eigen OVHcloud-account per instelling.
De instelling houdt dan haar eigen account en haar eigen data, en wij leveren het platform en het beheer.
Of dat binnen MSP kan, zeggen de openbare pagina's niet.

### Niveaus

| Niveau | Omzeteis | Support minimaal | Certificeringen | Overig |
|---|---|---|---|---|
| Standard | prognose van meer dan € 500 per maand | Premium | geen | geen |
| Advanced | € 5.000 MRR halen en vasthouden | Premium | 5 | geen |
| Elite | € 50.000 MRR, minstens 3 maanden | Business | 25 | 20% MRR-groei per jaar, 1 co-marketingactie per halfjaar |
| Strategic | € 250.000 MRR, minstens 6 maanden | Enterprise | 100 | 25% MRR-groei per jaar, 2 co-marketingacties per halfjaar |

MRR staat voor monthly recurring revenue, dus de bedragen gelden per maand.
Elk niveau tekent hetzelfde niet-exclusieve contract, en het lidmaatschap zelf is gratis.

Standard geeft toegang tot het Partner Portal, een badge, een vermelding in de directory, deal registration, training op het niveau Discover en een lagere inkoopprijs bij doorverkoop.
Advanced voegt volumekorting, MDF (marketingbudget), Labs, een ontwikkelplan, de partnerblog en gezamenlijke webinars en case studies toe.
Strategic voegt een eigen account manager en co-development met R&D toe.
Percentages en bedragen van kortingen staan niet op de pagina's.

### Supportprijzen

| Niveau | Prijs per maand, exclusief btw |
|---|---|
| Standard | inbegrepen |
| Premium | € 50 (€ 60,50 inclusief btw) |
| Business | 10% van de servicesfactuur, minimaal € 250 |
| Enterprise | 30% van de servicesfactuur, minimaal € 5.000 |

Het Standard-partnerschap vraagt Premium support, en het tegoed van het Startup Program dekt Premium support.
Die combinatie werkt alleen als beide programma's tegelijk kunnen.

## Open vragen voor OVHcloud

De openbare pagina's en de FAQ van het Partner Program geven op deze vragen geen antwoord.
Het antwoord staat misschien in de [Partner Program guide](https://partner.ovhcloud.com/en-gb/#form-guide), die achter een formulier zit.

1. Telt het verbruik op de accounts van klanten mee voor de MRR van de partner?
2. Wie factureert de klant in het MSP-model, en mag de klant een eigen account houden?
3. Kan een bedrijf tegelijk meedoen aan het Startup Program en het Partner Program?
4. Gaan de 12 maanden van het tegoed in bij de goedkeuring of bij het eerste gebruik?
5. Heeft Premium support een minimale looptijd?

## Bronnen

- [Startup Program (NL)](https://startup.ovhcloud.com/nl/), [FAQ](https://startup.ovhcloud.com/en/faq-support/), [Start](https://startup.ovhcloud.com/en/startups/) en [Scale](https://startup.ovhcloud.com/en/scaleups/)
- [Producten die het Startup-tegoed dekt](https://docs.ovhcloud.com/en/guides/account-and-service-management/startup-program/available-products)
- [Partner Program](https://partner.ovhcloud.com/nl/), [General path](https://partner.ovhcloud.com/nl/general-path/), [niveaus](https://partner.ovhcloud.com/en/partner-benefits/), [MSP](https://partner.ovhcloud.com/nl/managed-services-provider/), [VAR](https://partner.ovhcloud.com/nl/added-value-reseller/), [Referral Advisory path](https://partner.ovhcloud.com/nl/referral-advisory-path/) en [FAQ](https://partner.ovhcloud.com/en-gb/faq-partner-program/)
- [Supportniveaus en prijzen (NL)](https://www.ovhcloud.com/nl/support-levels/plans/)
