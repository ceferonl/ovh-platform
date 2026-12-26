# OpenMetadata als catalogus op pad C (ontwerp)

Issue: #117, milestone 1 "Pad C: productie-inrichting op OVHcloud".
Status: goedgekeurd, ontworpen op 22 december 2026.
De afwijkingen bij de bouw staan in §15.
Bouwt voort op de [spec van pad C](2026-12-22-pad-c-ovhcloud-productie-design.md) en op #31, dat [OpenMetadata als datacatalogus](../reference/datacatalogus.md) in Compose zet.

## 1. Doel en afbakening

Elke omgeving van pad C krijgt OpenMetadata als catalogus naast Marquez.
Beheerders zien daar de tabellen van de HR-keten, met de lineage van de bron tot platinum.

De besluiten van de maintainer op #31 blijven gelden.

- Dagster stuurt OpenLineage naar OpenMetadata, naast Marquez.
- In de catalogus staan de DuckLake-tabellen en de bron `hr-source`.
- De acceptatie is een smoke-test via REST.

Voor pad C heeft de maintainer op 22 december 2026 de antwoorden uit §2 gekozen.
Alleen beheerders gebruiken de catalogus.

Buiten dit ontwerp vallen:

- toegang voor medewerkers van de HHs en SSO binnen OpenMetadata,
- eigenaren, glossary, datakwaliteit en de ingestion-container van OpenMetadata,
- een wijziging aan pad A of aan Marquez,
- echte HHs-data.

## 2. De vier ontwerpvragen

| # | Vraag | Antwoord |
|---|---|---|
| O1 | Hoe komt OpenMetadata op de clusters? | Een eigen HelmRelease via Flux, met de upstream-chart `openmetadata` 2.1.2 en waarden per leaf |
| O2 | Welke database? | Een database `openmetadata` met een eigen rol op de managed Postgres van de omgeving |
| O3 | Welke zoekindex? | OpenSearch 3.4.0 met één node in het cluster |
| O4 | Hoe loggen gebruikers en Dagster in? | De basic-login van OpenMetadata, op een operator-route achter de mesh en oauth2-proxy, met een eigen RSA-sleutel |

### Afgewogen alternatieven

**O1, installatie.**
Een subchart in de SRDP-chart koppelt elke upgrade van OpenMetadata aan een release van SRDP, en brengt hem ook naar kind en pad B.
Losse manifesten bouwen de migratiestap, de probes en de secret-koppelingen na die de upstream-chart al heeft.

**O2, database.**
Een eigen Postgres in het cluster geeft een tweede plek met state zonder managed back-up.
Dat gaat in tegen beslissing C6 van pad C.

**O3, zoekindex.**
Managed OpenSearch van OVHcloud valt af op de versie.
OVHcloud biedt 2.19 en 3.3, en OpenMetadata vraagt minstens 3.4.0 (docs, zie Bronnen).
Elasticsearch 9.3.0 is getest in de spike van #31, maar de standaarddistributie valt onder de Elastic License.
OpenSearch is Apache-2.0 en wordt door OpenMetadata ondersteund, maar is hier nog niet getest.
Biedt OVHcloud later 3.4 of hoger, dan is een overstap een wijziging van host, login en TLS plus een herindexering.

**O4, login.**
OIDC met Zitadel geeft elke gebruiker een eigen account.
Het vraagt een tweede OIDC-client, een publieke of extra route en een bot-token dat na elke herbouw opnieuw ontstaat.
Dat past bij een catalogus voor medewerkers, en die is nu geen doel.
Het nadeel van de basic-login is dat beheerders één admin-account delen, zodat niet zichtbaar is wie iets wijzigt.
De overstap naar OIDC kan later met dezelfde database en index.

## 3. Bewijs

Beweringen over OpenMetadata en OpenSearch komen uit de documentatie en de broncode van de genoemde versies.
Beide charts zijn op 22 december 2026 met Helm 3.19.0 en de waarden uit dit ontwerp gerenderd.
Ze zijn niet op MKS uitgevoerd, dus §11 noemt wat de bouwer eerst moet bewijzen.
Verwijzingen `PC` gaan naar de spec van pad C en `S31` naar die van #31.
De spec van #31 staat niet meer in de repo.

## 4. Flux en Helm

