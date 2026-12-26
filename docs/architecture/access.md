---
area: access
summary: Regelt wie inlogt, welke rol iemand heeft en welke dienst welke sleutel krijgt.
paths:
  - path: deploy/opentofu/ovhcloud/lakehouse/access
    summary: Maakt op OVHcloud de identiteiten, rechten en secretdomeinen voor OpenTofu en de secretsynchronisatie.
  - path: deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service
    summary: Maakt op pad C de bucket van het lake, een eigenaar en per dienst een S3-gebruiker met rechten op zijn lagen.
  - path: deploy/opentofu/ovhcloud/lakehouse/modules/secrets
    summary: Bepaalt welke waarden van Postgres, het netwerk en de opslag op welk pad in Secret Manager komen.
  - path: deploy/secrets.toml
    summary: Noemt de secrets van het platform met hun sleutels en het formaat.
  - path: src/srdp/oeapi/auth.py
    summary: Controleert bij de OEAPI-API het token van Zitadel en de rol.
  - path: src/srdp/setup/local_secrets.py
    summary: Maakt lokale secrets en richt Zitadel in, met de rol, de accounts en de Entra-koppeling.
  - path: src/srdp/setup/okms_secrets.py
    summary: Vult Secret Manager van een omgeving van pad C zonder een gegenereerde waarde te vervangen.
  - path: src/srdp/setup/padc_oidc.py
    summary: Richt Zitadel op pad C in met de client van oauth2-proxy, de Entra-koppeling en de rol.
  - path: src/srdp/setup/padc_s3_keys.py
    summary: Meet welke lagen elke S3-sleutel van pad C opent en of S3 een oude sleutel weigert.
  - path: src/srdp/setup/padc_s3_key_replace.py
    summary: Bewaakt dat het vervangen van een gelekte S3-sleutel alleen de gebruiker van die dienst raakt.
---

# Toegang

<!-- lighthouse:begin architecture -->
| Unit | Description |
|---|---|
| [deploy/opentofu/ovhcloud/lakehouse/access](../../deploy/opentofu/ovhcloud/lakehouse/access) | Maakt op OVHcloud de identiteiten, rechten en secretdomeinen voor OpenTofu en de secretsynchronisatie. |
| [deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service](../../deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service) | Maakt op pad C de bucket van het lake, een eigenaar en per dienst een S3-gebruiker met rechten op zijn lagen. |
| [deploy/opentofu/ovhcloud/lakehouse/modules/secrets](../../deploy/opentofu/ovhcloud/lakehouse/modules/secrets) | Bepaalt welke waarden van Postgres, het netwerk en de opslag op welk pad in Secret Manager komen. |
| [deploy/secrets.toml](../../deploy/secrets.toml) | Noemt de secrets van het platform met hun sleutels en het formaat. |
| [src/srdp/oeapi/auth.py](../../src/srdp/oeapi/auth.py) | Controleert bij de OEAPI-API het token van Zitadel en de rol. |
| [src/srdp/setup/local_secrets.py](../../src/srdp/setup/local_secrets.py) | Maakt lokale secrets en richt Zitadel in, met de rol, de accounts en de Entra-koppeling. |
| [src/srdp/setup/okms_secrets.py](../../src/srdp/setup/okms_secrets.py) | Vult Secret Manager van een omgeving van pad C zonder een gegenereerde waarde te vervangen. |
| [src/srdp/setup/padc_oidc.py](../../src/srdp/setup/padc_oidc.py) | Richt Zitadel op pad C in met de client van oauth2-proxy, de Entra-koppeling en de rol. |
| [src/srdp/setup/padc_s3_keys.py](../../src/srdp/setup/padc_s3_keys.py) | Meet welke lagen elke S3-sleutel van pad C opent en of S3 een oude sleutel weigert. |
| [src/srdp/setup/padc_s3_key_replace.py](../../src/srdp/setup/padc_s3_key_replace.py) | Bewaakt dat het vervangen van een gelekte S3-sleutel alleen de gebruiker van die dienst raakt. |
<!-- lighthouse:end architecture -->

