# Kafka-events op de goudlaag

De sensor `hhs_hr_gold_event_sensor` publiceert na een geslaagde run één event per goudtabel op het topic `srdp.gold.materialized`.
De dienst `srdp-gold-event-listener` leest het topic en toont elk event als één logregel.
Het ontwerp staat in `docs/specs/2026-12-22-issue-30-kafka-eventing-design.md`.

## Een logregel

```text
2026-12-22T08:10:03Z gold/hr_employee rows=200 max_modified_at=2026-12-22T08:09:41.123456Z run=3417c8a5-...
```

Het veld `run` bevat hetzelfde run-id als de run in Dagster.

## De demo draaien

1. Start in een tweede terminal `just hhs-events`.
   Het recept leest alleen en werkt vanuit elke worktree.
2. Draai `just hhs-seed mutate-fte`.
3. Materialiseer de keten, of wacht op de schedule.
4. Controleer dat er drie regels verschijnen, één per goudtabel.
   Controleer dat het run-id gelijk is aan dat in Dagster.

## Gemiste events inhalen

1. Stop de listener met `just hhs-kafka stop gold-event-listener`.
2. Laat een run slagen.
3. Start de listener met `just hhs-kafka start gold-event-listener`.
4. Controleer dat de drie gemiste regels alsnog verschijnen.

## Op de Beelink

Start `just hhs-events` direct.
Start `hhs-events` nooit via `beelink-run`.
`beelink-run` houdt de stack-lock vast zolang het recept loopt.
Het commando `docker logs --follow` stopt niet.
Elke volgende `beelink-run` blijft daarom hangen.

Stop en start de listener met `just beelink-run hhs-kafka stop gold-event-listener` en `just beelink-run hhs-kafka start gold-event-listener`.
Stop en start de broker met `just beelink-run hhs-kafka stop kafka` en `just beelink-run hhs-kafka start kafka`.
Het recept `hhs-kafka` weigert elke andere actie en elke andere dienst.

## De toegang controleren

1. Draai `just hhs-check-kafka-access`.
   Op de Beelink draai je `just beelink-run hhs-check-kafka-access`.
2. Controleer dat het recept drie regels met `PASS` toont en stopt met exitcode 0.

De drie controles bewijzen drie dingen.
`subscriber` kan niet publiceren.
Een andere consumer group wordt geweigerd.
Een fout wachtwoord wordt geweigerd.
