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
| `<start>` | `just beelink-up` | in te vullen na #149 |
| `<run>` | `just beelink-run`, gevolgd door een `hhs-*`-recept | in te vullen na #149 |
| `<events>` | `just hhs-events`, zonder `beelink-run` | in te vullen na #105 |
| `<exclusief>` | `just beelink-claim 480` | in te vullen |
| `<toegang>` | de SSH-tunnel en de CA uit [het Beelink-runbook](beelink-runbook.md) | in te vullen |

De schermen zijn de volgende adressen.

- Dagster: `https://dagster.<domein>`
- Streamlit: `https://streamlit.<domein>`
- DuckDB UI: `https://duckdb.<domein>`
- Marquez: `https://marquez.<domein>`
- API: `https://api.<domein>`
- Grafana: `https://<domein>/grafana/`
- Gateway: `https://gateway.<domein>`
- Portal: `https://portal.<domein>`

**De kolom OVHcloud is nu niet uitvoerbaar.**
De HHs-laag van de chart bevat sinds #130 de API, `hr-source` en `hhs-hr`.
Het HR-rapport ontbreekt daar nog (#193).
De API geeft een service account met een geldig token een `302` naar de login (#199).
Een zoekopdracht naar Kafka en Gravitee in `deploy/kubernetes/` geeft geen resultaat.
De blokken GW en SB hebben daar dus nog geen uitrol.
De keuze voor OVHcloud vraagt eerst #149, #193 en #199.
Voor de volle keten vraagt zij ook de uitrol van de integratielaag uit #105.
Daarna is een nieuwe doorloop op die omgeving nodig.
Een repetitie op de Beelink bewijst niets over een andere omgeving.

## Indeling

De demo begint op 0:00 en eindigt op 30:00.
De tijden zijn het geplande begin van de stap.

| Stap | Begin | Duur | Titel | Usecase | Wacht op |
|---|---|---|---|---|---|
| **TL** | **0:00** | **5:00** | **Toelichting** | | |
| TL-1 | 0:00 | 2:00 | De keten in één plaat | alle | #144 voor de presentatie |
| TL-2 | 2:00 | 3:00 | Bouwblokken, open source en wat de demo niet dekt | alle | #144 voor de presentatie |
| **DP** | **5:00** | **10:00** | **Dataplatform** | | |
| DP-1 | 5:00 | 1:00 | Beginstand: fte 0,6 | 1 | |
| DP-2 | 6:00 | 1:00 | De bronwijziging | 1 | |
| DP-3 | 7:00 | 2:30 | De ketenrun | 1 | |
| DP-4 | 9:30 | 2:30 | De wijziging door de lagen | 1 | |
| DP-5 | 12:00 | 1:30 | Quarantaine | 1 | |
| DP-6 | 13:30 | 1:30 | Rapportcijfers | 1 | |
| **GW** | **15:00** | **7:00** | **API via de gateway** | | |
| GW-1 | 15:00 | 1:30 | De developer portal | 2 | |
| GW-2 | 16:30 | 1:30 | Geen toegang zonder abonnement | 2 | |
| GW-3 | 18:00 | 2:00 | De gewijzigde medewerker opvragen | 2 | |
| GW-4 | 20:00 | 2:00 | Versies en rate limit | 2 | |
| **SB** | **22:00** | **6:00** | **Servicebus** | | |
| SB-1 | 22:00 | 1:30 | CDC: de wijziging uit het databaselog | 3 | |
| SB-2 | 23:30 | 1:30 | Het goudevent | 3 | |
| SB-3 | 25:00 | 1:00 | Een mislukte levering op de dead-letter-topic | 3 | #98 |
| SB-4 | 26:00 | 2:00 | Herstel, replay en de CSV | 3 | #98 |
| **ML** | **28:00** | **2:00** | **Monitoring en lineage** | | |
| ML-1 | 28:00 | 1:00 | Lineage van bron tot levering | alle | #98 voor het laatste deel |
| ML-2 | 29:00 | 1:00 | Runs, checks en monitoring | alle | #203 voor de panels van de servicebus |

De bloktijden komen uit het issue.
De verdeling binnen een blok is een eigen keuze.

Voor #144 gelden drie regels.

- Een stap-id verandert niet meer na de merge van het draaiboek.
- Een vervallen id komt niet terug. Een nieuwe stap krijgt het volgende nummer in zijn blok.
- De korte opname dekt DP-1 tot en met DP-5, ML-1 en GW-3. #144 vraagt bronwijziging, lagen, quarantaine, lineage en API.

Vragen komen na 30:00.
Loopt een blok uit, dan kort de presentator in deze volgorde in: eerst GW-4, dan DP-6, dan ML-2.
Geen latere stap heeft de uitkomst van deze drie nodig.

Zolang #98 open is, vult stap SB-V de tijd van SB-3 en SB-4.

## De bronwijziging per stap

De bronwijziging is `hhs-seed mutate-fte`.
Het commando zet de fte van contract `100042-1` van 0,6 op 1,0 en zet `mutatiedatum` op `now()`.
Het contract hoort bij medewerker `100042` van afdeling `TEC-ICT`.
Tijdens de demo verandert er verder niets in de bron.

| Stap | Waar de wijziging zichtbaar is |
|---|---|
| TL-1 | De plaat noemt contract `100042-1` en de sprong van 0,6 naar 1,0 als rode draad. |
| TL-2 | De bouwblokken staan in de volgorde waarin de wijziging erlangs komt. |
| DP-1 | Goud toont één versie met fte 0,6. |
| DP-2 | De uitvoer meldt fte 1,0 op contract `100042-1`. |
| DP-3 | Het run-id van de geslaagde run is het spoor voor SB-2, SB-3, SB-4 en ML-2. |
| DP-4 | Brons en zilver tonen twee versies, en goud sluit de oude versie af. |
| DP-5 | Contract `100042-1` staat niet in quarantaine, en drie andere contracten wel. |
| DP-6 | `TEC-ICT`, `TEC` en `DH` hebben elk 0,4 fte meer. Het rapport toont dat als "Verschil FTE". |
| GW-1 | De specificatie toont `GET /persons`, de aanroep waarmee GW-3 de wijziging opvraagt. |
| GW-2 | Dezelfde aanroep zonder abonnement geeft de wijziging niet vrij. |
| GW-3 | `changed_since` geeft precies medewerker `100042`, met fte 1,0. |
| GW-4 | Versie 1 geeft dezelfde medewerker, met de headers van een uitgefaseerde versie. |
| SB-1 | Het CDC-event van contract `100042-1` heeft `_cdc_op` `u` en fte 1,0. |
| SB-2 | Drie logregels dragen het run-id van DP-3. `max_modified_at` van `gold/hr_employee` is het tijdstip van DP-2. |
| SB-3 | Het bericht op de dead-letter-topic draagt het run-id van DP-3 (ontwerp #98). |
| SB-4 | De CSV met het run-id van DP-3 in de naam bevat medewerker `100042` met fte 1,0 (ontwerp #98). |
| ML-1 | De lineage toont de weg die de wijziging nam, met de laatste run. |
| ML-2 | De runlijst toont de run van DP-3. Het dashboard toont de aanroepen waarmee GW-3 en GW-4 de wijziging opvroegen. |

Marquez toont geen rijen en ook niet het run-id van Dagster.
De bridge leidt per asset een eigen run-UUID af.
De presentator zegt bij ML-1 dus "langs deze weg".
Voor het run-id verwijst de presentator naar ML-2.

SB-1 volgt een tweede weg uit dezelfde bronwijziging.
CDC stopt nu in zilver, en goud leest de keten op `mutatiedatum`.
De presentator zegt dat hardop, zodat niemand denkt dat de API op CDC draait.

## Voorbereiding

Volgt.

## De stappen

Volgt.

## Reset

Volgt.

## Bouwblokken per usecase

Volgt.

## Formulier voor de uitkomst

Volgt.