## Wat het doet

Dit gebied regelt drie dingen: het inloggen, de rollen en de sleutels per dienst.
De tabel hierboven noemt de belangrijkste bestanden voor toegang.
De inlogstap van Traefik en de verdeling van de secrets over de diensten staan in de configuratie van Compose en de chart, en die horen bij het gebied [deploy](deploy.md).
Pad C is de productieopzet op OVHcloud, met de omgevingen dev, stage en prod.

### Inloggen

Zitadel beheert de accounts en geeft de tokens uit.
Traefik vraagt oauth2-proxy bij elke aanroep van een app of er een geldige sessie is.
Zonder sessie stuurt Traefik de gebruiker door naar het inlogscherm.
De app krijgt daarna de identiteit en het e-mailadres van de gebruiker in headers, en die zijn alleen bedoeld om te tonen.
oauth2-proxy controleert geen rol, dus elke actieve gebruiker van Zitadel opent elke app achter deze login, ook Dagster en de SQL-console.
Met de Entra-koppeling kan elk account van de Entra-tenant zo'n gebruiker worden, zoals [Security](../security.md#who-can-sign-in) beschrijft.

Entra ID is een optionele bron van identiteiten.
Zitadel blijft dan de uitgever van de tokens, zodat de diensten niets van Entra hoeven te weten.
Het setupscript maakt de koppeling `Microsoft` lokaal alleen als de Entra-gegevens zijn ingevuld, en wijzigt de instellingen van een bestaande koppeling niet.
Op pad C maakt `just padc-oidc` dezelfde koppeling.
Het leest de gegevens uit `srdp/srdp-entra` in Secret Manager en stopt als ze daar ontbreken.
Alle omgevingen met Entra delen één app-registratie, en dus één client secret.
[Zitadel en Entra ID](../reference/zitadel-entra.md) beschrijft de inrichting.

`just entra-check` controleert de koppeling op een draaiende omgeving.
Het logt met een echte browser in via Microsoft, zoekt de rol in het token en roept met dat token `GET /catalog/tables` aan.
Die route controleert de rol niet, dus alleen de controle van het token bewijst de rol.
Het recept maakt geen gebruiker aan, dus de eerste login doet een mens.
De controle staat los van de demotest in `e2e/`, zodat die niet van de Entra-tenant afhangt.

### Rollen

