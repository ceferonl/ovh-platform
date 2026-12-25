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
- Zit er meer dan 2 seconden tussen twee volledige scans, dan stopt de opname van video 2.
  De opname van video 1 filmt dat segment opnieuw, hooguit twee keer, en stopt daarna ook.
- Na het samenvoegen controleert de opname de video en de gegevens over het bestand op de bekende geheimen.
  Ze controleert de ondertitels, `rapport.txt` en `record.log` ook op de persoonsgegevens en accountgegevens.
- De opname stopt als een ondertitel buiten de grenzen valt of niet in zijn segment past.
- De opname stopt als video 1 langer dan 360 seconden is, of video 2 langer dan 180 seconden.
- De scènes op het platform controleren een deel van wat de ondertitels zeggen, en de opname stopt als zo'n controle faalt.

| Scène van video 1 | Controle |
|---|---|
| DP-1 | Contract `100042-1` heeft in goud één geldige versie, met fte 0,6. |
| DP-2 | Het commando meldt dat contract `100042-1` fte 1,0 kreeg. |
| DP-3 | De run eindigt in `SUCCESS`, en de getoonde duur komt uit Dagster. |
| DP-4 | Brons en zilver bevatten de oude en de nieuwe fte, en in goud geldt 1,0. |
| GW-3 | Het antwoord bevat alleen medewerker `100042`, met fte 1,0. |
| SB-1 | Het nieuwste event is de update naar fte 1,0, na de create met 0,6. |
| SB-3 | De dead letter heeft het run-id van DP-3 en noemt vijf pogingen. |
| SB-4 | De replay eindigt met exitcode 0, en de CSV van de run heeft een `.done`-bestand en medewerker `100042` met fte 1,0. |
| ML-1 | De map `/upload/hr` staat op de pagina. |
| ML-2 | Beide lijnen stijgen na de start van de run van 0 naar 1. |

| Scène van video 2 | Controle |
|---|---|
| Login | De knop van Microsoft en daarna het invulveld van Microsoft verschijnen. |
| Startpagina | Na het inloggen verschijnt minstens één kaart. |
| Run | De tag `Every 10 minutes` verschijnt, en de job had in de laatste 30 minuten een geslaagde run. |
| API | Het antwoord heeft een geslaagde status en minstens één medewerker. |
| Zonder mesh | De browser meldt `ERR_NAME_NOT_RESOLVED`. |
| Met mesh | De pagina toont een actieve knop `Reload`. |

De titelpagina, de knip en de slotpagina zijn eigen pagina's van de opname, zonder controle.
Geen controle toetst de volgende uitspraken uit de ondertitels van video 1.

- Alle gegevens zijn verzonnen.
- Het platform krijgt elke wijziging uit het logboek van de database.
- Marquez tekent de hele weg van de gegevens.
- De groene lijn in Grafana hoort bij de mislukte leveringen.

Geen controle toetst de volgende uitspraken uit de ondertitels van video 2.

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

## Video 1: de hele HR-keten op de Beelink

Het bestand heet `video-1-hr-keten`.
De video volgt de wijziging van contract `100042-1` van de bron tot het CSV-bestand bij de ontvanger.
De ontvanger staat tijdens de levering met opzet uit, zodat het bericht op de dead-letter-topic komt.
Daarna start de ontvanger weer en levert een replay het bestand alsnog af.
De scènes volgen [het draaiboek](draaiboek.md): DP-1 tot en met DP-4, GW-3, SB-1, SB-3, SB-4, ML-1 en ML-2.

### Voorwaarden

- De voorwaarden van [Opname en presentatie](opname.md#voorwaarden) gelden ook hier.
- De kijkgebruiker `demo-viewer` bestaat, zoals [Opname en presentatie](opname.md#eenmalig-na-elke-verse-stack) beschrijft.
- Er is geen demo bezig of in voorbereiding, want het recept wist de demodata en stopt de ontvanger enkele minuten.

### Opnemen

De opname duurt ongeveer een kwartier.

1. Rol de commit met de opnamecode uit.
   Dit commando neemt ook de lease.

   ```bash
   just beelink-up 9
   ```

2. Verleng de lease.

   ```bash
   just beelink-claim 120
   ```

3. Neem de video op.

   ```bash
   just beelink-run demo-record-full
   ```

4. Zet de demodata terug.

   ```bash
   just beelink-run hr-seed reset
   just beelink-run hr-seed init
   just beelink-run uc3-reset
   ```

5. Controleer dat `uc3-sftp-receiver` draait en dat `hr_chain_schedule` aanstaat.
6. Geef de lease vrij.

   ```bash
   just beelink-release
   ```

Doe de stappen 4 tot en met 6 ook als de opname is mislukt.
Het recept start de ontvanger en `uc3-camel` na een fout zelf weer, en zet de schedule terug.
Na een fout verwijdert het ook de hele map van de opname.
Na een replay die langer duurde dan zijn limiet, kan de container `srdp-uc3-replay` achterblijven.
Controleer dat met `docker ps -a --filter name=srdp-uc3-replay`.

### Wat afwijkt van de live demo

- DP-2, GW-3, SB-3 en SB-4 tonen een nagemaakte terminalpagina met echte uitvoer.
  Het script doet de actie van het getoonde commando buiten beeld en past het getoonde filter zelf toe.
  Alleen bij SB-3 en SB-4 draait het daarvoor het `just`-recept.
- Het wachten op de ketenrun, de dead letter en de replay is geknipt.
  De ondertitels noemen de echte duur van de run.
- Grafana toont de laatste 15 minuten.
  Daarin staat ook de geslaagde levering uit de voorbereiding, als gele lijn.
- Marquez kan ook jobs met een oude naam tonen, omdat de stack oude lineage bewaart.

### Opnames

| Omgeving | Commit | Datum | Duur | Bestandsnaam |
|---|---|---|---|---|
| Beelink, Compose | `94465538` | 2026-12-25 | 172,3 s | `video-1-hr-keten.webm` en `.srt` |

Ondertitel 17 is na de opname gecorrigeerd in het `.srt`-bestand en in `ondertitels.md`.
De eerste tekst noemde een onjuiste duur voor de vijf pogingen.
De beelden zijn ongewijzigd.

![Begin, midden en einde van video 1](images/video-1.jpg)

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
