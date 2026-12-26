# Demo van UC3: van Gold naar een CSV op SFTP (pad D)

Deze pagina laat zien hoe Camel een wijziging in Gold als CSV-bestand op een SFTP-ontvanger zet.
De dienst `uc3-camel` leest het goudevent `gold/hr_employee` op `srdp.gold.materialized`.
`uc3-camel` haalt de personen op via de OEAPI-router achter de gateway.
`uc3-camel` schrijft het bestand `hr-medewerkers-<run_id>.csv` met een `.done`-bestand naar `uc3-sftp-receiver`.
Daarna meldt `uc3-camel` de levering op `srdp.uc3.delivered`.
Dagster maakt van die melding een materialisatie van `uc3/hr_csv_delivery`, en Marquez toont het pad van Gold naar de levering.
Een levering die na vijf pogingen faalt, komt op de dead-letter-topic `srdp.uc3.dlt`.
De werking staat in [Integratie](../architecture/integration.md#goud-events-en-leveringen).
De details staan in [Aflevering met Camel en Kafka](../reference/camel-aflevering.md).

## Voorwaarden

- De stack van pad D draait met `docker-compose.integration.yml`.
- `just demo-accounts` heeft het service account `uc3-camel` gemaakt.
  Op de Beelink doet `just beelink-zitadel` dat.
- Na die stap is de stack opnieuw gestart, zodat `uc3-camel` de client-waarden heeft en `gravitee-setup` het abonnement maakt.
- Na een hernoeming van de accounts is de volgorde uit [Na een hernoeming van de accounts](#na-een-hernoeming-van-de-accounts) uitgevoerd.
- De diensten `uc3-camel` en `uc3-sftp-receiver` draaien en publiceren geen poort.
- De eenmalige diensten `uc3-setup` en `uc3-sftp-keys` tonen `exited` met code 0.

## Na een hernoeming van de accounts

Voer op de Beelink deze stappen in deze volgorde uit.

1. Draai `just beelink-up`.
   Dit brengt de nieuwe code op de stack.
   `gravitee-setup` verwijdert de oude applicaties, dus vanaf hier weigert de gateway de oude accounts.
2. Zet de schedule uit met `just beelink-run uc3-schedule off`.
   Een levering die tussen deze stappen draait, faalt en komt op `srdp.uc3.dlt`.
3. Draai `just beelink-zitadel`.
   Dit hernoemt de accounts.
4. Draai `just beelink-up` opnieuw.
   `uc3-camel` krijgt dan de nieuwe client-waarden.
5. Zet de schedule aan met `just beelink-run uc3-schedule on`.
6. Bekijk mislukte leveringen met `just beelink-run uc3-dlt`.
   Het recept toont de headers van alle berichten op `srdp.uc3.dlt`.
7. Verstuur ze opnieuw met `just beelink-run uc3-replay`.
   Het recept stopt `uc3-camel`, draait de replay en start `uc3-camel` weer.

Lokaal is de volgorde eerst `just demo-accounts` en daarna `just integration-up -d`.

## De demo lokaal draaien

Start de stack van pad D lokaal met `just integration-up -d`.

1. Wijzig de fte van medewerker `100042` en laat de keten draaien.

   ```bash
   just hr-seed mutate-fte
   just uc3-chain
   ```

   Het recept `uc3-chain` toont `run_id=<run_id>` als de run klaar is.
   Of wacht op de volgende run van `chain_schedule`.
   `mutate-fte` werkt alleen als de fte nog 0,6 is.
   Draai anders eerst `just hr-seed reset` en `just hr-seed init`.
2. Toon de bestanden op de ontvanger.

   ```bash
   just uc3-files
   just uc3-files hr-medewerkers-<run_id>.csv
   ```

   Er staat een nieuw bestand met een `.done`-bestand ernaast.
   De rij van medewerker `100042` heeft fte `1.0`.
3. Toon in Dagster de materialisatie van `uc3/hr_csv_delivery`.
   De metadata `uc3/ce_id` is `<run_id>:gold/hr_employee`.
   Toon in Marquez het pad van `ducklake.gold.hr_employee` naar de SFTP-dataset.
   Controleer het pad met `just check-uc3`.
   Het recept toont elke node van het pad en eindigt met exitcode 0.
4. Zet de schedule uit, stop de ontvanger en laat een wijziging door de keten gaan.

   ```bash
   just uc3-schedule off
   just uc3 stop uc3-sftp-receiver
   just hr-seed reset
   just hr-seed init
   just hr-seed mutate-fte
   just uc3-chain
   ```

   De log van `uc3-camel` toont vijf regels `Failed delivery` met `On delivery attempt: 0` tot en met `4`.
   Daarna volgt de regel `dead letter ce_id=<run_id>:gold/hr_employee error=com.jcraft.jsch.JSchException attempts=5`.
   Op de Beelink duurde dat ongeveer een minuut na het goudevent.

   ```bash
   docker logs srdp-uc3-camel 2>&1 | grep -E 'On delivery attempt|dead letter'
   ```

   Toon het bericht op de dead-letter-topic.

   ```bash
   just uc3-dlt
   ```

   Elke regel is één bericht, met de headers `ce_id`, `uc3_error`, `uc3_failed_at` en `uc3_attempts`.
5. Start de ontvanger en speel de dead-letter-topic opnieuw af.

   ```bash
   just uc3 start uc3-sftp-receiver
   just uc3-replay
   just uc3-files
   just uc3-schedule on
   ```

   Het bestand van die run verschijnt één keer.
   `just uc3-replay` toont alleen de logregels van UC3, zoals `INFO uc3-deliver - wrote hr-medewerkers-<run_id>.csv with <n> rows`.
   Een tweede `just uc3-replay` vindt geen nieuw bericht en stopt na 15 seconden.

`seed reset` in stap 4 wist de demodata.
Zonder `seed reset` en `seed init` werkt `mutate-fte` niet, omdat stap 1 de fte al op 1,0 zette.

### Een run van de schedule tussen stap 4 en 5

Laat de schedule in stap 4 aan.
Dan kan er een run tussen stap 4 en 5 komen.
Die run geeft een nieuw goudevent.
Als de ontvanger dan weer draait, levert `uc3-camel` de wijziging met dat event.
De replay in stap 5 slaat het oude event dan over, omdat het watermerk al verder staat.
Het bestand verschijnt ook dan één keer, met de `run_id` van de latere run.
Als de ontvanger nog gestopt is, komt ook het nieuwe event op de dead-letter-topic.
De replay levert dan de wijziging met het eerste event, en slaat het tweede event over.

## De demo op de Beelink draaien

Start eerst de gedeelde stack.

```bash
just beelink-up
```

Draai daarna elk recept met `just beelink-run`, bijvoorbeeld zo.

```bash
just beelink-run hr-seed mutate-fte
just beelink-run uc3-chain
just beelink-run uc3-files
just beelink-run uc3 stop uc3-sftp-receiver
just beelink-run uc3-dlt
just beelink-run uc3 start uc3-sftp-receiver
just beelink-run uc3-replay
just beelink-run check-uc3
```

## De stacktest draaien

`tests/integration/test_uc3_replay.py` bewijst de retry, de dead-letter-topic en de replay op de stack.
De test wist de demodata met `seed reset` en zet de schedule tijdens de test uit.
Op de Beelink duurden de twee tests samen ongeveer twaalf minuten.

Draai de test lokaal zo.

```bash
SRDP_INTEGRATION_UC3=1 uv run pytest tests/integration/test_uc3_replay.py -v
```

Draai de test op de Beelink zo.

```bash
SRDP_INTEGRATION_UC3=1 SRDP_UC3_RUNNER=beelink uv run pytest tests/integration/test_uc3_replay.py -v
```

## Monitoring

Het dashboard `Pad D: API gateway` op `https://<domein>/grafana/` toont de leveringen van UC3 in drie panels.
De sectie "Monitoring" in `docs/demo/api-gateway.md` beschrijft het dashboard.
Prometheus schraapt de metrics van `uc3-camel` over het netwerk `uc3-metrics`.
Dat netwerk voegt alleen `uc3-camel` toe aan wat Prometheus bereikt.
Prometheus bereikt daarom via dit netwerk geen Kafka, geen Postgres van UC3 en geen SFTP.

De panels gebruiken deze betekenissen.

| Begrip | Betekenis |
|---|---|
| Geslaagd | Een CSV-bestand staat op SFTP en de levering is vastgelegd. |
| Mislukt | Een gold-event komt in `uc3-dead`, na alle pogingen of direct bij een configuratiefout. |
| Dead letter | `uc3-dead` heeft het bericht met succes naar `srdp.uc3.dlt` geschreven. |
| Doorlooptijd | De tijd van de ontvangst van het gold-event in `uc3-gold-event` tot het vastleggen van het bestand, met de pogingen erbij. |

De panels `UC3 deliveries` en `UC3 delivery time (mean)` tonen een venster van 5 minuten.
Het panel `UC3 dead letters` toont het totaal sinds de start van `uc3-camel`.

Er zijn twee grenzen.

- Prometheus schraapt `uc3-replay` niet, dus een replay telt niet mee in de panels.
- Een herstart van `uc3-camel` zet de tellers op nul, terwijl `srdp.uc3.dlt` de berichten 30 dagen bewaart.

## Grens: een afnemer die bestanden weghaalt

De demo-ontvanger laat elk bestand staan.
Camel schrijft elk bestand met `fileExist=Ignore` onder een vaste naam per run.
Een herstart van Camel tussen het schrijven en de commit geeft daardoor geen tweede bestand.
Een echte afnemer kan een bestand direct na de levering weghalen.
Bij zo'n herstart schrijft Camel het bestand dan opnieuw, omdat `fileExist=Ignore` niets meer vindt.
Zo'n afnemer moet daarom ontdubbelen op de bestandsnaam.

## Problemen oplossen

### Een replay die blijft falen

Een replay die na vijf pogingen faalt, commit de offset niet.
De JVM stopt dan, en `just uc3-replay` eindigt met een exitcode ongelijk aan 0.
De log toont `replay stops at event <ce_id>`.
Elke volgende replay begint weer bij dat bericht.
Een bericht dat blijvend faalt, houdt zo elke latere replay tegen.

1. Lees de oorzaak in de headers van het bericht met `just uc3-dlt`.
   De header `uc3_error` heeft de klasse van de exception.
2. Lees de log van de replay in de uitvoer van `just uc3-replay`.
   Bij een exitcode ongelijk aan 0 toont het recept de volledige log op stderr.
3. Herstel de oorzaak, bijvoorbeeld de ontvanger, de gateway of het service account.
4. Draai `just uc3-replay` opnieuw.

Een replay die Kafka niet kan lezen, bijvoorbeeld door een ontbrekende ACL, stopt na 15 seconden met exitcode 0 en levert niets.
Zoek in de log van de replay naar `Requesting the consumer to re-connect`.

Het recept kan een bericht niet overslaan.
Een bericht overslaan vraagt een nieuwe offset voor de consumer group `uc3-replay`, en daarvoor is geen recept.

### De leverstatus wissen

`just uc3-reset` leegt het watermerk, de leverrijen en de idempotentie-tabel van Camel.
Daarna levert `uc3-camel` het volgende goudevent opnieuw, ook als er niets nieuws is.
Gebruik het recept na `seed reset`, omdat de seed oude wijzigingsdatums geeft.