De OEAPI-API vraagt de rol `hr-reader`, en leest die uit het token van Zitadel.
`src/srdp/setup/local_secrets.py` maakt de rol aan, en ook een demo-account met de rol en een zonder.
Van de gebruikers die via Entra inloggen, geeft het script de rol alleen aan de ingestelde demogebruiker, in een run na diens eerste login.
Een beheerder kent de rol in Zitadel toe aan elke andere gebruiker.
De rol afleiden uit Entra-groepen is in een spike gemeten en niet gebouwd, zoals [Rollen uit groepen in Entra](../reference/zitadel-entra.md#rollen-uit-groepen-in-entra) beschrijft.
[API](api.md#oeapi) beschrijft de API zelf.

Met Iceberg houdt Lakekeeper eigen rechten op de tabellen bij.
In de meting gaf een rol uit het token van Zitadel daar geen recht, en een synchronisatie bestaat niet.
[Login en rechten in Lakekeeper](../reference/lakekeeper-rechten.md#rollen) beschrijft die meting.

### Aparte sleutels voor schrijven en lezen

Dagster schrijft in het lake, en de apps lezen alleen.
Daarom heeft de catalogus twee databaserollen, en de opslag een schrijfsleutel en een leessleutel.
De ODS, de PostgreSQL-database met de actuele goudrijen voor de OEAPI-API, heeft op dezelfde manier een schrijfrol en een leesrol.
Met Iceberg krijgen Dagster en de apps ook elk een eigen account in Lakekeeper.
`deploy/secrets.toml` noemt elk secret met zijn sleutels.

Op pad C heeft elk van de zes diensten een eigen S3-gebruiker met rechten op de bestanden van alleen zijn eigen lagen.
[De tabel in het runbook](../12-leaked-s3-key.md#find-the-service) noemt de lagen per dienst.
De sleutel van `hr` opent alle zes lagen, omdat één proces de hele HR-keten schrijft en ook het onderhoud van het lake draait.
De sleutel van `duckdb-ui` leest ook alle zes lagen, omdat het een hulpmiddel voor beheerders is.
Een zevende gebruiker is eigenaar van de bucket, want volgens OVHcloud geldt een impliciete weigering niet voor de eigenaar.
Zijn sleutel gaat niet naar Secret Manager en staat alleen in de state en de outputs van OpenTofu.
De twee databaserollen van de catalogus blijven op pad C gedeeld.
Elke dienst met een login op de catalogus ziet daarom de namen, de kolommen en de statistieken van alle tabellen.
Zo'n dienst kan ook de rijen van kleine tabellen lezen, want [die staan in de catalogus zelf](../12-leaked-s3-key.md#what-an-s3-key-does-not-open).

### Rechten voor de uitrol op OVHcloud

`deploy/opentofu/ovhcloud/lakehouse/access` maakt per omgeving een account dat een plan maakt en een account dat het toepast.
De map maakt ook twee secretdomeinen, een voor het dataplatform en een voor de integratielaag.
Elk domein heeft een eigen account waarmee External Secrets de waarden leest.

### Secrets op OVHcloud

De roots in `deploy/opentofu/ovhcloud/lakehouse/envs/<env>` schrijven zelf niet naar Secret Manager.
Ze zetten hun waarden in twee gevoelige outputs, `okms_secrets` en `lake_service_secrets`.
`just padc-secrets` leest die outputs met het plan-account en schrijft ze met het apply-account naar Secret Manager.
Hetzelfde recept schrijft ook gegenereerde secrets en waarden uit lokale bestanden, zoals die van Entra.
Het leest alle paden vóór de eerste schrijfactie, laat een bestaande gegenereerde waarde staan en logt alleen paden en veldnamen.
Een waarde uit OpenTofu of uit een lokaal bestand schrijft het opnieuw als die anders is.
External Secrets zet de waarden daarna in het cluster.

Deze opzet geldt alleen voor de roots in `lakehouse/envs/`.
De integratielaag (`deploy/opentofu/ovhcloud/integration/envs/*`) en de hub (`deploy/opentofu/ovhcloud/lakehouse/hub/router-keys.tf`) beheren de paden met waarden uit OpenTofu nog zelf met de resource `ovh_okms_secret`.
De andere paden van de integratielaag vullen twee recepten.
`just padd-secrets` kopieert of maakt de waarden voor Gravitee, SFTP, SOAP, de databaserollen, de pull-login van dhi.io en het schrijven van metrics.
`just padc-oidc` schrijft de Zitadel-client van UC3, de levering van gewijzigde medewerkers als CSV-bestand.

Deze paden met `ovh_okms_secret` staan in het domein van het dataplatform:

- `mesh/router-auth-key` van de hub, voor elke omgeving met een routersleutel.
- `api-address` onder `integration/`, op dev, stage en prod, met het adres van de Kubernetes-API van het integratiecluster.
- `gateway-entry` onder `integration/`, alleen op dev, met het clientcertificaat en de private sleutel waarmee Traefik de gateway aanroept.
- `srdp/kafka` en per gebruiker `srdp/kafka-<gebruiker>`, alleen op dev zolang Kafka draait.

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

### Een waarde uit OpenTofu bereikt een pod op pad C

1. `just padc-apply` maakt de waarde in een root van `lakehouse/envs/<env>` en zet hem in een gevoelige output.
2. `just padc-secrets` schrijft hem naar Secret Manager als de waarde daar anders is.
3. External Secrets leest elk pad elk uur opnieuw, of direct als een recept daarom vraagt.
4. Een pod die het secret als omgevingsvariabele leest, krijgt een nieuwe waarde pas na een herstart.

### Een gelekte S3-sleutel op pad C vervangen

1. `just padc-s3-key-replace` bewaart de gelekte sleutel in een lokaal bestand met mode 600.
2. Het vervangt de hele S3-gebruiker van die dienst, met zijn credential en policy, en weigert een plan dat iets anders wijzigt.
3. Het schrijft de nieuwe sleutel met `just padc-secrets`, wacht op External Secrets en herstart de pods van de dienst.
4. `just padc-s3-key-check` meet met de bewaarde sleutel tot S3 hem vijf minuten achter elkaar weigert, met `SignatureDoesNotMatch` of `InvalidAccessKeyId`.

[Het runbook](../12-leaked-s3-key.md#replace-the-user) geeft de stappen voor de operator, ook als het recept halverwege stopt.

## Invarianten

- Met S3-opslag bereikt de S3-schrijfsleutel van DuckLake in het Compose-basisbestand alleen `dagster-code` en `srdp-setup`: `tests/deploy/test_compose.py:test_s3_writer_key_reaches_only_dagster_and_the_setup_service`.
- In de chart krijgen `api`, `duckdb-ui`, `marimo` en `streamlit` geen schrijfsecret van de catalogus en geen superuser van Postgres: `tests/deploy/test_chart.py:test_no_app_gets_writer_or_superuser`.
- Met Iceberg krijgen deze vier apps in Compose geen schrijfsecret van Iceberg: `tests/deploy/test_compose_iceberg.py:test_apps_get_no_iceberg_writer_secret`.
- Alleen de API krijgt het toegangstoken van de gebruiker door: `tests/deploy/test_chart.py:test_only_the_api_gets_the_token`.
- Zelfregistratie staat uit in een nieuwe Zitadel uit de chart: `tests/deploy/test_chart.py:test_self_registration_is_off`.
- In de chart voor pad C noemt de pod van elke app en elke code location van het lake alleen het S3-secret van die dienst: `tests/deploy/test_chart.py:test_padc_service_reads_only_its_s3_key`.
- De dienstnamen in de opslagmodule en `okms_secrets.py` zijn gelijk, en het kopcommentaar van `deploy/secrets.toml` noemt ze allemaal: `tests/deploy/test_pad_c.py:test_lake_service_names_agree`.
- In de roots van `lakehouse/envs/` verwijzen de twee outputs voor Secret Manager niet naar de sleutel van de bucketeigenaar: `tests/deploy/test_pad_c.py:test_env_owner_key_stays_out_of_okms`.
- In dezelfde roots hangt de output `lake_service_secrets` van geen andere module af dan de opslagmodule: `tests/deploy/test_pad_c.py:test_env_service_secrets_need_only_storage`.
- Geen root in `lakehouse/envs/` heeft een resource `ovh_okms_secret`, en de test leest de integratielaag en de hub niet: `tests/deploy/test_pad_c.py:test_env_manages_no_okms_secret`.
- Een leesfout bij het vullen van Secret Manager stopt het script voordat het iets schrijft: `tests/setup/test_okms_secrets.py:test_read_error_writes_nothing`.
- Bij het vervangen van een sleutel keurt de controle een plan af dat de bucket wijzigt, of dat de gebruiker, het credential of de policy uit de state niet vervangt: `tests/setup/test_padc_s3_key_replace.py:test_other_plan_is_refused`.
- De plancontrole van een gewone apply meldt het verwijderen van de S3-gebruiker van een dienst: `tests/setup/test_plan_guard.py:test_per_service_user_delete_stops`.
- Het setupscript zet `isAutoCreation` uit in een nieuwe Entra-koppeling: `tests/setup/test_local_secrets.py:test_entra_idp_is_made_without_auto_creation`.
  Zitadel toont bij de eerste login daarom eerst een formulier, en daarna kan de gebruiker het account nog steeds zelf aanmaken.
  Het script zet daarvoor `isCreationAllowed` aan, en de test controleert die instelling niet.
- Een geldig token zonder de rol `hr-reader` krijgt 403 van de tokencontrole van de OEAPI-API: `tests/oeapi/test_auth.py:test_token_without_role_is_403`.

## Waar je begint met lezen

- `src/srdp/oeapi/auth.py` controleert het token en de rol.
- `deploy/secrets.toml` noemt elk secret, zijn sleutels en het formaat.
- `config/traefik/dynamic/srdp.yml` bevat de inlogstap van Compose, en `deploy/kubernetes/srdp-chart/templates/ingress-auth.yaml` die van de chart.
- `src/srdp/setup/local_secrets.py` richt Zitadel in, en `src/srdp/setup/catalog.py` zet de rechten op de catalogus.
- `deploy/opentofu/ovhcloud/lakehouse/access` bevat de rechten voor de uitrol op OVHcloud.
- `deploy/opentofu/ovhcloud/lakehouse/modules/storage-per-service/main.tf` bevat de lagen en de S3-policy per dienst.
- `src/srdp/setup/okms_secrets.py` vult Secret Manager op pad C.
- `e2e/entra_session.py` bevat de stappen en de rolcontrole van `just entra-check`, zonder de browser.

## Afgewezen aanpakken

- [ADR-0005](../adr/0005-authorization-and-data-access.md) wees afdwinging in de engine af, omdat DuckDB en DuckLake geen beveiliging per rij of kolom hebben.
  Afdwinging in elke dienst apart viel af, omdat de garantie dan op meer plekken staat en uiteen kan lopen.
  Een aparte policy-engine is uitgesteld, tot de regels die rechtvaardigen.
- [ADR-0008](../adr/0008-identity-propagation-and-data-contracts.md) wees identiteitsheaders als bewijs van identiteit af, omdat elk proces dat een dienst bereikt zo'n header zelf kan maken.
- [ADR-0009](../adr/0009-data-plane-credential-materialization.md) wees af om rekenkracht te behandelen als datatoegang, omdat het mechanisme, de audit en de manier van falen verschillen.
- [ADR-0014](../adr/0014-ingress-and-login.md) heeft de status voorgesteld, en wijst een operatorroute achter een vlag af, omdat één verkeerde instelling Dagster met schrijfrechten aan het internet hangt.
- [ADR-0015](../adr/0015-operator-access.md) is ook een voorstel, en wijst beheer via de gewone login af, omdat een storing in Zitadel de operators dan buitensluit.
- De paden in Secret Manager als resource in de roots van `lakehouse/envs/` vielen af.
  `ovh_okms_secret` in provider `ovh/ovh` 2.27.0 kent geen import en weigert een bestaand pad, dus een apply na verlies van de state faalt.
  Wachten op import viel ook af, want [de wijziging in de provider](https://github.com/ovh/terraform-provider-ovh/pull/1584) stond op 23 december 2026 nog open zonder review.
  De integratielaag en de hub gebruiken deze resource nog en houden die beperking.
- Bestaande paden vóór de apply verwijderen viel af, omdat het apply-account dan verwijderrecht krijgt op het hele secretdomein, ook op de masterkey van Zitadel.
  Op dev heeft het account dat recht nu wel, voor het opruimen van de Kafka-secrets, en op stage en prod niet.
  De paden door `just padc-down` laten verwijderen helpt niet als de state een pad kwijt is.
- Een S3-sleutel per laag en per dienst viel af, omdat een gelekte pod van `hr` dan nog steeds alle sleutels geeft.
- Een code location per laag geeft de sterkste scheiding, maar viel af omdat de HR-keten dan in vijf processen moet.
- Een eigen S3-gebruiker voor het onderhoud van het lake viel af, omdat die job met de omgeving van `hr` draait en de scheiding dan niets extra beschermt.
- Tijdelijke S3-sleutels kunnen niet, omdat OVHcloud geen STS heeft, de dienst die zulke sleutels uitgeeft.
  Remote signing, waarbij Lakekeeper elke S3-aanvraag ondertekent en de sleutel zelf houdt, viel af, omdat DuckDB 2.0.1 dat niet kent, zoals [Toegang tot S3 op OVHcloud](../reference/ovhcloud-s3-toegang.md#uitkomst-per-route) laat zien.
- De controle van de Entra-login als pytest-test in `e2e/` viel af, omdat de demotest dan van de Entra-tenant afhangt.
- De Entra-koppeling met de hand maken in de console van Zitadel viel af, omdat dat na elke herbouw van een omgeving opnieuw moet.
- Een eigen app-registratie in Entra per omgeving viel af, omdat elk extra client secret een eigen vervaldatum heeft.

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
- Alleen het credential van een gelekte S3-sleutel intrekken is geen noodrem.
  Op 23 december 2026 las een ingetrokken sleutel na ongeveer 1540 s nog steeds.
  Vervang de hele S3-gebruiker en [meet de weigering](../12-leaked-s3-key.md#measure-the-refusal), want ook na het vervangen kan de oude sleutel nog minuten lezen.
- Elke dienstsleutel van pad C kan de bestandsnamen van alle lagen opvragen.
  De policy staat een list op de map van de omgeving toe, omdat de wachtcontainer die map leest.
- DuckLake bewaart kleine tabellen als rijen in de catalogus, en [daar geldt het S3-beleid niet voor](../12-leaked-s3-key.md#what-an-s3-key-does-not-open).
- Op pad C kan de S3-sleutel van `api` de bestanden van `bronze`, `silver` en `quarantine` niet lezen.
  Een preview in de API van een tabel met bestanden in die lagen hoort daarom te falen, en die fout is niet getest.
  Een kleine tabel blijft leesbaar, want haar rijen staan in de catalogus.
- Flux past `deploy/gitops/srdp/ovhcloud/externalsecrets.yaml` na een merge toe, en de chart van een omgeving verandert pas met een nieuwe pin.
  Haal een ExternalSecret daarom pas weg als de chart van elke omgeving zijn Secret niet meer leest, want anders start een pod zonder sleutel.
- Een nieuwe eigenaar vervangt de hele bucket.
  Bij een lek van [de sleutel van de eigenaar](../12-leaked-s3-key.md#replace-the-owner-key) bouw je daarom de omgeving opnieuw op.
- Een apply met `-target` werkt een output niet bij die ook van een andere module afhangt, bleek in een lokale proef met OpenTofu 1.13.13.
  Daarom staat `lake_service_secrets` los van `okms_secrets`.
- Na een apply in `lakehouse/envs/<env>` die een waarde wijzigt, staat de oude waarde in Secret Manager tot `just padc-secrets` klaar is.
- Een nieuw client secret van Entra komt niet vanzelf in een bestaande koppeling, dus [vervang het ook in Zitadel](../reference/zitadel-entra.md#het-client-secret-vervangen).
- Een account uitschakelen in Entra blokkeert alleen een nieuwe login via Entra.
  Een lopende sessie van Zitadel [gaf in de spike nog nieuwe tokens](../reference/zitadel-entra.md#hoe-lang-toegang-blijft).
  Een token blijft geldig tot `exp`, want de OEAPI-API vraagt Zitadel niet per aanroep of het nog geldig is.
- De apps achter de login hebben naast de sessie van Zitadel een eigen sessie, in de cookie van oauth2-proxy.
  Die duurt in de chart 168 uur, en `cookie-refresh` staat nergens aan.
  De gebruiker deactiveren en diens sessies in Zitadel beëindigen, stopt deze sessie daarom niet.
  Een nieuw cookiesecret en een herstart van oauth2-proxy horen alle sessies te beëindigen, zoals [Hoe lang toegang blijft](../reference/zitadel-entra.md#hoe-lang-toegang-blijft) beschrijft.
  Dit gedrag is niet getest.
- Lakekeeper meldt een ontbrekend leesrecht op een tabel als [HTTP 404](../reference/lakekeeper-rechten.md#lezen-en-weigeren), alsof de tabel niet bestaat.
