# Kubernetes JSON-schema, vastgepind

De map `source/` bevat ongewijzigde bestanden uit [`yannh/kubernetes-json-schema`](https://github.com/yannh/kubernetes-json-schema).
De Dagster-subcharts verwijzen in hun `values.schema.json` naar `v1.19.0/_definitions.json` op `raw.githubusercontent.com`.
De tests in `tests/deploy/` lezen deze kopie via `offline_chart`, zodat ze geen netwerk nodig hebben.
De functie `helm_template` in `tests/deploy/chart_schemas.py` sluit het netwerk af voor elke render.
Een render die toch een extern schema opvraagt, faalt daardoor altijd en toont de fout van Helm.

| Gegeven | Waarde |
|:---|:---|
| Commit | `f1d6e007abb9a84a0a734bc28b864326f7285f03` |
| Opgehaald op | 2026-12-25 |
| sha256 van `source/v1.19.0/_definitions.json` | `3cb56c53720f771b9bc59895939d0715ffbb6f475004400ca201d39505af7ef0` |
| Licentie | Apache-2.0, zie `source/LICENSE` |

## Bijwerken

Wijzig niets in `source/`.
`test_external_schemas_have_a_copy` faalt als een subchart naar een ander extern schema verwijst.

1. Zoek de commit op die het nieuwe bestand het laatst wijzigde.
2. Haal het bestand en `LICENSE` op bij die commit, via `https://raw.githubusercontent.com/yannh/kubernetes-json-schema/<commit>/<pad>`.
3. Zet het bestand onder `source/` op hetzelfde pad als in de bron.
4. Pas de verwijzing in `SCHEMA_COPIES` in `tests/deploy/chart_schemas.py` aan.
5. Werk de tabel hierboven bij.
6. Verwijder een kopie die geen subchart meer gebruikt.
