# Testrun: het lakehouse op Microsoft Azure (#401)

Op 24 december 2026 draaide het lakehouse voor het eerst op Azure.
De run was een verse installatie op AKS met Kubernetes 1.35.10, in de regio `swedencentral`.
De chart kwam uit de branch van #401 en de projectimages kwamen uit platformversie `0.1.0-rc.7`.
De chart van die platformversie zelf werkt nog niet op Azure, want de instellingen voor Postgres hieronder zitten er niet in.
De code komt uit [#345](https://github.com/ceferonl/polder/issues/345) en de keuzes komen uit de [verkenning](2026-12-24-verkenning-azure.md).
Deze notitie beschrijft wat anders is dan op OVHcloud, en wat de live run vond dat op papier niet te zien was.
Bedragen, IP-adressen en ID's van het abonnement staan hier niet in.

## Uitkomst

Het profiel `lakehouse` van de testset was groen, met 14 van de 14 controles.
De set dekt de keten van bron tot en met de API, de toegang, de certificaten en de lineage.
Een tweede `azure-up` op dezelfde omgeving liet de infrastructuur ongewijzigd en werkte de chart bij als upgrade.
Inloggen via Entra ID is niet getest, zie [Afwijkingen per koppeling](#afwijkingen-per-koppeling).
Na de demo-video is de omgeving afgebroken.
Alle 53 onderdelen van OpenTofu zijn weg en de resourcegroep is leeg.
De Key Vault blijft als verwijderd item bewaard tot zijn einddatum.
De demo-video staat buiten git.

![Beelden uit het begin, het midden en het einde van de demo-video](2026-12-24-testrun-azure-lakehouse/demo-video.jpg)

## Afwijkingen per onderdeel

De vergelijking gaat over de testrun op OVHcloud van [#66](https://github.com/ceferonl/polder/issues/66) en over pad C.

| Onderdeel | Op OVHcloud | In deze testrun op Azure | Gevolg |
|:---|:---|:---|:---|
| Kubernetes | Managed Kubernetes Service | AKS met Azure CNI Powered by Cilium, twee nodes | De NetworkPolicies van de chart werken ongewijzigd. |
| Toegang tot de Kubernetes-API | Publiek in #66, een mesh in pad C | Publiek, met een lijst van toegestane IP-reeksen | Het adres van de beheerder staat in een variabele van OpenTofu. |
| Postgres | Managed PostgreSQL | Flexible Server 18 met alleen privétoegang | De beheerder is geen superuser. Dat vraagt twee instellingen in de chart, zie hieronder. |
| Objectopslag | Object Storage met de S3-API | Garage in het cluster | Azure biedt geen S3-API. De data staat op een schijf van het cluster en heeft daardoor geen eigen levensduur. |
| Secrets | OKMS Secret Manager met een token | Key Vault met workload identity | External Secrets heeft geen wachtwoord of token nodig om de kluis te lezen. |
| Secret van oauth2-proxy | In de Secret Manager | Alleen in het cluster | `azure-up` maakt het aan en vult daarna de client van Zitadel in. |
| Publiek IP-adres | Van de load balancer | Vast adres in de eigen resourcegroep, via twee annotaties op Traefik | Het adres blijft gelijk als het cluster opnieuw wordt gemaakt. |
| Uitrol | Argo CD in pad C | Helm vanaf de machine van de beheerder | Er is geen GitOps-leaf voor Azure. |
| State van OpenTofu | Bucket op OVHcloud | Lokaal bestand op de machine van de beheerder | Eén beheerder tegelijk, wat voor een testrun genoeg is. |
| Budgetbewaking | Handmatig | Budget met alert, dat `azure-up` als eerste aanmaakt | Het alert stopt niets. Afbreken blijft handwerk. |

## Afwijkingen per koppeling

| Koppeling | In deze testrun | Afwijking van OVHcloud |
|:---|:---|:---|
| Dagster en de apps naar Postgres | `sslmode: verify-full` met de CA-bundel van Azure | Alleen de CA-bundel verschilt. |
| DuckLake naar de opslag | `s3://` naar Garage in het cluster, zonder TLS op het interne netwerk | Op OVHcloud gaat het verkeer met TLS naar de beheerde opslag. |
| dlt naar DuckLake | Dezelfde catalogus en dezelfde bucket | Geen. |
| Runs van Dagster | Een eigen pod per run | Geen. |
| Marquez en de lineage | Dezelfde events | Geen. |
| Browser naar Traefik | Let's Encrypt met de TLS-ALPN-challenge, door de Azure Load Balancer heen | Geen voor de publieke Traefik. De privé-Traefik van pad C, met de DNS-01-challenge, zit niet in deze testrun. |
| DNS | Records in een zone bij OVHcloud, met een sleutel die alleen die zone mag wijzigen | Geen. De testrun gebruikt geen Azure DNS. |
| oauth2-proxy naar Zitadel | OIDC op het eigen domein | Geen. |
| External Secrets naar de kluis | Federated credential voor de ServiceAccount | Op OVHcloud gebruikt de koppeling een token. |
| Zitadel naar Entra ID | Niet ingericht | Het recept voor Entra las zijn gegevens toen alleen uit de Secret Manager van OVHcloud. Sinds [#445](https://github.com/ceferonl/polder/issues/445) zet `azure-up` de IdP uit een lokale `entra.secrets`. Zie [Inloggen via Entra ID aanzetten](#inloggen-via-entra-id-aanzetten). |

## Wat alleen de live run liet zien

| Bevinding | Oplossing |
|:---|:---|
| De regio `westeurope` nam geen nieuwe klanten aan. | De standaardregio is nu `swedencentral`. |
| De burstable Postgres-server `B_Standard_B2s` had geen capaciteit in die regio. | De variabele `postgres_sku_name` kiest een andere server, en de standaardwaarde is nu de server die wel werkte. |
| De chart in de map vraagt images met tags die niet zijn gepubliceerd. | `azure-up` verpakt de chart zoals de release-workflow, met een vaste platformversie. |
| De beheerder van een Flexible Server krijgt geen rechten op rollen die hij zelf maakt, en die serverinstelling staat op slot. | `setup.pgOptions` zet `createrole_self_grant` per sessie. |
| Het schema `public` is van `azure_pg_admin`, dus de eigenaar van een nieuwe database mag er geen tabellen maken. | `setup.templateSql` zet het recht in `template1`, en elke nieuwe database neemt dat over. |
| Een tweede `azure-up` wilde de zone van Postgres wijzigen en liep daarop vast. Ook wilde OpenTofu waarden terugdraaien die Azure zelf invult. | De zone wordt genegeerd en de andere twee waarden staan nu in de code. |
| Een Helm-hook die faalt, houdt de hooks erna tegen. Daardoor leek Zitadel stuk, terwijl de oorzaak de seed van de HR-bron was. | Lees bij een mislukte uitrol eerst het log van de eerste mislukte hook. |
| Verwijderen in Azure vraagt om een aanmelding met MFA. | Meld je aan met `az login` voordat je `azure-down` draait. |

## Inloggen via Entra ID aanzetten

Deze stappen gelden voor een volgende testrun op Azure.
De login via Entra ID is nog niet live op Azure getest.

Na deze stappen kan elk account van de Entra-tenant alle apps achter de login openen, zoals Dagster en de SQL-console.
De rol `hr-reader` beschermt alleen de OEAPI-routes.
Zonder `entra.secrets` in `~/.config/platform/` voegt `azure-up` de IdP niet toe.
[Who Can Sign In](../security.md#who-can-sign-in) beschrijft wie er kan inloggen.

1. Zet `entra.secrets` in `~/.config/platform/`, met mode 600.
   Gebruik de keys uit [Gegevens van de app-registratie](../reference/zitadel-entra.md#gegevens-van-de-app-registratie).
2. Bepaal het domein.
   Het domein is `<TF_VAR_dns_subdomain>.<TF_VAR_dns_zone>`, met de waarden uit `azure.secrets`.
3. Open als beheerder *App registrations*, `platform-zitadel` en dan *Authentication*.
   Voeg onder het platform *Web* deze twee redirect-URI's toe:
    - `https://auth.<domein>/idps/callback` (Login V2)
    - `https://auth.<domein>/ui/login/login/externalidp/callback` (Login V1)
4. Draai `just azure-up`.
   Zonder `entra.secrets` meldt de uitvoer `No entra.secrets in <map>, so Zitadel gets no Entra IdP.`
   Ontbreekt in `entra.secrets` een key, dan stopt `azure-up` met een fout die de key noemt.
   Vul dan het bestand aan.
   Draai daarna `just azure-up` opnieuw.
5. Open `https://auth.<domein>/ui/v2/login/loginname` in een privévenster.
6. Log daar in met Microsoft als de Entra-gebruiker.
7. Accepteer bij de eerste login de gevraagde rechten.
8. Vul *Complete your data* in.
   [Inloggen met Entra](../reference/zitadel-entra.md#inloggen-met-entra) beschrijft deze schermen, met de URL van de lokale stack.
9. Houd het wachtwoord van de volgende stap uit logs en chats.
10. Lees het wachtwoord van de Zitadel-beheerder uit:

    ```bash
    kubectl --kubeconfig ~/.config/platform/kubeconfig-azure.yaml get secret srdp-zitadel --namespace srdp --output jsonpath='{.data.admin-password}' | base64 -d; echo
    ```

11. Open `https://auth.<domein>/ui/console` in een gewoon venster.
12. Log in als `zitadel-admin@zitadel.auth.<domein>`.
    Deze loginnaam volgt het patroon van de lokale stack.
    Zie [Sign in](../03-configuration.md#sign-in).
    De loginnaam is nog niet op Azure getest.
13. Kies een nieuw wachtwoord, want Zitadel vraagt dat bij de eerste aanmelding.
14. Geef de Entra-gebruiker met de hand `hr-reader`, volgens [De rol toekennen](../reference/zitadel-entra.md#de-rol-toekennen).
15. Open in het privévenster `https://api.<domein>/oauth2/sign_out`, zodat een nieuwe login volgt.
16. Open daarna in hetzelfde venster `https://api.<domein>/token`.
17. Controleer dat het token de rol `hr-reader` heeft.
    [Het token van de Entra-gebruiker controleren](../reference/zitadel-entra.md#het-token-van-de-entra-gebruiker-controleren) beschrijft hoe, met de URL's van de lokale stack.
    Het project-id staat in de console bij het project `srdp` als *Resource Id*.
18. Verwijder na `just azure-down` de twee redirect-URI's in Entra.

## Wat dit zegt over andere clouds

De twee instellingen voor Postgres zijn niet specifiek voor Azure.
Elke beheerde Postgres zonder superuser kan dezelfde fouten geven, en dan zijn `setup.pgOptions` en `setup.templateSql` de plek om ze op te lossen.
Buiten Postgres en de verpakking van de chart was voor Azure geen wijziging aan het platform nodig.
