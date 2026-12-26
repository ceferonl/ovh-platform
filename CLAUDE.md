@AGENTS.md

## Demo
- Wijzigingen ten opzichte van SRDP: `DEMO-CHANGES.md`
- Referenties die Context7 niet heeft, in `docs/reference/`:
  - `docs/reference/camel-aflevering.md`: instellingen en metingen voor een Camel-route die een Kafka-event aflevert, met watermerk en replay
  - `docs/reference/oeapi-v6/`: OEAPI-schema's, tag `v6.0-rc.3`, vastgepind
  - `docs/reference/oeapi-mapping.md`: HR-model naar OEAPI `Person`, `Organisation` en `x-ceda-hr`
  - `docs/reference/datacatalogus.md`: OpenMetadata als opt-in catalogus, met keuzes, beveiliging, de vergelijking met DataHub en wat ontbreekt
  - `docs/reference/hr-model.md`: lagen, entiteiten en HR2Day uit het HR-gold-model
  - `docs/reference/hr-keten-testresultaten.md`: wat op 22 december 2026 op de Compose-stack is getest aan orchestration, lineage en actualiteit van de HR-keten
  - `docs/reference/hersteltest.md`: tijden, dataverlies en geheimen van het herstel van het hele platform
  - `docs/reference/iceberg-probe.md`: wat DuckDB, dlt en Lakekeeper doen op Iceberg met Garage, met login, rechten en foutmeldingen
  - `docs/reference/integratielaag-op-dev.md`: ontwerpkeuzes en testresultaten van de integratielaag op dev, met de publieke ingang van de gateway
  - `docs/reference/kafka-keuzes.md`: keuzes en metingen rond de broker, Debezium, de rechten, een schema registry en Flink
  - `docs/reference/keuzes-nu-en-later.md`: per onderwerp wat de demo nu doet en wat beter past bij een platform in productie
  - `docs/reference/lake-op-objectopslag.md`: onderhoud, herstel, leessleutels en checksums van DuckLake en Iceberg op de objectopslag van OVHcloud
  - `docs/reference/lakekeeper-rechten.md`: login via Zitadel, rollen en rechten per tabel in Lakekeeper met OpenFGA
  - `docs/reference/ovhcloud-programmas.md`: Startup Program en Partner Program van OVHcloud, met tegoed, niveaus, supportprijzen en open vragen
  - `docs/reference/ovhcloud-lakehouse.md`: redenen, valkuilen en metingen van de productieopzet op OVHcloud, van netwerk en secrets tot Atlantis
  - `docs/reference/ovhcloud-netwerkproeven.md`: twee netwerkproeven met dev en demo in één vRack, met keuze, valkuilen en open metingen
  - `docs/reference/ovhcloud-s3-toegang.md`: welke S3-toegang op OVHcloud werkt, en hoe snel een ingetrokken sleutel stopt
  - `docs/reference/openlakeforge.md`: metingen aan OpenLakeForge met dbt op Trino, DuckDB en Polars, een atomaire Iceberg-commit op Lakekeeper, kind op rootless Podman en advies per onderdeel
  - `docs/reference/ontsluitingslaag.md`: platen en tekst van de stromen tussen bron en platform, met beslistabel
  - `docs/reference/pseudonimisering.md`: techniek, metingen, advies en voorwaarden voor pseudonimisering van HR-gegevens, die niet gebouwd is
  - `docs/reference/roadmap.md`: later werk per moment waarop het nodig wordt, met het gesloten issue
  - `docs/reference/semantische-laag.md`: Cube op DuckLake, de ODS en Trino, en Qlik op Cube, uit spikes; er draait geen semantische laag
  - `docs/reference/srdp.md`: vastgepinde commit, uitbreidpunten, valkuilen, DuckDB-versie per omgeving
  - `docs/reference/tabelformaten.md`: DuckLake, Iceberg en Delta met hun catalogi, rechten en toegang tot de opslag, uit spikes
