# Ontwerp: SOAP/XML-koppeling in Camel met CXF, WS-Security en XSLT (#103)

Issue: #103 (D7, milestone Pad D).
Basis: `origin/main` op `5c16275`.
Bijgewerkt op `2e44374`, na de spike van #95 en de merge van #102 (§14).

Elke bewering heeft een bron.
"Code" verwijst naar een bestand met regelnummer, "docs" naar een link of een spec en "gemeten" naar een controle op 2026-12-22.
Een spec die nog niet op `main` staat, heet "concept".

## 1. Doel en afbakening

Veel bestaande koppelingen op een service bus zijn SOAP/XML-diensten met WS-Security.
Pad D laat zien dat Camel zo'n koppeling bouwt en het bericht in het canonieke model op Kafka zet (docs, #103 en milestone Pad D).

Een synthetische SOAP-dienst stuurt een ondertekende contractmutatie naar Camel.
Camel ontvangt het bericht met CXF, controleert de WS-Security-handtekening, valideert tegen de XSD en zet het met XSLT om naar het canonieke model.
Daarna publiceert Camel het als CloudEvent op Kafka.
Een afgekeurd bericht gaat met de reden naar een dead-letter-topic.

De maintainer besliste op 2026-12-22 twee punten in de brainstorm voor dit issue.

1. Het bericht is een contractmutatie, zoals de fte-mutatie van contract `100042-1`. Het issue noemt een salarismutatie als voorbeeld, maar de demo laadt geen salaris (docs, `docs/reference/hr-model.md:383`).
2. CXF controleert de handtekening met de standaard `WSS4JInInterceptor`, en een eigen fault-interceptor zet elk afgekeurd bericht op de dead-letter-topic (aanpak A in §4).

De bouw begint pas als drie andere issues op `main` staan *(eigen keuze na builder-check)*.
GitHub registreert #95 al als blokkade van #103.

- #30 levert `kafka`, `kafka-init`, `hhs-kafka-init.sh`, de principal `admin` en het recept `hhs-kafka` (docs, #30-spec `:412-428`, `:497-500`).
- #102 levert `docker-compose.pad-d.yml`, de recepten `pad-d-up` en `pad-d-down`, en de Beelink-lijst die de overlay laadt (docs, concept #102-spec `:106-112`).
- #95 levert de notitie met de afspraken uit §14.

Stand op `2e44374`: #95 en #102 zijn af, en #30 is nog open.
`kafka`, `kafka-init`, `hhs-kafka-init.sh` en de principal `admin` staan al op `main` (code, `deploy/docker/docker-compose.hhs.yml:76-144`, `deploy/docker/hhs-kafka-init.sh:1-40`).
De overlay en de recepten van pad D staan op `main` (code, `deploy/docker/docker-compose.pad-d.yml:1-194`, `Justfile:181-189`, `Justfile:30`).
Het recept `hhs-kafka` bestond op `2e44374` nog niet (gemeten, `grep -n hhs-kafka Justfile` gaf geen recept).
Daarna bracht #30 het recept `hhs-kafka <actie> <dienst>` op `main` (PR #175).
Bij de merge met `main` vervalt daarom het eigen recept van #103, en T9 gebruikt `hhs-kafka stop kafka` en `hhs-kafka start kafka` (§13) *(afwijking na de merge met `main`)*.

#103 bouwt de rest van die infrastructuur niet zelf, en voegt alleen zijn eigen diensten, topics, principal, secrets en dat recept toe.

Buiten dit issue vallen de levering van het canonieke event aan Bronze, een replay van de dead-letter-topic, TLS, de API-gateway vóór het SOAP-endpoint, Kubernetes en productie.
De integratielaag leest geen Bronze en schrijft niets in het lakehouse (docs, milestone Pad D, No-Gos).

## 2. Wat er al is

- Goud is het canonieke model (docs, `docs/reference/hr-model.md:292`). Een contract staat in `gold.hr_contract` (docs, `hr-model.md:85-111`).
- Het ODCS-contract van `gold.hr_contract` noemt de kolommen, hun typen en de waarden van `contract_type` (code, `projects/hhs-hr/contracts/hr_contract.yaml:30-138`).
- De bron kent `contracttype` met de waarden `V`, `T`, `vast` en `tijdelijk`, en zilver maakt daar `permanent` of `temporary_fixed` van (docs, `hr-model.md:98`).
- Een fte ligt tussen 0 (exclusief) en 1,2 (inclusief) (docs, `hr-model.md:99`). Een contract-id heeft de vorm `<employee_id>-<volgnummer>` (docs, `hr-model.md:94`). Een lege kostenplaats betekent de kostenplaats van de eenheid (docs, `hr-model.md:97`).
- De demomutatie zet contract `100042-1` van 0,6 op 1,0 fte (code, `projects/hhs-hr/src/seed/generate.py:13`, `projects/hhs-hr/src/seed/source.py:94-110`). Het contract is vast, start op 1 september 2019, heeft geen einddatum en heeft de kostenplaats `4110` van `TEC-ICT` (code, `generate.py:28`, `:67` en `:219`).
- De BIV van `gold.hr_contract` is l·m·m (docs, `hr-model.md:328`).
- Het HR-gold-model noemt de CloudEvent `hr.gold.<entiteit>.updated`, die bij de stretch S1 hoort (docs, `hr-model.md:331`).
- #30 legt het CloudEvent-formaat vast, namelijk binary mode met `ce_`-headers en een JSON-value (docs, `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md:103-165`). Het event van #30 bevat geen persoonsgegevens (docs, idem `:161-165`).
- #30 laat afnemers zelf ontdubbelen op `ce_id`, omdat Kafka niet ontdubbelt over producers heen (docs, idem `:345-356`).
- #30 draait Kafka 4.4.0 met SASL/PLAIN, `StandardAuthorizer` en een init-script voor topics en ACL's (docs, idem `:175-252`, `:364-428`). Camel krijgt volgens #30 een eigen principal in dat script (docs, idem `:580`).
- Spike #95 bevestigt Camel Main 4.22.3 met de YAML DSL, en een dead-letter-topic met het achtervoegsel `.dlt` (docs, `docs/research/2026-12-22-camel-kafka-spike.md:15-26` en `:33`). De code staat in `spikes/camel-kafka/camel/` (code, `pom.xml:15-33`, `Dockerfile:1-12`).
- #102 maakt de overlay `deploy/docker/docker-compose.pad-d.yml` voor pad D (code, `deploy/docker/docker-compose.pad-d.yml:1-8`).
- De JAAS-regel van de listener `INTERNAL` noemt `admin`, `cdc-connect` en `cdc-reader` (code, `deploy/docker/docker-compose.hhs.yml:97-102`).
- Het init-script heeft de functies `topic` en `acl` (code, `deploy/docker/hhs-kafka-init.sh:16-22`). Het topic `srdp.gold.materialized` van #30 staat nog niet in het script (code, idem `:24-38`).
- `beelink-run` laat alleen recepten met het prefix `hhs-` toe (code, `scripts/beelink_stack.py:785`).
- `tests/deploy/test_pinning.py` eist een digest op elke `FROM` in elke `Dockerfile` (code, `tests/deploy/test_pinning.py:53-56`) en op elke image in `deploy/docker/docker-compose*.yml` (code, idem `:71`).

## 3. Overzicht

