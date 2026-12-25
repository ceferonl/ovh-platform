# Opname en presentatie

Deze pagina beschrijft hoe de uitvoerder de opname van de keten maakt, controleert, verpakt en publiceert.
De opname toont de bronwijziging van contract `100042-1` tot en met het API-antwoord via de gateway.
Ze duurt hooguit 180 seconden.
Draai `just demo-record` nooit rechtstreeks op de Beelink, want dat omzeilt de lease.
Draai het altijd met `just beelink-run demo-record`.
De presentatie in `demo/presentatie/` gebruikt de opname als terugval en als slide 17.
[Het draaiboek](draaiboek.md) verwijst naar deze pagina bij TL-1, TL-2 en regel 4 van de terugval.
[Demovideo's](videos.md) beschrijft de video's met ondertitels en AI-label.
Video 1 op die pagina toont de hele keten, met een mislukte levering en het herstel.

## Voorwaarden

- Installeer `ffmpeg` en `ffprobe` op de Beelink (zie de [downloadpagina van FFmpeg](https://ffmpeg.org/download.html)).
- Installeer `certutil` uit de NSS-tools (zie de [documentatie van NSS](https://firefox-source-docs.mozilla.org/security/nss/index.html)).
- Installeer `git` (zie de [downloadpagina van Git](https://git-scm.com/downloads)).
- Installeer `mkcert` (zie de [installatie-instructies van mkcert](https://github.com/FiloSottile/mkcert#installation)).
- Rol de commit met de code van de opname uit met `just beelink-up`.
- Houd de lease van de Beelink-stack vast.
  [Het Beelink-runbook](beelink-runbook.md#de-stack-delen) beschrijft de lease.
- Gebruik `gh` met rechten om een release te maken.

Het script controleert `ffmpeg`, `ffprobe`, `certutil` en `git` bij de start.
Het script stopt als `DEBUG` of `PWDEBUG` een waarde heeft.

## Eenmalig na elke verse stack

Een verse stack heeft de kijkgebruiker `demo-viewer` niet.
Neem eerst de lease met `just beelink-up`, zoals bij Opnemen.
Maak de gebruiker dan aan met dit commando.

```bash
just beelink-run demo-record-viewer
```

Het recept maakt de gebruiker zonder rol en zonder beheerrechten.
Het schrijft login en wachtwoord naar `~/.config/platform/demo-viewer.secrets` met mode 600.
De keys heten `VIEWER_LOGIN_NAME` en `VIEWER_PASSWORD`.
Een bestaande gebruiker `demo-viewer` blijft bestaan.
Noemt het bestand nog een oude naam met een voorvoegsel, dan vervangt het recept die kijkgebruiker en schrijft het bestand opnieuw.
Het recept schrijft het bestand opnieuw als het ontbreekt, als een key leeg is of als de mode niet 600 is.
Het zet dan ook een nieuw wachtwoord.
Wijst het recept het bestand zo af, dan blijft een oude kijkgebruiker in Zitadel staan en verwijder je die in de console onder *Users*.

Zet zo een nieuw wachtwoord voor de kijkgebruiker.

```bash
rm ~/.config/platform/demo-viewer.secrets
just beelink-run demo-record-viewer
```

## Opnemen

Draai `demo-record` niet tussen VB-5 en het einde van een demo.
Het recept `demo-record` wist de demodata.

1. Rol de stack uit.
   Dit commando neemt ook de lease.

   ```bash
   just beelink-up
   ```

2. Controleer in Dagster dat geen run zonder proces actief is.
   Compose heeft geen run monitoring van Dagster.
   Een uitrol tijdens een ketenrun kan daarom een run op `Started` achterlaten zonder proces.
   `beelink-up` zet zo'n run op `Failure` ([#215](https://github.com/ceferonl/polder/issues/215)).
   Controleer het toch, want zonder deze controle wacht `demo-record` 600 seconden en stopt het daarna.
   De melding is dan `run <id> of job hr_chain_job is still active`.
   1. Open `https://dagster.<domein>` en open de lijst met runs.
   2. Filter op de status `Started`.
   3. Zoek een run die vóór de uitrol is gestart.
   4. Open die run en klik op `Terminate`.
   5. Kies `Force termination immediately` en bevestig.
   6. Controleer dat de run de status `Canceled` heeft.

3. Neem de keten op.

   ```bash
   just beelink-run demo-record
   ```

4. Geef de lease vrij.

   ```bash
   just beelink-release
   ```

Geeft een `beelink-*`-commando exitcode 75, dan houdt een andere sessie de lease.
Rond dan eerst ander werk af.
Probeer het daarna opnieuw met `just beelink-up 9`.

Het script roept zelf geen `beelink-*`-recept aan.
Het gebruikt alleen `docker exec` en start, stopt of herstart geen container.
Elke wachttijd van Playwright heeft een maximum.
De aanroepen van `evaluate` en `playwright install` hebben geen maximum.
Stop het script met Ctrl-C als het blijft hangen.
Het script geeft de lease niet vrij.
Alleen `just beelink-release` of het verlopen van de lease geeft haar vrij.

Het script schrijft naar `~/.local/share/platform/opname/<YYYYMMDD-HHMMSS>/`.
Die map bevat vier bestanden.

| Bestand | Inhoud |
|---|---|
| `demo-keten.webm` | De opname in WebM met VP9, 1280 bij 720 pixels, zonder geluid |
| `rapport.txt` | Omgeving, commit, datum, duur en per scène de gecontroleerde waarde |
| `contactvel.png` | Eén plaat met de beelden van de video |
| `record.log` | De log van het script, die het script op geheimen scant |

Na een fout verwijdert het script al deze bestanden en de losse scènebestanden.
Het script zet na elke fout ook de schedule van de keten terug.
Dat geldt ook na Ctrl-C en na de signalen SIGTERM en SIGHUP.
Start dan een nieuwe opname.
Elke opname laat een "Untitled Notebook" achter in de DuckDB UI.

## Controleren

Publiceer de opname pas na deze controle.

1. Lees `rapport.txt`.
2. Controleer dat elke scène een gecontroleerde waarde noemt.
3. Controleer dat `proef` de waarde `geslaagd` heeft.
4. Controleer dat de duur hooguit 180 seconden is.
5. Bekijk `contactvel.png`.
6. Speel de hele video af.
7. Zoek in beeld naar een token, een wachtwoord, een geheim of een inlogscherm.
8. Controleer dat `rapport.txt` bij "niet gescand (te kort)" geen onverwachte key noemt.

Staat er een geheim in beeld, dan publiceert de uitvoerder de opname niet.
Noem in de release dat de uitvoerder het contactvel en de video heeft bekeken.

## Verpakken

Het pakket bevat de presentatie en de opname.
Het commando heeft de stack en de lease niet nodig.
Het recept leest wel `deploy/docker/.env` in de eigenaar-clone van de stack, voor de geheimencontrole.
De eigenaar-clone is `~/repositories/polder-stack`, of het pad in `SRDP_STACK_OWNER`.
Ontbreekt dat bestand, dan stopt het recept met exitcode 1 en noemt het het pad.

```bash
just demo-presentation ~/.local/share/platform/opname/<YYYYMMDD-HHMMSS>/demo-keten.webm 2026-12-23
```

De datum is de demodatum in de vorm `YYYY-MM-DD`.
Laat de datum weg als de demodatum nog niet vaststaat.
De presentatie toont dan geen datum.

Het recept schrijft `presentatie.zip` naast de video.
Het recept stopt als de video ontbreekt.
Het recept voert eerst de geheimencontrole uit op de bestanden.

Controleer het pakket zo.

1. Pak `presentatie.zip` uit in een lege map.
2. Open `index.html` in Chrome of Firefox.
3. Controleer dat de opname op slide 17 afspeelt.

## Publiceren

Maak een prerelease met de tag `demo-opname-<YYYYMMDD-HHMMSS>`.
De tijd in de tag is de tijd van de map met de opname.
Elke opname krijgt een nieuwe tag, dus een oude link blijft werken.
De tag past niet op `platform-v*` en `v*`, dus geen release-workflow start.

```bash
gh release create demo-opname-<YYYYMMDD-HHMMSS> --prerelease --title "Demo-opname <YYYYMMDD-HHMMSS>" --notes-file release.md <pad>/demo-keten.webm <pad>/presentatie.zip
```

De tekst in `release.md` noemt deze zeven punten.

- De omgeving.
- De commit van de stack.
- De datum van de opname.
- De duur van de opname.
- De uitkomst van de controle in `rapport.txt`.
- De uitkomst van de visuele controle van het contactvel en de video.
- De opmerking over de nagemaakte terminalpagina's, zoals hieronder beschreven.

Plaats daarna een nieuwe comment op #144.
De comment linkt naar de release, de video, `presentatie.zip` en de bron van de presentatie in `demo/presentatie/`.
Open elke link zonder login om te controleren dat hij werkt.

## Opnieuw opnemen

Neem opnieuw op na een wijziging in de keten die de scènes raakt.
Volg dan de stappen van Opnemen tot en met Publiceren.
De nieuwe release krijgt een nieuwe tag en een nieuwe comment op #144.

Sinds #263 toont de slide van SB de stappen SB-3 en SB-4, zonder SB-V.
Maak daarom voor de volgende demo een nieuw pakket met `just demo-presentation` en de bestaande video.
De opname bevat SB-3 en SB-4 niet, dus een nieuwe opname is niet nodig.
Publiceer het nieuwe pakket als nieuwe release met een nieuwe comment.

## Waar de laatste release staat

Toon de lijst met releases.

```bash
gh release list --exclude-drafts
```

De laatste release is de nieuwste tag die met `demo-opname-` begint.
Het draaiboek en de comment op #144 verwijzen naar die release.

## Wat afwijkt van de live demo

De opname toont echte uitvoer van de stack.
Drie onderdelen wijken af van de live demo.

- DP-2 en GW-3 tonen een nagemaakte terminalpagina.
  De uitvoer op die pagina is echt.
  De opmaak van de terminal is nagebootst.
- DP-3 toont een knip.
  Het bijschrift noemt de echte duur van de run.
- Het script start de run van DP-3 pas als Debezium de wijziging van DP-2 heeft gepubliceerd.
  Het wacht buiten beeld tot de CDC-topics gegroeid zijn en drie seconden gelijk blijven.
  Na 60 seconden zonder dat resultaat stopt het script met een fout.
  In de live demo start de presentator de run ten vroegste 60 seconden na DP-2.

De DuckDB UI en de andere schermen zijn de echte pagina's van de stack.
De release noemt deze afwijkingen ook.
