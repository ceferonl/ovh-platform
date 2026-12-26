# Testresultaten van de HR-keten

Deze pagina legt vast wat op 2026-12-22 op een draaiende stack is getest aan orchestration, lineage en actualiteit van de HR-keten.
De tests liepen op de Compose-stack op `demo-host`, onder rootless Podman, met synthetische data.
Elke test liep na een upgrade van een draaiende stack.
De job, de schedule, de sensoren en de `just`-recepten hadden tijdens de tests een voorvoegsel dat de namen van nu niet hebben, en deze pagina gebruikt de namen van nu.

## Orchestration

Deze test hoort bij #24 en liep met Dagster 1.13.20.

- De daemon startte een run via `chain_schedule`, en die run eindigde in SUCCESS.
- `run_success_sensor` reageerde op die run.
- `just check-orchestration` gaf exit 0 en meldde 1 SUCCESS-tick.

## Lineage

Deze test hoort bij #25 en liep met Marquez 0.51.1.

- Een handmatig gestarte run van `chain_job` eindigde in SUCCESS.
- `just check-lineage` gaf exit 0 en meldde `jobs found: 16 of 16` en `datasets found: 16 of 16`.
- De kolomlineage van `silver.hr_person` in Marquez noemt `bronze.hr_employee`.

## Actualiteit en mislukte runs

Deze test hoort bij #27 en liep met Dagster 1.13.20.

- De daemon startte een run via `chain_schedule`, en die run eindigde in SUCCESS.
- `freshness_sensor` startte na de deploy een run om de freshness checks uit te voeren.
- `just check-orchestration` gaf exit 0 en vond een tick voor `run_success_sensor`, `freshness_sensor` en `run_failure_sensor`, zonder regel `MISSING:`.

Twee situaties zijn niet op de stack getest:

- Een rode check na 30 minuten zonder update is niet getest, omdat de schedule daarvoor stil moet staan.
  `test_stale_table_fails_red` in `tests/orchestration/test_freshness.py` controleert dat gedrag.
- Een mislukte run is niet getest.
  `test_failure_sensor_logs_failed_run` in `tests/orchestration/test_chain.py` controleert de foutregel in de log.
