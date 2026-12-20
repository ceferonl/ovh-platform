# Wijzigingen ten opzichte van SRDP

Basis: `srdp-hub/srdp` @ `5512ad0` (tag `srdp-base-5512ad0`). Licentie van gewijzigde SRDP-bestanden: MPL-2.0. Nieuwe code- en configbestanden: `SPDX-License-Identifier: MPL-2.0`.

| Bestand | Wijziging | Waarom | Upstream? |
|---|---|---|---|
| `.github/workflows/{images,mirror,publish,release,renovate,scans,docs}.yml` | uitgezet in de GitHub-instellingen, bestand ongewijzigd | publiceren naar `ghcr.io/srdp-hub` en vragen secrets van `srdp-hub`; de bestanden blijven omdat twee tests `images.yml` lezen | nee |
| `README.md` | kop bovenaan | zeggen dat dit een kopie is | nee |
| `.github/dependabot.yml` | verwijderd | de demo blijft op `5512ad0`; Dependabot opende bij de eerste push zes bump-PR's (gesloten) | nee |
