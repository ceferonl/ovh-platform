# Runbook voor de SRDP-compose op de Beelink

Deze pagina beschrijft hoe de demo-stack op de Beelink start, draait en stopt.
De stack draait onder rootless Podman van de gebruiker die de eigenaar-clone bezit.
De eigenaar-clone is `~/repositories/srdp-hhs-demo-stack`.
De variabele `SRDP_STACK_OWNER` overschrijft dat pad.
De Docker CLI met de Compose-plugin praat via `DOCKER_HOST` met de Podman-socket van die gebruiker.
Traefik bindt alleen op `SRDP_BIND_ADDRESS`, standaard `127.0.0.1`, op poort 80 en 443.
De Mac bereikt de stack via een SSH-tunnel.

## Hostvoorwaarden

Doe deze stappen één keer.
De Beelink draait Fedora met SELinux in de modus enforcing.
De Beelink-override geeft elke bind-mount het label `z`, dus SELinux vraagt geen eigen stap.

1. Laat gebruikers vanaf poort 80 binden, met een bestand in `/etc/sysctl.d/`.

   ```bash
   echo 'net.ipv4.ip_unprivileged_port_start=80' | sudo tee /etc/sysctl.d/90-unprivileged-ports.conf
   sudo sysctl --system
   ```

   Rootless Podman publiceert de poorten van Traefik als de gebruiker, dus de host moet poort 80 en 443 toestaan.
2. Zet als de gebruiker de Podman-socket aan.

   ```bash
   systemctl --user enable --now podman.socket
   ```

3. Zet `DOCKER_HOST` in de shell-omgeving van de gebruiker.

   ```bash
   export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/podman/podman.sock"
   ```

4. Zet de Docker CLI met de Compose-plugin, `uv`, `just` en `mkcert` in het pad van de gebruiker.
5. Log in op `dhi.io` met `just dhi-login`.
6. Maak de mkcert-CA met `mkcert -install`.
   Het commando vraagt `sudo` voor de trust store van het systeem.
7. Controleer dat poort 80 en 443 op loopback vrij zijn.

   ```bash
   ss -ltn '( sport = :80 or sport = :443 )'
   ```

   De uitvoer toont alleen de kopregel.

## De eigenaar-clone maken

Doe deze stappen één keer, als de gebruiker.
Doe ze alleen als geen sessie de stack gebruikt.
Het eenmalig overzetten van de stack die nu draait, staat in issue #84.

1. Clone de repo vanuit een bestaande checkout naar de map van de eigenaar.

   ```bash
   git clone "$(git remote get-url origin)" "${SRDP_STACK_OWNER:-$HOME/repositories/srdp-hhs-demo-stack}"
   ```

2. Verplaats `deploy/docker/.env`, `deploy/docker/certs/`, `deploy/docker/login-client.pat` en `deploy/zitadel-admin/` uit de oude checkout naar dezelfde paden in de eigenaar-clone.
   Gebruik daarvoor `mv`.
   Toon de inhoud van deze bestanden niet, want ze bevatten geheimen.
3. Werk daarna niet in de eigenaar-clone.
   Alleen de `beelink-*`-recepten wijzigen deze map.

## Starten, OIDC instellen en stoppen

Doe deze stappen als de gebruiker, in een eigen worktree met gecommitte code.
De stack draait uit de eigenaar-clone en niet uit je worktree.

1. Start de stack met `just beelink-up`.
   Het recept zet de commit van je worktree op de eigenaar-clone en start de stack daar.
   Het recept weigert als je worktree niet-gecommitte wijzigingen aan gevolgde bestanden heeft.
   Niet-gevolgde bestanden blokkeren de start niet.
   Het recept maakt `deploy/docker/.env` van de eigenaar aan als het ontbreekt.
   Het recept geeft de certificaten bij elke start opnieuw uit.
