# Draaiboek van de demo

Dit draaiboek beschrijft de demo van 30 minuten voor één presentator.
Elke stap heeft een vaste tijd, een scherm of commando, en een terugval.

## Invulpunten

Dit draaiboek gebruikt de namen in de eerste kolom.
Een andere omgeving wijzigt alleen deze tabel.

| Invulpunt | Beelink (generale repetitie) | OVHcloud |
|---|---|---|
| `<datum>` | in te vullen | in te vullen |
| `<domein>` | de uitvoer van `just --evaluate domain` | in te vullen |
| `<start>` | `just beelink-up` | de uitrol uit [ADR 0020](../adr/0020-ovhcloud-reference-deployment.md), zonder GW en SB |
| `<run>` | `just beelink-run`, gevolgd door een recept uit `ALLOWED_RECIPES` in `scripts/beelink_stack.py` | in te vullen, want alleen de ketenrun en de OEAPI-check hebben een recept, `just prod-hr-chain` en `just prod-oeapi-check` |
| `<events>` | `just events`, zonder `beelink-run` | in te vullen na #105 |
| `<exclusief>` | `just beelink-claim 480` | in te vullen |
| `<toegang>` | de SSH-tunnel en de CA uit [het Beelink-runbook](beelink-runbook.md) | in te vullen |
| `<qlik>` | de waarde van `QLIK_SHEET_URL` in `~/.config/platform/qlik-tenant.conf` op de machine van de presentator | dezelfde waarde, want de Qlik-tenant staat los van de stack |

De schermen zijn de volgende adressen.

- Dagster: `https://dagster.<domein>`
- Streamlit: `https://streamlit.<domein>`
- DuckDB UI: `https://duckdb.<domein>`
- Marquez: `https://marquez.<domein>`
- API: `https://api.<domein>`
- Grafana: `https://<domein>/grafana/`
- Gateway: `https://gateway.<domein>`
- Portal: `https://portal.<domein>`
- Qlik: `<qlik>`

Het bestand `~/.config/platform/qlik-tenant.conf` bevat ook `QLIK_TENANT_URL`, het adres van de tenant.
De adressen staan niet in dit draaiboek, want de repo is publiek.

