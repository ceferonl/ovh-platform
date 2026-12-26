---
area: access
summary: Regelt wie inlogt, welke rol iemand heeft en welke dienst welke sleutel krijgt.
paths:
  - path: deploy/opentofu/ovhcloud/lakehouse/access
    summary: Maakt op OVHcloud de identiteiten, rechten en secretdomeinen voor OpenTofu en de secretsynchronisatie.
---

# Toegang

<!-- lighthouse:begin architecture -->
| Unit | Description |
|---|---|
| [deploy/opentofu/ovhcloud/lakehouse/access](../../deploy/opentofu/ovhcloud/lakehouse/access) | Maakt op OVHcloud de identiteiten, rechten en secretdomeinen voor OpenTofu en de secretsynchronisatie. |
<!-- lighthouse:end architecture -->

## Wat het doet

Dit gebied regelt drie dingen: het inloggen, de rollen en de sleutels per dienst.
De tabel hierboven noemt één pad, maar de meeste code ligt elders.
De instellingen staan onder `deploy`, de inrichting staat in `src/srdp/setup`, en de tokencontrole van de API staat in `src/srdp/oeapi/auth.py`.

### Inloggen

Zitadel beheert de accounts en geeft de tokens uit.
Traefik vraagt oauth2-proxy bij elke aanroep van een app of er een geldige sessie is.
Zonder sessie stuurt Traefik de gebruiker door naar het inlogscherm.
De app krijgt daarna de identiteit en het e-mailadres van de gebruiker in headers, en die zijn alleen bedoeld om te tonen.
[Security](../security.md#who-can-sign-in) beschrijft wie er mag inloggen.

Entra ID is een optionele bron van identiteiten.
Zitadel blijft dan de uitgever van de tokens, zodat de diensten niets van Entra hoeven te weten.
Het setupscript maakt de koppeling alleen als de Entra-gegevens zijn ingevuld, en wijzigt de instellingen van een bestaande koppeling niet.
[Zitadel en Entra ID](../reference/zitadel-entra.md) beschrijft de inrichting.

### Rollen

De OEAPI-API vraagt de rol `hr-reader`, en leest die uit het token van Zitadel.
`src/srdp/setup/local_secrets.py` maakt de rol aan, en ook een demo-account met de rol en een zonder.
[API](api.md#oeapi) beschrijft de API zelf.

### Aparte sleutels voor schrijven en lezen

Dagster schrijft in het lake, en de apps lezen alleen.
Daarom heeft de catalogus twee databaserollen, en de opslag een schrijfsleutel en een leessleutel.
De ODS heeft op dezelfde manier een schrijfrol en een leesrol.
Met Iceberg krijgen Dagster en de apps ook elk een eigen account in Lakekeeper.
`deploy/secrets.toml` noemt elk secret met zijn sleutels.

In pad C, de productieopzet op OVHcloud, heeft elke dienst een eigen S3-gebruiker met rechten op alleen de lagen die hij nodig heeft.
[Een gelekte S3-sleutel](../12-leaked-s3-key.md) beschrijft hoe je daar een sleutel vervangt.

### Rechten voor de uitrol op OVHcloud

`deploy/opentofu/ovhcloud/lakehouse/access` maakt per omgeving een account dat een plan maakt en een account dat het toepast.
De map maakt ook twee secretdomeinen, een voor het dataplatform en een voor de integratielaag.
Elk domein heeft een eigen account waarmee External Secrets de waarden leest.

## Hoofdstromen

### Een gebruiker opent een app

1. Traefik legt de aanroep voor aan oauth2-proxy.
2. Zonder sessie gaat de gebruiker via oauth2-proxy naar Zitadel, en als de koppeling er is desgewenst door naar Microsoft.
3. Na het inloggen laat Traefik de aanroep door met de identiteitsheaders.

### Een systeem vraagt de OEAPI-API

1. Het systeem haalt met zijn eigen account een token op bij Zitadel.
2. De paden `/persons` en `/organisations` slaan de inlogstap van Traefik over.
3. De API controleert het token zelf, en geeft 401 bij een ongeldig token en 403 zonder de rol.

### Een dienst krijgt zijn sleutel

1. `just docker-secrets` of `just local-secrets` maakt lokaal de ontbrekende waarden, en laat bestaande waarden staan.
2. Met `manage_databases` aan zet `srdp-setup` bij elke uitrol de wachtwoorden van de databaserollen op de ingestelde waarde.
3. Dezelfde stap geeft de leesrol alleen leesrechten op de catalogus.
4. Elke dienst krijgt alleen de secrets die in zijn eigen definitie staan.

## Invarianten

- Met S3-opslag bereikt de S3-schrijfsleutel van DuckLake in het Compose-basisbestand alleen `dagster-code` en `srdp-setup`: `tests/deploy/test_compose.py:test_s3_writer_key_reaches_only_dagster_and_the_setup_service`.
- In de chart krijgen `api`, `duckdb-ui`, `marimo` en `streamlit` geen schrijfsecret van de catalogus en geen superuser van Postgres: `tests/deploy/test_chart.py:test_no_app_gets_writer_or_superuser`.
- Met Iceberg krijgen deze vier apps in Compose geen schrijfsecret van Iceberg: `tests/deploy/test_compose_iceberg.py:test_apps_get_no_iceberg_writer_secret`.
- Alleen de API krijgt het toegangstoken van de gebruiker door: `tests/deploy/test_chart.py:test_only_the_api_gets_the_token`.
- Zelfregistratie staat uit in een nieuwe Zitadel uit de chart: `tests/deploy/test_chart.py:test_self_registration_is_off`.

## Waar je begint met lezen

- `src/srdp/oeapi/auth.py` controleert het token en de rol.
- `deploy/secrets.toml` noemt elk secret, zijn sleutels en het formaat.
- `config/traefik/dynamic/srdp.yml` bevat de inlogstap van Compose, en `deploy/kubernetes/srdp-chart/templates/ingress-auth.yaml` die van de chart.
- `src/srdp/setup/local_secrets.py` richt Zitadel in, en `src/srdp/setup/catalog.py` zet de rechten op de catalogus.
- `deploy/opentofu/ovhcloud/lakehouse/access` bevat de rechten voor de uitrol op OVHcloud.

## Afgewezen aanpakken

- [ADR-0005](../adr/0005-authorization-and-data-access.md) wees afdwinging in de engine af, omdat DuckDB en DuckLake geen beveiliging per rij of kolom hebben.
  Afdwinging in elke dienst apart viel af, omdat de garantie dan op meer plekken staat en uiteen kan lopen.
  Een aparte policy-engine is uitgesteld, tot de regels die rechtvaardigen.
- [ADR-0008](../adr/0008-identity-propagation-and-data-contracts.md) wees identiteitsheaders als bewijs van identiteit af, omdat elk proces dat een dienst bereikt zo'n header zelf kan maken.
- [ADR-0009](../adr/0009-data-plane-credential-materialization.md) wees af om rekenkracht te behandelen als datatoegang, omdat het mechanisme, de audit en de manier van falen verschillen.
- [ADR-0014](../adr/0014-ingress-and-login.md) heeft de status voorgesteld, en wijst een operatorroute achter een vlag af, omdat één verkeerde instelling Dagster met schrijfrechten aan het internet hangt.
- [ADR-0015](../adr/0015-operator-access.md) is ook een voorstel, en wijst beheer via de gewone login af, omdat een storing in Zitadel de operators dan buitensluit.

## Bekende valkuilen

- Een verschil tussen het domein, de redirect in Zitadel en de uitgever in oauth2-proxy geeft een [inloglus](../07-troubleshooting.md#oauth-login-loops-or-401s).
- Een nieuwe rol staat pas in het token nadat de gebruiker opnieuw inlogt.
- Een Entra-gebruiker bestaat pas in Zitadel na de eerste aanmelding, en kan pas daarna de rol krijgen.
- Draaide `srdp-setup` niet, dan meldt een app [`permission denied for table ducklake_metadata`](../07-troubleshooting.md#an-app-fails-with-permission-denied-for-table-ducklake_metadata).
- Mist de tijdelijke beheerderspolicy extra leesrechten, dan leest de refresh in `deploy/opentofu/ovhcloud/lakehouse/access` de OKMS-domeinen als verwijderd.
  Een 403 in dat plan betekent dat je niet weet of er een wijziging is.
  Stop dan en vraag de maintainer wat de volgende stap is, want ruimere rechten in die policy vragen een nieuw akkoord.
  Pas zo'n plan nooit toe, ook niet met een los `tofu apply`, want dat mist de plancontrole van `just padc-access`.
  Een ander ontbrekend recht in deze policy geeft een [tainted OKMS-domein](../06-deployment.md#repair-a-tainted-okms-domain).
- Een geldige, nieuwe S3-sleutel kan tijdelijk [`SignatureDoesNotMatch`](../07-troubleshooting.md#new-s3-keys-fail-with-signaturedoesnotmatch) geven, ook een tijd na het aanmaken.
