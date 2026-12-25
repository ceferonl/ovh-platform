# Demovideo's

Deze pagina beschrijft de zes end-to-end video's van [#447](https://github.com/ceferonl/polder/issues/447).
Ze noemt de eisen aan elke video, de controles tijdens de opname en per video het recept met de voorwaarden.
[Opname en presentatie](opname.md) beschrijft de oudere opname `demo-keten.webm` van `just demo-record`.

## Eisen aan elke video

- De ondertitels zijn Nederlands en staan in een los `.srt`-bestand met dezelfde naam als de video.
  Ze staan niet in het beeld gebrand.
- Een ondertitel heeft hooguit 2 regels van 42 tekens en hooguit 17 tekens per seconde.
- Een ondertitel staat 1 tot 7 seconden in beeld.
- Een ondertitel duurt minstens een halve seconde langer dan het hoogste van `woorden / 2,5` en `tekens / 13`.
- Het EU-icoon "AI" met de tekst `Gemaakt met AI` staat van het eerste tot het laatste beeld rechtsboven.
- Beeld en ondertitels tonen geen secret, IP-adres, e-mailadres, account-ID of bedrag.
- Alle gegevens zijn verzonnen.

## Waar de bestanden staan

Elke opname krijgt een eigen map `~/.local/share/srdp-hhs/opname/<YYYYMMDD-HHMMSS>/` met mode 700, op de machine die opneemt.

| Bestand | Inhoud |
|---|---|
| `<naam>.webm` | De video, 1280 bij 720 pixels, zonder geluid |
| `<naam>.srt` | De ondertitels |
| `begin.png`, `midden.png`, `einde.png` | Drie beelden uit de video |
| `ondertitels.md` | Per ondertitel de duur en de toets aan de grenzen |
| `rapport.txt` | Omgeving, commit, datum, duur en per segment de controle |
| `record.log` | Het logbestand van de opname |

Geen video is gepubliceerd.
De maintainer beslist of een video publiek wordt.

## Hoe een opname zichzelf controleert

- De opname start met een nagemaakt geheim op een pagina, en stopt als de controle dat geheim niet vindt.
- Tijdens het filmen leest een scan elke 500 ms de tekst en de invulvelden van de pagina.
- De scan zoekt de geheimen die de opname kent, en e-mailadressen, IP-adressen, account-ID's en bedragen.
- Zit er meer dan 2 seconden tussen twee volledige scans, dan stopt de opname.
- Na het samenvoegen controleert de opname de video en de gegevens over het bestand op de bekende geheimen.
  Ze controleert de ondertitels, `rapport.txt` en `record.log` ook op de persoonsgegevens en accountgegevens.
- De opname stopt als een ondertitel buiten de grenzen valt of niet in zijn segment past.
- De opname stopt als de video langer dan 180 seconden is.
- De scènes van video 2 op het platform controleren een deel van wat de ondertitels zeggen, en de opname stopt als zo'n controle faalt.

| Scène van video 2 | Controle |
|---|---|
| Login | De knop van Microsoft en daarna het invulveld van Microsoft verschijnen. |
| Startpagina | Na het inloggen verschijnt minstens één kaart. |
| Run | De tag `Every 10 minutes` verschijnt, en de job had in de laatste 30 minuten een geslaagde run. |
| API | Het antwoord heeft een geslaagde status en minstens één medewerker. |
| Zonder mesh | De browser meldt `ERR_NAME_NOT_RESOLVED`. |
| Met mesh | De pagina toont een actieve knop `Reload`. |

De titelpagina, de knip en de slotpagina zijn eigen pagina's van de opname, zonder controle.
Geen controle toetst de volgende uitspraken uit de ondertitels.

- Het platform draait in de cloud van OVHcloud.
- Alle gegevens zijn verzonnen.
- Het invullen is geknipt omdat er een e-mailadres staat.
- De startpagina opent alle onderdelen.
- Het inloggen gebeurt met het account van de instelling.
- De schedule van de keten staat aan.
- De schedule heeft de getoonde run gestart.
  Een run die iemand met de hand start, slaagt ook voor de controle.