**De kolom OVHcloud is nu niet uitvoerbaar.**
Op OVHcloud draait nu geen cluster.
Op 2026-12-23 draaide de HR-keten op een cluster van pad B, dat daarna is afgebroken (#149, ADR 0020 onder "HR chain of path A on the cluster of path B").
Op dat cluster gaf de OEAPI-check `401` zonder token, `403` zonder rol en `200` met de rol (ADR 0020).
De platformlaag van de chart bevat de OEAPI, en de HR-laag bevat `hr-source`, `hr` en het HR-rapport.
Een zoekopdracht naar Kafka en Gravitee in `deploy/kubernetes/` geeft geen resultaat.
De blokken GW en SB hebben daar dus nog geen uitrol, en die wacht op de integratielaag uit #105.
Daarna zijn een nieuwe uitrol en een doorloop op die omgeving nodig.
Een repetitie op de Beelink bewijst niets over een andere omgeving.

## Indeling

De demo begint op 0:00 en eindigt op 30:00.
De tijden zijn het geplande begin van de stap.

| Stap | Begin | Duur | Titel | Usecase |
|---|---|---|---|---|
| **TL** | **0:00** | **4:00** | **Toelichting** | |
| TL-1 | 0:00 | 2:00 | De keten in één plaat | alle |
| TL-2 | 2:00 | 2:00 | Bouwblokken, open source en wat de demo niet dekt | alle |
| **DP** | **4:00** | **11:00** | **Dataplatform** | |
| DP-1 | 4:00 | 1:00 | Beginstand: fte 0,6 | 1 |
| DP-2 | 5:00 | 1:00 | De bronwijziging | 1 |
| DP-3 | 6:00 | 2:30 | De ketenrun | 1 |
| DP-4 | 8:30 | 2:30 | De wijziging door de lagen | 1 |
| DP-5 | 11:00 | 1:30 | Quarantaine | 1 |
| DP-6 | 12:30 | 1:30 | Rapportcijfers | 1 |
| DP-7 | 14:00 | 1:00 | Hetzelfde cijfer in Qlik | 1 |
| **GW** | **15:00** | **7:00** | **API via de gateway** | |
| GW-1 | 15:00 | 1:30 | De developer portal | 2 |
| GW-2 | 16:30 | 1:30 | Geen toegang zonder abonnement | 2 |
| GW-3 | 18:00 | 2:00 | De gewijzigde medewerker opvragen | 2 |
| GW-4 | 20:00 | 2:00 | Versies en rate limit | 2 |
| **SB** | **22:00** | **6:00** | **Servicebus** | |
| SB-1 | 22:00 | 1:30 | CDC: de wijziging uit het databaselog | 3 |
| SB-2 | 23:30 | 1:30 | Het goudevent | 3 |
| SB-3 | 25:00 | 1:00 | Een mislukte levering op de dead-letter-topic | 3 |
| SB-4 | 26:00 | 2:00 | Herstel, replay en de CSV | 3 |
| **ML** | **28:00** | **2:00** | **Monitoring en lineage** | |
| ML-1 | 28:00 | 1:00 | Lineage van bron tot levering | alle |
| ML-2 | 29:00 | 1:00 | Runs, checks en monitoring | alle |

De bloktijden komen uit het issue, met één verschil.
TL gaf één minuut aan DP voor de Qlik-stap DP-7 (#414).
De verdeling binnen een blok is een eigen keuze.

Voor de stap-id's gelden drie regels.

- Een stap-id verandert niet meer na de merge van het draaiboek.
- Een vervallen id komt niet terug.
- Een nieuwe stap krijgt het volgende nummer in zijn blok.

De korte opname uit #144 dekt DP-1 tot en met DP-5, ML-1 en GW-3.
[Video 1](videos.md#video-1-de-hele-hr-keten-op-de-beelink) dekt ook SB-1, SB-3, SB-4 en ML-2, en laat DP-5 weg.

Vragen komen na 30:00.
Loopt een blok uit, dan kort de presentator in deze volgorde in: eerst DP-7, dan GW-4, dan DP-6, dan ML-2.
Vervalt DP-6, dan vervalt DP-7 ook, want DP-7 vergelijkt met het rapport van DP-6.
Geen andere latere stap heeft de uitkomst van deze vier nodig.

## De bronwijziging per stap

De bronwijziging is `hr-seed mutate-fte`.
Het commando zet de fte van contract `100042-1` van 0,6 op 1,0 en zet `mutatiedatum` op `now()`.
Het contract hoort bij medewerker `100042` van afdeling `TEC-ICT`.
Tijdens de demo verandert er verder niets in de bron.
De foute rijen voor DP-5 staan er al vóór het begin (zie VB-6).

| Stap | Waar de wijziging zichtbaar is |
|---|---|
| TL-1 | De plaat noemt contract `100042-1` en de sprong van 0,6 naar 1,0 als rode draad. |
| TL-2 | De bouwblokken staan in de volgorde waarin de wijziging erlangs komt. |
| DP-1 | Goud toont één versie met fte 0,6. |
| DP-2 | De uitvoer meldt fte 1,0 op contract `100042-1`. |
| DP-3 | Het run-id van de geslaagde run is het spoor voor SB-2, SB-3, SB-4 en ML-2. |
| DP-4 | Brons en zilver tonen twee versies, en goud sluit de oude versie af. |
| DP-5 | Contract `100042-1` staat niet in quarantaine, en drie andere contracten wel. |
| DP-6 | `TEC-ICT`, `TEC` en `DH` hebben elk 0,4 fte meer.<br>Het rapport toont dat als "Verschil FTE". |
| DP-7 | De wijziging is hier niet zichtbaar.<br>Qlik toont `TEC-ICT` met 9,8 FTE, de stand van de laatste laadactie.<br>`BEC` verandert niet door de wijziging, dus daar zijn Qlik en het rapport gelijk. |
| GW-1 | De specificatie toont `GET /persons`, de aanroep waarmee GW-3 de wijziging opvraagt. |
| GW-2 | Dezelfde aanroep zonder abonnement geeft de wijziging niet vrij. |
| GW-3 | `changed_since` geeft precies medewerker `100042`, met fte 1,0. |
| GW-4 | Versie 1 geeft dezelfde medewerker, met de headers van een uitgefaseerde versie. |
| SB-1 | Het CDC-event van contract `100042-1` heeft `_cdc_op` `u` en fte 1,0. |
| SB-2 | Drie logregels dragen het run-id van DP-3.<br>`max_modified_at` van `gold/hr_employee` is het tijdstip van DP-2. |
| SB-3 | Het bericht op de dead-letter-topic draagt in `ce_id` het run-id van DP-3. |
| SB-4 | De CSV `hr-medewerkers-<run_id>.csv` met het run-id van DP-3 bevat medewerker `100042` met fte `1.0`. |
| ML-1 | De lineage toont de weg die de wijziging nam, met de laatste run, tot de SFTP-dataset `/upload/hr`. |
| ML-2 | De runlijst toont de run van DP-3.<br>Het dashboard toont de aanroepen waarmee GW-3 en GW-4 de wijziging opvroegen.<br>De panels van UC3 tonen de mislukte levering van DP-3. |

Marquez toont geen rijen en ook niet het run-id van Dagster.
De bridge leidt per asset een eigen run-UUID af.
De presentator zegt bij ML-1 dus "langs deze weg".
Voor het run-id verwijst de presentator naar ML-2.

Het databaselog levert één stroom van wijzigingen.
Die stroom voedt de keten van brons tot goud en de API.
SB-1 toont het begin van die stroom.

## Voorbereiding

De tijden zijn relatief ten opzichte van het begin van de demo.
De doorloop van 2026-12-23 op de Beelink mat ruim 3 minuten voor VB-2, 18 minuten voor VB-3, 3 minuten voor VB-5 en 2 minuten voor VB-6.
Een ketenrun duurde daar 60 tot 70 seconden.

| Stap | Wanneer | Actie | Klaar als |
|---|---|---|---|
| VB-1 | uiterlijk 2 dagen ervoor | De controles van #89 op de omgeving van de demo | #89 noemt datum en uitkomst |
| VB-2 | T−75 min | `<start>`, `<exclusief>` en `just beelink-status` | De stack draait op de gekozen commit, `docker inspect --format '{{.State.ExitCode}}' srdp-gravitee-setup` geeft `0`, en geen andere sessie kan de stack overnemen |
| VB-3 | T−70 min | `<run> platform-demo` | Twee keer `7 passed` |
| VB-4 | T−50 min | Zet `chain_schedule` uit in Dagster, en wacht tot geen run meer actief is | De schedule staat uit |
| VB-5 | T−45 min | `<run> uc3 start uc3-sftp-receiver`, `<run> uc3-replay`, `<run> uc3-reset`, `<run> hr-seed reset`, `<run> hr-seed init`, 60 seconden wachten en een ketenrun | De run eindigt in `SUCCESS` |
| VB-6 | T−15 min | `<run> hr-seed inject-bad`, en daarna 60 seconden wachten en een ketenrun | Q5 toont drie rijen, en Q1 toont één rij met fte 0,6 |
| VB-7 | T−12 min | `<run> check-lineage`, `<run> check-kafka-access` en `<run> check-uc3` | Alle drie eindigen met exitcode 0 |
| VB-8 | T−10 min | Volg [De terminal klaarmaken (VB-8)](#de-terminal-klaarmaken-vb-8). | De telling van de aanroep van GW-3 geeft `0`, en Grafana toont na 15 seconden verkeer op de gateway |
| VB-9 | T−8 min | Controleer de levering van de run van VB-5, en stop de ontvanger met `<run> uc3 stop uc3-sftp-receiver` | `<run> uc3-files` toont een CSV met het run-id van VB-5 in de naam, met een `.done`-bestand ernaast |

De volgorde heeft vier redenen.

- `platform-demo` wist de demodata en zet de schedule aan het eind terug naar de stand in de code.
  VB-3 komt dus vóór VB-4 en VB-5.
- De schedule draait elke tien minuten.
  Een tick tussen DP-2 en DP-3 zou de wijziging buiten beeld verwerken.
- Een goud- of platinumtabel kleurt na 30 minuten zonder update rood.
  De run van VB-6 ligt daarom 15 minuten voor het begin.
  De run van DP-3 ververst de tabellen tot na het einde.
- `$T0` ligt na VB-6, zodat `changed_since` alleen de wijziging van DP-2 geeft.

De lijst van `uc3-files` staat op naam en bewaart de bestanden van eerdere runs.
Zoek daarom op het run-id, want de nieuwste CSV staat niet onderaan.

VB-5 wist de leverstand met `<run> uc3-reset`, omdat de levering een eigen stand bijhoudt.
De reset leegt de dead-letter-topic niet.
Daarom komen de ontvanger en een replay vóór de reset.
Zo verschijnt een bericht van een afgebroken doorloop niet in SB-4 als tweede CSV.
De run van VB-6 levert geen CSV.
De drie contracten van `inject-bad` gaan naar quarantaine, dus `modified_at` van `gold.hr_employee` schuift niet op.
De levering logt dan "already delivered".

### De terminal klaarmaken (VB-8)

De terminal van de presentator is een SSH-sessie op de Beelink.
Daar staan de secrets, de eigenaar-clone en `just beelink-run`.
Het blok draait in die sessie.
Draai elk `just`-commando in de worktree van VB-2, ook in de tweede terminal.
Dat is de houder van de lease, zoals [het Beelink-runbook](beelink-runbook.md#de-stack-delen) beschrijft.
`mkcert -CAROOT` wijst dan naar de CA op de Beelink, zoals [het Beelink-runbook](beelink-runbook.md#de-stack-openen-vanaf-de-mac) beschrijft.
Vervang `<domein>` door het domein uit [Invulpunten](#invulpunten) voordat je plakt.

```bash
DOMEIN="<domein>"
CA="$(mkcert -CAROOT)/rootCA.pem"

STAPLOG="$HOME/draaiboek-stappen.log"
stap() { printf '%s\t%s\n' "$(date +%T)" "$1" | tee -a "$STAPLOG"; }

call() { curl -4 -s --cacert "$CA" "$@"; }
GW="https://gateway.$DOMEIN"

set -a; . ~/.config/platform/zitadel-service-accounts.secrets; set +a
SRDP_PROJECT_ID="$(grep -m1 '^SRDP_PROJECT_ID=' "${SRDP_STACK_OWNER:-$HOME/repositories/polder-stack}/deploy/docker/.env" | cut -d= -f2-)"

token() {
  curl -4 -s --cacert "$CA" "https://auth.$DOMEIN/oauth/v2/token" \
    -u "$1:$2" -d grant_type=client_credentials \
    --data-urlencode "scope=openid urn:zitadel:iam:org:project:id:$SRDP_PROJECT_ID:aud urn:zitadel:iam:org:projects:roles" |
    jq -r .access_token
}
TOKEN="$(token "$CLIENT_ID_WITH_ROLE" "$CLIENT_SECRET_WITH_ROLE")"
TOKEN_NOROLE="$(token "$CLIENT_ID_NO_ROLE" "$CLIENT_SECRET_NO_ROLE")"

T0="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
```

Het blok toont geen waarde van een secret en geen token.
Het bestand met de secrets heeft de keys `CLIENT_ID_WITH_ROLE`, `CLIENT_SECRET_WITH_ROLE`, `CLIENT_ID_NO_ROLE` en `CLIENT_SECRET_NO_ROLE`.
De functie `token` komt uit [Controleren](../reference/zitadel-entra.md#controleren).
Het project-id komt uit `deploy/docker/.env` van de eigenaar-clone.

Volg daarna deze stappen.

1. Open een tweede terminal met `<events>`.
2. Open alle tabs van [Invulpunten](#invulpunten) en log overal in.
3. Vergelijk de rij `BEC` in Qlik met de rij "Business & Economie" in het HR-rapport.
   Beide tonen 36 medewerkers en 30,7 FTE.
4. Doe GW-2, GW-3 en GW-4 één keer.
5. Tel de medewerkers van GW-3 met het blok hieronder.
   Het resultaat is `0`.
6. Laat de tokenpagina van de API buiten beeld, want die pagina toont een token.

```bash
call -H "Authorization: Bearer $TOKEN" "$GW/v2/oeapi/persons?affiliations=employee&changed_since=$T0" | jq '.items | length'
```

## De stappen

Elke stap heeft vijf velden: tijd, scherm of commando, wat de kijker ziet, wat de presentator zegt en de terugval.
De spreektekst is een voorstel.
De presentator mag haar in eigen woorden zeggen, maar de genoemde onderdelen moeten erin staan.

De regels voor de terugval zijn deze.

1. Geef een stap live hooguit 60 seconden herstel.
2. Voer daarna de terugval uit de tabel uit en ga door naar de volgende stap.
3. Faalt ook de terugval, dan toont de presentator het stapbeeld.
   Dat is een schermafbeelding met de naam `<stap-id>.png` uit de laatste doorloop waarin die stap slaagde.
4. Valt de hele stack weg, dan toont de presentator de opname op slide 17 van de presentatie (anker `#/opname`, zie [Opname en presentatie](opname.md)) en daarna de stapbeelden van de rest.

De stapbeelden staan buiten de repo, op de machine van de presentator.
Ze bevatten geen tokens en geen inlogschermen.
De uitvoerder maakt ze tijdens de doorloop, direct na elke geslaagde stap.
In de eerste doorloop bestaan ze nog niet.
Een stap die dan alleen een stapbeeld als terugval heeft, telt bij een fout als niet gezien.

Roep `stap <id>` aan bij het begin van elke stap, en `stap EINDE` na de laatste.
De functie `stap` schrijft de tijd naar het logbestand van de terminal.

### Toelichting (TL)

#### TL-1 De keten in één plaat

| Veld | Inhoud |
|---|---|
| Tijd | 0:00 tot 2:00 |
| Scherm of commando | De presentatie, slide 2 tot en met 9 ([Opname en presentatie](opname.md)) |
| Wat de kijker ziet | De keten van bron tot levering, met contract `100042-1` als rode draad |
| Wat de presentator zegt | Wij volgen één wijziging door de hele keten. Het contract van medewerker 100042 gaat van 0,6 naar 1,0 fte. |
| Terugval | De tabel van [De bronwijziging per stap](#de-bronwijziging-per-stap) |

#### TL-2 Bouwblokken, open source en wat de demo niet dekt

| Veld | Inhoud |
|---|---|
| Tijd | 2:00 tot 4:00 |
| Scherm of commando | De presentatie, slide 10 en 11 ([Opname en presentatie](opname.md)) |
| Wat de kijker ziet | De bouwblokken per usecase en de grenzen van de demo |
| Wat de presentator zegt | De bouwblokken staan in de volgorde waarin de wijziging erlangs komt. Ik zeg ook wat de demo niet toont, zodat niemand dat verwacht. |
| Terugval | De tabel van [Bouwblokken per usecase](#bouwblokken-per-usecase) |

### Dataplatform (DP)

De query's staan hier om te plakken.
Q1 en Q4 zijn dezelfde query.
Een reset laat de CDC-topics staan, dus goud en zilver bouwen ook de versies van eerdere doorlopen opnieuw op.
Q1 tot en met Q4 tonen daarom alleen de versies sinds de laatste create of snapshot (`c` of `r`) van het contract.

```sql
-- Q1 (DP-1) en Q4 (DP-4)
SELECT contract_id, fte, valid_from, valid_to, is_current
FROM ducklake.gold.hr_contract WHERE contract_id = '100042-1'
AND valid_from >= (SELECT max(to_timestamp(_cdc_ts_ms / 1000)) FROM ducklake.bronze.hr_cdc_contract
WHERE contract_id = '100042-1' AND _cdc_op IN ('c', 'r')) ORDER BY valid_from;
-- Q2 (DP-4)
SELECT _cdc_op, contract_id, fte, mutatiedatum
FROM ducklake.bronze.hr_cdc_contract WHERE contract_id = '100042-1'
AND _kafka_offset >= (SELECT max(_kafka_offset) FROM ducklake.bronze.hr_cdc_contract
WHERE contract_id = '100042-1' AND _cdc_op IN ('c', 'r')) ORDER BY _kafka_offset;
-- Q3 (DP-4)
SELECT employment_id, fte, modified_at
FROM ducklake.silver.hr_employment WHERE employment_id = '100042-1'
AND modified_at >= (SELECT max(to_timestamp(_cdc_ts_ms / 1000)) FROM ducklake.bronze.hr_cdc_contract
WHERE contract_id = '100042-1' AND _cdc_op IN ('c', 'r')) ORDER BY modified_at;
-- Q5 (DP-5)
SELECT contract_id, rejection_rule FROM ducklake.quarantine.hr_employment ORDER BY contract_id;
-- Q6 (DP-6)
SELECT org_unit_id, org_unit_name, active_employees, total_fte
FROM ducklake.platinum.fte_per_ou WHERE org_unit_id IN ('DH', 'TEC', 'TEC-ICT') ORDER BY hierarchy_level;
-- Q7 (SB-1)
SELECT _cdc_op, contract_id, fte, _kafka_offset
FROM ducklake.bronze.hr_cdc_contract WHERE contract_id = '100042-1' ORDER BY _kafka_offset DESC LIMIT 2;
```

#### DP-1 Beginstand: fte 0,6

| Veld | Inhoud |
|---|---|
| Tijd | 4:00 tot 5:00 |
| Scherm of commando | DuckDB UI, query Q1 |
| Wat de kijker ziet | Eén rij met fte 0,6 en `is_current` waar |
| Wat de presentator zegt | Dit is de beginstand in goud. Contract `100042-1` heeft nu 0,6 fte. |
| Terugval | `https://api.<domein>/catalog/tables/platinum/fte_per_ou/preview?limit=100` als beginstand |

#### DP-2 De bronwijziging

| Veld | Inhoud |
|---|---|
| Tijd | 5:00 tot 6:00 |
| Scherm of commando | Terminal, `<run> hr-seed mutate-fte` |
| Wat de kijker ziet | De regel `Set fte 1.0 on contract 100042-1.` |
| Wat de presentator zegt | Dit is de enige wijziging in de bron. Daarna raken wij de bron niet meer aan. |
| Terugval | Meldt het commando dat de fte niet 0,6 is, dan is de wijziging al gedaan. Ga door bij DP-3. |

#### DP-3 De ketenrun

| Veld | Inhoud |
|---|---|
| Tijd | 6:00 tot 8:30 |
| Scherm of commando | Dagster, de job `chain_job` onder Jobs, knop "Materialize all", ten vroegste 60 seconden na DP-2, zodat Debezium de wijziging heeft gepubliceerd<br>De knop start de run direct, en "View" in de melding opent hem |
| Wat de kijker ziet | De assets lopen van brons naar platinum en de run eindigt in `SUCCESS` |
| Wat de presentator zegt | Wij starten de keten met de hand. Het run-id van deze run volgt de wijziging tot het einde van de demo. |
| Terugval | Toont Q2 na de run geen `u`, wacht dan 30 seconden.<br>Start de job daarna opnieuw.<br>Faalt de run, start de job dan één keer opnieuw en vertel intussen DP-5. |

#### DP-4 De wijziging door de lagen

| Veld | Inhoud |
|---|---|
| Tijd | 8:30 tot 11:00 |
| Scherm of commando | DuckDB UI, query Q2, Q3 en Q4 |
| Wat de kijker ziet | Twee versies in brons en zilver, en in goud een afgesloten en een actuele versie |
| Wat de presentator zegt | Brons en zilver bewaren elke stand. Goud sluit de oude versie af, dus de historie blijft. |
| Terugval | Het stapbeeld, want de preview van de API kan niet op één contract filteren |

#### DP-5 Quarantaine

| Veld | Inhoud |
|---|---|
| Tijd | 11:00 tot 12:30 |
| Scherm of commando | Dagster, asset `quarantine/hr_employment`, en DuckDB UI met query Q5 |
| Wat de kijker ziet | De check `no_rejected_rows` toont "Failed" met een oranje waarschuwing, en drie contracten staan er elk met hun regel |
| Wat de presentator zegt | Foute rijen stoppen de keten niet. Zij gaan naar quarantaine, en contract `100042-1` staat daar niet bij. |
| Terugval | De check `no_rejected_rows` in Dagster als de DuckDB UI ontbreekt, en anders het stapbeeld |

#### DP-6 Rapportcijfers

| Veld | Inhoud |
|---|---|
| Tijd | 12:30 tot 14:00 |
| Scherm of commando | `https://streamlit.<domein>`, na herladen<br>Klik twee keer op de kolom "Verschil FTE", zodat de drie gewijzigde rijen bovenaan staan |
| Wat de kijker ziet | "Totaal FTE" met +0.40, en de rijen "Demo Hogeschool" (`DH`), "Techniek" (`TEC`) en "ICT & Media" (`TEC-ICT`) met "Verschil FTE" 0,4 |
| Wat de presentator zegt | Het rapport laat zien wat de wijziging doet voor de afdeling en de lijn erboven. Het verschil is 0,4 fte. |
| Terugval | DuckDB UI met query Q6, en daarna de preview van `platinum/fte_per_ou` zoals bij DP-1 |

#### DP-7 Hetzelfde cijfer in Qlik

| Veld | Inhoud |
|---|---|
| Tijd | 14:00 tot 15:00 |
| Scherm of commando | `<qlik>`, het werkblad "Medewerkers en FTE uit Cube" in de app `cubetest`, naast het HR-rapport van DP-6 |
| Wat de kijker ziet | De rij `BEC` in Qlik en de rij "Business & Economie" in het rapport, beide met 36 medewerkers en 30,7 FTE<br>Bovenaan in Qlik staan 186 medewerkers en 143,2 FTE, het totaal van de laatste laadactie |
| Wat de presentator zegt | Qlik rekent dit cijfer niet zelf uit. Cube levert de definitie, en Qlik geeft hetzelfde cijfer als het platform. Qlik toont de laatste laadactie, dus de wijziging van zojuist staat er nog niet in. |
| Terugval | Het stapbeeld, en anders de tabel met geladen cijfers onder [Qlik opnieuw koppelen](#qlik-opnieuw-koppelen) |

De drie contracten falen op `fte_missing`, `end_before_start` en `cost_centre_unknown`.
De check heeft severity `WARN` en stopt de keten niet.

Het rapport bewaart zijn data 30 seconden, dus de presentator herlaadt de pagina bij DP-6.
Het rapport vergelijkt met de laatste afwijkende stand sinds de reset.
De afgekeurde contracten van VB-6 veranderen platinum niet.
Vóór DP-3 staat er bij "Vorige stand" dus "geen", en erna de stand met fte 0,6.

Query Q7 toont alleen de laatste twee events.
De CDC-topics bewaren ook de events van eerdere repetities.
Na een reset bouwt brons opnieuw op uit de volledige stroom.

De demo toont in DP-7 de cijfers die al in de app staan, en laadt niet live.
De route naar Cube is dicht, en `just spike-qlik-close` wist de sleutels van de gateway.
Live laden vraagt een open route en een nieuwe registratie van de gateway (zie [Qlik opnieuw koppelen](#qlik-opnieuw-koppelen)).

De app staat in de space `spike317` van de Qlik Cloud-proeftenant van de maintainer, in regio `fr`.
De licentie van de proeftenant loopt tot 2027-01-23.
Valt de demo na die datum, dan vervalt DP-7.

De geladen cijfers horen bij de beginstand met fte 0,6.
Platinum telt de contracten die op de dag van de run lopen.
Tot en met 2027-01-04 zijn alle 21 onderdelen van de beginstand gelijk aan Qlik.
Vanaf 2027-01-05 zijn twee contracten bij `ONW` afgelopen, en dan heeft platinum een lager totaal dan Qlik (184 medewerkers en 141,6 FTE).
`BEC` blijft tot het einde van de proefperiode gelijk.
Vergelijk daarom altijd de rij `BEC`, en niet het totaal.

Tel de medewerkers in Qlik nooit op.
De drie onderdelen onder `BEC` tellen samen 39 medewerkers op, terwijl `BEC` er 36 heeft.
Sommige medewerkers hebben een contract bij twee onderdelen.
Klik tijdens de demo niet op een cel, want een klik filtert de tabel.

### API via de gateway (GW)

De terminal staat klaar sinds VB-8, dus geen commando toont een token of een geheim.

| Veld | Inhoud |
|---|---|
| `$GW` | `https://gateway.<domein>` |
| `$T0` | Een tijdstip na de laatste voorbereidende run, zonder `+` in de URL |
| `$TOKEN` | Het token van `demo-client` |
| `$TOKEN_NOROLE` | Het token van `demo-norole` |
| `call` | `curl` met de CA van de omgeving en zonder voortgangsbalk |

#### GW-1 De developer portal

| Veld | Inhoud |
|---|---|
| Tijd | 15:00 tot 16:30 |
| Scherm of commando | `https://portal.<domein>/`, dan "Explore APIs", "OEAPI v2", "Documentation" en de groep `oeapi` openklappen |
| Wat de kijker ziet | Twee versies van de OEAPI met hun specificatie, zonder login.<br>"General information" toont als Access URL `https://gateway.<domein>/v2/oeapi`. |
| Wat de presentator zegt | Een developer vindt hier de API en haar specificatie. De aanroep `GET /persons` gebruiken wij zo om de wijziging op te vragen. |
| Terugval | Het stapbeeld |

#### GW-2 Geen toegang zonder abonnement

| Veld | Inhoud |
|---|---|
| Tijd | 16:30 tot 18:00 |
| Scherm of commando | `call -i` op `$GW/v2/oeapi/persons`, eerst zonder token en dan met `$TOKEN_NOROLE`, zoals in het bash-blok hieronder |
| Wat de kijker ziet | Twee keer 401 van de gateway |
| Wat de presentator zegt | Zonder token laat de gateway niemand door. Een token zonder rol en zonder abonnement geeft ook geen toegang. |
| Terugval | Het stapbeeld |

#### GW-3 De gewijzigde medewerker opvragen

| Veld | Inhoud |
|---|---|
| Tijd | 18:00 tot 20:00 |
| Scherm of commando | `call` op `$GW/v2/oeapi/persons` met `changed_since=$T0` en `$TOKEN`, door `jq` met het jq-filter hieronder |
| Wat de kijker ziet | Eén medewerker, `100042`, met fte 1,0 |
| Wat de presentator zegt | Met `changed_since` vragen wij alleen op wat sinds de voorbereiding veranderde. Dat is precies de medewerker uit DP-2. |
| Terugval | Doe dezelfde aanroep op `https://api.<domein>/persons`.<br>Het bash-blok hieronder toont hem.<br>De presentator zegt erbij dat deze aanroep buiten de gateway om gaat. |

#### GW-4 Versies en rate limit

| Veld | Inhoud |
|---|---|
| Tijd | 20:00 tot 22:00 |
| Scherm of commando | De query van GW-3 op `$GW/oeapi/persons`, en daarna de lus met 65 aanroepen, zoals in het bash-blok hieronder |
| Wat de kijker ziet | Medewerker `100042` met de headers `Deprecation` en `Sunset`, en daarna minstens één 429 |
| Wat de presentator zegt | Versie 1 geeft dezelfde medewerker, maar meldt dat zij verdwijnt. Na te veel aanroepen houdt de gateway het verkeer tegen. |
| Terugval | Alleen de headers |

De limiet geldt per versie.
GW-4 gebruikt daarom versie 1 en laat versie 2 vrij voor een herhaling van GW-3.
Elke URL met een `&` staat tussen dubbele aanhalingstekens.

```bash
JQ_MEDEWERKER='.items[] | {medewerker: .primaryCode.code, naam: .displayName, fte: .ext["x-ceda-hr"].fte}'

# GW-2
call -i "$GW/v2/oeapi/persons"
call -i -H "Authorization: Bearer $TOKEN_NOROLE" "$GW/v2/oeapi/persons"

# GW-3
call -H "Authorization: Bearer $TOKEN" "$GW/v2/oeapi/persons?affiliations=employee&changed_since=$T0" | jq "$JQ_MEDEWERKER"
# GW-3 terugval, buiten de gateway om
call -H "Authorization: Bearer $TOKEN" "https://api.$DOMEIN/persons?affiliations=employee&changed_since=$T0" | jq "$JQ_MEDEWERKER"

# GW-4
call -D /dev/stderr -H "Authorization: Bearer $TOKEN" "$GW/oeapi/persons?affiliations=employee&changed_since=$T0" | jq "$JQ_MEDEWERKER"
for _ in $(seq 65); do
  call -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $TOKEN" "$GW/oeapi/persons?affiliations=employee&changed_since=$T0"
done
```

### Servicebus (SB)

Een nieuwe listener toont ook de regels van eerdere runs, want `events` volgt de volledige log.
De presentator wijst daarom op het run-id.
`events` stopt niet vanzelf en draait daarom in de tweede terminal, die vanaf VB-8 openstaat.

#### SB-1 CDC: de wijziging uit het databaselog

| Veld | Inhoud |
|---|---|
| Tijd | 22:00 tot 23:30 |
| Scherm of commando | DuckDB UI, query Q7 |
| Wat de kijker ziet | Het nieuwste event is een `u` met fte 1,0, en daaronder de `c` met 0,6 |
| Wat de presentator zegt | Het databaselog levert één stroom van wijzigingen. Die stroom voedt de keten van brons tot goud en de API. Hier zien wij het begin van die stroom. |
| Terugval | Het stapbeeld |

#### SB-2 Het goudevent

| Veld | Inhoud |
|---|---|
| Tijd | 23:30 tot 25:00 |
| Scherm of commando | Terminal, `<events>` |
| Wat de kijker ziet | Drie regels met het run-id van DP-3, één per goudtabel |
| Wat de presentator zegt | Na de run publiceert de keten een event per goudtabel. Een ontvanger hoeft dus niet te vragen of er iets nieuws is. |
| Terugval | De geslaagde tick van `gold_event_sensor` in Dagster |

#### SB-3 Een mislukte levering op de dead-letter-topic

| Veld | Inhoud |
|---|---|
| Tijd | 25:00 tot 26:00 |
| Scherm of commando | Terminal, `<run> uc3-dlt` |
| Wat de kijker ziet | Het nieuwste bericht heeft het run-id van DP-3 in `ce_id`, omdat de ontvanger sinds de voorbereiding stilstaat |
| Wat de presentator zegt | De levering is mislukt, en het bericht staat nu veilig op de dead-letter-topic. Niets gaat verloren. |
| Terugval | Het stapbeeld |

#### SB-4 Herstel, replay en de CSV

| Veld | Inhoud |
|---|---|
| Tijd | 26:00 tot 28:00 |
| Scherm of commando | Terminal, `<run> uc3 start uc3-sftp-receiver`, `<run> uc3-replay`, `<run> uc3-files` en `<run> uc3-files hr-medewerkers-<run_id>.csv` met het run-id van DP-3 |
| Wat de kijker ziet | `uc3-replay` toont na het stoppen van `uc3-camel` de regel `INFO uc3-deliver - wrote hr-medewerkers-<run_id>.csv with <n> rows` en de regel `INFO uc3-report - reported hr-medewerkers-<run_id>.csv ce_id=<run_id>:gold/hr_employee`, met het run-id van DP-3.<br>Daarna volgen het starten van `uc3-camel` en de slotregel `uc3-replay: the replay ended with exit code 0.`<br>`uc3-files` toont precies één nieuwe CSV met het run-id van DP-3 in de naam en een `.done`-bestand ernaast, met medewerker `100042` en fte `1.0` |
| Wat de presentator zegt | Wij herstellen de ontvanger en spelen het bericht opnieuw af. Daarna ligt de CSV met de wijziging klaar. |
| Terugval | Het stapbeeld |

SB-3 leest de dead-letter-topic vanaf het begin en toont dus ook berichten van eerdere repetities.
SB-3 en SB-4 tonen de storing en het herstel met dezelfde bronwijziging.
Een storing van vóór de demo werkt niet.
Een replay slaat een ouder event over zodra een nieuwere levering is geslaagd, zoals [UC3](uc3.md) beschrijft.
De levering faalt ongeveer een minuut na het goudevent, en tussen DP-3 en SB-3 zit een kwartier.
Een agent heeft geen spreektekst, en komt daardoor veel eerder bij SB-3.
Bij een doorloop door een agent begint SB-3 pas als de dead-letter-topic een bericht met het run-id van DP-3 in `ce_id` heeft.
De agent herhaalt `<run> uc3-dlt` tot dat bericht er staat.
Bij een doorloop door een agent zitten er tussen SB-3 en SB-4 minstens twee minuten.
Prometheus leest de tellers van `uc3-camel` dan nog vóór de herstart in SB-4, zodat ML-2 de dead letter in Grafana toont.
`uc3-replay` stopt `uc3-camel`, draait de replay en start `uc3-camel` weer.
Een replay zonder nieuw bericht stopt na 15 seconden.
Tijdens de build van het image en de replay zelf toont de terminal niets.
Een replay zonder nieuw bericht toont alleen de slotregel.
Eindigt de replay met een andere exitcode dan 0, dan toont `uc3-replay` de volledige log met de oorzaak.

### Monitoring en lineage (ML)

#### ML-1 Lineage van bron tot levering

| Veld | Inhoud |
|---|---|
| Tijd | 28:00 tot 29:00 |
| Scherm of commando | Marquez, dataset `ducklake.gold.hr_contract` in de namespace `ducklake`, en daarna `ducklake.gold.hr_employee` met "Depth" op 3, zodat het pad tot de SFTP-dataset `/upload/hr` in beeld komt |
| Wat de kijker ziet | De keten van brons naar platinum, en van `gold.hr_employee` door tot de CSV op SFTP |
| Wat de presentator zegt | De wijziging liep langs deze weg. Marquez toont geen rijen en niet het run-id van Dagster, dus dat tonen wij zo in Dagster. |
| Terugval | De uitvoer van `<run> check-lineage` en `<run> check-uc3` uit de voorbereiding |

#### ML-2 Runs, checks en monitoring

| Veld | Inhoud |
|---|---|
| Tijd | 29:00 tot 30:00 |
| Scherm of commando | Dagster, de runlijst en de checks, en daarna Grafana met het dashboard `Pad D: API gateway` |
| Wat de kijker ziet | De run van DP-3, de waarschuwing van quarantaine en de geslaagde check `ods_matches_gold` in de events van die run<br>In Grafana staan de aanroepen op de gateway, met de 401 van GW-2 en de 429 van GW-4<br>In het laatste uur toont de grafiek van `UC3 deliveries` een piek `failed` na DP-3, en toont de grafiek van `UC3 dead letters` de dead letter van DP-3 tot SB-4 |
| Wat de presentator zegt | Hier staat het run-id van de wijziging. In Grafana zien wij dat de aanroepen van zojuist zijn geteld. De grafiek van UC3 toont de mislukte levering van DP-3. |
| Terugval | Alleen Dagster als Grafana ontbreekt, en anders het stapbeeld |

De freshness checks tonen na een ketenrun meestal "Not Evaluated".
De sensor evalueert een check pas opnieuw als de vorige uitkomst bijna verloopt, ongeveer elke 30 minuten.
De presentator toont ze daarom niet.

Het dashboard toont het laatste uur, dus het verkeer van blok GW staat bij ML-2 nog in beeld.
Na een herstart van de gateway mist het dashboard de eerste aanroep per statuscode.
VB-8 geeft daarom vooraf verkeer met dezelfde statuscodes.
Dat verkeer staat bij ML-2 ook nog in beeld, dus de presentator wijst de laatste piek aan.
Een replay telt niet mee in de panels van UC3.
`uc3-replay` herstart `uc3-camel` in SB-4, en een herstart zet de tellers op nul.
In de grafiek van `UC3 dead letters` staat de dead letter dus van DP-3 tot SB-4, en daarna `0`.

## Reset

| Stap | Wanneer | Actie |
|---|---|---|
| RS-1 | tussen twee doorlopen | Voer VB-5 tot en met VB-9 opnieuw uit |
| RS-2 | na afloop | Zet `chain_schedule` aan, start `uc3-sftp-receiver` met `<run> uc3 start uc3-sftp-receiver` als die nog stilstaat, en geef de stack vrij met `just beelink-release` |
| RS-3 | na de laatste demo via de tunnel | Trek het vertrouwen in de CA in, zoals [het Beelink-runbook](beelink-runbook.md#de-stack-openen-vanaf-de-mac) beschrijft |
| RS-4 | na de laatste demo, uiterlijk op 2027-01-23 | Ruim de Qlik-tenant op met de stappen hieronder, en noem de verwijderde onderdelen in een comment op #414 |

Een reset is altijd nodig.
`mutate-fte` werkt alleen bij fte 0,6.
`inject-bad` werkt alleen als de foute contracten ontbreken.
De CDC-topics hoeven niet leeg.
RS-2 geldt ook als een doorloop halverwege stopt.

Verwijder voor RS-4 deze onderdelen in de Qlik-tenant, in deze volgorde.

1. Verwijder de apps `cubetest` en `cubedirect`.
2. Verwijder de verbinding `cube_gateway`.
3. Verwijder de gateway `beelink`.
4. Verwijder de space `spike317`.
5. Verwijder `~/.config/platform/qlik-tenant.conf` op de machine van de presentator.

Is Qlik daarna opnieuw gekoppeld, verwijder dan ook de nieuwe gateway en de nieuwe verbinding.
Die stappen staan onder [Qlik opnieuw koppelen](#qlik-opnieuw-koppelen).

## Bouwblokken per usecase

Deze tabel noemt de bouwblokken per usecase en hun licentie.
De licenties zijn op 23-12-2026 opgevraagd bij de GitHub-API voor de repository van elk product, tenzij de rij iets anders zegt.

| Bouwblok | Usecase | Open source of propriëtair |
|---|---|---|
| Dagster | 1 | open source, Apache 2.0 |
| dlt | 1 | open source, Apache 2.0 |
| DuckDB en DuckLake | 1 | open source, MIT |
| Polars | 1 | open source, MIT |
| PostgreSQL | 1, 2, 3 | open source, PostgreSQL License (de GitHub-API herkent de licentie niet) |
| Debezium | 1, 3 | open source, Apache 2.0 |
| Apache Kafka | 1, 3 | open source, Apache 2.0 |
| Marquez en OpenLineage | 1, 3 | open source, Apache 2.0 |
| Streamlit (het HR-rapport) | 1 | open source, Apache 2.0 |
| Cube Core | 1 | open source, Apache 2.0, met onderdelen onder MIT (de GitHub-API herkent de licentie niet); draait niet in de stack van de demo |
| Qlik Cloud Analytics | 1 | propriëtaire clouddienst, in een proeftenant |
| FastAPI (de OEAPI-router) | 2 | open source, MIT |
| Gravitee APIM, Community Edition | 2 | open source, Apache 2.0; de leverancier heeft ook een betaalde editie die de demo niet gebruikt |
| Prometheus | 2 | open source, Apache 2.0 |
| Grafana | 2 | open source, AGPL 3.0; de leverancier heeft ook een betaalde editie die de demo niet gebruikt |
| Apache Camel | 3 | open source, Apache 2.0; draait voor de SOAP-koppeling en de CSV-levering |
| Zitadel | alle | open source, AGPL 3.0 |
| Traefik en oauth2-proxy | alle | open source, MIT |
| Microsoft Entra ID | alle | propriëtair, alleen als bron van accounts |
| Basisimages van `dhi.io` | alle | dienst met een login<br>De kern is gratis onder Apache 2.0, met de betaalde abonnementen Select en Enterprise (docs.docker.com/dhi, 23-12-2026) |
| OVHcloud | alleen als omgeving | propriëtaire clouddienst (zie `docs/reference/keuzes-nu-en-later.md`) |

Wat de demo niet dekt, per usecase:

- **Usecase 1:** De demo heeft geen echte HR-bron.
  De bron is een Postgres-database met fictieve data (zie `docs/reference/hr-model.md`).
  De demo toont geen verwijdering.
  Het Beelink-runbook toont die stap onder "Een wijziging en een verwijdering tot in de API".
  OpenMetadata is een opt-in catalogus en staat standaard uit.
  Zij komt in de demo niet in beeld (zie `docs/reference/srdp.md`).
  Qlik toont geladen cijfers en leest Cube niet live.
  Direct Query werkt niet via de gateway van Qlik (zie `docs/reference/semantische-laag.md`).
- **Usecase 2:** De demo heeft geen afnemer die zichzelf aanmeldt.
  De portal is alleen-lezen en de setup maakt het abonnement (zie [de API-gateway](api-gateway.md)).
  Het dashboard heeft geen alerting en bewaart 7 dagen aan metrics.
- **Usecase 3:** Een schema registry ontbreekt (spike #166 adviseert hem alleen voor productie).
  De SOAP-koppeling draait, en de demo toont haar niet.
  De panels van UC3 tellen een replay niet mee.
- **Alle usecases:** De demo heeft geen hoge beschikbaarheid, back-up en herstel, en geen scheiding tussen dev, stage en prod.
  De demo draait als één stack op één machine (zie `docs/reference/keuzes-nu-en-later.md`).
- **Toegang tot de opslag:** De demo op Compose heeft één schrijf- en één leessleutel voor de opslag.
  De code van pad C geeft elke dienst een eigen sleutel, die alleen de lagen van die dienst opent.
  Dev gebruikt deze sleutels sinds 25 december 2026, en de sleutelcontrole slaagde daar.
  Stage en prod zijn niet live getest.
  De sleutel van `hr` opent alle lagen, omdat `hr` de hele keten schrijft en het onderhoud draait.
  OVHcloud geeft geen tijdelijke sleutels, dus elke route gebruikt vaste sleutels per dienst of per rol.
  Een ingetrokken sleutel werkte in spike #164 nog ongeveer 25 minuten.
  Pas het verwijderen van de S3-gebruiker weigerde de sleutel in die spike binnen ongeveer 3 minuten (zie `docs/research/2026-12-23-toegang-opslag-ovhcloud.md`).
  Bij de oefening op dev op 25 december 2026 kreeg elk verzoek met de oude sleutel vanaf 151 s een weigering op rechten, en pas vanaf 993 s kende S3 de sleutel niet meer.
  Alleen diensten krijgen een sleutel, en eindgebruikers lezen via de API of een engine.
  Het runbook voor een gelekte sleutel staat in `docs/12-leaked-s3-key.md`.

Controleer bij het schrijven en vlak voor de demo de status van elk genoemd issue.

## Formulier voor de uitkomst

Zet de uitkomst van een doorloop of generale repetitie als comment op #211.
Zet in de comment geen tokens, wachtwoorden, IP-adressen of hostnamen van machines.

```text
Soort: doorloop | generale repetitie
Datum en begintijd:
Omgeving:
Commit van de stack:
Duur voorbereiding / duur demo:
Uitkomst:
Niet uitgevoerd (met issue):

| Stap | Gepland | Echt | Gezien | Terugval | Opmerking |
```

De resultaten staan niet in dit draaiboek, want het draaiboek beschrijft alleen hoe de demo loopt.

### Uitkomst bepalen

| Uitkomst | Voorwaarde |
|---|---|
| geslaagd | Elke stap uit de rij "Inhoud" van de tabel "Twee momenten" toonde wat de stap noemt, zonder terugval, binnen 32 minuten |
| geslaagd met terugval | De demo liep door binnen 32 minuten<br>Minstens één stap gebruikte de terugval, of de presentator sloeg DP-7, GW-4, DP-6 of ML-2 over volgens de indeling |
| niet geslaagd | De demo stopte, duurde langer dan 32 minuten, sloeg een andere stap over, of toonde de bronwijziging niet live in DP-4, GW-3 of SB-4 |

Een stapbeeld van een eerdere doorloop telt in DP-4, GW-3 en SB-4 niet als live getoond.
Bij een doorloop door een agent vervalt ook de grens van 32 minuten, omdat de spreektekst ontbreekt.
Alleen "geslaagd" en "geslaagd met terugval" voldoen aan AC1 en AC2 van #211.
Geef elke stap met een terugval een eigen issue of een aanpassing van het draaiboek.
Voer na "niet geslaagd" een nieuwe doorloop uit.

### Twee momenten

| | Doorloop (AC1 van #211) | Generale repetitie (AC2 van #211) |
|---|---|---|
| Doel | Werkt elke stap? | Past de hele keten in 30 minuten, met spreektekst? |
| Inhoud | Alle stappen | Alle stappen, met spreektekst |
| Omgeving | Beelink | Beelink |
| Wie | Een agent of de presentator | De presentator, hardop |
| Wanneer | Vóór de generale repetitie | Na een geslaagde doorloop |

Een agent kan de doorloop alleen doen als hij een browser heeft.
Een controller-run heeft geen browser.
Op de Beelink is de browserkoppeling niet getest.
Draai de demo op de commit van de generale repetitie.
Vraag bij een nieuwere commit op de stack eerst een nieuwe doorloop.

### Tijd meten

De presentator roept `stap <id>` aan bij het begin van elke stap.
VB-8 definieert de functie `stap` en zet `$STAPLOG` klaar.
De laatste aanroep is `stap EINDE`.
De duur van een stap is het verschil met de volgende regel van `$STAPLOG`.
Bij een doorloop door een agent geldt de duur alleen voor de techniek, en de comment zegt dat.
Leg per stap vast of de kijker zag wat de stap noemt, en of de terugval nodig was.

### Controleer in de eerste doorloop

- De namen van knoppen en menu's in Dagster, Marquez en de portal.
  Neem ze over van het scherm.
- Of de DuckDB UI laadt zonder internettoegang vanuit de stack.
- De wachttijd op Debezium na DP-2.
- De duur van een ketenrun en van de sensoren.
- De duur van `beelink-up` bij VB-2 als de images opnieuw gebouwd worden.
- De duur van SB-4, want `uc3-replay` bouwt zijn image en wacht aan het eind 15 seconden.
- De tijd van DP-3 tot het bericht op de dead-letter-topic.
- Het HR-rapport en het Grafana-dashboard in een browser, achter de SRDP-login.
- Of Marquez de keten van brons tot platinum in één beeld toont.
- Of 65 aanroepen in GW-4 binnen één minuut klaar zijn.
- De geldigheidsduur van de tokens uit VB-8.
  Is die korter dan de demo, draai dan vlak voor GW-2 alleen de twee regels `TOKEN=` en `TOKEN_NOROLE=` opnieuw.
  Plak het hele blok niet opnieuw, want dat zet `$T0` opnieuw en GW-3 geeft dan een lege lijst.

## Qlik opnieuw koppelen

Volg deze sectie om Qlik Cloud weer op Cube te laden.
DP-7 heeft deze stappen niet nodig, want de app toont de geladen cijfers ook met de route dicht.
De redenen en beperkingen staan in [een semantische laag op het lake](../reference/semantische-laag.md#qlik).

Deze stappen zijn één keer uitgevoerd, op 24 december 2026, in een tenant zonder gateway.
Opnieuw registreren is niet getest.
Na die test stonden in de tenant nog de gateway van de `demo-host`, de verbinding `cube_gateway` en de apps `cubetest` en `cubedirect`.
`just spike-qlik-close` wiste de sleutels van die gateway.
Maak daarom een nieuwe gateway en een nieuwe verbinding, en pas de naam in `LIB CONNECT` aan.

De route start een eigen Compose-project, `srdp-qlik-gateway`, met PostgreSQL, Cube en de gateway.
Cube leest een eigen ODS met de actuele goudrijen van de seed, en niet de ODS van de demo-stack.
De peildatum ligt vast op 2027-01-04.
De gateway gebruikt alleen uitgaand verkeer (HTTPS en WSS naar de tenant), en geen service publiceert een poort naar buiten.
De route is gemeten op 24 december 2026 met Cube 1.8.46, Qlik Data Gateway - Direct Access 1.8.3 en engine 12.3056.0.
Op een Mac is de gateway niet gestart.

### Nodig

- Een Qlik Cloud-tenant met beheerrechten.
  De proeftenant loopt tot 2027-01-23, en daarna is een andere tenant nodig.
- Een login op `dhi.io`, zoals [de SRDP-referentie](../reference/srdp.md) beschrijft.
- Het compose-bestand van de gateway.
  Download het in het beheer van de tenant, en zet het in `~/.config/platform/qlik-gateway/` met de naam `docker-compose.qlik-data-gateway-direct-access.yml`.
  De [Qlik-pagina over de gateway in een container](https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/Gateways/direct-access-gateway-setup-container.htm) beschrijft de download.

Het gemeten bestand had `x-version` 1.8.3 en sha256 `ae8007b0ad95cb12a2f2b4ad5d7f4ad56b2f2488c143b83a4468ed5c9da9fc44`.
Het noemt de services `direct-access-agent-1` en `dcaas-dg-1`.
`spikes/qlik-gateway/gateway.override.yml` zet beide images op de digest van 1.8.3, ook als een nieuwer bestand andere tags noemt.
De test `test_gateway_merged_config` in `tests/spikes/test_qlik_gateway.py` controleert de samenvoeging, en slaat over zonder het bestand.

Het bestand van Qlik publiceert de poorten 9027 en 5052 op alle interfaces en 5050 op loopback.
De override verwijdert deze poorten.
Start het bestand van Qlik daarom nooit zonder de override.

De override bevat ook twee aanpassingen voor rootless Podman met SELinux.

- De optie `notmpcopyup` op de tmpfs voorkomt dat de agent stopt met `EACCES` op `/tmp/.dotnet`.
- Beide services krijgen het vaste niveau `s0:c306,c317`, zodat een nieuwe container `configuration.properties` kan lezen.

### De route openen

1. Controleer de cijfers zonder gateway met `just spike-qlik-check`.
   Het recept geeft exit 0 als alle cijfers gelijk zijn aan platinum.
2. Start de route met `just spike-qlik-open`.

### Gateway registreren

Voer deze stappen uit nadat `just spike-qlik-open` klaar is.

1. Zet het adres van de tenant met `docker exec direct-access-agent-1 dotnet ConnectorAgent.dll qcs set_config --tenant_url <tenant>.<regio>.qlikcloud.com`.
2. Maak de sleutels met `docker exec direct-access-agent-1 dotnet ConnectorAgent.dll qcs generate_keys`.
3. Toon de registratie met `docker exec direct-access-agent-1 dotnet ConnectorAgent.dll qcs get_registration`.
4. Maak in het beheer van de tenant een gateway van het type Direct Access, en plak de registratie.
5. Start de agent opnieuw met `docker restart direct-access-agent-1`.
6. Maak in een gedeelde space een verbinding "PostgreSQL (via Direct Access gateway)" met de waarden onder "Leesaccount".

De tenant toont de gateway daarna als "Connected", en de test van de verbinding geeft "Connection succeeded".

### Leesaccount

`just spike-qlik-open` maakt `~/.config/platform/qlik-cube.secrets` met mode 600 als het bestand ontbreekt.

| Veld | Waarde |
|---|---|
| Host | `cube` |
| Poort | 15432 |
| Database | `db` |
| Gebruiker | de key `CUBE_QLIK_SQL_USER` uit dat bestand |
| Wachtwoord | de key `CUBE_QLIK_SQL_PASSWORD` uit dat bestand |

Een nieuw bestand geeft een nieuw wachtwoord, dus werk dan ook de verbinding in Qlik bij.

### Laadscript

De namen `spike317` en `cube_gateway` zijn de space en de verbinding van de bestaande app.
Pas ze aan als de verbinding anders heet.

```text
LIB CONNECT TO 'spike317:cube_gateway';
units:
SQL SELECT org_unit_id, MEASURE(active_employees) AS active_employees, MEASURE(total_fte) AS total_fte FROM workforce GROUP BY 1 ORDER BY 1;
totals:
SQL SELECT MEASURE(active_employees) AS all_employees, MEASURE(total_fte) AS all_fte FROM workforce;
```

Laad de cijfers met deze stappen.

1. Open de app `cubetest`, en plak het script in de editor voor het laadscript.
2. Zet in `LIB CONNECT` de naam van de nieuwe verbinding.
3. Start de laadactie.
4. Controleer dat het script 21 onderdelen en 1 totaal laadt.
5. Vergelijk de cijfers met de tabel onder "Geladen cijfers".

Gebruik de wizard "Add data" niet, en tel een geladen aantal medewerkers nooit op.
Tel ook de medewerkers en de FTE niet op over alle onderdelen, want een bovenliggend onderdeel telt zijn onderliggende onderdelen mee.

Ontbreekt de app, maak dan de app `cubetest` met het werkblad "Medewerkers en FTE uit Cube".
Zet daarop de twee totalen en een tabel van de 21 onderdelen, met de geladen velden als dimensies.
Het werkblad is niet opnieuw opgebouwd vanuit deze beschrijving.
Zet voor een nieuwe tenant of app ook `QLIK_TENANT_URL` en `QLIK_SHEET_URL` in `~/.config/platform/qlik-tenant.conf`.

### Geladen cijfers

Deze cijfers laadde Qlik op 24 december 2026, gelijk aan platinum met de peildatum 2027-01-04.

| Onderdeel | Medewerkers | FTE |
|---|---:|---:|
| `BDV` | 36 | 28,2 |
| `BDV-FIN` | 12 | 8,9 |
| `BDV-HRM` | 12 | 11 |
| `BDV-INF` | 12 | 8,3 |
| `BEC` | 36 | 30,7 |
| `BEC-ACC` | 13 | 9,4 |
| `BEC-BKO` | 13 | 10,9 |
| `BEC-COM` | 13 | 10,4 |
| `DH` | 186 | 143,2 |
| `ONW` | 35 | 26,8 |
| `ONW-LER` | 13 | 10 |
| `ONW-PAB` | 12 | 9,3 |
| `ONW-PED` | 12 | 7,5 |
| `TEC` | 40 | 27,5 |
| `TEC-BOU` | 13 | 8,3 |
| `TEC-ICT` | 14 | 9,8 |
| `TEC-WTB` | 13 | 9,4 |
| `ZOR` | 39 | 30 |
| `ZOR-FYS` | 13 | 10,2 |
| `ZOR-VED` | 13 | 9,7 |
| `ZOR-VPK` | 14 | 10,1 |
| Totaal | 186 | 143,2 |

### De route sluiten

Sluit de route na het laden met `just spike-qlik-close`.
Het recept eindigt met `qlik route: closed, 0 containers in project srdp-qlik-gateway`.
Het wist ook de sleutels van de gateway, dus een volgende start vraagt een nieuwe registratie.
De secret-bestanden blijven bestaan.