```
deploy/gitops/
  openmetadata/base/
    kustomization.yaml
    helmrepository.yaml        openmetadata en opensearch
    helmrelease-search.yaml    openmetadata-search
    helmrelease.yaml           openmetadata
    externalsecrets.yaml
    networkpolicies.yaml
    ingress.yaml
  clusters/ovhcloud/<env>/apps/
    openmetadata-values.yaml   patch per omgeving
```

De Kustomization `apps` van elke leaf neemt de base op, naast `srdp/base` (PC §6.1).
De base komt niet in de leaf `demo` van pad B.
Alles draait in de namespace `srdp`, omdat de Secrets, de login-middlewares en Dagster daar al staan.

| HelmRelease | Chart | Wacht op |
|---|---|---|
| `openmetadata-search` | `opensearch` 3.4.0 van `https://opensearch-project.github.io/helm-charts` | niets |
| `openmetadata` | `openmetadata` 2.1.2 van `https://helm.open-metadata.org` | `openmetadata-search` en de HelmRelease van SRDP |

De afhankelijkheid van SRDP is nodig omdat `srdp-setup` de database maakt.
Die Job is een post-install-hook (`deploy/kubernetes/srdp-chart/templates/setup-job.yaml:9`), en Helm wacht op hooks, ook met `disableWait`.
SRDP hangt zelf niet van OpenMetadata af, zodat een storing in de catalogus het platform niet tegenhoudt.

### Images

Beide charts plakken repository en tag aan elkaar, dus de digest staat achter de tag.

| Image | Tag |
|---|---|
| `docker.io/openmetadata/server` | `2.1.2@sha256:0a9eebfc52f076373d3e4b2fb7cc9986b638f0ee3d75a2ef532ee3eee2ced515` |
| `docker.io/opensearchproject/opensearch` | `3.4.0@sha256:1647ce2e07371f1ac8bbad28890a64ef77c5a694a61f656120f0ace09e66bf48` |

`tests/deploy/test_pinning.py:102-115` controleert alleen de SRDP-chart.
Dit issue voegt een test toe die ook elke image en chartversie in `deploy/gitops/openmetadata/` controleert.

De chart van OpenSearch leest de tag als versienummer en rendert niet met een digest erin.
`openmetadata-search` zet daarom ook `majorVersion: "3"` *(eigen keuze na spec-review, r1-f2)*.

### Vaste waarden van de chart

- `pipelineServiceClientConfig.enabled` en `deployPipelinesConfig.enabled` staan op `false`, want er is geen ingestion-container (S31 §3).
- `pipelineServiceClientConfig.airflow.auth.enabled` staat ook op `false`. Anders verwijst elke container nog naar het Secret `airflow-secrets`, dat niet bestaat, en start de pod niet *(eigen keuze na spec-review, r1-f3)*.
- `reindexConfig.enabled` blijft `true`. De chart maakt dan een CronJob `cron-reindex` met `suspend: true`, die een beheerder met de hand start.
- `reindexConfig.additionalArgs` is `--force` (§6).
- `testConnection.enabled` en `automountServiceAccountToken` staan op `false`.
- De pod draait als gebruiker `65532`, zonder capabilities en zonder privilege escalation.
- `enableSelfSignup` staat op `false`.

De migratie van de database draait als init-container van de chart, bij elke start.
Beide HelmReleases krijgen een `timeout` van 15 minuten, omdat de eerste migratie en het ophalen van het image langer kunnen duren dan de standaard van 5 minuten.

## 5. Database

De leaf voegt één rij toe aan `setup.databases`, volgens C17 van pad C.

```yaml
setup:
  databases:
    - name: openmetadata
      role: openmetadata
```

Helm vervangt een lijst in zijn geheel, dus de leaf noemt ook alle andere databases.
De standaardwaarden van de chart blijven gelijk, want `tests/deploy/test_chart.py:87-94` legt die vast.

`setup-job.yaml:41-65` geeft een vaste lijst rolwachtwoorden door.
De chart moet er daarom een kunnen toevoegen.
Is het mechanisme van #130 voor de rol van `hr-source` algemeen bruikbaar, dan gebruikt dit issue dat.
Anders komt er een waarde `setup.extraPasswords`, een lijst van rol, Secret-naam en Secret-key die standaard leeg is.

De verbinding gebruikt `sslmode=verify-full` met de CA uit het Secret `postgres-ca`, zoals PC §6.3 voor elke component eist.

