# Runbook voor de SRDP-compose op de Beelink

Deze pagina beschrijft hoe de demo-stack op de Beelink start, draait en stopt.
De stack draait onder de rootless Docker-engine van gebruiker `srdp`.
Traefik bindt alleen op `SRDP_BIND_ADDRESS`, standaard `127.0.0.1`, op poort 80 en 443.
De Mac bereikt de stack via een SSH-tunnel.

## Hostvoorwaarden

Doe deze stappen één keer.

1. Geef als admin `rootlesskit` de capability om lage poorten te binden.

   ```bash
   sudo setcap cap_net_bind_service=ep "$(readlink -f "$(command -v rootlesskit)")"
   ```

   Draai deze stap opnieuw na elke update van `rootlesskit`, omdat een pakketupdate de capability verwijdert.
   Herstart daarna als `srdp` de rootless Docker-engine met `systemctl --user restart docker`.
2. Zet als admin `uv`, `just` en `mkcert` in het pad van `srdp`.
3. Clone als `srdp` de repo in de home van `srdp`.
   Alleen `srdp` kan bij de Docker-socket van `srdp`.
   Daarom bezit `srdp` de checkout.
4. Log als `srdp` in op `dhi.io` met `just dhi-login`.
5. Maak als `srdp` de mkcert-CA met `mkcert -install`.
   De stap naar de trust store van het systeem faalt, omdat `srdp` geen sudo heeft.
   De CA staat daarna in de map die `mkcert -CAROOT` toont.
6. Zet als admin `rootCA.pem` uit die map in de trust store van het systeem.

   ```bash
   sudo cp /home/srdp/.local/share/mkcert/rootCA.pem /usr/local/share/ca-certificates/srdp-mkcert.crt
   sudo update-ca-certificates
   ```

   Gebruik het pad dat `mkcert -CAROOT` als `srdp` toont, als het afwijkt.
7. Draai als `srdp` opnieuw `mkcert -install`.
   Het commando slaagt nu zonder sudo, omdat de CA al vertrouwd is.
8. Controleer dat poort 80 en 443 op loopback vrij zijn.

   ```bash
   ss -ltn '( sport = :80 or sport = :443 )'
   ```

   De uitvoer toont alleen de kopregel.

## Starten, OIDC instellen en stoppen

Doe deze stappen als `srdp` in de checkout.

1. Start de stack met `just beelink-up`.
   Het recept maakt `deploy/docker/.env` aan als het ontbreekt.
   Het recept geeft de certificaten bij elke start opnieuw uit.
2. Controleer in `deploy/docker` de status van de stack.

   ```bash
   COMPOSE_FILE="$(just --evaluate beelink_compose_files)" SRDP_DOMAIN="$(just --evaluate domain)" docker compose ps
   ```

   Elke dienst moet `healthy` of `running` tonen.
3. Stel de OIDC-app van oauth2-proxy in met `just beelink-oidc`.
4. Stop de stack met `just beelink-down`.

Zet `SRDP_BIND_ADDRESS` in `deploy/docker/.env` alleen als Traefik op een ander adres dan loopback moet binden.
Een ander adres dan loopback zet de stack open voor het netwerk van dat adres.

## De stack openen vanaf de Mac

1. Kopieer alleen `rootCA.pem` van de Beelink naar een eigen map op de Mac.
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
