# Spike: rollen uit groepen in Entra ID

Dit is testcode voor #167.
De uitkomsten staan in `docs/reference/zitadel-entra.md`, onder *Rollen uit groepen in Entra*.

De spike heeft [mkcert](https://github.com/FiloSottile/mkcert), Docker en Google Chrome nodig.

1. Start de stack met `just spike-entra-up`.
2. Start in een tweede terminal de webhook, de nagebootste provider en de HR-API met `just spike-entra-serve`.
3. Draai de tests met `just spike-entra-test`.
4. Ruim alles op met `just spike-entra-down`.

## Meten met Entra ID

1. Maak een app-registratie met de redirect-URI `https://auth.spike167.localhost:8443/idps/callback`.
2. Voeg de groups-claim toe, zoals `docs/reference/zitadel-entra.md` beschrijft.
3. Zet `ENTRA_SPIKE_APP_TENANT_ID`, `ENTRA_SPIKE_APP_CLIENT_ID` en `ENTRA_SPIKE_APP_CLIENT_SECRET` in `~/.config/platform/entra-spike-app.secrets`, met mode 600.
4. Koppel de groep met `uv run python spikes/entra-groepen/run.py entra <groep-ID>`.
5. Start `just spike-entra-serve` opnieuw.
6. Log in met `uv run --with playwright python spikes/entra-groepen/person.py <profiel>`.

Een persoon typt het wachtwoord zelf in het venster van Microsoft.