- `database.dbScheme` is `postgresql` en `driverClass` is `org.postgresql.Driver`.
- `database.dbParams` is `sslmode=verify-full&sslrootcert=/pg-ca/ca.crt`. De CA komt binnen met `extraVolumes` en `extraVolumeMounts`, die de chart ook aan de migratie geeft.
- Host en poort komen met `valuesFrom` uit het Secret met de OpenTofu-outputs.
- De verbindingspool gaat van maximaal 50 naar 20 en van minimaal 10 naar 5. `DB_CONNECTION_POOL_MIN_IDLE` krijgt ook 5, want die staat in de server standaard op 20 en heeft geen chartwaarde.

De migraties maken de extensies `pgcrypto` en `pg_trgm`.
PostgreSQL laat de eigenaar van een database die zelf installeren, dus de rol heeft geen superuser nodig.
OpenMetadata vraagt PostgreSQL 15 of hoger, en #126 kiest dus minstens die versie.

## 6. Zoekindex

- Eén node (`singleNode: true`), met een volume van 8 GiB en een heap van 1 GB.
- `node.store.allow_mmap: false`, zodat geen geprivilegieerde container `vm.max_map_count` hoeft te wijzigen.
- `persistence.enableInitChown: false`. De chart start anders een init-container met `busybox:latest`, zonder digest. `fsGroup` regelt de rechten op het volume.
- De security-plugin staat uit. Er is geen wachtwoord en geen TLS binnen het cluster.
- Een NetworkPolicy laat alleen de pods van OpenMetadata toe, op poort 9200.

De NetworkPolicy is daarmee de enige grens voor de index.
Of MKS NetworkPolicy afdwingt is nog open (PC §12), dus de live-test in §10 bewijst het.
Dwingt MKS het niet af, dan gaat de security-plugin aan met een wachtwoord en TLS voordat de index in gebruik gaat.

De index bevat niets dat niet ook in Postgres staat en krijgt geen back-up.
Na verlies start een beheerder een Job uit `cron-reindex`.
Die draait met `--force`. Zonder die vlag vergelijkt OpenMetadata alleen hashes in Postgres, slaat het werk over en eindigt toch met code 0 *(eigen keuze na spec-review, r1-f4)*.

## 7. Route en login

De catalogus staat op `openmetadata.ops.<domain>`, met IngressClass `srdp-traefik-private` (PC §7).
De naam is alleen via de mesh bereikbaar.
De hub krijgt er per omgeving één record voor in het bestand van `extra_records_path` (PC §5.1).
Het wildcard-certificaat voor `*.ops.<domain>` van #132 dekt de naam.

| Pad | Backend | Middleware |
|---|---|---|
| `/oauth2` | `srdp-oauth2-proxy` | geen |
| `/api` | `openmetadata:8585` | `oauth-auth` |
| `/` | `openmetadata:8585` | `oauth-errors` en `oauth-auth` |

De middlewares bestaan al in `deploy/kubernetes/srdp-chart/templates/ingress-auth.yaml:2-47`.
`oauth-errors` vervangt elke 401 en 403 door de loginpagina.
De UI moet een eigen 401 van OpenMetadata zelf zien, dus `/api` krijgt die middleware niet (S31 §9).

Het OIDC-recept van #131 registreert de callback van deze host bij de client van oauth2-proxy.
De beheerder logt eerst in bij Zitadel en daarna bij OpenMetadata met het admin-account.
Hij leest het wachtwoord uit Secret Manager.

Een tweede NetworkPolicy laat op poort 8585 alleen de privé Traefik en de pods van `hhs-hr` toe.
De policy van de upstream-chart blijft uit, omdat die elke bron toelaat en policies bij elkaar optellen.

### Eigen RSA-sleutel

Het image bevat een publiek bekende sleutel waarmee de server tokens ondertekent (S31 §8).
Wie de server bereikt, kan daarmee een admin-token maken.
Pad C vervangt die sleutel door het sleutelpaar uit `srdp-openmetadata-jwt`.