```text
soap-stub (CXF-client, tekent met WSS4J)
  -> HTTP POST, SOAP 1.1
camel: CXF-endpoint /soap/contractmutatie (PAYLOAD)
  in-interceptors:  RawRequestCapture -> WSS4JInInterceptor -> DefaultCryptoCoverageChecker
  route:            validator (XSD) -> xslt-saxon (XSLT 3.0 naar JSON) -> ce_-headers -> kafka
  -> Kafka, topic srdp.hr.contract.changed
fout:
  out-fault-interceptor DeadLetterFaultInterceptor
  -> Kafka, topic srdp.hr.contract.changed.dlt, met dlt_reason
  -> SOAP-fault naar de afzender
```

| Onderdeel | Plaats |
|---|---|
| Maven-parent met de Camel-BOM | `integration/pom.xml` |
| WSDL en XSD | `integration/soap-contract/src/main/resources/wsdl/` |
| Camel-applicatie | `integration/camel/` |
| Route | `integration/camel/src/main/resources/routes/soap-contractmutatie.camel.yaml` |
| XSLT | `integration/camel/src/main/resources/xslt/contractmutatie-to-canonical.xsl` |
| Endpoint, interceptors en redenen | `integration/camel/src/main/java/` |
| Synthetische afzender | `integration/soap-stub/` |
| Diensten en volumes | `deploy/docker/docker-compose.pad-d.yml` |
| Topics en ACL's | het init-script van #30, `deploy/docker/hhs-kafka-init.sh` |
| Secrets | `deploy/secrets.toml` en `deploy/docker/.env.example` |
| Integratietest | `tests/integration/test_soap_contractmutatie.py` |
| Demo | `docs/demo/soap-contractmutatie.md` |

