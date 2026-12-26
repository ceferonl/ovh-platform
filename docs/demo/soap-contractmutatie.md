# Demo van de SOAP-contractmutatie (pad D)

Deze pagina laat zien hoe Camel een ondertekend SOAP-bericht controleert en als event op Kafka zet.
De afzender `soap-stub` stuurt een contractmutatie naar `camel`.
`camel` controleert de XSD, de handtekening en de tijdstempel.
Een geldig bericht wordt het event `srdp.hr.contract.changed`.
Een ongeldig bericht komt als record op `srdp.hr.contract.changed.dlt`.
De werking staat in [Integratie](../architecture/integration.md#soap-ontvangst).
De redenen staan onder [Redenen op de dead-letter-topic](#redenen-op-de-dead-letter-topic).

## Voorwaarden

- De stack van pad D draait met `docker-compose.integration.yml`.
- De dienst `soap-keys-init` heeft de sleutels en de truststore gemaakt.
- De dienst `camel` draait en publiceert geen poort.
- De dienst `kafka` draait.

## De demo lokaal draaien

Start de stack van pad D lokaal met `just integration-up -d`.

1. Volg in een eerste terminal beide topics.

   ```bash
   just hr-contract-events
   ```

2. Stuur in een tweede terminal een geldige mutatie.

   ```bash
   just soap-send valid
   ```

   Er verschijnt één event met `ce_type: srdp.hr.contract.changed` en `fte` 1,0.
3. Stuur een bericht met een gewijzigde inhoud na het tekenen.

   ```bash
   just soap-send tampered
   ```

   Er verschijnt één record op de dead-letter-topic met `dlt_reason: signature_invalid`.
4. Stuur een bericht dat niet aan de XSD voldoet.

   ```bash
   just soap-send xsd-invalid
   ```

   Er verschijnt één record met `dlt_reason: xsd_invalid`.

Om alles sinds de start te lezen, draai `just hr-contract-events dump`.

## De demo op de Beelink draaien

Start eerst de gedeelde stack.

```bash
just beelink-up
```

Draai daarna elk recept met `just beelink-run`.

```bash
just beelink-run soap-send valid
just beelink-run soap-send tampered
just beelink-run soap-send xsd-invalid
just beelink-run hr-contract-events dump
```

Gebruik op de Beelink altijd `dump`.
Zonder `dump` blijft het recept lopen en houdt het de lock van de stack vast.
Elk volgend `beelink-run`-recept wacht dan tot je het stopt.

## Gevallen

`soap-send` kent deze gevallen.
Elk ander geval geeft exitcode 2, en het recept stuurt dan geen SOAP-verzoek.

| Geval | Uitkomst |
|---|---|
| `valid` | één event, exitcode 0 |
| `xsd-invalid` | één record met `xsd_invalid` |
| `tampered` | één record met `signature_invalid` |
| `untrusted` | één record met `certificate_untrusted` |
| `unsigned` | één record met `security_header_invalid` |
| `body-not-signed` | één record met `signature_coverage` |
| `expired` | één record met `timestamp_expired` |
| `resend` | twee events met dezelfde `ce_id`, exitcode 0 |
| `doctype` | één record met `soap_invalid` |

Een afgewezen bericht geeft exitcode 2 en geen event.
Het ontdubbelen van `resend` is werk van de afnemer.

## Kafka stoppen

Dit toont dat `camel` de afzender een fout geeft als de broker uitvalt.

1. Stop de broker.

   ```bash
   just kafka stop kafka
   ```

2. Draai `just soap-send valid`.
   Het recept eindigt met exitcode 3 na ongeveer 10 seconden.
   Er komt geen event en geen record.
3. Start de broker.

   ```bash
   just kafka start kafka
   ```

4. Draai `just soap-send valid` opnieuw.
   Er verschijnt nu een event.

## Problemen oplossen

Een wijziging van een wachtwoord voor de keystore of de truststore past de bestaande sleutels niet aan.
De volumes `srdp-soap-sender-keys` en `srdp-soap-camel-trust` houden de oude bestanden.
Er is geen Beelink-recept dat deze volumes verwijdert.
Vraag de eigenaar van de stack om ze te verwijderen en de stack opnieuw te starten.

## Keuzes voor de koppeling

De dienst gebruikt SOAP 1.1, omdat bestaande koppelingen die versie veel gebruiken.
CXF geeft bij SOAP 1.1 ook de foutcode van WSS4J door als faultcode.
De afzender is een Java-programma, zodat hij met dezelfde WSS4J tekent als Camel.
Python met `zeep` zou native `xmlsec` vragen in de image.
Het endpoint staat in Java en de routes staan in YAML, omdat de interceptors in Java beter te lezen en te testen zijn.

Voor productie ontbreken nog drie dingen.
Een partner levert dan zijn eigen certificaat aan, en het endpoint komt achter TLS en de gateway.
Persoonsgegevens op Kafka vragen ook een besluit over de bewaartijd en de toegang.

## Redenen op de dead-letter-topic

`camel` schrijft elk afgekeurd bericht naar `srdp.hr.contract.changed.dlt`, met de eerste reden uit deze tabel die past.
De faultcode is de SOAP-faultcode die de afzender krijgt.

| `dlt_reason` | `dlt_stage` | Oorzaak | Faultcode |
|---|---|---|---|
| `message_too_large` | `transport` | Het verzoek is groter dan 256 KiB. | `Client` |
| `signature_invalid` | `security` | De handtekening klopt niet, bijvoorbeeld na een wijziging van de inhoud (`FAILED_CHECK`). | code van WSS4J |
| `certificate_untrusted` | `security` | Het certificaat staat niet in de truststore (`FAILED_AUTHENTICATION`, of `FAILURE` met `certpath`). | code van WSS4J |
| `timestamp_expired` | `security` | De tijdstempel is verlopen (`MESSAGE_EXPIRED`). | code van WSS4J |
| `security_header_invalid` | `security` | De `Security`-header of het token ontbreekt of is ongeldig, de tijdstempel is al eens gebruikt, of het algoritme is niet toegestaan, zoals SHA-1. | code van WSS4J |
| `security_error` | `security` | Elke andere fout van WS-Security. | code van WSS4J |
| `signature_coverage` | `security` | De handtekening dekt niet de body en de tijdstempel. | `Client` |
| `xsd_invalid` | `validation` | Het bericht voldoet niet aan het XSD-schema. | `Client` |
| `transform_failed` | `transform` | De omzetting of een latere stap in de route faalt. | `Server` |
| `soap_invalid` | `transport` | Elke andere fout vóór de route, zoals XML die niet parst of een `DOCTYPE`. | `Client` |

Bij een code van WSS4J krijgt de afzender alleen de algemene foutmelding van WSS4J, zodat hij uit die melding niets over de controle leert.
De echte oorzaak staat alleen op de dead-letter-topic.

Een fout binnen de route geeft de afzender ook een vaste melding, via `doCatch` en `RouteFaultProcessor`.
Haal die niet weg, want Camel 4.22 geeft anders de melding van een onverwachte exception als `faultstring` terug, en `muteException` verbergt die pas vanaf 4.23 standaard.

Een record heeft een lege key, en de value is het verzoek zoals het binnenkwam.
Bij `message_too_large` bevat de value alleen de eerste 256 KiB en één byte.
Het record heeft deze headers.

| Header | Inhoud |
|---|---|
| `content-type` | `text/xml; charset=utf-8` |
| `dlt_reason` | de reden uit de tabel |
| `dlt_stage` | de stage uit de tabel |
| `dlt_detail` | de melding van de diepste oorzaak, hoogstens 1000 tekens |
| `dlt_time` | het tijdstip van afkeuren in UTC |
| `dlt_source` | `/srdp/integration/soap/contractmutatie` |

Het record heeft geen `ce_`-headers, omdat er geen geldig event is.
De bewaartijd van de topic staat op 7 dagen en de maximale grootte op 64 MiB, en er is geen replay.
Kafka verwijdert alleen hele segmenten, en op tijd pas als ook het nieuwste record in het segment ouder is dan de bewaartijd.
Deze topic heeft geen eigen instelling voor segmenten, dus een record kan er langer dan 7 dagen staan.

Een fout bij het publiceren naar Kafka geeft geen record.
Het bericht is dan goed, en de afzender krijgt een `Server`-fault met de vraag om het opnieuw te proberen.
Lukt het schrijven naar de dead-letter-topic zelf niet, dan logt `camel` één regel met de reden en het `BerichtId`, en krijgt de afzender toch zijn fault.
Die regel noemt verder alleen de klasse van de fout, want de inhoud van een bericht hoort niet in de log.