De chart heeft daarvoor `jwtTokenConfiguration.keysSecret`, maar versie 2.1.2 rendert ongeldige YAML als die samen met `extraVolumeMounts` staat.
De CA van Postgres gebruikt `extraVolumeMounts` al (§5).
Het sleutelpaar komt daarom ook met `extraVolumes` en `extraVolumeMounts` binnen, op `/jwt` *(eigen keuze na spec-review, r1-f1)*.
`rsapublicKeyFilePath` is `/jwt/public_key.der` en `rsaprivateKeyFilePath` is `/jwt/private_key.der`.
`keysSecret.secretRef` blijft leeg.
Een test eist die mount, die twee paden en een gezette `fernetkey.secretRef`.

## 8. Secrets

| Secret | Key | Formaat |
|---|---|---|
| `srdp-openmetadata` | `db-password` | `alnum:24` |
| `srdp-openmetadata` | `admin-password` | `zitadel-password`, met hoofdletter, kleine letter, cijfer en symbool |
| `srdp-openmetadata` | `fernet-key` | nieuw formaat, 32 willekeurige bytes in base64 |
| `srdp-openmetadata-jwt` | `private_key.der` en `public_key.der` | nieuw formaat, één RSA-sleutelpaar van 2048 bits in DER, in Secret Manager als base64 |

De Secrets komen in `deploy/secrets.toml`, zoals `AGENTS.md` eist.
Dat bestand vult nu ook de `.env` van Compose en de Secrets van kind (`src/srdp/setup/local_secrets.py:807-810`).
De namen `OPENMETADATA_DB_PASSWORD`, `OPENMETADATA_ADMIN_PASSWORD` en `OPENMETADATA_FERNET_KEY` zouden dan samenvallen met die van #31, die een eigen recept heeft.
Een rij krijgt daarom een optioneel veld `scope = "padc"`.
`just docker-secrets` en `just local-secrets` slaan zo'n rij over, en `just padc-secrets` van #127 maakt hem.
Pad A en kind veranderen zo niet.

`just padc-secrets` maakt het sleutelpaar in één keer en vervangt een bestaande waarde nooit.
De private sleutel is PKCS#8 en de publieke sleutel is X.509 SubjectPublicKeyInfo.
De server leest alleen die vormen, en meldt een andere vorm alleen in zijn log. Een test controleert beide *(eigen keuze na spec-review, r1-f6)*.
Ontbreekt één helft van het paar, dan stopt het recept met een melding.
ESO decodeert de base64 naar het DER-bestand.

Alleen `srdp-setup` en OpenMetadata lezen `db-password`.
Alleen `hhs-hr` leest `admin-password`.

## 9. Dagster en de catalogus

De code komt uit #31 en zit in het image van `hhs-hr`: de sensor `hhs_hr_openmetadata_sensor`, het setup-commando en de smoke-test (S31 §5-7 en §11).
Pad C voegt daar alleen configuratie en een recept aan toe.
De leaf zet drie variabelen op de code location `hhs-hr` van #130.

| Variabele | Waarde |
|---|---|
| `OPENMETADATA_ENABLED` | `true` |
| `OPENMETADATA_URL` | `http://openmetadata:8585` |
| `OPENMETADATA_ADMIN_PASSWORD` | uit `srdp-openmetadata/admin-password` |

De namen in de catalogus zijn gelijk aan die van #31, ook al is `hr-source` op pad C een database op de managed Postgres (C15).

### Volgorde bij een verse installatie

OpenMetadata start met een standaardwachtwoord, en het setup-commando vervangt dat.
Een sensor die eerder inlogt, faalt, en na drie mislukte logins blokkeert OpenMetadata het account tien minuten.
In Compose lost #31 dat op door de sensor later in `.env` aan te zetten.
Op pad C zou dat na elke herbouw een extra commit vragen.

De sensor krijgt daarom een instelling `OPENMETADATA_SENSOR_AUTOSTART`, standaard `true`, die de leaf op `false` zet.
De sensor bestaat dan wel, maar staat stil tot iemand hem start.
Dagster bewaart die stand in zijn eigen database, dus een nieuwe release houdt hem aan en een herbouwde omgeving begint weer gestopt.

`just padc-openmetadata-setup <env>` doet over de mesh het volgende.

1. Wacht tot `openmetadata` Ready is.
2. Draait `python -m etl.openmetadata_setup` in de pod van `hhs-hr`. Zolang een bronstabel ontbreekt, probeert het recept opnieuw, tot 30 minuten. De keten draait elke tien minuten (`projects/hhs-hr/src/etl/orchestration.py:29`).
3. Start de sensor.

