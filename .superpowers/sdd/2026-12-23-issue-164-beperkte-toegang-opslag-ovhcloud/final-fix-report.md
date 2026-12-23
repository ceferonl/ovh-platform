# Final fix report #164

1. keuzes-nu-en-later.md r24: Nu-cel terug naar "Eén schrijf- en één leessleutel". Advies staat in de Later-cel, voorafgegaan door "Advies uit spike #164 voor DuckLake:". Geen nieuwe claims.
2. spike.py part_revoked telt alleen InvalidAccessKeyId, SignatureDoesNotMatch en AccessDenied als weigering (`cases.is_key_refusal`, `KEY_REFUSAL_CODES`). Andere ClientError: blijf pollen tot de grens, dan "faalt". Test: `test_key_refusal_codes` (eerst rood met AttributeError). Mutatie: "HTTP 404" in de set zetten gaf rood; hersteld.
3. Onderzoeksnotitie: "meldt een vaste waarde van acht stappen"; "binnen ongeveer een minuut" (task-4-report: 35 keer werkt binnen een minuut).
4. test_storage_access_spike.py: isinstance-assert voor services; `ty check` groen.
5. refuse_env zet een stub `tofu` voorop (marker, exit 99); beide refuse-tests asserten dat de marker ontbreekt. Mutatie: `tofu version` voor de prelude in spike-access-bucket gaf 2 rode tests; Justfile hersteld.
6. Motivatie uit `clip`- en `run_pyiceberg`-docstring verwijderd.

Commando's: pytest (4 bestanden) 125 passed; ruff check, ruff format --check, ty check, lighthouse imports check: schoon.