- Alleen wie de rol `hr-reader` heeft, krijgt het antwoord van de API.
- Dagster beheren kan alleen via de mesh.

De scan leest geen afbeeldingen, canvassen, gesloten shadow roots of tekst uit CSS.
Ze mist ook een waarde die alleen tussen twee volledige scans in beeld staat, en dat kan bijna 2 seconden duren.
Bekijk daarom na elke opname de hele video voordat iemand anders hem krijgt.

## Video 2: het platform bij OVHcloud gebruiken

Het bestand heet `video-2-platform-ovhcloud`.
De video toont de Entra-login, de startpagina, de laatste run van de HR-keten en een antwoord van de API.
Daarna toont hij dat het beheeradres van Dagster zonder de mesh niet bestaat, en met de mesh wel.
De HR-keten draait op dev, en de video noemt dat in de ondertitels.
De video knipt het invullen van het e-mailadres en het wachtwoord weg.

### Voorwaarden

- Dev draait, en de job `hhs_hr_chain_job` had in de laatste 30 minuten een geslaagde run.
- De opname werkt alleen op `dev`, en het recept weigert elke andere omgeving.
  De ondertitels noemen `dev`, en stage en prod hebben nog geen beheeradres in de mesh.
- `~/.config/platform/entra-user.secrets` bestaat met mode 600, zoals voor [`entra-check`](../reference/zitadel-entra.md).
- Het account heeft de rol `hr-reader` en heeft één keer eerder ingelogd.
- De machine heeft de toegang tot de hub die `just padc-mesh-probe` vraagt.
- `uv`, `just`, `ffmpeg`, `ffprobe`, `certutil`, `git`, `tailscale`, `tailscaled`, `tofu`, `jq`, `curl` en `ssh` staan geïnstalleerd.
- Poort 1055 op `localhost` is vrij.
- De variabelen `DEBUG` en `PWDEBUG` zijn leeg.
- Een apply van de hub vraagt toegang tot de API van OVHcloud.
  Maak daarvoor een tijdelijk service-account met een IAM-policy met einddatum en alleen de nodige acties.
  [`secrets.sh.example` van de hub](https://github.com/ceferonl/polder/blob/main/deploy/opentofu/ovhcloud/pad-c/hub/secrets.sh.example) noemt die acties.

### Opnemen

De gebruiker `probe` heeft alleen tijdens de opname toegang tot het beheeradres.

1. Maak het tijdelijke service-account met zijn policy.
   Zet de keys `OVH_CLIENT_ID` en `OVH_CLIENT_SECRET` in `~/.config/platform/ovhcloud-hub.secrets`.
2. Voeg `probe` toe aan `TF_VAR_operators` in hetzelfde bestand.
3. Draai `just padc-hub-plan -exclude=ovh_iam_policy.dns`.
4. Controleer dat het plan alleen `terraform_data.headscale_files` vervangt.
   Soms vervangt het door een andere wijziging ook `terraform_data.atlantis_files` of `terraform_data.atlantis_env`.
   Sluit die resources dan uit met `-exclude` en draai het plan opnieuw.
   Wijzigt het plan iets anders, stop dan en pas het niet toe.
5. Draai `just padc-hub-apply`.
6. Neem de video op.

   ```bash
   just demo-record-platform dev
   ```

7. Verwijder `probe` uit `TF_VAR_operators`.
8. Herhaal de stappen 3 tot en met 5.
9. Verwijder daarna het service-account, de policy en de twee regels met de keys.

Doe de stappen 7 tot en met 9 ook als de opname is mislukt.

[Het runbook van de mesh](../11-operator-mesh.md#reach-the-atlantis-ui) beschrijft de toegang van `probe`.

Het recept maakt voor de opname een eigen meshsessie met `scripts/padc-mesh-session.sh`.
De sessie verwijdert na afloop de node, de gebruiker `probe` en de sleutel, ook na een fout.
Na een fout verwijdert de opname ook haar hele map.

De commit in het beeld is die van de werkkopie die opneemt.
De chartversie komt uit de GitOps-map van de omgeving in die werkkopie.

### Bekende beperking

De opname stopt als er meer dan 2 seconden tussen twee volledige scans zit.
Dat kan gebeuren als de machine die opneemt te weinig vrij geheugen heeft.
Neem dan opnieuw op wanneer de machine rustig is.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| OVHcloud dev, chart `0.1.0-rc.5` | `1659cd67` | 2026-12-25 | 96,1 s | `video-2-platform-ovhcloud.webm` en `.srt` |

![Begin, midden en einde van video 2](images/video-2.jpg)

## De andere video's

| Video | Onderwerp | Bestandsnaam | Status |
|---|---|---|---|
| 1 | De hele HR-keten op de Beelink | `video-1-hr-keten` | nog niet opgenomen |
| 3 | Van pull request tot draaiend platform op dev | `video-3-pr-tot-platform` | nog niet opgenomen |
| 4 | Een verse installatie op OVHcloud | `video-4-installatie-ovhcloud` | nog niet opgenomen |
| 5 | De CDC-keten op managed Kafka | `video-5-managed-kafka` | nog niet opgenomen |
| 6 | Uitval bij Kafka met Strimzi | `video-6-strimzi-uitval` | nog niet opgenomen |

## De video van de hersteltest

Deze video toont het platform vóór het verlies en na het herstel uit een back-up.
De bestandsnaam is `hersteltest-platform`.
Je neemt hem op met `just restore-test-film before` en `just restore-test-film after`.
[Het runbook van de hersteltest](../06-deployment.md#film-the-test) zegt wanneer elk recept kan draaien.

De commando's in beeld staan op een nagemaakte terminalpagina.
De opname voert die commando's niet uit.
De uitvoer komt uit de bestanden van de test, en bij de API uit een echt antwoord van de API.
Op de pagina van het verlies komt alleen de duur uit die bestanden, en de andere regels zijn vaste tekst.

| Deel | Scène | Controle |
|---|---|---|
| vóór | titel | geen |
| vóór | login | een bezoeker zonder sessie krijgt de loginpagina met een leeg veld |
| vóór | run | Dagster heeft een geslaagde run van de HR-keten |
| vóór | API | een account zonder rol krijgt 403, en een account met de rol `hr-reader` krijgt 200 met medewerkers |
| vóór | rijen | geen, de aantallen komen uit het bestand van de back-up |
| na | verlies | de test heeft het begin en het einde van het opruimen vastgelegd |
| na | herstel | de test heeft het begin en het einde van elke herstelstap vastgelegd |
| na | rijen | elke tabel in het bestand van de controle heeft dezelfde rijen en checksum als bij de back-up, en elke laag heeft rijen |
| na | login | een bezoeker zonder sessie krijgt de loginpagina met een leeg veld |
| na | run | de laatste geslaagde run van de HR-keten eindigde na het herstel |
| na | API | dezelfde controle als vóór het verlies |
| na | slot | geen |

Vóór elk deel logt de opname buiten beeld in met de testgebruiker, en stopt als dat mislukt.
Na de laatste scène van het deel vóór het verlies meet de opname elk filmbestand.
Zij stopt als een bestand geen video is of korter duurt dan zijn ondertitels, en laat een eerder deel dan staan.
Bij het samenvoegen meet de opname de bestanden van beide delen op dezelfde manier.

De ondertitels en de pagina's in beeld bevatten ook uitspraken zonder controle:

- De data is verzonnen.
- Het platform draait bij OVHcloud.
- De back-up staat buiten het cluster en bleef bewaard.
- Het wachtwoord is hetzelfde als vóór het verlies.
- Het hele platform is terug uit een back-up buiten het cluster, zoals de ondertitel van het slot zegt.
- De slotpagina zegt dat het platform is hersteld vanaf een back-up buiten het cluster.