Het recept mag opnieuw draaien.
`just padc-check-openmetadata <env>` draait de smoke-test van #31 op dezelfde manier.

### Opbouwen en afbreken

`just padc-up` draait `padc-openmetadata-setup` na het OIDC-recept.
`just padc-down` verwijdert de HelmReleases `openmetadata` en `openmetadata-search` en daarna het volume van de index, vóór `tofu destroy`.
Zonder die stap kan een betaald volume achterblijven.
#134 bouwt beide recepten, en een comment op dat issue vraagt deze stappen.

### Geheugen

De spike van #31 mat in rust 1,2 GB voor de server en 1,5 GB voor Elasticsearch.
Elke pod vraagt daarom 1,5 GiB aan met een limiet van 2,5 GiB.
Een omgeving heeft dus minstens 3 GiB extra nodig, en de nodepool van #124 moet dat dragen.

## 10. Testen en acceptatiecriteria

Dit issue levert eerst de spec.
Na goedkeuring vervangen deze criteria voor de bouw de huidige twee, zodra die zijn afgevinkt.

- [ ] **AC1, manifesten.** `kustomize build` slaagt op elke leaf van pad C met OpenMetadata, en de leaf `demo` bevat het niet. Bewijs: `uv run pytest tests/deploy`.
- [ ] **AC2, veilige waarden.** Tests bewijzen dat elke image een digest heeft, dat de RSA- en Fernet-sleutel uit een Secret komen, dat de route class `srdp-traefik-private` heeft en dat geen leaf een secretwaarde bevat.
- [ ] **AC3, render.** Een test rendert beide upstream-charts met `helm template`, op de gepinde versie en met de samengevoegde waarden van elke leaf. Hij controleert in de uitvoer de digests, de mounts en dat elke verwijzing naar een Secret in §8 of in PC staat *(eigen keuze na spec-review, r1-f5)*.
- [ ] **AC4, pad A en kind.** Tests bewijzen dat `docker-secrets` en `local-secrets` rijen met `scope = "padc"` overslaan. `git diff --stat` in de PR toont geen wijziging in `deploy/docker/`.
- [ ] **AC5, server.** `flux get helmreleases` toont `openmetadata` en `openmetadata-search` Ready in dev, als verse installatie.
- [ ] **AC6, catalogus en lineage.** Na `just padc-openmetadata-setup dev` en één geslaagde run eindigt `just padc-check-openmetadata dev` met code 0.
- [ ] **AC7, toegang.** De UI opent over de mesh na beide logins. `curl --resolve` op het publieke IP geeft 404. OpenMetadata weigert het wachtwoord `admin` en een token dat met de meegeleverde sleutel is ondertekend.
- [ ] **AC8, netwerk.** Een pod zonder toegestaan label krijgt geen verbinding met poort 9200 van de index en poort 8585 van de server.
- [ ] **AC9, herindexeren.** Na het verwijderen van het volume van de index en een Job uit `cron-reindex` eindigt `just padc-check-openmetadata dev` weer met code 0 *(eigen keuze na spec-review, r1-f4)*.
- [ ] **AC10, isolatie.** Met `openmetadata` op nul replica's slaagt een run van de keten, en de Marquez-sensor ook.

De PR noemt bij AC5 tot en met AC10 de regio, de Kubernetes-versie en een verse installatie.
Stage en prod volgen in #134.

## 11. Eerst bewijzen

De bouwer test deze punten in dev voordat hij de rest afmaakt.

- OpenMetadata 2.1.2 met OpenSearch 3.4.0, inclusief de lineage-API. Werkt het niet, dan is Elasticsearch 9.3.0 uit #31 de terugval.
- De migratie op de managed Postgres met een gewone rol en `verify-full`.
- De dubbele login in de browser, omdat de UI een eigen Bearer-token langs oauth2-proxy stuurt.
- Of de symbolen uit het formaat `zitadel-password` voldoen aan de wachtwoordregel van OpenMetadata.
- Het starten van de sensor vanuit het recept, met de Dagster-CLI of GraphQL.
- Het aantal verbindingen dat het Postgres-plan van #126 toelaat, naast een pool van 20.

## 12. Afhankelijkheden

De bouw wacht op deze issues, en #117 krijgt een `blocked_by`-relatie naar elk daarvan.

