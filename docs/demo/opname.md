# Opname en presentatie

Deze pagina beschrijft hoe de uitvoerder de opname van de keten maakt, controleert, verpakt en publiceert.
De opname toont de bronwijziging van contract `100042-1` tot en met het API-antwoord via de gateway.
Ze duurt hooguit 180 seconden.
De presentatie in `demo/presentatie/` gebruikt de opname als terugval en als slide 17.
[Het draaiboek](draaiboek.md) verwijst naar deze pagina bij TL-1, TL-2 en regel 4 van de terugval.

## Voorwaarden

- Installeer `ffmpeg` en `ffprobe` op de Beelink. Zie de [downloadpagina van FFmpeg](https://ffmpeg.org/download.html).
- Installeer `certutil` uit de NSS-tools. Zie de [documentatie van NSS](https://firefox-source-docs.mozilla.org/security/nss/index.html).
- Installeer `git`. Zie de [downloadpagina van Git](https://git-scm.com/downloads).
- Rol de commit met de code van de opname uit met `just beelink-up`.
- Houd de lease van de Beelink-stack vast. [Het Beelink-runbook](beelink-runbook.md#de-stack-delen) beschrijft de lease.
- Gebruik `gh` met rechten om een release te maken.

Het script controleert `ffmpeg`, `ffprobe`, `certutil` en `git` bij de start.
Het script stopt als `DEBUG` of `PWDEBUG` een waarde heeft.

## Eenmalig na elke verse stack

Een verse stack heeft de kijkgebruiker `hhs-demo-viewer` niet.
Maak hem aan met dit commando.

```bash
just beelink-run hhs-record-viewer
```

Het recept maakt de gebruiker zonder rol en zonder beheerrechten.
Het schrijft login en wachtwoord naar `~/.config/srdp-hhs/demo-viewer.secrets` met mode 600.
De keys heten `VIEWER_LOGIN_NAME` en `VIEWER_PASSWORD`.
Het recept laat de bestaande gebruiker ongemoeid.

## Opnemen

Draai het recept niet tussen VB-5 en het einde van een demo.
`hhs-record` wist de demodata.

1. Rol de stack uit en neem de lease.

   ```bash
   just beelink-up
   ```

2. Neem de keten op.

   ```bash
   just beelink-run hhs-record
   ```

3. Geef de lease vrij.

   ```bash
   just beelink-release
   ```

Draai nooit `just hhs-record` rechtstreeks op de Beelink.
Dat omzeilt de lease.

Geeft een `beelink-*`-commando exitcode 75, dan houdt een andere sessie de lease.
Rond dan eerst ander werk af.
Probeer het daarna opnieuw met `just beelink-up 9`.

Het script roept zelf geen `beelink-*`-recept aan.
Het gebruikt alleen `docker exec` en start, stopt of herstart geen container.
Elke wachttijd heeft een maximum, dus de lease komt altijd vrij.

Het script schrijft naar `~/.local/share/srdp-hhs/opname/<YYYYMMDD-HHMMSS>/`.
Die map bevat vier bestanden.

| Bestand | Inhoud |
|---|---|
| `demo-keten.webm` | De opname in WebM met VP9, 1280 bij 720 pixels, zonder geluid |
| `rapport.txt` | Omgeving, commit, datum, duur en per scène de gecontroleerde waarde |
| `contactvel.png` | Eén plaat met de beelden van de video |
| `record.log` | De log van het script, die het script op geheimen scant |

Na een fout verwijdert het script al deze bestanden en de losse scènebestanden.
Start dan een nieuwe opname.
Elke opname laat een "Untitled Notebook" achter in de DuckDB UI.

## Controleren

Publiceer de opname pas na deze controle.

1. Lees `rapport.txt`. Elke scène noemt een gecontroleerde waarde, en `proef` meldt `geslaagd`.
2. Controleer dat de duur hooguit 180 seconden is.
3. Bekijk `contactvel.png`.
4. Speel de hele video af.
5. Zoek in beeld naar een token, een wachtwoord, een geheim of een inlogscherm.
6. Controleer dat `rapport.txt` bij "niet gescand (te kort)" geen onverwachte key noemt.

Staat er een geheim in beeld, dan publiceert de uitvoerder de opname niet.
Noem in de release dat je het contactvel en de video hebt bekeken.

## Verpakken

Het pakket bevat de presentatie en de opname.
Het commando heeft de stack en de lease niet nodig.

```bash
just hhs-presentation ~/.local/share/srdp-hhs/opname/<YYYYMMDD-HHMMSS>/demo-keten.webm 2026-12-23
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
De tag past niet op `hhs-v*` en `v*`, dus geen release-workflow start.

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

Neem opnieuw op in deze twee gevallen.

- Na de merge van #150. De opname van vóór #150 is dan verouderd.
- Na een wijziging in de keten die de scènes raakt.

Volg dan de stappen van Opnemen tot en met Publiceren.
De nieuwe release krijgt een nieuwe tag en een nieuwe comment op #144.

Na de merge van #98 verandert de slide van SB, en SB-V vervalt.
Maak dan een nieuw pakket met `just hhs-presentation` en de bestaande video.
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
Twee onderdelen wijken af van de live demo.

- DP-2 en GW-3 tonen een nagemaakte terminalpagina. De uitvoer is echt, maar de opmaak van de terminal is nagebootst.
- DP-3 toont een knip. Het bijschrift noemt de echte duur van de run.

De DuckDB UI en de andere schermen zijn de echte pagina's van de stack.
De release noemt deze afwijkingen ook.
