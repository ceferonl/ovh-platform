# Runbook voor de SRDP-compose op de Beelink

Deze pagina beschrijft hoe de demo-stack op de Beelink start, draait en stopt.
De stack draait onder rootless Podman van de gebruiker die de checkout bezit.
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

## Starten, OIDC instellen en stoppen

Doe deze stappen als de gebruiker in de checkout.

1. Start de stack met `just beelink-up`.
   Het recept maakt `deploy/docker/.env` aan als het ontbreekt.
   Het recept geeft de certificaten bij elke start opnieuw uit.
2. Controleer in `deploy/docker` de status van de stack.

   ```bash
   COMPOSE_FILE="$(just --evaluate beelink_compose_files)" SRDP_DOMAIN="$(just --evaluate domain)" SRDP_LOGIN_PUBLIC_HOST="$(just --evaluate hhs_login_public_host)" docker compose ps -a
   ```

   Elke dienst moet `running` tonen.
   De eenmalige diensten `srdp-setup`, `zitadel-init` en `zitadel-trusted-domain` tonen `exited` met code 0.
   Onder Podman toont `docker compose ps` geen healthstatus.
   Toon die per container met `podman inspect srdp-zitadel --format '{{.State.Health.Status}}'`.
3. Stel de OIDC-app van oauth2-proxy in met `just beelink-oidc`.
4. Stop de stack met `just beelink-down`.

Zet `SRDP_BIND_ADDRESS` in `deploy/docker/.env` alleen als Traefik op een ander adres dan loopback moet binden.
Een ander adres dan loopback zet de stack open voor het netwerk van dat adres.

## Zitadel na een afgebroken eerste start

Zitadel kan bij de eerste start falen op `Errors.Instance.Domain.AlreadyExists`.
Dat gebeurt als een eerdere start de setup halverwege afbrak.
Deze stappen wissen de Zitadel-database met alle gebruikers, apps en sleutels.

1. Wis de database in de Postgres-container.

   ```bash
   docker exec srdp-postgres sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres -c "DROP DATABASE zitadel WITH (FORCE);"'
   ```

2. Verwijder de oude tokens in `deploy/docker`.

   ```bash
   rm -f login-client.pat ../zitadel-admin/admin.pat
   ```

3. Start de stack opnieuw met `just beelink-up`.
   De dienst `srdp-setup` maakt de database opnieuw aan.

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
