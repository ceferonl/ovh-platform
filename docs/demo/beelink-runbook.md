# Runbook voor de SRDP-compose op de Beelink

Deze pagina beschrijft hoe de demo-stack op de Beelink start, draait en stopt.
De stack draait onder de rootless Docker-engine van gebruiker `srdp`.
Traefik bindt alleen op `SRDP_BIND_ADDRESS`, standaard `127.0.0.1`, op poort 80 en 443.
De Mac bereikt de stack via een SSH-tunnel.

## Hostvoorwaarden

Doe deze stappen één keer.

1. Geef als admin `rootlesskit` de capability om lage poorten te binden.

   ```bash
   sudo setcap cap_net_bind_service=ep "$(command -v rootlesskit)"
   ```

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
8. Controleer dat poort 443 op loopback vrij is.

   ```bash
   ss -ltn 'sport = :443'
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

## De stack openen vanaf de Mac

1. Kopieer alleen `rootCA.pem` van de Beelink naar een eigen map op de Mac.
   De CA-sleutel `rootCA-key.pem` blijft op de Beelink.
2. Vertrouw de CA op de Mac.

   ```bash
   CAROOT="<map>" mkcert -install
   ```

3. Open de tunnel.

   ```bash
   ssh -N -L 127.0.0.1:443:127.0.0.1:443 <beelink>
   ```

   Vervang `<beelink>` door je eigen SSH-alias.
   Faalt de bind op poort 443, start de tunnel dan met `sudo`.
   Geef daarbij je SSH-config mee met `-F "$HOME/.ssh/config"`.
4. Open `https://dagster.srdp.localhost` in de browser en log in via Zitadel.

Poort 443 op de Mac is bezet zolang de tunnel open is.
Een lokale stack op de Mac kan dan niet tegelijk draaien.
