# Testrun van het lakehouse op Scaleway

## Doel

Deze pagina beschrijft de testrun van #349.
De run bouwt het lakehouse als verse installatie in `nl-ams` op Scaleway.
Daarna draait de testset van `docs/demo/testset-cloudrun.md` met het profiel `lakehouse`.
Direct daarna breekt de run alles weer af.
De run kost geld zolang hij draait.
Breek de omgeving daarom dezelfde dag af.

## Wat de run bouwt

- Een state-bucket van OpenTofu, gemaakt door de bootstrap en als laatste verwijderd.
- Een VPC met een Private Network en een Public Gateway.
- Een Kapsule-cluster zonder publiek IP op de nodes.
- Een load balancer voor Traefik, gemaakt door de cloud controller.
- Een Managed Database for PostgreSQL zonder publiek endpoint (`public_exposition = false`).
- Een bucket voor DuckLake.
- Vijf secrets in Secret Manager.
- Drie IAM-applicaties voor de schrijver, de lezer en External Secrets.

Het domein is `<ip>.sslip.io`, met het IP van de load balancer.
Traefik haalt zijn certificaat op met TLS-ALPN-01.
Het issue noemt HTTP-01.
OVHcloud gebruikt ook TLS-ALPN-01.
Flux leest de branch van de issue op GitHub.

## Voorbereiding

Doe deze stappen eenmalig in de console van Scaleway.

1. Maak een Project voor de testrun, bijvoorbeeld `polder`.
2. Zet een billing alert van 200 euro op de Organization.
3. Maak een IAM-applicatie met de naam `platform-tofu`.
4. Maak een IAM-policy voor de applicatie.
5. Voeg de permission sets uit de volgende tabel toe als regels met het testproject als scope.
6. Voeg `IAMManager` toe als aparte regel met de Organization als scope.
7. Maak een API-sleutel voor de applicatie.
8. Kies het testproject als preferred Project van de sleutel.

| Dienst | Permission set |
|---|---|
| Kapsule | `KubernetesFullAccess` |
| VPC en Public Gateway | `VPCFullAccess`, `VPCGatewayFullAccess` |
| Private Network, dat niet in `VPCFullAccess` zit | `PrivateNetworksFullAccess` |
| Load Balancer | `LoadBalancersFullAccess` |
| Managed Databases | `RelationalDatabasesFullAccess` |
| Object Storage | `ObjectStorageFullAccess` |
| Secret Manager | `SecretManagerFullAccess` |
| IAM voor de drie applicaties van de stack | `IAMManager` |
| Block Storage lezen | `BlockStorageReadOnly` |
| IPAM lezen voor de database en de Public Gateway in het Private Network | `IPAMReadOnly` |

De maintainer controleert de namen van de sets met de lijst in de console van Scaleway.
De eerste `just scaleway-up` faalt op een ontbrekende set.
`IAMManager` werkt op het niveau van de Organization.
Met die set kan de sleutel zichzelf elk recht geven.
Verwijder de regel `IAMManager` na de run.

Zonder `BlockStorageReadOnly` eindigt de controle op restanten van `just scaleway-down` altijd met code 1.
Zonder het preferred Project leest de telling van buckets het verkeerde Project.

Een nieuwe Organization heeft een quotum per type node.
Zonder geverifieerde identiteit is het quotum 0 voor `PRO2-S` en 5 voor `DEV1-L`.
De stack start daarom met drie nodes `DEV1-L` en schaalt tot vijf.
Verifieer de identiteit in de console voor een run met grotere nodes en zet dan `TF_VAR_node_type`.
Kies een type met x86_64, want de image van Marquez heeft geen arm64-versie.

Maak daarna het secretbestand.

```bash
mkdir -p ~/.config/platform
cp deploy/opentofu/scaleway/scaleway.secrets.example ~/.config/platform/scaleway.secrets
chmod 600 ~/.config/platform/scaleway.secrets
```

Vul in het bestand deze vijf sleutels.

| Sleutel | Inhoud |
|---|---|
| `SCW_ACCESS_KEY` | Access key van `platform-tofu`. |
| `SCW_SECRET_KEY` | Secret key van `platform-tofu`. |
| `SCW_DEFAULT_ORGANIZATION_ID` | ID van de Organization. |
| `SCW_DEFAULT_PROJECT_ID` | ID van het testproject. |
| `SRDP_BILLING_ALERT` | `set`, nadat de billing alert van 200 euro bestaat. |

Zet `SRDP_BILLING_ALERT=set` pas na de billing alert.
`just scaleway-up` weigert te starten zonder die regel.
Zet nooit een secret in de chat, een commit of een issue.

## Omgeving starten

Push eerst de branch.
Flux leest de branch op GitHub.
`just scaleway-up` stopt als `HEAD` afwijkt van de branch op origin.

```bash
git push -u origin HEAD
just scaleway-up
```

Het recept doet deze stappen.

1. Het maakt de state-bucket met de bootstrap.
2. Het maakt de stack met OpenTofu.
3. Het wacht op zeven ExternalSecrets in de namespace `srdp`.
4. Het maakt de gegenereerde secrets met `local_secrets.py`.
5. Het start de HelmRelease `srdp` opnieuw en wacht tot hij `Ready` is.
6. Het wacht op een geldig certificaat voor `auth.<domein>`.
7. Het maakt de OIDC-instellingen en de serviceaccounts.
8. Het toont het domein, de versies en de revisie van `flux2-sync`.