`integration/` is een nieuwe map op de root, omdat Camel geen Dagster-project is en geen SRDP-platformcode *(eigen keuze)*.
UC3 (#98) kan zijn routes in `integration/camel/` zetten.
De WSDL en de XSD staan in een eigen module, omdat de afzender en Camel ze allebei gebruiken.

## 4. Aanpakken

| Aanpak | Wat | Gekozen? |
|---|---|---|
| A | `WSS4JInInterceptor` controleert de handtekening vóór de route. Een eigen out-fault-interceptor zet elk afgekeurd bericht op de dead-letter-topic. | Ja, door de maintainer op 2026-12-22. |
| B | Het endpoint draait in `RAW`-modus zonder security-interceptor. De route valideert eerst de XSD, en een eigen bean roept `WSSecurityEngine` aan. | Nee. We zouden de security-afhandeling zelf schrijven, zoals vertrouwen, timestamp en welke delen getekend zijn. Dat is foutgevoeliger en minder representatief voor een service bus. |
| C | Alleen een SOAP-fault, zonder dead-letter-topic. | Nee. Het issue eist de reden op de dead-letter-topic. |

Bij A wordt de handtekening vóór de XSD gecontroleerd.
Een bericht met beide fouten krijgt dus de reden van de handtekening.
Dat is ook de veilige volgorde, omdat de route alleen inhoud van een vertrouwde afzender verwerkt.

De zorg over twee foutpaden bij A vervalt.
Een fout in de route komt als CXF-fault in dezelfde out-fault-keten als een fout van de interceptor (§7.3).
Er is dus één plek die de dead-letter-topic schrijft.

## 5. Het canonieke model

### 5.1 Vorm

Het canonieke model is `gold.hr_contract`, en de spec definieert het niet opnieuw (§1).
Het event draagt de volledige stand van één contract na de mutatie, met de kolomnamen en de typen van het ODCS-contract (code, `hr_contract.yaml:30-138`).

| Veld | Type | Leeg toegestaan | Bron in het SOAP-bericht |
|---|---|---|---|
| `contract_id` | string | nee | `ContractId` |
| `employee_id` | string | nee | `Personeelsnummer` |
| `org_unit_id` | string | nee | `Afdeling` |
| `cost_centre_code` | string | ja, dan geldt de kostenplaats van de eenheid | `Kostenplaats` |
| `contract_type` | `permanent` of `temporary_fixed` | nee | `Contracttype`, omgezet zoals zilver dat doet |
| `fte` | number | nee | `Fte` |
| `start_date` | date (ISO 8601) | nee | `Startdatum` |
| `end_date` | date (ISO 8601) | ja | `Einddatum` |
| `modified_at` | timestamp in UTC (ISO 8601) | nee | `Mutatiedatum` |

Het event bevat geen `fte_total`, `employer_id` of `employer_name`.
Goud leidt die af of vult ze met een vaste waarde (docs, `hr-model.md:100-101`).
Het event bevat ook geen `valid_from`, `valid_to` of `is_current`, want dat is de SCD2-historie van goud (docs, `hr-model.md:104`).
De integratielaag vertaalt alleen en zoekt niets op.

```json
{
  "contract_id": "100042-1",
  "employee_id": "100042",
  "org_unit_id": "TEC-ICT",
  "cost_centre_code": "4110",
  "contract_type": "permanent",
  "fte": 1.0,
  "start_date": "2019-09-01",
  "end_date": null,
  "modified_at": "2027-01-04T09:15:00Z"
}
```

Dit voorbeeld volgt de demomutatie en de seed (§2), met een verzonnen tijdstip.
`cost_centre_code` is `null` als het SOAP-bericht geen `Kostenplaats` heeft.

### 5.2 CloudEvent

Het event volgt dezelfde Kafka-binding als #30, in binary mode (docs, #30-spec `:105-106`).

| Header | Waarde | Reden |
|---|---|---|
| `ce_specversion` | `1.0` | Zoals #30. |
| `ce_id` | `BerichtId` uit het SOAP-bericht, een UUID | Een afzender die opnieuw verstuurt, houdt het id. Een afnemer ontdubbelt dan op `ce_id`, zoals bij #30 (docs, #30-spec `:345-356`). |
| `ce_source` | `/srdp/integration/soap/contractmutatie` | Het endpoint dat het event maakte. |
| `ce_type` | `srdp.hr.contract.changed` | Prefix `srdp.` zoals #30 (docs, #30-spec `:139`). |
| `ce_time` | `Mutatiedatum` in UTC | Het tijdstip van de wijziging in de bron. Het tijdstip van publiceren staat al in de timestamp van het Kafka-bericht. |
| `ce_subject` | `contract_id` | Een afnemer filtert op het contract zonder de value te lezen. |
| `content-type` | `application/json` | Zoals #30. |

Het type is geen `hr.gold.contract.updated` (§2).
Dat type meldt een wijziging die goud al heeft verwerkt.
Dit event komt van buiten en is nog niet door brons, zilver en goud gegaan.

Het event bevat persoonsgegevens, namelijk het personeelsnummer en de contractgegevens.
Het event van #30 doet dat bewust niet.
Hier kan het niet anders, omdat het SOAP-bericht de enige bron van de mutatie is.
De ACL's beperken wie het topic leest (§8.2), en de demo gebruikt alleen fictieve data.

### 5.3 XSLT

De XSLT is versie 3.0 en draait in `camel-xslt-saxon` met Saxon-HE (§9).
Ze maakt direct JSON met `xsl:output method="json"` en een XPath-map.
De mapping van `Contracttype` volgt zilver: `V` en `vast` worden `permanent`, en `T` en `tijdelijk` worden `temporary_fixed` (docs, `hr-model.md:98`).
`Mutatiedatum` wordt omgerekend naar UTC met `adjust-dateTime-to-timezone`.
Een leeg optioneel element wordt JSON `null`.

Of Saxon via JAXP JSON serialiseert in `camel-xslt-saxon`, is niet gemeten.
Lukt dat niet, dan bouwt de XSLT XML in de vorm van de `fn:xml-to-json`-vocabulaire en roept ze die functie aan.

## 6. De synthetische SOAP-dienst

### 6.1 WSDL

De dienst is document/literal wrapped, SOAP 1.1 over HTTP *(eigen keuze)*.
SOAP 1.1 is de gangbare versie bij bestaande koppelingen, en CXF geeft bij 1.1 de WSS4J-foutcode als fault code door (code, `WSS4JUtils.java:242-243` in CXF 4.2.3).

| Onderdeel | Waarde |
|---|---|
| Namespace | `urn:demo-hogeschool:hr:contractmutatie:v1` |
| Service en port | `ContractmutatieService`, `ContractmutatiePort` |
| Operatie | `MeldContractmutatie` |
| Verzoek | `ContractmutatieVerzoek` |
| Antwoord | `ContractmutatieBevestiging`, met `BerichtId` en `Status` (`ontvangen`) |
| Adres | `http://camel:8080/soap/contractmutatie` |

De namespace is een `urn:` met de fictieve instelling, omdat de demo geen eigen domein heeft (docs, #30-spec `:139`).

### 6.2 XSD

`ContractmutatieVerzoek` volgt de kolommen van de bron `CONTRACT` (docs, `hr-model.md:391-395`).

| Element | Type en regel | Verplicht |
|---|---|---|
| `BerichtId` | UUID, patroon `[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}` | ja |
| `ContractId` | patroon `[0-9]{6}-[0-9]+` | ja |
| `Personeelsnummer` | patroon `[0-9]{6}` | ja |
| `Afdeling` | string, 1 tot 32 tekens | ja |
| `Kostenplaats` | patroon `[0-9]{4}` | nee |
| `Contracttype` | enumeratie `V`, `T`, `vast`, `tijdelijk` | ja |
| `Fte` | `xs:decimal`, groter dan 0 en hooguit 1,2, twee decimalen | ja |
| `Startdatum` | `xs:date` | ja |
| `Einddatum` | `xs:date` | nee |
| `Mutatiedatum` | `xs:dateTime` met verplichte tijdzone (`explicitTimestamp="required"` kan pas in XSD 1.1, dus een patroon dat op `Z` of `[+-]hh:mm` eindigt) | ja |

De XSD is versie 1.0, omdat de JAXP-validator van de JDK geen XSD 1.1 kent *(niet gemeten)*.
Twee regels uit zilver passen daarom niet in de XSD, namelijk een einddatum vóór de startdatum en een tijdelijk contract zonder einddatum (docs, `hr-model.md:231`).
Verwijzingen naar personen, eenheden en kostenplaatsen controleert de integratielaag ook niet, omdat ze Bronze niet leest (§1).
Die regels blijven bij zilver, waar het event later landt.

### 6.3 De afzender

`soap-stub` is een Java-client uit dezelfde Maven-build als Camel *(eigen keuze in de brainstorm, niet tegengesproken)*.
Hij bouwt het SOAP-verzoek met de DOM-API van WSS4J (`WSSecHeader`, `WSSecTimestamp`, `WSSecSignature`) en verstuurt het met `java.net.http.HttpClient` *(afwijking, besloten in het plan)*.
Zo tekent dezelfde WSS4J als bij Camel, en vragen de gevallen `tampered`, `body-not-signed`, `expired` en `doctype` geen eigen CXF-interceptors.
Python `zeep` zou native `xmlsec` vragen in de image op `dhi.io/python`.
De afzender tekent met RSA-SHA256 over de SOAP-body en een `Timestamp`, met een `BinarySecurityToken` met het certificaat.

De afzender is een eenmalig commando: `send <geval>`.
Het geval kiest het bericht uit §10.
De afzender schrijft eerst `bericht_id=<uuid>` naar stdout.
Daarna schrijft hij per verzoek één regel `status=<http-status> fault=<faultcode|->`, zonder de inhoud van het bericht.
Zonder SOAP-antwoord is die regel `status=- fault=-`.
De exitcode is 0 bij een bevestiging, 2 bij een fault met de code `Client` of een WS-Security-code, 3 bij een fault met de code `Server`, en 4 bij een transportfout zonder SOAP-antwoord, zoals een timeout *(eigen keuze na spec-review, r1-f2)*.
Bij een fout in het gebruik, de instellingen of de keystore stopt de afzender met exitcode 1, vóór hij iets verstuurt.
Bij meer verzoeken, zoals bij `resend`, is de exitcode de hoogste van alle verzoeken.
De verbindings- en antwoordtimeout van de `HttpClient` is 30 seconde (code, `SendCommand.java:31`).

## 7. Camel

### 7.1 Runtime en afhankelijkheden

De runtime is Camel Main 4.22.3 met de YAML DSL, zoals spike #95 (§2).
Wijkt de uitkomst van #95 af, dan volgt dit ontwerp de spike (§14).

| Artefact | Rol |
|---|---|
| `camel-main`, `camel-yaml-dsl` | runtime en routes |
| `camel-cxf-soap` | het SOAP-endpoint |
| `cxf-rt-ws-security` | WS-Security. Sinds Camel 4.21 is dit optioneel en moet het er expliciet in (docs, [upgrade-gids 4.21](https://github.com/apache/camel/blob/camel-4.23.0/docs/user-manual/modules/ROOT/pages/camel-4x-upgrade-guide-4_21.adoc)). |
| `cxf-rt-transports-http-jetty` | de HTTP-server. Een losse Java-applicatie heeft Jetty of Undertow nodig (docs, [CXF-component, HTTP Transport](https://github.com/apache/camel/blob/camel-4.23.0/catalog/camel-catalog/src/generated/resources/org/apache/camel/catalog/docs/cxf-component.adoc)). |
| `camel-validator` | XSD-validatie |
| `camel-xslt-saxon` | XSLT 3.0 |
| `camel-xpath` | `BerichtId` lezen voor de headers |
| `camel-kafka` | publiceren |

De versies staan in §9.

### 7.2 Endpoint en interceptors

Een configuratieklasse met `@BindToRegistry` maakt de `CxfEndpoint` en de interceptors (docs, [Camel Main](https://github.com/apache/camel/blob/camel-4.23.0/catalog/camel-catalog/src/generated/resources/org/apache/camel/catalog/docs/main.adoc)) *(eigen keuze)*.
De route verwijst ernaar met `cxf:bean:contractmutatieEndpoint`.
Interceptorlijsten in de `beans`-syntax van de YAML DSL zijn mogelijk, maar Java is hier leesbaarder en testbaar.

Het endpoint gebruikt `dataFormat=PAYLOAD`.
In `RAW`-modus verwijdert CXF een deel van de interceptors en is er geen SOAP-verwerking (docs, CXF-component, "Descriptions of the data formats" en "SOAP headers are not available in RAW mode").

De in-keten heeft drie interceptors.

1. `RawRequestCaptureInterceptor` in de fase `RECEIVE` leest met `readNBytes` hoogstens de grens plus één byte in een `byte[]`, bewaart die bytes op de CXF-exchange en zet een `ByteArrayInputStream` terug. Een verzoek boven 256 KiB weigert hij met de reden `message_too_large`, zonder de rest van het verzoek te lezen *(eigen keuze)*.
2. `WSS4JInInterceptor` met `action=Timestamp Signature` en `signatureVerificationPropRefId`, dat naar Merlin-properties met de truststore wijst (docs, `ConfigurationConstants.java:74`, `:92` en `:322` in WSS4J 4.0.1; `Merlin.java:82`). `timeToLive` en `futureTimeToLive` houden de standaard van 300 en 60 seconde (docs, `ConfigurationConstants.java:918-936`).
3. `DefaultCryptoCoverageChecker` eist dat de SOAP-body en de `Timestamp` getekend zijn (code, `DefaultCryptoCoverageChecker.java:29-69` in CXF 4.2.3). Zonder deze controle is een bericht met een geldige handtekening over een ander element ook geldig. CXF noemt dat signature wrapping (docs, [CXF THREAT_MODEL.md](https://github.com/apache/cxf/blob/main/THREAT_MODEL.md), §9 en §11).

De afzender krijgt de veilige foutmelding van WSS4J, omdat `ws-security.return.security.error` op de standaard `false` blijft (code, `WSS4JUtils.java:232-240` in CXF 4.2.3).
De SOAP-fault houdt de `WSSecurityException` wel als oorzaak (idem `:243-245`).
Daaruit leest de out-fault-interceptor de echte reden.

De timestamp-cache van WSS4J staat aan.
`cxf-rt-ws-security` 4.2.3 heeft ehcache als compile-afhankelijkheid (code, `cxf-rt-ws-security-4.2.3.pom:95-100`).
CXF kiest dan `CXFEHCacheReplayCache`, met een diskstore in een nieuwe tijdelijke map (code, `WSS4JUtils.java:142-155` in CXF 4.2.3) *(eigen keuze na spec-review, r1-f6)*.
Met `read_only` komt die map in de tmpfs op `/tmp` (§12.1), dus de cache telt mee in het geheugen van AC6.
Een herhaald bericht met dezelfde getekende timestamp wordt geweigerd zolang Camel draait.
Na een herstart is de cache leeg, en dan begrenst alleen de TTL van 300 seconde een herhaling.

### 7.3 Route

`soap-contractmutatie` leest van `cxf:bean:contractmutatieEndpoint`.

1. Zet het body om naar een string met het `ContractmutatieVerzoek`-element.
2. Valideer met `validator:wsdl/contractmutatie.xsd`.
3. Lees `BerichtId`, `ContractId` en `Mutatiedatum` met XPath in exchange-properties, en niet in headers.
4. Zet het bericht om met `xslt-saxon:xslt/contractmutatie-to-canonical.xsl`.
5. Verwijder alle headers met `removeHeaders: "*"`. Zet daarna alleen de zeven headers uit §5.2 en `CamelKafkaKey`, en publiceer naar `kafka:srdp.hr.contract.changed` met `contract_id` als key.
6. Geef `ContractmutatieBevestiging` met `BerichtId` en `Status` `ontvangen` terug.

Stap 5 verwijdert de headers, omdat de CXF-consumer de HTTP-headers en `SOAPAction` als Camel-headers doorgeeft, en `camel-kafka` elke header zonder Camel-prefix meestuurt (review r1-f1, `DefaultCxfBinding.java` in camel-cxf-soap en `KafkaHeaderFilterStrategy.java` in camel-kafka, 4.22.3) *(eigen keuze na spec-review, r1-f1)*.
Zonder die stap krijgt een afnemer de HTTP-metadata van de afzender, en faalt de exacte vergelijking van AC1.

De header voor de key heet in camel-kafka 4.22.3 `CamelKafkaKey` (`KafkaConstants.KEY`), en niet `kafka.KEY` (gemeten in `SoapRouteTest`, code `KafkaConstants.java:31`).
Een header `kafka.KEY` zou camel-kafka filteren en niet als key gebruiken (code, `KafkaHeaderFilterStrategy.java`).
Camel 4.22 zet in de standaard hoofdletterongevoelige headermap de naam `content-type` om naar `Content-Type` (code, `CaseInsensitiveMap.registerKnownKeys` in camel-util 4.22.3, gemeten in `SoapRouteTest`).
Kafka-headers zijn hoofdlettergevoelig, dus het event zou dan `Content-Type` dragen in plaats van `content-type`.
`application.properties` zet daarom `camel.main.case-insensitive-headers=false`.
De route verwijdert alle headers vóór het publiceren en vóór het antwoord, dus geen stap leest een HTTP-header met een andere schrijfwijze.

De route antwoordt pas als Kafka de publicatie bevestigt.
De producer gebruikt `acks=all` en `enable.idempotence=true`, zoals #30 (docs, #30-spec `:312-318`).
Of `camel-kafka` standaard op die bevestiging wacht, controleert de bouwer.

Beide producers, voor het event en voor de dead-letter-topic, krijgen een begrensde wachttijd *(eigen keuze na spec-review, r1-f2)*.

| Instelling | Waarde | Standaard |
|---|---|---|
| `maxBlockMs` | 5000 | 60000 |
| `requestTimeoutMs` | 5000 | 30000 |
| `deliveryTimeoutMs` | 10000 | 120000 |
| `lingerMs` | 0 | 0 |

De standaarden komen uit de review (r1-f2, `KafkaConfiguration.java:223` en `:235` in camel-kafka 4.22.3).
Kafka eist dat `deliveryTimeoutMs` minstens `lingerMs` plus `requestTimeoutMs` is.
#30 begrenst elke publicatie om dezelfde reden met `message.timeout.ms=8000` (docs, #30-spec `:315`).
Met de standaarden zou de route bij een gestopte broker tot 120 seconde wachten, en de afzender na 60 seconde een timeout krijgen in plaats van een fault.
Met deze waarden krijgt de afzender in T9 binnen ongeveer 10 seconde een `Server`-fault, ruim onder de timeout van 30 seconde van zijn `HttpClient` (§6.3).
Bij een onbereikbare broker duurt ook de poging om de dead-letter-topic te schrijven hooguit ongeveer 10 seconde.

Bij een fout gooit de route een `SoapFault` met een vaste melding en de oorzaak.
Een XSD-fout krijgt de code `Client` en de melding `Bericht voldoet niet aan het schema`.
Een fout in de XSLT krijgt de code `Server`.
Een Kafka-fout krijgt de code `Server` en de melding `Bericht niet verwerkt, probeer het opnieuw`.
Camel 4.22 zou anders de melding van een onverwachte exception als `faultstring` teruggeven.
Pas vanaf 4.23 verbergt `muteException` die melding standaard (docs, [upgrade-gids 4.23](https://github.com/apache/camel/blob/camel-4.23.0/docs/user-manual/modules/ROOT/pages/camel-4x-upgrade-guide-4_23.adoc)).

### 7.4 Dead-letter-topic en redenen

`DeadLetterFaultInterceptor` staat in de out-fault-keten van het endpoint.
Hij leest de exception van de fault, bepaalt de reden met de tabel hieronder en stuurt het opgeslagen ruwe verzoek met een `ProducerTemplate` naar `direct:soap-dead-letter`.
Die route publiceert naar `srdp.hr.contract.changed.dlt`.
Dit is de enige plek die de dead-letter-topic schrijft (§4).

De interceptor kijkt eerst of de oorzaakketen een `org.apache.kafka.common.KafkaException` bevat *(eigen keuze na spec-review, r1-f4)*.
Dan schrijft hij geen record (zie hieronder).
Anders kiest hij de eerste rij die past.

| Reden (`dlt_reason`) | `dlt_stage` | Oorzaak | Fault code naar de afzender |
|---|---|---|---|
| `message_too_large` | `transport` | §7.2 | `Client` |
| `signature_invalid` | `security` | `WSSecurityException` met `FAILED_CHECK`, zoals een gewijzigde body na het tekenen | WSS4J-code (veilig) |
| `certificate_untrusted` | `security` | `FAILED_AUTHENTICATION`, of `FAILURE` met msgID `certpath` (een sleutel buiten de truststore met dezelfde DN als de vertrouwde, gemeten in WSS4J 4.0.1), zoals een certificaat buiten de truststore | WSS4J-code (veilig) |
| `timestamp_expired` | `security` | `MESSAGE_EXPIRED` | WSS4J-code (veilig) |
| `security_header_invalid` | `security` | `INVALID_SECURITY`, `INVALID_SECURITY_TOKEN`, `SECURITY_TOKEN_UNAVAILABLE` of `UNSUPPORTED_ALGORITHM`, zoals een bericht zonder `Security`-header, een herhaalde timestamp of een handtekening met SHA-1 (§14.3) | WSS4J-code (veilig) |
| `security_error` | `security` | elke andere `WSSecurityException` | WSS4J-code (veilig) |
| `signature_coverage` | `security` | een `SoapFault` van `CryptoCoverageChecker`, zonder `WSSecurityException` als oorzaak | `Client` |
| `xsd_invalid` | `validation` | `org.apache.camel.ValidationException` als oorzaak | `Client` |
| `transform_failed` | `transform` | `javax.xml.transform.TransformerException` of een andere fout in de route na de validatie | `Server` |
| `soap_invalid` | `transport` | elke andere fault vóór de route, zoals XML die niet parst of een `DOCTYPE` | `Client` |

De foutcodes komen uit `WSSecurityException.ErrorCode` in WSS4J 4.0.1 (code, `WSSecurityException.java:104-116`).
`SoapRouteTest` heeft de code van elk geval gemeten via CXF 4.2.3, en elk geval valt in de verwachte rij.

| Geval | Gemeten oorzaak | Reden |
|---|---|---|
| T2 `xsd-invalid` | `SchemaValidationException` in de route | `xsd_invalid` |
| T3 `tampered` | `FAILED_CHECK` | `signature_invalid` |
| T4 `untrusted` | `FAILURE` met msgID `certpath` | `certificate_untrusted` |
| T5 `unsigned` | `INVALID_SECURITY` | `security_header_invalid` |
| T6 `body-not-signed` | buitenste `SoapFault` van `CryptoCoverageChecker`, zonder oorzaak | `signature_coverage` |
| T7 `expired` | `MESSAGE_EXPIRED` met msgID `invalidTimestamp` | `timestamp_expired` |
| T10 `doctype` | `SoapFault` "Received event DTD", zonder `WSSecurityException` | `soap_invalid` |
| SHA-1 (§14.3) | `INVALID_SECURITY` van `AlgorithmSuiteValidator` | `security_header_invalid` |

Een Kafka-fout bij het publiceren geeft geen record op de dead-letter-topic.
Het bericht is goed, en Kafka is waarschijnlijk ook voor de dead-letter-topic onbereikbaar.
De afzender krijgt een `Server`-fault en verstuurt opnieuw met hetzelfde `BerichtId` en een nieuwe timestamp.
Lukt het schrijven naar de dead-letter-topic niet, dan logt de interceptor één regel met de reden en het `BerichtId`, en krijgt de afzender toch zijn fault.

Een record op de dead-letter-topic ziet er zo uit *(eigen keuze, afgestemd op spike #95 in §14.1)*.

| Deel | Inhoud |
|---|---|
| Key | leeg |
| Value | het ruwe SOAP-verzoek zoals ontvangen, als bytes |
| `content-type` | `text/xml; charset=utf-8` |
| `dlt_reason` | de reden uit de tabel |
| `dlt_detail` | de melding van de exception, hooguit 1.000 tekens |
| `dlt_stage` | de stage uit de tabel |
| `dlt_time` | tijdstip van afkeuren in UTC |
| `dlt_source` | `/srdp/integration/soap/contractmutatie` |

Het record heeft geen `ce_`-headers, omdat er nog geen geldig event is.
Een replay is er niet.
Een afgekeurd bericht is blijvend fout, en de afzender herstelt het en verstuurt het opnieuw.

Logregels bevatten de reden en het `BerichtId` als dat te lezen is, en nooit de inhoud van het bericht.

## 8. Kafka

### 8.1 Topics

Het init-script van #30 maakt twee topics aan, met dezelfde instellingen als `srdp.gold.materialized` behalve de naam (docs, #30-spec `:87-97`).
Dat topic staat nog niet op `main` (§2), dus het script zet de waarden zelf: `retention.ms=604800000` en `retention.bytes=67108864`.

| Topic | Partities | Key | Retentie |
|---|---|---|---|
| `srdp.hr.contract.changed` | 1 | `contract_id` | 7 dagen, 64 MiB |
| `srdp.hr.contract.changed.dlt` | 1 | leeg | 7 dagen, 64 MiB |

De naam gebruikt alleen punten, omdat punt en underscore botsen in Kafka-metrieken (docs, #30-spec `:101`).
De key houdt de volgorde per contract, ook als er later partities bij komen.

### 8.2 Principal en ACL's

| Principal | Gebruikt door | Rechten |
|---|---|---|
| `camel-soap` | `camel` | `Write` en `Describe` op beide topics |

Een idempotente producer heeft met alleen `Write` en `Describe` genoeg (docs, #30-spec `:384`).
Geen andere principal krijgt `Read` op deze topics.
De integratietest leest als `admin` (§11).
Een afnemer, zoals een landing in Bronze, krijgt zijn eigen principal in zijn eigen issue.

De JAAS-config van de listener `INTERNAL` staat in één variabele van `kafka` (docs, #30-spec `:232`).
Op `main` noemt die regel `admin`, `cdc-connect` en `cdc-reader` (code, `deploy/docker/docker-compose.hhs.yml:97-102`).
De bouwer voegt `user_camel-soap` toe aan die regel *(eigen keuze na builder-check)*.
Er komt geen tweede overlay die de variabele opnieuw vervangt, omdat twee overrides elkaars principals zouden wissen.

## 9. Versies

| Onderdeel | Versie | Bron |
|---|---|---|
| Camel | 4.22.3 (LTS 4.22) | gemeten, `maven-metadata.xml` van `camel-main` op Maven Central |
| CXF | 4.2.3 | gemeten, `cxf-version` in `camel-parent-4.22.3.pom` |
| WSS4J | 4.0.1 | gemeten, `cxf.jakarta.wss4j.version` in `cxf-parent-4.2.3.pom` |
| Saxon-HE | 13.0 | gemeten, `saxon-version` in `camel-parent-4.22.3.pom` |
| Kafka-client | 4.3.2 | gemeten, `kafka-version` in `camel-parent-4.22.3.pom` |
| Kafka-broker | 4.4.0 | docs, #30-spec `:179` |
| Build-image | `dhi.io/maven:3-jdk21-dev@sha256:f522690942da16482bf52f2deeacd09004a75add44b6e9e12c6a86a357c5b9a2` | code, `spikes/camel-kafka/camel/Dockerfile:2`, gemeten in spike #95 |
| Runtime-image | `dhi.io/eclipse-temurin:21@sha256:940d52bfd2320ff4c8e4c1281e929afdb7640f15a8851c4ec65047c011aacaa9` | code, idem `:9`, gemeten in spike #95 (Temurin 21.0.13.1) |

Beide images zijn dezelfde als in spike #95, op dezelfde digest.
De spike bouwde ze op de Beelink (docs, `docs/research/2026-12-22-camel-kafka-spike.md:22-23`).
De eerdere keuze voor de tag `3-jdk21-alpine-dev` vervalt, omdat die image op de Beelink niet gemeten is.
De PR noemt de versies van Camel en CXF (AC3 van #103).

## 10. Testgevallen

De afzender kent één geval per rij.
Elke aanroep maakt een nieuw willekeurig `BerichtId`.
Alleen `resend` stuurt in één aanroep twee keer hetzelfde bericht, met hetzelfde `BerichtId` en elk een nieuwe timestamp *(eigen keuze na spec-review, r1-f5)*.

| Nr | Geval (`send <geval>`) | Verwachting |
|---|---|---|
| T1 | `valid`, de demomutatie van `100042-1` naar 1,0 fte | 1 event op `srdp.hr.contract.changed` met de headers en de value uit §5, 0 op de dead-letter-topic, exitcode 0 |
| T2 | `xsd-invalid`, getekend met `Fte` 1,5 | 0 events, 1 record met `xsd_invalid`, exitcode 2 |
| T3 | `tampered`, `Fte` gewijzigd na het tekenen | 0 events, 1 record met `signature_invalid`, exitcode 2 |
| T4 | `untrusted`, getekend met een sleutel buiten de truststore | 0 events, 1 record met `certificate_untrusted`, exitcode 2 |
| T5 | `unsigned`, zonder `Security`-header | 0 events, 1 record met `security_header_invalid`, exitcode 2 |
| T6 | `body-not-signed`, alleen de `Timestamp` getekend | 0 events, 1 record met `signature_coverage`, exitcode 2 |
| T7 | `expired`, `Timestamp` met `Expires` in het verleden | 0 events, 1 record met `timestamp_expired`, exitcode 2 |
| T8 | `resend`, het bericht van T1 twee keer in één aanroep | 2 events met dezelfde `ce_id` |
| T9 | `valid` terwijl `kafka` gestopt is | 0 events, 0 records, exitcode 3 binnen ongeveer 10 seconde (§7.3). Na het starten van `kafka` geeft `valid` weer een event. |
| T10 | `doctype`, een verzoek met een `DOCTYPE` | 0 events, 1 record met `soap_invalid`, exitcode 2 |

T1 bewijst AC1 van #103.
T2 en T3 bewijzen AC2, met één test per geval.
T4 tot en met T7 en T10 dekken de andere redenen.
T8 laat zien dat ontdubbelen bij de afnemer ligt, zoals bij #30.
T9 stopt en start `kafka` met het recept `hhs-kafka` uit §13, zodat het geval ook op de Beelink via `just beelink-run` werkt.

## 11. Tests

**JUnit in de Maven-build.**
`integration/camel/` heeft tests met `camel-test-main-junit5` voor de XSLT, de XSD, de redenentabel en de route zonder Kafka.
De XSLT-test vergelijkt de JSON voor T1 en voor elke waarde van `Contracttype`.
`mvn verify` draait in de build-stage van de Dockerfile, zodat een rode test de image niet laat bouwen *(eigen keuze)*.

**pytest tegen de stack.**
`tests/integration/test_soap_contractmutatie.py` heeft één testfunctie per geval uit §10.
De module slaat over zonder Docker of zonder `SRDP_PAD_D_SOAP=1`, zodat de commit-gate hem niet draait, zoals spike #95 (docs, concept #95-spec §7).
De test start de afzender met het recept `hhs-soap-send` (§13), op de Beelink via `just beelink-run hhs-soap-send <geval>` *(eigen keuze na spec-review, r1-f7)*.
Hij leest beide topics met `kafka-console-consumer.sh` in de container `kafka`, als `admin`, met `--property print.headers=true`.
Hij leest elk topic vanaf het begin, met een timeout, en houdt alleen de records van het `BerichtId` van het geval over *(afwijking, besloten in het plan)*.
Een event herkent hij aan `ce_id`, een record op de dead-letter-topic aan het `BerichtId` in de value.
Zo is er geen recept voor offsets nodig.
Het admin-wachtwoord komt niet in de uitvoer of in een logregel.

`tests/deploy/` krijgt tests voor de harding van `camel` en `soap-stub`, de afwezigheid van poorten en de digests (§12).
`uv run pytest tests/deploy/test_compose_beelink.py` draait na elke Compose-wijziging (`AGENTS.md`).

Het bewijs voor de acceptatiecriteria komt van de Beelink, met de stack die `just beelink-up` uitrolt *(eigen keuze na builder-check)*.
Daar verandert de test de stack alleen via `just beelink-run hhs-...` (§13).
De pytest-module draait op de Beelink met `SRDP_PAD_D_SOAP=1` en gebruikt dezelfde Compose-bestanden als `beelink_compose_files` (code, `Justfile:30`).
Op de Mac draait dezelfde module tegen `just pad-d-up`.

## 12. Compose, secrets en sleutels

### 12.1 Diensten

`docker-compose.pad-d.yml` (§2) krijgt drie diensten en twee volumes.

| Dienst | Image | Wat |
|---|---|---|
| `soap-keys-init` | de build-image uit §9, op digest | Draait `deploy/docker/soap-keys-init.sh`, dat met `keytool` de sleutels en de truststore maakt als ze nog niet bestaan, en stopt. |
| `camel` | eigen build uit `integration/camel/` | Het endpoint op poort 8080 binnen het netwerk, zonder gepubliceerde poort. |
| `soap-stub` | eigen build uit `integration/soap-stub/` | De afzender, met `profiles: ["tools"]`, zodat `up` hem niet start. |

`soap-keys-init` gebruikt de `-dev`-variant, omdat het script een shell nodig heeft en de runtime-images van dhi.io er geen hebben (code, `docs/security.md:110`; `deploy/docker/docker-compose.yml:517`) *(eigen keuze na spec-review, r1-f3)*.
De build-image is een JDK-image met shell, want de spike draaide er `RUN mvn` in (code, `spikes/camel-kafka/camel/Dockerfile:5-7`). Zo komt er geen nieuwe image bij.
Het script komt als read-only bind-mount binnen, zoals `hhs-kafka-init.sh` bij #30 (docs, #30-spec `:414-422`).
Het draait idempotent, en `restart: on-failure` start het opnieuw na een fout.

Alle drie zitten op het netwerk `db`, waar ook `kafka` zit (docs, #30-spec `:272`).
`camel` krijgt `read_only: true`, een tmpfs op `/tmp`, `cap_drop: [ALL]`, `no-new-privileges:true` en de gebruiker `65532`, zoals de listener van #30 (docs, #30-spec `:463`).
Of Jetty en CXF zo starten, is niet gemeten.
`camel` heeft geen `depends_on` op `kafka` of `soap-keys-init`, zoals de diensten van #30 (docs, #30-spec `:468-472`) *(eigen keuze na spec-review, r1-f3)*.
Een fout in de sleutels laat zo `beelink-up` niet falen.
`camel` krijgt `restart: unless-stopped`.
Camel start ook zonder truststore, want WSS4J laadt de Merlin-crypto pas bij het eerste ondertekende verzoek (code, `integration/camel/src/main/java/nl/hhs/integration/soap/SoapEndpointConfiguration.java:77-94` geeft alleen properties door).
Tot `soap-keys-init` klaar is, wijst `camel` een verzoek daarom af met een SOAP-fault met een reden uit de fase `security`.
Welke reden dat precies is, is niet gemeten.

### 12.2 Sleutels

`soap-keys-init` schrijft twee volumes *(eigen keuze)*.

| Volume | Inhoud | Gemount in |
|---|---|---|
| `soap-sender-keys` | `sender.p12` met de sleutel van de afzender, `untrusted.p12` met een tweede sleutel voor T4 | `soap-stub`, read-only |
| `soap-camel-trust` | `truststore.p12` met alleen het certificaat van `sender.p12` | `camel`, read-only |

`camel` en `soap-stub` lezen de bestanden als `65532`.
Een nieuw named volume krijgt de eigenaar van het mountpunt in de image, of `root` als dat mountpunt niet bestaat (review r1-f3).
Het script zet daarom de eigenaar of de rechten zo dat `65532` de bestanden kan lezen.
`camel` en `soap-keys-init` starten tegelijk, zonder `depends_on`.
Mount `camel` een nieuw `soap-camel-trust` als eerste, dan kan rootless Podman dat volume aan `65532` geven.
`soap-keys-init` draait daarom expliciet als `0:0`, met `cap_add: [CHOWN, DAC_OVERRIDE]` na `cap_drop: [ALL]`, zodat root zo'n volume toch kan schrijven.
`FOWNER` is niet nodig, want het script maakt de bestanden zelf en zet de rechten vóór de `chown`.
De bouwer meet de eigenaar van een nieuw volume onder rootless Podman, zoals #30 dat voor `kafka` deed (docs, #30-spec `:256-260`).

Beide sleutels zijn RSA 3072, zelfondertekend, met een fictieve DN `CN=soap-stub, O=Demo Hogeschool` en een geldigheid van 2 jaar.
`camel` ziet nooit een private key.
Er komt geen sleutel in de repo of in een bind-mount.
Alleen het script van `soap-keys-init` is een bind-mount.

### 12.3 Secrets

`deploy/secrets.toml` krijgt drie regels met `format = "alnum:24"`.

| Secret | Key | Variabele in `.env` | Gebruikt door |
|---|---|---|---|
| `srdp-soap` | `sender-keystore-password` | `SOAP_SENDER_KEYSTORE_PASSWORD` | `soap-keys-init`, `soap-stub` |
| `srdp-soap` | `truststore-password` | `SOAP_TRUSTSTORE_PASSWORD` | `soap-keys-init`, `camel` |
| `srdp-kafka` | `camel-soap-password` | `KAFKA_CAMEL_SOAP_PASSWORD` | `kafka`, `camel` |

`.env.example` krijgt drie lege regels, zoals #30 (docs, #30-spec `:399`).
Compose eist elke variabele met `${...:?...}`.
Niets komt in `srdp.toml`.
De PR noemt elk nieuw secret met bestand en key (`AGENTS.md`).

### 12.4 Beelink

De Beelink-override krijgt de bind-mount van `soap-keys-init.sh` met `:ro,z`, zoals `hhs-kafka-init.sh` bij #30 (docs, #30-spec `:477-478`).
`HHS_REQUIRED_ENV` in `tests/deploy/test_compose_beelink.py` krijgt de drie variabelen.
De stack verandert op de Beelink alleen via de `beelink-*`-recepten (`AGENTS.md`).

## 13. Recepten en demo

| Recept | Doet |
|---|---|
| `hhs-soap-send <geval>` | draait `soap-stub send <geval>` met `docker compose run --build --rm --no-deps`. `--build` is nodig, omdat `up --build` een dienst met een niet-actief profiel niet bouwt *(eigen keuze na spec-review, r1-f7)*. Het recept bouwt met de klassieke builder (`DOCKER_BUILDKIT=0`, `COMPOSE_BAKE=false`), zoals de spike-recepten (code, `Justfile:270`). |
| `hhs-soap-events` | volgt beide topics met `kafka-console-consumer.sh`, met headers |
| `hhs-kafka <stop\|start> kafka` | het recept van #30. T9 stopt en start er de dienst `kafka` mee. Het weigert een andere actie of dienst. |

`hhs-soap-send` en `hhs-soap-events` gebruiken de bestanden van `pad_d_compose` (code, `Justfile:181`).
Het recept `hhs-kafka` van #30 gebruikt `hhs_compose`, waarin de dienst `kafka` al staat.
`beelink-run` zet geen `COMPOSE_FILE` (code, `scripts/beelink_stack.py:549`), en `hhs-seed` werkt op dezelfde manier met expliciete bestanden (code, `Justfile:196-197`).
Alle drie hebben het prefix `hhs-`, zodat `just beelink-run` ze toelaat (code, `scripts/beelink_stack.py:785`).
`hhs-soap-send` weigert een geval dat niet in §10 staat.

`docs/demo/soap-contractmutatie.md` beschrijft de demo.

1. Start `just hhs-soap-events` in een tweede terminal.
2. Draai `just hhs-soap-send valid`. Er verschijnt één event met `ce_type: srdp.hr.contract.changed` en `fte` 1,0.
3. Draai `just hhs-soap-send tampered`. Er verschijnt één record op de dead-letter-topic met `dlt_reason: signature_invalid`.
4. Draai `just hhs-soap-send xsd-invalid`. Er verschijnt één record met `dlt_reason: xsd_invalid`.

`DEMO-CHANGES.md` krijgt rijen voor `integration/`, de diensten, de secrets, de recepten en de tests.

### 13.1 Acceptatiecriteria

De drie criteria van #103 blijven, met deze uitwerking.

- [ ] **AC1.** T1 geeft precies één event op `srdp.hr.contract.changed` met de zeven headers uit §5.2 en de negen velden uit §5.1. Een test vergelijkt beide verzamelingen exact.
- [ ] **AC2.** T2 en T3 geven elk precies één record op `srdp.hr.contract.changed.dlt` met de reden uit §7.4 en geen event. Elk geval heeft een eigen test.
- [ ] **AC3.** De PR noemt de versies van Camel en CXF.
- [ ] **AC4.** T4 tot en met T10 geven de uitkomst uit §10.
- [ ] **AC5.** `camel` publiceert geen poort, draait als `65532` met `read_only`, en ziet geen private key.
- [ ] **AC6.** De PR noemt het gemeten geheugen van `camel` naast de stack.

## 14. Nog niet vastgelegd

### 14.1 Vastgelegd na spike #95

De notitie van #95 staat in `docs/research/2026-12-22-camel-kafka-spike.md`.
Dit ontwerp volgt haar op vier punten.

- **Runtime en versie.** Camel Main 4.22.3 met de YAML DSL en `kafka-clients` 4.3.2 werkt tegen broker 4.4.0 (docs, notitie `:15-26`). §7.1 en §9 blijven. De images uit §9 zijn die van de spike.
- **Vorm van de dead-letter-topic.** De spike schrijft het originele Kafka-record met alle `ce_`-headers naar `<topic>.dlt`, met `deadLetterChannel` en `useOriginalMessage=true` (docs, notitie `:33` en `:85`). Een SOAP-verzoek heeft geen origineel Kafka-record en geen geldig event. Dit ontwerp houdt daarom de vorm uit §7.4: het ruwe verzoek als value, de `dlt_`-headers en geen `ce_`-headers. De gedeelde afspraak voor #98 wordt: het achtervoegsel `.dlt`, en een record van een route die een CloudEvent leest, houdt alle `ce_`-headers. De `dlt_`-headers zijn de vorm voor een record zonder event. Of #98 ze ook zet, beslist #98.
- **Ontdubbelen.** Een afnemer van `srdp.hr.contract.changed` ontdubbelt op `ce_id` met een idempotente consumer met `eager=false`, `completionEager=true`, een JDBC-repository en een handmatige commit in een `doTry` (docs, notitie `:64-76`). #103 heeft geen afnemer. T8 laat alleen zien dat twee events dezelfde `ce_id` dragen (§10).
- **Headers als tekst.** Een Camel-consumer krijgt Kafka-headers als `byte[]`, en `StringHeaderDeserializer` lost dat op (docs, notitie `:92`). #103 leest geen Kafka in Camel, dus de deserializer komt er niet in. De test leest de headers met `kafka-console-consumer.sh` (§11).

Twee bevindingen uit de spike gelden ook voor de bouw.

- Op de Beelink hing de gedeelde buildkit op pulls van dhi.io. Een recept dat een image bouwt, gebruikt de klassieke builder (docs, notitie `:94`).
- Camel gebruikte in de spike 164 MiB met een heap van 192 MiB (docs, notitie `:103`). `camel` krijgt `-Xmx256m`, omdat CXF, Jetty en Saxon erbij komen *(eigen keuze)*. AC6 meet het werkelijke gebruik.

### 14.2 Nog open

- **Levering aan Bronze.** De milestone laat open hoe inkomende data in Bronze komt, bijvoorbeeld via een landing-topic met Dagster als enige schrijver (docs, milestone Pad D, "Nog niet vastgelegd"). `srdp.hr.contract.changed` is een kandidaat voor dat topic.
- **Productie.** Een partner levert zijn certificaat buiten de demo om, en het endpoint komt achter TLS en de gateway (#97). Persoonsgegevens op Kafka vragen dan een besluit over retentie en toegang.

### 14.3 Gemeten bij de bouw

Dit punt stond eerst in §14.2.

- **Ondertekenalgoritmen.** De afzender tekent met RSA-SHA256. Met alleen `action=Timestamp Signature` accepteerde `WSS4JInInterceptor` een verzoek dat met RSA-SHA1 en een SHA-1-digest getekend was, met HTTP 200 (gemeten in `SoapRouteTest`). Het endpoint zet daarom `signatureAlgorithm` op RSA-SHA256 en `signatureDigestAlgorithm` op SHA-256. Een verzoek met SHA-1 geeft dan `INVALID_SECURITY` en de reden `security_header_invalid` (§7.4). De test `sha1SignatureIsRejected` bewijst dat.

## 15. Wat gemeten is en wat niet

Gemeten of nagelezen op 2026-12-22:

- de versies in §9, uit Maven Central en `skopeo list-tags`;
- de broncode van CXF 4.2.3 en WSS4J 4.0.1 voor de foutafhandeling, de coverage-check en de replay-cache (§7.2 en §7.4);
- de documentatie van Camel 4.23 via Context7, omdat Context7 geen documentatie voor 4.22 heeft.

Gemeten met `SoapRouteTest` in de Maven-build, met `mock:`-endpoints in plaats van Kafka:

- de route en het endpoint met de verzoeken van de afzender, voor T1 tot en met T7 en T10;
- welke `WSSecurityException`-code elk geval uit §10 geeft (§7.4);
- JSON-uitvoer van Saxon via `camel-xslt-saxon`, met `xsl:output method="json"` (§5.3);
- dat de oorzaak van een route-fault in de out-fault-interceptor aankomt. De interceptor ziet dat de route liep aan de Camel-exchange op de CXF-exchange, en de fallback met een property is niet nodig;
- dat de WSDL de XSD met een relatieve `schemaLocation` van het classpath laadt.

Niet gemeten:

- de afzender tegen de stack;
- of `camel-kafka` op de bevestiging van Kafka wacht vóór het SOAP-antwoord (§7.3);
- `camel` met `read_only` en een tmpfs, en het geheugengebruik;
- de XSD 1.0-beperking van de JAXP-validator in de JDK.
- of `keytool` in de build-image uit §9 als `soap-keys-init` draait, en de eigenaar van een nieuw volume onder rootless Podman (§12.1, §12.2);
- de standaardwaarden van `camel-kafka` en CXF in §6.3 en §7.3, die uit de spec-review komen (r1-f2).

## 16. Zelf gekozen

| Keuze | Reden |
|---|---|
| Contractmutatie in plaats van salaris | Besluit van de maintainer, omdat de demo geen salaris laadt (§1). |
| Aanpak A met één out-fault-interceptor | Besluit van de maintainer. Standaard WSS4J, en één plek die de dead-letter-topic schrijft (§4, §7.4). |
| Volledige contractstand in het event, met de namen van goud | Een afnemer hoeft niets op te zoeken, en goud blijft het canonieke model (§5.1). |
| `ce_id` is `BerichtId` | Een herhaalde verzending geeft dezelfde `ce_id` (§5.2). |
| `ce_type` `srdp.hr.contract.changed` | Het event komt van buiten en is nog niet door goud gegaan (§5.2). |
| SOAP 1.1, document/literal wrapped | Gangbaar bij bestaande koppelingen, en de WSS4J-code komt in de fault (§6.1). |
| XSD 1.0, zonder regels tussen velden | De JDK-validator kent geen XSD 1.1, en zilver toetst die regels al (§6.2). |
| Java-afzender op CXF | Dezelfde WSS4J als Camel, zonder native `xmlsec` (§6.3). |
| Endpoint in Java, routes in YAML | Interceptors zijn in Java leesbaar en testbaar (§7.2). |
| `DefaultCryptoCoverageChecker` | Tegen signature wrapping (§7.2). |
| Veilige foutmelding naar de afzender, echte reden op de dead-letter-topic | De afzender leert niets over de beveiliging, en de beheerder ziet wel de oorzaak (§7.2, §7.4). |
| Geen record op de dead-letter-topic bij een Kafka-fout | Het bericht is goed, en de afzender verstuurt opnieuw (§7.4). |
| Geen replay van de dead-letter-topic | Een afgekeurd bericht is blijvend fout (§7.4). |
| Sleutels in volumes via een init-container | Geen sleutel in de repo of op de host, en `camel` ziet geen private key (§12.2). |
| Opruimen van de headers vóór Kafka | Geen HTTP-metadata van de afzender op het topic (§7.3). |
| Begrensde wachttijd van de producers | De afzender krijgt een fault vóór zijn eigen timeout (§7.3). |
| Init-container op de `-dev`-image, zonder `depends_on` | Het script heeft een shell nodig, en een fout laat `beelink-up` niet falen (§12.1). |
| JUnit in de build, pytest tegen de stack | Route-logica snel in Java, acceptatie tegen echte Kafka (§11). |
| Map `integration/` op de root | Camel is geen Dagster-project en geen platformcode (§3). |
| Bouwen na #30, #102 en #95 | #103 voegt alleen eigen onderdelen toe en botst zo niet met de overlay van #102 (§1). |
| `user_camel-soap` in de bestaande JAAS-regel | Twee overrides van dezelfde variabele wissen elkaars principals (§8.2). |
| Bewijs van de Beelink | Daar draait de gedeelde stack, en T9 gebruikt het recept `hhs-kafka` (§11). |
| Recept `hhs-kafka` van #30 | Het stopt en start `kafka` ook, dus het eigen recept van #103 viel bij de merge met `main` weg (§1, §13). |
| Build-image ook voor `soap-keys-init` | Gemeten in spike #95, met shell en JDK, zonder nieuwe image (§12.1). |
| Geen `StringHeaderDeserializer` | #103 leest geen Kafka in Camel (§14.1). |
