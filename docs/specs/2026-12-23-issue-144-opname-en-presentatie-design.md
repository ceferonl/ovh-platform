# Ontwerp: schermopname van de keten en presentatie (#144)

Datum: 23 december 2026.
Issue: #144 (milestone Demo).
Basis: `origin/main` op `b810141`.
Leidende invoer: het ontwerp van het draaiboek (#148), `docs/specs/2026-12-23-issue-148-draaiboek-design.md` op de branch `issue-148-draaiboek-en-generale-repetitie-voor-de`, commit `acd3a4b`.
Dat document staat nog niet op `main` en heet hieronder "ontwerp #148".

Een verwijzing `bestand:regel` geldt voor de basiscommit.
De stap-id's (TL, DP, GW, SB en ML) komen uit ontwerp #148, §4, en veranderen hier niet.
Voor deze spec is de stack niet gestart en is er niets geïnstalleerd.
§13 noemt daarom wat de bouw nog moet bevestigen.

## 1. Doel en afbakening

Dit issue levert twee dingen op.

- Een opname van hooguit 180 seconden toont één bronwijziging, van de HR-bron tot en met het API-antwoord via de gateway. Een script maakt die opname opnieuw.
- Een presentatie in de stijl van Cefero volgt de indeling van het draaiboek en bevat de opname als terugval.

Tot dit issue klaar is, blijven de tabellen in het draaiboek het gewone scherm van TL-1 en TL-2 (ontwerp #148, §6.2).
Dit issue houdt dus geen doorloop of repetitie tegen.

De volgende zaken vallen buiten dit issue:

- een ingesproken stem, muziek of ondertitelbestanden
- een opname van de stappen die ontwerp #148 niet aan de korte opname toewijst
- een automatische opname in CI of volgens een schema
- een website voor de presentatie
- wijzigingen aan de keten, de API of de stack

De opname gebruikt alleen de synthetische data van de seed-generator.
De repo is publiek, dus de presentatie citeert niets uit de marktconsultatie.

De demodatum en de omgeving zijn nog niet gekozen, en deze spec behandelt ze als invoer (§9).

## 2. Wat er nu is

| Onderdeel | Stand | Bron |
|---|---|---|
| Aansturing van de keten in Python | `e2e/stack.py` pauzeert schedules, draait seed-commando's, start een ketenrun en leest DuckLake | `e2e/stack.py:260`, `:278`, `:463`, `:530` |
| Tokens van de service accounts | `e2e/oeapi.py` leest de secrets uit een bestand en houdt tokens in een `SecretStr` | `e2e/oeapi.py:191`, `:219` |
| Recept dat dit onder de lock draait | `hhs-demo`, via `just beelink-run hhs-demo` | `Justfile:256`, `docs/demo/beelink-runbook.md` ("Het demoscript") |
| Schermafbeeldingen | één handgemaakte afbeelding van OpenMetadata, zonder script | `docs/images/beelink-openmetadata-explore.png` |
| Browserbesturing | alleen Claude in Chrome, voor interactieve sessies, en niet getest op de Beelink | `docs/demo/browserbesturing.md:6`, `:7` |
| Opname- of presentatietool | geen in deze repo | zoekopdracht naar Playwright, VHS, asciinema, Slidev en Marp |
| Stijl van Cefero | een merkmap met beeldmerk, lockup, twee geanimeerde SVG's, kleuren en lettertypen | de privérepo `cefero-site`, `brand/README.md` op commit `d3adb34` |
| Presentatiesjabloon van Cefero | niet gevonden | zoekopdracht in de lokale repo's van de maintainer |

De maintainer heeft ook een repo met Slidev-presentaties.
Die gebruikt de huisstijl van een andere organisatie, dus niets daaruit komt in deze presentatie.

## 3. Keuze van de opnametool

**Keuze: Playwright voor Python, met `page.screencast`, en `ffmpeg` om de scènes samen te voegen.**

`page.screencast` start en stopt een opname op een gekozen moment en schrijft een WebM-bestand met VP9 (Playwright-documentatie, beschikbaar vanaf versie 1.59).
Vier eigenschappen passen bij dit issue.

- De opname bevat alleen de inhoud van de pagina. Een adresbalk, een tabblad en een melding van het bureaublad kunnen dus niet in beeld komen.
- Inloggen gebeurt voordat de opname start, dus het loginscherm staat in geen enkel beeld.
- De browser draait zonder scherm, dus het script heeft geen bureaubladsessie op de Beelink nodig.
- De code is Python en hergebruikt `e2e/stack.py` en `e2e/oeapi.py`.

| Alternatief | Waarom niet |
|---|---|
| OBS of een andere opname van het bureaublad | De opname toont de adresbalk en meldingen, vraagt een grafische sessie en is moeilijk te herhalen. |
| `record_video_dir` van Playwright | Die optie neemt de hele levensduur van een pagina op, dus ook het wachten en het inloggen. |
| VHS voor de terminalscènes | VHS neemt alleen een terminal op en vraagt `ttyd` als extra programma. De browserscènes vragen dan nog steeds Playwright. |
| asciinema | De uitvoer is een terminalopname in een eigen formaat, en de keten speelt zich vooral in de browser af. |
| Losse schermafbeeldingen achter elkaar | Het issue vraagt een opname van de werkende keten. De stapbeelden uit ontwerp #148, §6.1, dekken dit al. |

### 3.1 Terminalscènes

DP-2 en GW-3 zijn in het draaiboek terminalstappen.
Het script voert het commando of de aanroep zelf uit en toont het resultaat op een lokale HTML-pagina die op een terminal lijkt.
De uitvoer op die pagina is echt, en de opmaak is nagemaakt.
De release en de documentatie zeggen dat erbij.

Deze vorm heeft een voordeel voor de geheimhouding.
Het script bepaalt welke tekst op de pagina komt, terwijl een echte shell ook een prompt, een geschiedenis en omgevingsvariabelen kan tonen.

### 3.2 Formaat

De opname is een WebM-bestand met VP9, van 1280 bij 720 pixels en zonder geluid.
Bij deze maat blijft tekst in Dagster en Marquez leesbaar op een projector.
Playwright schaalt een opname standaard terug naar 800 bij 800, dus het script geeft `size` expliciet mee.

Playwright kan ook MP4 met AV1 schrijven, vanaf versie 1.64.
WebM heeft de voorkeur, omdat elke browser van Playwright dat formaat ondersteunt en de presentatie in Chrome of Firefox draait.

## 4. Keuze van het presentatieformaat

**Keuze: reveal.js, met de gebouwde bestanden in de repo en één `index.html`.**

- De presentatie is een map met HTML, CSS en SVG. De presentator opent `index.html` zonder internet, zonder server en zonder bouwstap.
- Fragmenten en `data-auto-animate` geven de animaties die het issue vraagt.
- Een `video`-element speelt de opname af, en reveal.js pauzeert die bij het verlaten van de slide.
- Een slide met een `id` is bereikbaar via een interne link, dus de terugval is vanaf elk blok één klik ver.
- De repo krijgt geen Node-project, geen lockfile en geen extra afhankelijkheden om bij te werken.

Van reveal.js 6.0.2 zijn alleen `dist/reveal.js`, `dist/reveal.css` en `LICENSE` nodig.
Dat is samen ongeveer 175 KB.
De slides staan als HTML in `index.html`, want de markdown-plugin kan een extern bestand niet zonder webserver laden.

| Alternatief | Waarom niet |
|---|---|
| Slidev | De maintainer kent Slidev, en de animaties zijn goed. Het vraagt wel een Node-project met Vite en Vue in een Python-repo, en een bouwstap na elke wijziging. |
| Marp | Marp maakt vooral statische slides uit Markdown, en het issue vraagt animaties. |
| PowerPoint | Een binair bestand laat zich niet reviewen of met een test aan het draaiboek koppelen. |

Vindt de maintainer schrijven in Markdown belangrijker dan een presentatie zonder bouwstap, dan is Slidev de tweede keus.

### 4.1 Stijl van Cefero

De feiten hieronder komen uit `brand/README.md` en `site/assets/site.css` van `cefero-site`.

| Element | Waarde | Regel |
|---|---|---|
| Achtergrond | `#EDE6DA`, met `#FAF7F1` voor een verhoogd vlak | lichte variant, omdat die op een projector het best leesbaar is (eigen keuze) |
| Tekst | `#1F1B16` | |
| Accent | `#F27A21` | alleen voor de C en één accent per pagina, en nooit als tekstkleur |
| Lettertypen | Geist voor tekst en Fraunces cursief voor een enkele accentregel | als `woff2` in de map, met de licentietekst ernaast |
| Beeldmerk | `cefero-lockup-light.svg` | niet draaien, vervormen of van een schaduw voorzien |
| Animaties | `cefero-verbinden.svg` op de titelslide en `cefero-datastroom.svg` op de slotslide | de SVG's bevatten hun eigen CSS-animatie en geen script |

De twee geanimeerde SVG's kiezen hun inktkleur met `prefers-color-scheme`.
Op een laptop in donkere modus wordt de inkt dus licht op een lichte slide.
De kopie in de presentatie krijgt daarom een vaste lichte variant, zonder die media query.

De merkregels zeggen dat het merk niet als één geheel met dat van een andere organisatie mag staan.
De presentatie toont daarom geen ander logo, ook niet dat van de HHs.

Er is nog geen Cefero-sjabloon voor presentaties.
De indeling van de slides is dus een eigen keuze op basis van de waarden hierboven.

## 5. Scènes van de opname

Ontwerp #148, §4, wijst DP-1 tot en met DP-5, ML-1 en GW-3 aan de korte opname toe.
De opname zet ML-1 vóór GW-3, omdat het issue vraagt dat de opname tot en met het API-antwoord loopt.

| Scène | Stap | Scherm | Wat de kijker ziet | Maximaal |
|---|---|---|---|---|
| 1 | titel | lokale pagina | Titel, "synthetische data", datum, omgeving en commit | 5 s |
| 2 | DP-1 | DuckDB UI, Q1 | Contract `100042-1` met één versie en fte 0,6 | 15 s |
| 3 | DP-2 | terminalpagina | `hhs-seed mutate-fte` met de regel `Set fte 1.0 on contract 100042-1.` | 12 s |
| 4 | DP-3 | Dagster, pagina van de run | De assets starten, en na de knip staat de run op `SUCCESS` | 28 s |
| 5 | DP-4 | DuckDB UI, Q2 tot en met Q4 | Twee versies in brons en zilver, en in goud een afgesloten en een actuele versie | 35 s |
| 6 | DP-5 | Dagster, `quarantine/hr_employment`, en DuckDB UI, Q5 | De check waarschuwt, en drie contracten staan er met hun regel | 20 s |
| 7 | ML-1 | Marquez, `ducklake.gold.hr_contract` | De weg van brons naar platinum | 20 s |
| 8 | GW-3 | terminalpagina | De aanroep op de gateway en één medewerker, `100042`, met fte 1,0 | 25 s |
| 9 | slot | lokale pagina | "Eén bronwijziging, van bron tot API" | 5 s |
| | | | **Totaal** | **165 s** |

De marge tot de grens van het issue is 15 seconden.
Elke scène met een stap toont een balk met de stap-id en een korte zin, omdat er geen geluid is.
Die balk is een overlay van `page.screencast.show_overlay`.

### 5.1 De knip in DP-3

Een ketenrun duurde 34 tot 48 seconden (ontwerp #148, §2).
Het script neemt daarom het begin en het einde van de run op en wacht daartussen zonder opname.
De balk meldt na de knip de echte duur van de run, zodat de kijker weet dat er tijd is weggelaten.
Zo hangt de lengte van de opname niet af van de snelheid van de machine.

### 5.2 Bewaking van de tijd

De scènes staan als lijst in de code, elk met een stap-id en een maximum in seconden.
Een unittest controleert dat de som hooguit 180 is.
Het script breekt af als een scène haar maximum overschrijdt.
Na het samenvoegen leest `ffprobe` de echte duur, en meer dan 180 seconden is een fout.

### 5.3 Query's

De query's Q1 tot en met Q5 staan in het draaiboek, en het script bevat dezelfde tekst.
Een test vergelijkt beide, zodat een wijziging in het draaiboek het script niet stil laat verouderen.

De DuckDB UI is een extern product zonder vaste kenmerken voor automatisering.
De bouw begint daarom met een proef die Q1 invoert en uitvoert.
Slaagt die proef niet drie keer achter elkaar, dan tonen DP-1, DP-4 en DP-5 de query en haar echte resultaat op een lokale pagina, met `read_frame` als bron.
De release noemt dan dat deze schermen afwijken van de live demo.

## 6. Het script

### 6.1 Opzet

| Bestand | Inhoud |
|---|---|
| `e2e/recording_plan.py` | De scènes, de tijden, de query's en de tekst van de lokale pagina's, als pure functies |
| `e2e/secret_guard.py` | De controle op geheimen (§7.3), als pure functies |
| `e2e/record.py` | De browser, de opname, `ffmpeg` en de volgorde van de stappen |
| `Justfile` | De recepten `hhs-record` en `hhs-presentation` |
| `demo/presentatie/` | `index.html`, de stijl, reveal.js, de lettertypen en de SVG's |
| `docs/demo/opname.md` | De procedure om op te nemen, te controleren en te publiceren |

De namen in de code en van de recepten zijn Engels, net als de bestaande recepten.
Playwright komt in een eigen dependency-groep `recording` in `pyproject.toml`.
Die groep hoort niet bij `dev`, dus een gewone `uv sync` en de images krijgen haar niet.
`hhs-record` haalt de bijpassende Chromium op met `playwright install chromium`, dat niets doet als die versie er al is.
`ffmpeg` en `ffprobe` zijn een voorwaarde op de host, en `docs/demo/opname.md` linkt naar de installatie-instructie.

`Chain.materialize` start een run en wacht er direct op (`e2e/stack.py:463`).
Scène 4 heeft die twee delen los nodig.
De bouw maakt daarom van `_launch` en `_await_run` twee publieke methoden, en `materialize` blijft ze samen gebruiken.

Het seed-commando logt op stderr, en `docker_runner` geeft alleen stdout terug (`projects/hhs-hr/src/seed/__main__.py:68`, `e2e/stack.py:255`).
Voor scène 3 stuurt het script binnen de container stderr naar stdout, zodat de echte regel op de terminalpagina komt.

### 6.2 Verloop

1. Controleer de invoer: de secrets, `ffmpeg`, `ffprobe`, de tokens en de login. Deze controle komt vóór het wissen van data.
2. Pauzeer de schedules met `stopped_schedule`, zoals het demoscript dat doet.
3. Zet de beginstand klaar volgens VB-5 en VB-6: `reset`, `init`, een ketenrun, `inject-bad` en nog een ketenrun. De CDC-run van die stappen vervalt, want geen scène toont CDC.
4. Leg het tijdstip voor `changed_since` vast met `container_now`, en gebruik het formaat van `$T0` uit ontwerp #148, §6.4.
5. Neem de scènes op, elk in een eigen bestand. Een scène start pas als de verwachte waarde op het scherm staat.
6. Voeg de bestanden samen met `ffmpeg`, zonder metadata.
7. Voer de eindcontrole uit (§7.3) en schrijf een rapport.
8. Zet de schedules terug. Dat gebeurt ook na een fout.

Het script vergelijkt per scène de getoonde waarde met de verwachte waarde.
Een opname waarin de fte niet verandert, of waarin de API iets anders dan medewerker `100042` geeft, levert dus een fout op en geen video.

Na afloop staat de demodata in de stand na de bronwijziging.
De volgende doorloop begint met een reset (RS-1), dus dat stoort niet.

### 6.3 Uitvoer

De uitvoer staat buiten de repo, in `~/.local/share/srdp-hhs/opname/<tijdstip>/`.
De eigenaar-clone blijft zo schoon.
De map bevat `demo-keten.webm`, `rapport.txt` en `contactvel.png`.
Na een fout verwijdert het script de video en de losse scènes, zodat niemand een ongecontroleerd bestand publiceert.

## 7. Geen geheimen in beeld, in de log of in de metadata

### 7.1 Inloggen

De schermen van Dagster, DuckDB UI en Marquez staan achter de login van Zitadel (`config/traefik/dynamic/srdp.yml:40`, `:64`, `:86`).

1. Het script gebruikt een eigen Zitadel-gebruiker `hhs-demo-viewer`, zonder beheerrechten.
2. De agent maakt die gebruiker één keer in de Zitadel-console, volgens "Work autonomously" in `AGENTS.md`.
3. De gegevens staan in `~/.config/srdp-hhs/demo-viewer.secrets`, met mode 600 en de keys `VIEWER_LOGIN_NAME` en `VIEWER_PASSWORD`.
4. Het script logt in op een aparte pagina, voordat er een opname loopt, en sluit die pagina.
5. Het opent daarna elk scherm één keer zonder opname, zodat de cookies van de hosts er zijn.
6. De opnamepagina deelt alleen de browsercontext met de inlogpagina. De sessie blijft in het geheugen en komt niet als `storage_state` op schijf.

Voor GW-3 haalt het script een token op met `fetch_token`, en geeft dat alleen mee in de header van de aanroep.
De terminalpagina toont de letterlijke tekst `$TOKEN`.

De browser accepteert alleen het certificaat van de eigen CA.
Het script gebruikt geen `ignore_https_errors`, want dan zou het wachtwoord naar elke server kunnen gaan die zich voor Zitadel uitgeeft.

### 7.2 Waar een geheim kan lekken

| Plek | Maatregel |
|---|---|
| Adresbalk | `page.screencast` neemt alleen de pagina op, dus er is geen adresbalk. |
| Loginscherm of callback | De opname loopt niet tijdens het inloggen. Gaat de opnamepagina naar een host of pad buiten de vaste lijst, dan breekt het script af. `auth.<domein>`, elk pad `/oauth2/` en `/token` staan niet op die lijst. |
| De tokenpagina van de API | Geen scène opent haar (`src/srdp/api/main.py:103`). |
| Terminaluitvoer in beeld | De terminalpagina toont alleen tekst die het script zelf samenstelt en eerst controleert. |
| Log van het recept | Geheimen zitten in een `SecretStr`. Het script stopt als `DEBUG` of `PWDEBUG` gezet is, want Playwright logt dan zijn aanroepen. |
| Foutmelding van Playwright | Een fout op de inlogpagina kan de ingevulde waarde bevatten. Het script vervangt die fout door een eigen melding zonder oorzaak. Dit is een bewuste uitzondering op `raise ... from err`. |
| Trace of HAR-bestand | Het script maakt geen van beide, want ze bevatten cookies en headers. |
| Metadata van de video | `ffmpeg` schrijft het eindbestand met `-map_metadata -1` en `-fflags +bitexact`. |
| Bestandsnaam en presentatie | De namen liggen vast, en de presentatie doorloopt dezelfde controle. |

### 7.3 De controle die dit bewijst

De controle zoekt naar twee soorten tekst.

- **Bekende waarden:** elke waarde uit `deploy/docker/.env` waarvan de key op een geheim wijst, de gegevens in de twee secretbestanden, de opgehaalde tokens en de cookies van de browsercontext.
- **Patronen:** een JWT (`eyJ` met een vervolg), `Bearer` met een waarde, een private key, en de queryparameters `code`, `state`, `token`, `access_token` en `id_token`.

Voor de vergelijking verwijdert de controle witruimte, zodat een afgebroken regel een geheim niet verbergt.
Een vondst meldt alleen de naam van de key of het patroon en de plek, en nooit de waarde.

| Moment | Wat de controle leest |
|---|---|
| Vóór een lokale pagina verschijnt | De volledige tekst van die pagina |
| Tijdens elke scène, bij de start, elke 500 ms en na elke navigatie | De zichtbare tekst, de waarden van invoervelden en de URL van de pagina en haar frames |
| Na het samenvoegen | De bytes van het bestand en alle metadata die `ffprobe` toont, tegen een lijst van toegestane velden |
| Aan het eind | De log van het script |
| Bij het verpakken van de presentatie | Elk bestand in het pakket |

De controle bewijst alleen iets als zij een geheim ook echt vindt.
Elke opname begint daarom met een proef: een testpagina zonder opname toont een nepgeheim in tekst, in een invoerveld en in de URL.
Vindt de controle er één niet, dan stopt het script.
`rapport.txt` noemt de uitkomst van die proef, het aantal metingen per scène, de duur en de metadata.

De automatische controle leest tekst en geen pixels.
Tekst in een `canvas` of een afbeelding ziet zij dus niet.
Daarom maakt het script `contactvel.png`, met één beeld per twee seconden.
De uitvoerder bekijkt dat contactvel en de video vóór publicatie, en legt dat vast in de release.

## 8. De Beelink-stack en de lock

De opname gebruikt de stack alleen via de `beelink-*`-recepten.

```bash
just beelink-up
just beelink-run hhs-record
just beelink-release
```

`beelink-run` houdt de lock van de stack vast zolang het recept loopt (`scripts/beelink_stack.py:650`, `:659`).
Dat heeft vier gevolgen voor het ontwerp.

- De hele opname is één recept, van reset tot eindcontrole. Geen andere sessie kan de data of de stack halverwege wijzigen.
- Het script roept zelf nooit een `beelink-*`-recept aan. Vanuit de eigenaar-clone krijgt zo'n aanroep exitcode 75, omdat de lease van een andere worktree is. Vanuit de worktree van de houder wacht hij zonder limiet op zijn eigen lock (`scripts/beelink_stack.py:387`), en dan hangt de opname.
- Het script gebruikt binnen de lock `docker exec`, net als het demoscript (`e2e/stack.py:231`). Het start, stopt en herstart geen container.
- Geen onderdeel volgt een log zonder einde, zoals `hhs-events` doet. Elke wachttijd heeft een maximum, zodat de lock altijd vrijkomt.

`beelink-run` accepteert alleen recepten met `hhs-` vooraan (`scripts/beelink_stack.py:783`), en vandaar de naam `hhs-record`.
Het recept draait uit de eigenaar-clone op de uitgerolde commit, dus de code van de opname moet eerst met `beelink-up` uitgerold zijn.
Bij exitcode 75 doet de uitvoerder eerst ander werk en probeert hij het opnieuw met `just beelink-up 9`.
`just hhs-record` rechtstreeks op de Beelink omzeilt de lease, net als bij `hhs-demo`, en `docs/demo/opname.md` verbiedt dat.

`hhs-record` wist de demodata.
De uitvoerder draait het dus niet tussen VB-5 en het einde van een demo.

`hhs-presentation` heeft de stack niet nodig en draait zonder lease.

## 9. Omgeving en datum als invoer

| Invoer | Bron |
|---|---|
| Domein | `SRDP_DOMAIN`, dat het recept uit `srdp.toml` zet, zoals `hhs-demo` dat doet |
| Naam van de omgeving op de titelscène | de variabele `SRDP_RECORD_ENVIRONMENT`, standaard `Compose` |
| Commit op de titelscène | `git rev-parse` in de map waaruit het recept draait |
| Datum van de opname | de klok op het moment van de opname |
| Demodatum in de presentatie | een parameter van `hhs-presentation`, en zonder parameter staat er geen datum |

De eerste versie neemt een Compose-stack op, want `docker_runner` praat met containers via `docker exec`.
Een opname op Kubernetes vraagt een tweede `Runner` en een andere manier om de stack te reserveren.
Dat werk hoort bij de keuze voor die omgeving, en ontwerp #148, §3, noemt wat daar nog meer voor nodig is.

Een opname van de Beelink blijft bruikbaar als terugval voor een demo op een andere omgeving.
De titelscène noemt de omgeving, zodat de opname zich niet als iets anders voordoet.

## 10. De presentatie

### 10.1 Slides

| Slide | Stap | Inhoud | Animatie |
|---|---|---|---|
| 1 | titel | Titel en lockup van Cefero | `cefero-verbinden.svg` |
| 2 | TL-1 | De keten in één plaat, met contract `100042-1` van fte 0,6 naar 1,0 | De wijziging loopt met `data-auto-animate` langs de onderdelen |
| 3 | TL-2 | De bouwblokken per usecase, met open source of propriëtair | Per usecase een fragment |
| 4 | TL-2 | Wat de demo niet dekt | Per usecase een fragment |
| 5 | DP | DP-1 tot en met DP-6 met titel | geen |
| 6 | GW | GW-1 tot en met GW-4 met titel | geen |
| 7 | SB | SB-1 tot en met SB-4 met titel, en SB-V zolang #98 open is | geen |
| 8 | ML | ML-1 en ML-2 met titel | geen |
| 9 | slot | Samenvatting per usecase | `cefero-datastroom.svg` |
| 10 | terugval | De opname, met bediening en zonder automatisch afspelen | geen |

Slides 5 tot en met 8 staan in beeld bij de overgang naar het live scherm.
Elke slide van 2 tot en met 9 heeft een kleine link naar slide 10.
Zo is de opname bereikbaar als de hele stack wegvalt (ontwerp #148, §6.1, regel 4).
De opname dekt zeven stappen, en voor de andere stappen blijven de stapbeelden de terugval.

De inhoud van TL-2 komt uit de tabel met bouwblokken en de lijst eronder in ontwerp #148, §9.
De slides herhalen de spreektekst van het draaiboek niet, zodat die op één plek staat.

### 10.2 Koppeling met het draaiboek

Elke genoemde stap heeft in de HTML een attribuut `data-step` met de stap-id.
Een test leest de tabel met de indeling uit `docs/demo/draaiboek.md`, en controleert dat de presentatie dezelfde id's en titels in dezelfde volgorde heeft.
SB-V staat niet in die tabel, dus de test staat die id apart toe zolang het draaiboek hem noemt.
Verandert een ander issue een stap, dan faalt die test, en past dezelfde pull request de slide aan.

De pull request van #144 werkt ook het draaiboek bij.
TL-1 en TL-2 noemen dan de presentatie als gewoon scherm en de tabellen als terugval, en "Wacht op #144" vervalt.

### 10.3 Pakket

`just hhs-presentation <pad-naar-video>` kopieert `demo/presentatie/` en de opname naar één map, voert de controle van §7.3 uit en maakt `presentatie.zip`.
De presentator pakt het bestand uit en opent `index.html` in Chrome of Firefox.
Ontbreekt de video, dan stopt het recept.

## 11. Waar de bestanden staan

| Wat | Plek | Reden |
|---|---|---|
| Bron van de presentatie | `demo/presentatie/` in de repo | Het is tekst van een paar honderd KB, en review en tests werken erop. |
| Opname en `presentatie.zip` | Een GitHub-release in deze repo, met de tag `demo-opname-<tijdstip>` | De bestanden zijn binair en veranderen bij elke opname. |
| Rapport en contactvel | Lokaal in de uitvoermap, en de samenvatting in de tekst van de release | Ze horen bij één opname. |

De git-objecten van de lokale clone zijn nu samen 7,37 MiB (`git count-objects -vH`, 23 december 2026).
Een video van enkele megabytes kan die historie in één commit verdubbelen, en elke nieuwe opname blijft er voor altijd in staan.
De pre-commit-hook `check-added-large-files` weigert zo'n bestand bovendien.

| Alternatief voor de opname | Waarom niet |
|---|---|
| De video in git | De historie groeit bij elke opname. |
| Git LFS | Het vraagt een extra programma bij elke clone en gebruikt het LFS-quotum van het account. |
| Artefact van een workflow | Een artefact verloopt, dus de link in het issue breekt. |
| Een videodienst | Het vraagt een extra account en zet de opname buiten de repo. |

De release is een prerelease, zodat zij niet als versie van de software verschijnt.
De tag past niet op `hhs-v*` en `v*`, dus geen release-workflow start erdoor (`.github/workflows/hhs-release.yml:15`, `.github/workflows/release.yml:6`).
Elke nieuwe opname krijgt een nieuwe tag, zodat een oude link blijft werken en bij een vaste commit hoort.

De tekst van de release noemt de omgeving, de commit, de datum, de duur, de uitkomst van de controle, de visuele controle en de opmerking over de nagemaakte terminalpagina's.

**Links in het issue.**
Een comment op #144 linkt naar de release, de video, `presentatie.zip` en de bron van de presentatie.
Na een nieuwe opname volgt een nieuwe comment.
`docs/demo/draaiboek.md` linkt naar `docs/demo/opname.md`, dat uitlegt waar de laatste release staat.

## 12. Afhankelijkheden en volgorde

| Issue | Gevolg voor #144 | Kan #144 zonder? |
|---|---|---|
| #148 | De tests lezen `docs/demo/draaiboek.md`, en de slides volgen de indeling | Nee, het plan wacht op de merge van #148 |
| #150 | DP-3 start pas nadat Debezium de wijziging heeft gepubliceerd. Q1, Q3 en Q4 filteren op de tijd na de reset, en Q2 leest `bronze.hr_cdc_contract` (ontwerp #148, §6.3) | Ja, maar een opname van vóór #150 is na de merge verouderd |
| #98 | De slide van SB verliest SB-V en de melding "gepland", en Marquez toont bij ML-1 ook de levering | Ja, want de opname bevat SB-3 en SB-4 niet |
| #203 | De slide van ML kan de panels van de servicebus noemen | Ja |

De opname gebruikt `e2e/stack.py`, en het ontwerp van #150 past het wachten op Debezium in het demoscript aan (branch `issue-150-cdc-doortrekken-van-silver-naar-gold-ods`, commit `ff4ca28`).
Staat die wachtfunctie na de merge van #150 in `e2e/stack.py`, dan gebruikt het opnamescript haar ook.

#98 en #150 zijn op 23 december 2026 open.
De volgorde is dus: #148 mergen, het script en de presentatie bouwen, bij voorkeur #150 mergen, opnemen en publiceren.
Na de merge van #98 past die pull request de slide aan, en maakt de uitvoerder een nieuw pakket.

## 13. Nog te bevestigen in de bouw

- Of Playwright de DuckDB UI betrouwbaar bedient (§5.3).
- Of Chromium zonder scherm op de Beelink start, ook in een controller-run. De sandbox daar kan dat blokkeren.
- Hoe Chromium de CA van `mkcert` vertrouwt. De eerste keus is een vlag met de vingerafdruk van alleen die CA, en die vlag staat niet in de documentatie van Playwright.
- Of `hhs-demo-viewer` zonder rol langs oauth2-proxy komt, en of Zitadel na verloop van tijd opnieuw om een tweede factor vraagt.
- Of de overlay blijft staan als de pagina tijdens een scène navigeert.
- Of `ffmpeg` de scènes zonder hercoderen kan samenvoegen.
- De grootte van de video en de duur van het hele recept. Beide zijn niet gemeten.
- Of een browser de lettertypen en de video vanaf `file://` laadt.

## 14. Tests

De unittests draaien zonder browser, zonder stack en zonder netwerk, in `tests/e2e/` en `tests/demo/`.

| Test | Bewijst |
|---|---|
| De som van de scènes is hooguit 180 | AC1 |
| De scènes zijn precies DP-1 tot en met DP-5, ML-1 en GW-3, en GW-3 komt als laatste stap | AC1 |
| De query's zijn gelijk aan die in het draaiboek | AC2 |
| Een fout halverwege zet de schedules terug en verwijdert de video | AC2 |
| De controle vindt een nepgeheim in tekst, over twee regels, in een invoerveld, in een URL en in metadata | AC3 |
| De melding van een vondst bevat de waarde niet | AC3 |
| De terminalpagina van GW-3 bevat `$TOKEN` en niet het token | AC3 |
| Een navigatie naar `auth.<domein>` of `/token` breekt de opname af | AC3 |
| Een fout bij het inloggen bevat het wachtwoord niet | AC3 |
| `DEBUG=pw:api` stopt het script | AC3 |
| De id's en titels van de presentatie zijn gelijk aan die in het draaiboek | AC4 |
| De presentatie bevat de slide met de opname, en elke slide van 2 tot en met 9 linkt ernaar | AC4 |
| De presentatie laadt niets van een externe host | AC4 |

De nepgeheimen in de tests zijn zichtbaar nep en worden tijdens de test opgebouwd, zodat gitleaks er niet op aanslaat.

De livetest is de opname zelf op de Beelink, twee keer achter elkaar.
De tweede keer bewijst dat het script zonder handwerk opnieuw kan draaien.
De pull request noemt de omgeving, de commit en of het een verse installatie of een upgrade was.

## 15. Acceptatiecriteria

| # | Criterium uit #144 | Onderdeel | Bewijs |
|---|---|---|---|
| AC1 | Een opname van hooguit drie minuten toont de bronwijziging tot en met het API-antwoord via de gateway | §5 | `ffprobe` geeft hooguit 180 seconden, en `rapport.txt` noemt per scène de gecontroleerde waarde |
| AC2 | Een script maakt de opname opnieuw | §6 en §8 | Twee geslaagde runs van `just beelink-run hhs-record` achter elkaar |
| AC3 | De opname bevat geen geheimen | §7 | De proef met het nepgeheim slaagt, de controle vindt niets, en de uitvoerder heeft het contactvel en de video bekeken |
| AC4 | De presentatie volgt de indeling van het draaiboek en bevat de opname als terugval | §10 | De tests van AC4 zijn groen, en de opname speelt af uit het uitgepakte `presentatie.zip` zonder netwerk |
| AC5 | Het issue linkt naar de opname en de presentatie | §11 | De comment op #144, waarvan elke link zonder login opent |

De Definition of Done vraagt ook documentatie.
Dat zijn `docs/demo/opname.md`, de aanpassing van het draaiboek en de regels in `DEMO-CHANGES.md` voor de recepten, de dependency-groep en `demo/presentatie/`.

De merge van de code bewijst AC2 en AC5 niet.
#144 sluit pas als de release bestaat en de comment er staat.

## 16. Licenties

De licenties zijn op 23 december 2026 opgevraagd bij de GitHub-API, PyPI of npm, tenzij de rij iets anders zegt.

| Onderdeel | Licentie | Gebruik |
|---|---|---|
| Playwright voor Python (nu 1.66.1) | Apache 2.0 | Alleen als hulpmiddel. `uv.lock` legt de versie vast. |
| Chromium, geleverd door Playwright | BSD-licentie met onderdelen van derden (uit eigen kennis, niet opgezocht) | Alleen als hulpmiddel, en niet verspreid. |
| ffmpeg | LGPL of GPL, afhankelijk van de build. De build op de Beelink heeft `--enable-gpl`. | Extern programma, en niet verspreid. |
| reveal.js 6.0.2 | MIT | In de repo en in het pakket, met de licentietekst ernaast. |
| Geist en Fraunces | SIL Open Font License, volgens `OFL-geist.txt` en `OFL-fraunces.txt` in de merkmap | In de repo en in het pakket, met de licentieteksten ernaast. |
| Beeldmerk van Cefero | Eigendom van Cefero. De repo `cefero-site` heeft een MIT-licentie. | In de repo en in het pakket, zie O3. |

VP9 heeft geen licentiekosten voor het afspelen of maken van een video (uit eigen kennis, niet opgezocht).

## 17. Eigen keuzes

| # | Keuze | Reden |
|---|---|---|
| K1 | Playwright als enige opnametool | Eén tool dekt de browser en de terminalpagina's, en de adresbalk komt niet in beeld. |
| K2 | Nagemaakte terminalpagina's met echte uitvoer | Het script beheerst zo elke letter in beeld. |
| K3 | reveal.js zonder bouwstap | De presentatie werkt zonder internet en zonder Node. |
| K4 | ML-1 vóór GW-3 | Het issue laat de opname eindigen bij het API-antwoord. |
| K5 | De wachttijd in DP-3 is weggeknipt, met de echte duur in beeld | De lengte van de opname blijft vast en de kijker weet van de knip. |
| K6 | Eén recept onder de lock | Een andere sessie kan de opname niet verstoren, en een genest recept faalt of hangt. |
| K7 | Een release per opname | De repo blijft klein, en elke link hoort bij een vaste commit. |
| K8 | Geen geluid en geen sprekersnotities | Het issue vraagt ze niet, en de spreektekst staat in het draaiboek. |

## 18. Open punten voor de maintainer

Elk punt heeft een aanbeveling, en het plan kan daarmee starten.

| # | Vraag | Aanbeveling |
|---|---|---|
| O1 | Logt het script in met een eigen gebruiker of met `zitadel-admin`? | Een eigen gebruiker `hhs-demo-viewer` zonder beheerrechten. Het beheerwachtwoord komt dan nooit in een browserscript, en de extra moeite is één keer een gebruiker maken. |
| O2 | Wacht de definitieve opname op #150? | Ja. #150 verandert DP-3 en vier query's, dus een eerdere opname verouderd direct. Bouw het script wel eerder, en maak een voorlopige opname als de demo vóór #150 valt. |
| O3 | Mogen het beeldmerk en de lockup van Cefero in deze publieke repo staan? | Ja, alleen de drie SVG's die de presentatie gebruikt. Een `README.md` in de map zegt dat het merk niet onder de MPL-2.0 van deze repo valt. |
| O4 | Mag de opname als publieke release verschijnen? | Ja. De repo is al publiek en de data is synthetisch. De release volgt pas na de controle en het bekijken van de video. |