2. Controleer de status van de stack met `just beelink-status`.
   Het recept toont de houder, de tijden, de commit en de containers die afwijken.
   Voor de volledige lijst draai je in `deploy/docker` van de eigenaar-clone dit commando.

   ```bash
   COMPOSE_FILE="$(just --evaluate beelink_compose_files)" SRDP_DOMAIN="$(just --evaluate domain)" SRDP_LOGIN_PUBLIC_HOST="$(just --evaluate hhs_login_public_host)" docker compose ps -a
   ```

   Elke dienst moet `running` tonen.
   De eenmalige diensten `srdp-setup`, `zitadel-init` en `zitadel-trusted-domain` tonen `exited` met code 0.
   Onder Podman toont `docker compose ps` geen healthstatus.
   Toon die per container met `podman inspect srdp-zitadel --format '{{.State.Health.Status}}'`.
3. Stel de OIDC-app van oauth2-proxy in met `just beelink-oidc`.
4. Stop de stack met `just beelink-down`.

Zet `SRDP_BIND_ADDRESS` in de `.env` van de eigenaar-clone alleen als Traefik op een ander adres dan loopback moet binden.
Een ander adres dan loopback zet de stack open voor het netwerk van dat adres.

## Zitadel na een afgebroken eerste start

Zitadel kan bij de eerste start falen op `Errors.Instance.Domain.AlreadyExists`.
Dat gebeurt als een eerdere start de setup halverwege afbrak.
Deze stappen wissen de Zitadel-database met alle gebruikers, apps en sleutels.

1. Neem de lease met `just beelink-claim`.
2. Wis de database in de Postgres-container.

   ```bash
   docker exec srdp-postgres sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres -c "DROP DATABASE zitadel WITH (FORCE);"'
   ```

3. Verwijder de oude tokens in `deploy/docker` van de eigenaar-clone.

   ```bash
   rm -f login-client.pat ../zitadel-admin/admin.pat
   ```

4. Start de stack opnieuw met `just beelink-up`.
   De dienst `srdp-setup` maakt de database opnieuw aan.

## De stack delen

Meerdere sessies delen één stack.
Een lease in `$XDG_RUNTIME_DIR/srdp-stack/lease.json` bepaalt wie de stack mag wijzigen.
De houder van de lease is het pad van een worktree.
De lease duurt 60 minuten vanaf elk commando van de houder.

Gebruik deze commando's.

| Commando | Wat het doet |
|---|---|
| `just beelink-up` | Neemt of verlengt de lease en zet de commit van je worktree op de stack. |
| `just beelink-run <hhs-recept> [args]` | Draait een `hhs-*`-recept bij de eigenaar. Het weigert `hhs-up`, `hhs-down`, `hhs-zitadel` en recepten zonder `hhs-` vooraan. |
| `just beelink-zitadel [secrets-map]` | Zet de Zitadel-instellingen van de HHs-demo bij de eigenaar, zoals `hhs-zitadel` dat doet. |
| `just beelink-claim [minuten]` | Houdt de lease langer vast. De standaard is 60 minuten en het maximum is 480. |
| `just beelink-release` | Geeft de lease terug. |

Een normale live test ziet er zo uit.

```bash
just beelink-up
just beelink-run hhs-seed reset
just beelink-run hhs-check-orchestration
just beelink-release
```

Als een ander de lease houdt, stopt het commando met exitcode 75.
Het commando stopt ook met exitcode 75 als een commando van een andere worktree het slot langer dan 30 seconden vasthoudt.
Rond dan eerst ander werk af en probeer het opnieuw met `just beelink-up 9`.
Het getal is het aantal minuten dat het recept wacht, met een nieuwe poging elke 15 seconden.
Exitcode 1 betekent bij `beelink-claim`, `beelink-release` en `beelink-status` dat het recept de actie weigert.
`beelink-up`, `beelink-run`, `beelink-oidc`, `beelink-zitadel` en `beelink-down` weigeren ook met exitcode 1.
Als ze niet weigeren, geven ze de exitcode van het recept bij de eigenaar door.
Een andere exitcode dan 0 kan dus ook betekenen dat dat recept faalde.
Exitcode 2 betekent een fout in het gebruik.

`just beelink-status` leest de lease zonder er een te nemen.
Elke sessie mag dat altijd doen.

De recepten `hhs-up` en `hhs-down` weigeren zolang de map van de eigenaar bestaat.
Gebruik op de Beelink altijd de `beelink-*`-recepten.

Een maintainer kan een vastgelopen lease wissen.
Controleer eerst dat de houder niet meer draait.
Verwijder daarna `$XDG_RUNTIME_DIR/srdp-stack/lease.json`.