| Issue | Wat dit ontwerp nodig heeft | Relatie |
|---|---|---|
| #126 | de managed Postgres, `postgres-ca` en `verify-full` | bestaat |
| #127 | ESO, de ClusterSecretStore, de Kustomization `apps` en `just padc-secrets` | bestaat |
| #31 | de sensor, het setup-commando en de smoke-test | nieuw |
| #130 | de code location `hhs-hr` en `hr-source` op Kubernetes | nieuw |
| #131 | SRDP als HelmRelease, `setup.databases` in de leaf en het OIDC-recept | nieuw |
| #132 | de privé Traefik, het certificaat voor `*.ops.<domain>` en de records in de hub | nieuw |

#134 is geen blokkade.
Dat issue krijgt een comment over `padc-up`, `padc-down` en de uitrol naar stage en prod.
#124 krijgt een comment over het extra geheugen.

## 13. Documentatie

- `docs/06-deployment.md` krijgt bij pad C een korte sectie over setup, smoke-test en herindexeren.
- `DEMO-CHANGES.md` noemt de wijzigingen in de SRDP-chart en in `src/srdp/setup/local_secrets.py`.
- ADR 0003 blijft gelden, want Marquez blijft de lineage-backend van het platform. Er komt geen nieuwe ADR.

## 14. Zelf gekozen

De maintainer koos O1 tot en met O4 en de doelgroep.
De ontwerper koos het volgende.

| Keuze | Reden |
|---|---|
| Namespace `srdp` | Secrets en middlewares hoeven niet dubbel te bestaan. |
| OpenSearch zonder security-plugin, met een NetworkPolicy | De index bevat alleen metadata van synthetische data, en één grens is eenvoudiger te beheren. |
| Veld `scope` in `deploy/secrets.toml` | Er blijft één lijst met secrets, en pad A verandert niet. |
| Sensor start gestopt | Een herbouwde omgeving heeft geen extra commit nodig. |
| Dagster logt in als admin | Dezelfde keuze als #31. |

## 15. Afwijkingen bij de bouw

| Spec | Bouw | Reden |
|---|---|---|
| §4: gewone base, met `openmetadata-values.yaml` per leaf | een Component, met alleen de host per leaf | De host van Postgres komt uit `srdp-chart-values`. Een Component mag ook de HelmRelease `srdp` patchen. |
| §5: de leaf noemt `setup.databases` | de Component zet `setup.databases` en `setup.extraPasswords` | `setup.extraPasswords` bestaat al (`setup-job.yaml:102`), ook in rc.5. |
| §8: `zitadel-password` voor `admin-password` | nieuw formaat `openmetadata-password` | #31 gebruikt al een generator met `!@#` (`local_secrets.py`, `_openmetadata_password`). Dat beantwoordt een punt uit §11. |
| §9: de leaf zet de variabelen op `hhs-hr` | een post-renderer in de Component, op `srdp-dagster-user-deployments-(hhs-)?hr` | Een lijst in de leaf moet alle code locations herhalen. De regex past op rc.5 en op de chart van #356. |
| §9: het recept probeert opnieuw zolang een tabel ontbreekt | het recept probeert elke mislukking opnieuw, tot 30 minuten, en stopt eerst de sensor | De image van rc.5 kent `OPENMETADATA_SENSOR_AUTOSTART` niet. Zijn sensor kan het account tien minuten blokkeren, en die blokkade verloopt vanzelf. |

De bouw is afgebakend tot dev.
Alleen de leaf `dev` krijgt OpenMetadata.
Milestone 1 zet stage en prod in pad F, en hun leaves nemen de map `apps/ops/` nog niet op.
De eis uit §1 en AC1 voor elke omgeving geldt dus nu alleen voor dev.

## Bronnen

- [OpenMetadata: minimumeisen, versie 2.0.x](https://docs.open-metadata.org/v2.0.x/deployment/minimum-requirements)
- [OpenMetadata Helm-chart 2.1.2](https://github.com/open-metadata/openmetadata-helm-charts/releases/tag/openmetadata-2.1.2)
- [OpenSearch Helm-charts](https://github.com/opensearch-project/helm-charts)
- [OVHcloud: OpenSearch, capabilities and limitations](https://docs.ovhcloud.com/en/guides/public-cloud/databases/opensearch-capabilities), bijgewerkt op 6 november 2026
