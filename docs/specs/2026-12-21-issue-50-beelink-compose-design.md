# Ontwerp: SRDP-compose op de Beelink (#50)

Issue: #50.
Status: goedgekeurd op 2026-12-21.
De spec van #72 (`docs/specs/2026-12-22-issue-72-gedeelde-compose-stack-design.md`) vervangt §3 (clone, `.env`) en §4.3 (recepten) door de eigenaar-clone en de private recepten.

## 1. Doel en afbakening

De volledige SRDP-compose draait op de Beelink, onder de rootless Docker-engine van gebruiker `srdp` (CorneeldH/personal_ai_agent#1903).
De Beelink wordt de machine waar deze repo straks draait en vanaf wordt aangestuurd.
Dit issue zet die machine op.

Drie keuzes liggen vast.

- #50 komt vóór #13. Het bewijst de Beelink-laag met de basis-compose en de dev-override. De HHs-override uit #13 (`deploy/docker/docker-compose.hhs.yml`) schuift aan zodra dat bestand bestaat. Het risico van de Beelink (rootless poorten, loopback, tunnel, OIDC) staat los van de HHs-code, dus het verdwijnt zo eerder.
- De repo staat als clone op de Beelink. Images bouwen en `just` draaien gebeurt daar.
- Traefik bindt op de Beelink gewoon poort 80 en 443 op loopback. Dat kan omdat `rootlesskit` de capability `CAP_NET_BIND_SERVICE` krijgt. Zitadel, oauth2-proxy en de OIDC-callbacks blijven daardoor ongewijzigd.

Buiten dit issue vallen de HHs-override zelf (#13), de Kubernetes-chart en `docker-compose.prod.yml`.

## 2. Waarom geen hoge poort

De stack gaat op elke plek uit van poort 443 zonder poort in de URL.

- Zitadel heeft `ZITADEL_EXTERNALPORT: 443` (`deploy/docker/docker-compose.yml:164`).
- oauth2-proxy gebruikt `--oidc-issuer-url=https://auth.${SRDP_DOMAIN}` zonder poort (`deploy/docker/docker-compose.yml:259`).
- `just docker-oidc` bouwt `auth_url = f"https://auth.{domain}"` (`src/srdp/setup/local_secrets.py:455`) en registreert callbacks `https://{host}/oauth2/callback` (`src/srdp/setup/local_secrets.py:379`).

Met Traefik op een hoge poort zou elk van die plekken een poort moeten krijgen, of moet de browser een andere poort zien dan Zitadel kent.
Docker documenteert twee manieren om rootless toch onder 1024 te binden, namelijk `CAP_NET_BIND_SERVICE` op de `rootlesskit`-binary of een lagere `net.ipv4.ip_unprivileged_port_start`.
De capability is de smalste van de twee, omdat alleen de rootless engine de lage poorten krijgt en niet elk proces op de host.

## 3. Hostvoorwaarden

Deze stappen vallen buiten de repo.
Ze horen in personal_ai_agent of zijn een eenmalige handstap, en de runbook (§5) noemt ze.

| Stap | Door | Waarom |
|---|---|---|
| `setcap cap_net_bind_service=ep $(command -v rootlesskit)` | admin | Traefik bindt 80 en 443 onder rootless Docker |
| `uv`, `just` en `mkcert` in het pad van `srdp` | admin | de recepten gebruiken ze |
| `mkcert -install` met de `CAROOT` van `srdp` | admin, eenmalig | `just docker-tls` roept `mkcert -install` aan (`Justfile:51`), en dat vraagt op Linux sudo |
| `git clone` van de publieke repo in de home van `srdp` | `srdp` | alleen `srdp` kan bij diens Docker-socket, dus `srdp` bezit de checkout en draait `just` |
| `just dhi-login` | `srdp` | de runtime-images bouwen op `dhi.io` (`Justfile:65`) |

Loopback-poort 443 moet op de Beelink vrij zijn.
De implementatie controleert dat met `ss -ltn` voordat de stack start.

Een tweede `mkcert -install` slaat mkcert over als de CA al in de trust store staat.
De implementatie controleert dat gedrag als `srdp`, zonder sudo.
Faalt het, dan krijgen de Beelink-recepten een eigen certificaatstap zonder `-install`.

De `.env` en de certificaten ontstaan op de Beelink zelf, via `just docker-secrets` en `just docker-tls`.
Er gaat geen secret van de Mac naar de Beelink.

## 4. Repo-wijzigingen

### 4.1 `deploy/docker/docker-compose.beelink.yml`

Een nieuw bestand met een `SPDX-License-Identifier: MPL-2.0`-kop.
Het raakt alleen Traefik.

```yaml
services:
  traefik:
    ports: !override
      - "${SRDP_BIND_ADDRESS:-127.0.0.1}:80:80"
      - "${SRDP_BIND_ADDRESS:-127.0.0.1}:443:443"
```

`!override` vervangt de poortlijst volledig.
Zonder die tag voegt Compose de lijsten van de bestanden samen.
Daarmee verdwijnt ook dashboardpoort `8080:8080` uit de dev-override (`deploy/docker/docker-compose.override.yml:11`).
De basis-compose publiceert verder geen poort, want alleen Traefik heeft `ports` (`deploy/docker/docker-compose.yml:130-131`).

`SRDP_BIND_ADDRESS` komt uit de omgeving of uit `deploy/docker/.env`.
De standaard is loopback, en dat past bij de tunnel (§4.3).
Geen adres van de Beelink staat in de repo.

### 4.2 Volgorde van de compose-bestanden

De Beelink-stack laadt deze bestanden, in deze volgorde.

1. `docker-compose.yml`
2. `docker-compose.override.yml`
3. `docker-compose.beelink.yml`
4. `docker-compose.hhs.yml`, alleen als het bestand bestaat

De dev-override blijft nodig.
Hij mount het mkcert-certificaat en `local-tls.yml` in Traefik (`deploy/docker/docker-compose.override.yml:13-15`), laat Traefik en Zitadel als de eigenaar van de sleutel draaien (`:8`, `:24`) en geeft `just docker-oidc` de admin-PAT (`:26`, `:31`).

### 4.3 Justfile

Drie nieuwe recepten zetten `COMPOSE_FILE` op de volgorde uit §4.2 en roepen daarna het bestaande recept aan.

| Recept | Roept aan |
|---|---|
| `beelink-up *args` | `docker-up -d {{args}}` (`Justfile:145`) |
| `beelink-oidc` | `docker-oidc` (`Justfile:155`) |
| `beelink-down` | `docker-down` (`Justfile:160`) |

Een Justfile-variabele bouwt de lijst, met `path_exists` voor de HHs-override.
De bestaande recepten draaien `docker compose` in `deploy/docker`, dus de bestandsnamen in `COMPOSE_FILE` zijn relatief aan die map.
`local_secrets.py`, Zitadel en oauth2-proxy blijven ongewijzigd.

### 4.4 Runbook `docs/demo/beelink-runbook.md`

Een korte pagina in het Nederlands, volgens ASD-STE100 voor procedures.
Ze komt niet in de SRDP-nav van `zensical.toml`, net als `docs/specs/`.

Inhoud:

- de hoststappen uit §3;
- starten (`just beelink-up`), OIDC instellen (`just beelink-oidc`) en stoppen (`just beelink-down`), als `srdp`;
- de Mac vertrouwt eenmalig de mkcert-CA van de Beelink door alleen `rootCA.pem` te kopiëren en `CAROOT=<map> mkcert -install` te draaien, zodat de CA-sleutel op de Beelink blijft;
- de tunnel vanaf de Mac, `sudo ssh -N -L 127.0.0.1:443:127.0.0.1:443 <beelink>`, met `<beelink>` als eigen SSH-alias;
- poort 443 op de Mac is dan bezet, dus een lokale stack op de Mac draait niet tegelijk.

### 4.5 `DEMO-CHANGES.md`

Nieuwe rijen voor `deploy/docker/docker-compose.beelink.yml`, de recepten in `Justfile`, `docs/demo/beelink-runbook.md` en de nieuwe test.
De reden is telkens dat de demo-stack op de Beelink draait onder rootless Docker en alleen op loopback mag binden.

## 5. Testen en bewijs

`tests/deploy/test_compose_beelink.py` krijgt twee tests.

- Elke Traefik-poort in `docker-compose.beelink.yml` begint met `${SRDP_BIND_ADDRESS`. Deze test leest alleen YAML en draait altijd.
- `docker compose config` op de drie bestanden uit §4.2 geeft geen gepubliceerde poort met een lege `host_ip` of `0.0.0.0`. Deze test volgt `render_project` in `tests/deploy/test_compose.py:28-39` en wordt zonder docker overgeslagen (`tests/deploy/test_compose.py:19`).

`tests/deploy/test_pinning.py:50` leest al `deploy/docker/docker-compose*.yml` en dekt de nieuwe override vanzelf.

Het bewijs op de Beelink komt in de PR-body.

- `docker compose ps` als `srdp` toont elke dienst `healthy` of `running`.
- `ss -ltn` toont de poorten van de stack alleen op `127.0.0.1:80` en `127.0.0.1:443`.
- Inloggen vanaf de Mac via Zitadel op de Dagster-UI lukt, met de stappen erbij.

## 6. Aanpassing van het issue

Acceptatiecriterium 1 van #50 wordt: "Een `just`-recept start de stack op de Beelink met de basis-compose, de dev-override en de Beelink-override, en neemt de HHs-override mee zodra #13 die oplevert. `docker compose ps` als `srdp` toont alle diensten `healthy` of `running`."

## 7. Risico's

- Loopback-poort 443 kan op de Beelink bezet zijn door een andere stack. Dan valt de keuze uit §2 om en is een hoge poort met aanpassingen in de OIDC-keten nodig.
- Of `mkcert -install` zonder sudo slaagt als de CA al geïnstalleerd is, is niet gemeten (§3).
- De volledige compose is nog nooit gestart (`docs/specs/2026-12-19-pad-a-srdp-hhs-hr-design.md:192`). Een dienst die op de Beelink niet gezond wordt, is een bevinding voor de PR-body en mogelijk een eigen issue.