## OpenMetadata aanzetten

OpenMetadata is een opt-in catalogus met het Compose-profiel `openmetadata`.
`docs/reference/srdp.md` beschrijft het profiel en de volgorde.
Wijzig de `.env` van de eigenaar-clone niet met de hand.
Doe deze stappen in een eigen worktree, met de lease.

1. Zet het profiel en de secrets in de `.env` van de eigenaar met `just beelink-run hhs-openmetadata-env`.
2. Start de stack opnieuw met `just beelink-up`.
   Wacht tot de keten minstens één keer gedraaid heeft.
3. Registreer de callback van `openmetadata.<domein>` met `just beelink-oidc`.
   Doe dit één keer, na de eerste start met het profiel.
4. Vervang het admin-wachtwoord en vul de catalogus met `just beelink-run hhs-openmetadata-setup`.
5. Zet de sensor aan met `just beelink-run hhs-openmetadata-env sensor=on`.
6. Start de stack opnieuw met `just beelink-up`.
7. Controleer de catalogus en de lineage met `just beelink-run hhs-check-openmetadata`.

Met het profiel toont `docker compose ps -a` vier diensten extra.
De eenmalige dienst `openmetadata-migrate` toont `exited` met code 0.
De diensten `openmetadata-db`, `openmetadata-search` en `openmetadata` tonen `running`.

`just beelink-run hhs-openmetadata-stop` en `just beelink-run hhs-openmetadata-start` stoppen en starten alleen de dienst `openmetadata`.

Zet OpenMetadata uit in deze volgorde.

1. Haal het profiel en de sensor uit de `.env` met `just beelink-run hhs-openmetadata-env off`.
2. Stop de stack met `just beelink-down`.
3. Toon de containers met het commando `docker compose ps -a` uit "Starten, OIDC instellen en stoppen".

`beelink-run` vraagt een geslaagde `beelink-up` in de lease, dus de `.env` verandert hier vóór de stop.
Lokaal is de volgorde omgekeerd, zie `docs/reference/srdp.md`.
Compose slaat een inactief profiel over, dus de containers `srdp-openmetadata*` kunnen blijven bestaan (ongetest).
Meld dat in issue #31 als de lijst ze nog toont.

## De stack openen vanaf de Mac

1. Kopieer alleen `rootCA.pem` uit de map die `mkcert -CAROOT` op de Beelink toont naar een eigen map op de Mac.
   De CA-sleutel `rootCA-key.pem` blijft op de Beelink.
2. Vertrouw de CA op de Mac.

   ```bash
   CAROOT="<map>" mkcert -install
   ```

   De Mac vertrouwt nu elk certificaat dat deze CA tekent, voor elk domein.
   De CA-sleutel blijft daarom op de Beelink.
   Maak dit ongedaan als de demo eindigt.

   ```bash
   CAROOT="<map>" mkcert -uninstall
   ```

3. Open de tunnel.

   ```bash
   sudo ssh -F "$HOME/.ssh/config" -N -L 127.0.0.1:443:127.0.0.1:443 <beelink>
   ```

   Vervang `<beelink>` door je eigen SSH-alias.
   Je hebt `sudo` nodig, omdat macOS alleen root poort 443 op loopback laat binden.
   Onder `sudo` wijst `~` in de SSH-config naar de home van root.
   Geef daarom je sleutel mee, bijvoorbeeld `sudo ssh -F "$HOME/.ssh/config" -i "$HOME/.ssh/<sleutel>" -N -L 127.0.0.1:443:127.0.0.1:443 <beelink>`.
   Dat is de betrouwbare route, want dit runbook toetst niet of `sudo` `SSH_AUTH_SOCK` behoudt.
   Bind de tunnel nooit aan `0.0.0.0` en gebruik nooit `-g`, want dan staat de stack open op het netwerk.
4. Open `https://dagster.<domein>` in de browser en log in via Zitadel.
   Het commando `just --evaluate domain` toont het domein.
   De standaardwaarde is `srdp.localhost`.

Poort 443 op de Mac is bezet zolang de tunnel open is.
Een lokale stack op de Mac kan dan niet tegelijk draaien.
