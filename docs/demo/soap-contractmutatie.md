# Demo van de SOAP-contractmutatie (pad D)

Deze pagina laat zien hoe Camel een ondertekend SOAP-bericht controleert en als event op Kafka zet.
De afzender `soap-stub` stuurt een contractmutatie naar `camel`.
`camel` controleert de XSD, de handtekening en de tijdstempel.
Een geldig bericht wordt het event `srdp.hr.contract.changed`.
Een ongeldig bericht komt als record op `srdp.hr.contract.changed.dlt`.
Het ontwerp staat in `docs/specs/2026-12-22-issue-103-soap-koppeling-design.md`.
De redenen op de dead-letter-topic staan in paragraaf 7.4 van die spec.

## Voorwaarden

- De stack van pad D draait met `docker-compose.pad-d.yml`.
- De dienst `soap-keys-init` heeft de sleutels en de truststore gemaakt.
- De dienst `camel` draait en publiceert geen poort.
- De dienst `kafka` draait.

## De demo lokaal draaien

Start de stack van pad D lokaal met `just pad-d-up -d`.

1. Volg in een eerste terminal beide topics.

   ```bash
   just hhs-soap-events
   ```

2. Stuur in een tweede terminal een geldige mutatie.

   ```bash
   just hhs-soap-send valid
   ```

   Er verschijnt één event met `ce_type: srdp.hr.contract.changed` en `fte` 1,0.
3. Stuur een bericht met een gewijzigde inhoud na het tekenen.

   ```bash
   just hhs-soap-send tampered
   ```

   Er verschijnt één record op de dead-letter-topic met `dlt_reason: signature_invalid`.
4. Stuur een bericht dat niet aan de XSD voldoet.

   ```bash
   just hhs-soap-send xsd-invalid
   ```

   Er verschijnt één record met `dlt_reason: xsd_invalid`.

Om alles sinds de start te lezen, draai `just hhs-soap-events dump`.

## De demo op de Beelink draaien

Start eerst de gedeelde stack.

```bash
just beelink-up
```

Draai daarna elk recept met `just beelink-run`.

```bash
just beelink-run hhs-soap-send valid
just beelink-run hhs-soap-send tampered
just beelink-run hhs-soap-send xsd-invalid
just beelink-run hhs-soap-events dump
```

Gebruik op de Beelink altijd `dump`.
Zonder `dump` blijft het recept lopen en houdt het de lock van de stack vast.
Elk volgend `beelink-run`-recept wacht dan tot je het stopt.

## Gevallen

`hhs-soap-send` kent deze gevallen.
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
   just hhs-kafka stop kafka
   ```

2. Draai `just hhs-soap-send valid`.
   Het recept eindigt met exitcode 3 na ongeveer 10 seconden.
   Er komt geen event en geen record.
3. Start de broker.

   ```bash
   just hhs-kafka start kafka
   ```

4. Draai `just hhs-soap-send valid` opnieuw.
   Er verschijnt nu een event.

## Problemen oplossen

Een wijziging van een wachtwoord voor de keystore of de truststore past de bestaande sleutels niet aan.
De volumes `srdp-soap-sender-keys` en `srdp-soap-camel-trust` houden de oude bestanden.
Er is geen Beelink-recept dat deze volumes verwijdert.
Vraag de eigenaar van de stack om ze te verwijderen en de stack opnieuw te starten.