Het recept schrijft deze bestanden in `~/.config/platform/`.

| Bestand | Inhoud |
|---|---|
| `scaleway-bootstrap.tfstate` | State van de bootstrap. |
| `scaleway-backend.hcl` | Backend van de stack. |
| `kubeconfig-scaleway.yaml` | Kubeconfig van het cluster. |
| `scaleway/zitadel-service-accounts-kind.secrets` | Client-ID en secret van de serviceaccounts. |

De ACL van de Kubernetes-API laat het IP van de operator en het IP van de Public Gateway toe.
Bij een tweede run staat de ACL al in de state.
Het recept zet de ACL dan eerst op het huidige publieke IP, met `tofu apply -target=scaleway_k8s_acl.srdp`.
Die stap roept de Kubernetes-API niet aan.
De variabele `operator_cidr` is optioneel.
Draai `tofu apply` nooit met de hand zonder `TF_VAR_operator_cidr`.
De regel van de operator verdwijnt dan uit de ACL.

## Testset draaien

Lees het project-ID uit de ConfigMap `srdp-oeapi`.

```bash
export KUBECONFIG=~/.config/platform/kubeconfig-scaleway.yaml
kubectl -n srdp get configmap srdp-oeapi -o yaml
```

De chart zet `CHECK_GRAPHQL_URL` voor `hr` via `values-hr.yaml`.

Draai daarna de testset.

```bash
SRDP_TESTSET_NAMESPACE=srdp KUBECONFIG=~/.config/platform/kubeconfig-scaleway.yaml SRDP_PROJECT_ID=<project-ID uit de ConfigMap> DEMO_CLIENTS_FILE=~/.config/platform/scaleway/zitadel-service-accounts-kind.secrets just testset <domein> lakehouse kubernetes
```

Laat het vierde argument `ca` leeg.
Het certificaat is publiek.
De testset wist de demodata (`docs/demo/testset-cloudrun.md`).
Draai haar alleen tegen deze testomgeving.

## Omgeving afbreken

Maak eerst de demo-video, zoals de sectie "Demo-video van de run" in `docs/demo/testset-cloudrun.md` beschrijft.

`just scaleway-down` zet de ACL van de Kubernetes-API eerst op het huidige publieke IP.
Het recept werkt dus ook vanaf een ander IP dan `just scaleway-up`.
Zonder antwoord van `api.ipify.org` blijft de ACL zoals hij is.
Draai het recept dan vanaf hetzelfde publieke IP als `just scaleway-up`.

```bash
just scaleway-down
```

Het recept doet deze stappen.

1. Het zet de ACL op het huidige publieke IP.
2. Het pauzeert de Kustomization `apps`, zodat Flux niets terugbrengt.
3. Het verwijdert de Service `srdp-traefik`, zodat de load balancer verdwijnt.
4. Het verwijdert de HelmRelease, de jobs, de ExternalSecrets en de PVC's.
5. Het draait `tofu destroy` voor de stack en daarna voor de bootstrap.
6. Het telt wat er nog in de regio en de zone van de stack staat.

De uitvoer eindigt met een regel per soort object.
Code 0 betekent dat het Project leeg is.
Na een schone destroy verwijdert het recept ook `scaleway-backend.hcl`, `kubeconfig-scaleway.yaml` en de state van de bootstrap.
Code 1 betekent een restant of een mislukte destroy.
Een vraag aan de API zonder antwoord telt ook als restant.
Een antwoord met een andere code dan HTTP 200 toont die code.
Draai het recept dan opnieuw.
Zoek een restant dat blijft in de console van Scaleway.
Verwijder het daar.

## Na de run

1. Verwijder de regel `IAMManager` uit de policy.
2. Laat de applicatie `platform-tofu`, haar API-sleutel en `~/.config/platform/scaleway.secrets` staan voor de volgende run (#350).
3. Noteer het domein, de versie van Kubernetes, de versie van PostgreSQL en de revisie van `flux2-sync` in het issue.

## Verschillen met OVHcloud

| Onderwerp | OVHcloud (pad C) | Scaleway (deze run) |
|---|---|---|
| Ingang | NodePort met Floating IP | LoadBalancer van de cloud controller |
| Domein | Gedelegeerde zone | `sslip.io` |
| DNS | external-dns | Geen external-dns |
| Traefik | Operator-Traefik | Geen operator-Traefik |
| Secrets | Alle secrets via ExternalSecrets, OKMS-token | Zeven ExternalSecrets, waarvan `srdp-ducklake-s3-cbs-example` en `srdp-ducklake-s3-hr` de schrijfsleutel lezen, en Secret Manager met een IAM-applicatie |
| ClusterSecretStore | Voor alle namespaces | Alleen voor de namespace `srdp` |
| Beheerrol van PostgreSQL | `avnadmin` | `srdp_admin` zonder superuser, met `createrole_self_grant` voor de setup-job |
| API-sleutels | Geen IAM-sleutels | Einddatum van een jaar, die de stack negeert |
