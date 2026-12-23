# Ontwerp: OpenTofu-waarden via `padc-secrets` naar Secret Manager (#229)

Issue: #229.
Basis: `main` na de merge van PR #231 (`33a133a`).

## Doel en reden

Een apply van `envs/<env>` slaagt, ook als een pad al in Secret Manager staat.
Nu faalt die apply, omdat `ovh_okms_secret` in `ovh/ovh` 2.27.0 geen import kent en een bestaand pad weigert.
Dat gebeurt als de state een pad kwijt is, en als `just padc-up` (#134) een omgeving herbouwt terwijl het OKMS-domein bleef staan.

## Aanpakken

| Aanpak | Afweging |
|---|---|
| **A. Zes paden naar `just padc-secrets`** (keuze van de maintainer, 2026-12-23) | De apply hangt niet af van de inhoud van Secret Manager, en het apply-account krijgt geen delete-recht. `tofu plan` ziet geen afwijking in de paden meer, en het recept moet na elke apply draaien die een waarde wijzigt |
| B. Bestaande paden vóór de apply verwijderen | OpenTofu blijft eigenaar. Het apply-account krijgt dan een delete-recht op het hele OKMS-domein, dus ook op de Zitadel-masterkey |
| C. Wachten op import in de provider | De minste eigen code. [PR #1584](https://github.com/ovh/terraform-provider-ovh/pull/1584) staat sinds 2026-11-09 open zonder review, en #134 zou daarop wachten |

`padc-down` de paden laten verwijderen viel af, want dat helpt niet als de state een pad kwijt is.

## Ontwerp

**De zes paden** zijn `srdp/srdp-postgres`, `srdp/postgres-ca`, `srdp/srdp-ducklake-s3-writer`, `srdp/srdp-ducklake-s3-reader`, `srdp/srdp-chart-values` en `mesh/routes`.
Hun namen, velden en formaat veranderen niet, dus ESO en de root `hub/` lezen ze zoals nu.

**OpenTofu**

- De module `secrets` houdt de indeling van de vijf paden, en verliest de resource en de variabele `okms_id`.
- Elke root `envs/<env>` krijgt één gevoelige output `okms_secrets`, een map van pad naar data.
- De output bevat `mesh/routes` alleen als `mesh_router` aan staat.
- Elke root krijgt een `removed`-blok met `destroy = false` voor `module.secrets.ovh_okms_secret.this` en `ovh_okms_secret.mesh_routes`.
  De paden verdwijnen uit de state en blijven in Secret Manager.
  Dit werkt met OpenTofu 1.13.13, getest op een lokale state met `terraform_data` in een module.

**`just padc-secrets <env>`**

- Het recept leest `okms_secrets` met het plan-account via `_padc-tofu`, en geeft de JSON via stdin aan `srdp.setup.okms_secrets`.
  Zo komt geen waarde in een argument, een bestand of een log.
- Het schrijven gaat met het apply-account, zoals nu.
- Een pad dat ontbreekt, maakt het aan. Een pad met andere data krijgt een nieuwe versie met de volledige data. Een gelijk pad blijft ongemoeid.
- De gegenereerde platformsecrets houden hun bestaande waarde, zoals nu.
- Het recept leest alle paden vóór de eerste schrijfactie, en logt alleen paden en veldnamen.
- Zonder de output `okms_secrets` stopt het met een fout voordat het iets schrijft. Het recept draait dus voortaan na de eerste apply.
- De client accepteert ook een getal en een lijst als waarde, want `postgres-port` in `srdp/srdp-chart-values` is een getal en `routes` in `mesh/routes` is een lijst.

**Volgorde**

1. `just padc-apply <env>`
2. `just padc-secrets <env>`
3. Met een mesh-router ook `just padc-hub-plan` en `just padc-hub-apply`, want de hub leest `mesh/routes`.

Na een herbouw staan de oude waarden in Secret Manager tot stap 2 klaar is.
`padc-up` (#134) draait stap 2 daarom direct na de apply, en laat ESO daarna opnieuw synchroniseren.
Met Atlantis (#133) hoort stap 2 na elke apply die een van deze waarden wijzigt.

## Testen

- Offline: `tofu test` op de module en op `envs/dev`, met en zonder mesh-router.
- Offline: pytest voor aanmaken, bijwerken, ongemoeid laten, de lijstwaarde, een ontbrekende output, en een log zonder waarden.
- Offline: de recepttest controleert dat het plan-account leest en het apply-account schrijft.
- Live op dev, na afstemming met de maintainer en zonder destroy:
  1. Een apply haalt de paden uit de state.
  2. Een tweede apply slaagt terwijl `srdp/postgres-ca` in Secret Manager staat en niet in de state.
  3. `just padc-secrets dev` draait, en de SHA-256 van `ca.crt` in Secret Manager is gelijk aan die van `postgres_ca_certificate`.

De live run toont ook of de KMS-API een lijst als waarde aanneemt, zodra dev een mesh-router heeft.
Tot dan staat dat punt als open in §12 van de spec van pad C.

## Gevolgen voor andere issues

- **#230:** een destroy laat alle paden staan. Het criterium wordt dat de destroy slaagt zonder delete-recht, en dat `just padc-secrets dev` de zes paden na de herbouw bijwerkt.
- **#134:** `padc-up` draait `padc-secrets` direct na de apply.
- **#192:** de hub-apply met `routed = true` komt na `just padc-secrets dev`, als #229 dan al gemerged is.

## Buiten dit issue

- `mesh/router-auth-key` in de root `hub/` heeft dezelfde beperking. De state van de hub overleeft een herbouw van een omgeving, dus dit pad blijft bij OpenTofu.
- Het apply-account houdt de schrijfacties `okms:apiovh:secret/...`, die na deze wijziging ongebruikt zijn. Ze intrekken vraagt een run van `just padc-access` met extra adminrechten, en past daarom bij #230.

## Documentatie

De bouw werkt §4.2, §6.5 en §12 van de spec van pad C bij, en ook `docs/06-deployment.md`, `docs/11-operator-mesh.md`, `DEMO-CHANGES.md` en het commentaar in `deploy/secrets.toml`.
