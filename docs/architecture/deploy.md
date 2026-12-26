---
area: deploy
summary: Zet het platform neer op Compose en Kubernetes, en regelt back-up en herstel.
paths:
  - path: deploy
    summary: Bevat de Compose-bestanden, de Helm-charts, de Flux-manifesten, de OpenTofu-code en de lijst met secrets.
  - path: src/srdp/setup
    summary: Bereidt een omgeving voor met herhaalbare stappen voor databases, opslag, sleutels en het beheer van omgevingen.
  - path: src/srdp/backup
    summary: Kopieert een Postgres-dump en de DuckLake-bestanden als één paar naar de back-upbucket.
  - path: src/srdp/hub
    summary: Toont de startpagina met een overzicht van de onderdelen van het platform.
  - path: config/traefik
    summary: Stelt de routering en TLS van Traefik in.
  - path: config/haproxy
    summary: Beperkt via een socketproxy welke delen van de container-API Alloy kan lezen.
  - path: config/prometheus
    summary: Stelt in welke doelen Prometheus uitleest.
  - path: config/grafana
    summary: Bevat de dashboards en databronnen van Grafana.
  - path: config/loki
    summary: Stelt de logopslag van Loki in.
  - path: config/alloy
    summary: Laat Alloy de containerlogs verzamelen.
  - path: Justfile
    summary: Bundelt de taken om het platform te bouwen, te starten en uit te rollen.
  - path: scripts
    summary: Bevat hulpscripts voor onder andere releases, de gedeelde Compose-stack en controles.
  - path: services/hub
    summary: Bouwt het image van de startpagina.
  - path: .github/workflows
    summary: Draait in GitHub Actions de controles, de imagebouw en de releases.
  - path: srdp.toml
    summary: Is de centrale configuratie van het platform, zonder secrets.
---

# Deployment

<!-- lighthouse:begin architecture -->
| Unit | Description |
|---|---|
| [deploy](../../deploy) | Bevat de Compose-bestanden, de Helm-charts, de Flux-manifesten, de OpenTofu-code en de lijst met secrets. |
| [src/srdp/setup](../../src/srdp/setup) | Bereidt een omgeving voor met herhaalbare stappen voor databases, opslag, sleutels en het beheer van omgevingen. |
| [src/srdp/backup](../../src/srdp/backup) | Kopieert een Postgres-dump en de DuckLake-bestanden als één paar naar de back-upbucket. |
| [src/srdp/hub](../../src/srdp/hub) | Toont de startpagina met een overzicht van de onderdelen van het platform. |
| [config/traefik](../../config/traefik) | Stelt de routering en TLS van Traefik in. |
| [config/haproxy](../../config/haproxy) | Beperkt via een socketproxy welke delen van de container-API Alloy kan lezen. |
| [config/prometheus](../../config/prometheus) | Stelt in welke doelen Prometheus uitleest. |
| [config/grafana](../../config/grafana) | Bevat de dashboards en databronnen van Grafana. |
| [config/loki](../../config/loki) | Stelt de logopslag van Loki in. |
| [config/alloy](../../config/alloy) | Laat Alloy de containerlogs verzamelen. |
| [Justfile](../../Justfile) | Bundelt de taken om het platform te bouwen, te starten en uit te rollen. |
| [scripts](../../scripts) | Bevat hulpscripts voor onder andere releases, de gedeelde Compose-stack en controles. |
| [services/hub](../../services/hub) | Bouwt het image van de startpagina. |
| [.github/workflows](../../.github/workflows) | Draait in GitHub Actions de controles, de imagebouw en de releases. |
| [srdp.toml](../../srdp.toml) | Is de centrale configuratie van het platform, zonder secrets. |
<!-- lighthouse:end architecture -->

## Wat het doet

## Hoofdstromen

## Invarianten

## Waar je begint met lezen

## Afgewezen aanpakken

## Bekende valkuilen
