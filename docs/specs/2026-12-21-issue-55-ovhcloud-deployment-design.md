# Pad B: Scaleway-deployment vervangen door Kubernetes op OVHcloud (ontwerp)

*Ontwerp voor #55, 21 december 2026.
Bouwt voort op pad B in `docs/specs/2026-12-19-pad-a-srdp-hhs-hr-design.md:188`.
Pad C (de volle productie-landing zone) staat in milestone 1, "Pad C: productie-landing zone op OVHcloud".*

*Sinds #127 heet de leaf van pad B `clusters/ovhcloud/demo`, zodat pad C de leaf `prod` kan gebruiken.*

## Kern

- **Doel:** de repo krijgt één werkend pad naar een Kubernetes-cluster bij OVHcloud, en het Scaleway-pad van upstream SRDP verdwijnt in dezelfde PR.
- **Cluster:** Managed Kubernetes Service (MKS) van OVHcloud, één omgeving, zonder vRack.
- **Bovenop het cluster:** Flux reconcilet één leaf met alleen External Secrets Operator, zoals upstream nu doet. SRDP zelf gaat via Helm met de bestaande `just prod-*`-recepten.
- **State en toegang:** OpenTofu-state in OVHcloud Object Storage, aangemaakt door een kleine bootstrap-stack. De provider logt in met een OAuth2-serviceaccount met een IAM-policy op één Public Cloud-project.
- **ADR:** een nieuwe ADR 0020 beschrijft de OVHcloud-deployment. ADR 0019 blijft staan met de status superseded.
- **Niet in pad B:** privé-nodes, hub-and-spoke, mesh, CI-runner, aparte dev/stage/prod, managed Postgres, SRDP via Flux en een SecNumCloud-toets. Die staan in milestone 1 (pad C).

## 1. Beslissingen

| # | Beslissing | Waarom |
|---|---|---|
| O1 | MKS, geen eigen cluster op instances | MKS houdt het contract van de huidige stack: `tofu apply` levert een kubeconfig (`deploy/opentofu/scaleway/main.tf:141-145`), en de Justfile leest die (`Justfile:186-188`). SecNumCloud geldt niet voor een demo met synthetische data. MKS valt volgens één bron buiten SecNumCloud (`docs/research/2026-12-20-eu-soevereiniteit-srdp-tooling.md:333`); die vraag gaat naar pad C |
| O2 | Geen vRack en geen privénetwerk | Een privénetwerk bij OVHcloud vraagt een vRack en een gateway, en dat is een extra bestelstap. De oude Scaleway-stack gaf de nodes ook publieke IP's (`docs/adr/0019-scaleway-reference-deployment.md:12`). Privé-nodes horen bij pad C |
| O3 | Flux via `helm_release`, overgenomen uit de upstream-module, met één leaf `deploy/gitops/clusters/ovhcloud/demo` | De upstream-module installeert Flux alleen met Helm en noemt geen cloud (`deploy/scaleway/modules/flux/main.tf:1-12`). De repo is publiek, dus Flux leest hem zonder deploy-key (`deploy/scaleway/modules/flux/main.tf:32-37`). De GitOps-boom deployt nu alleen ESO, en SRDP zelf zit er nog niet in (`deploy/gitops/README.md:41-43`) |
| O4 | Twee stacks: `deploy/opentofu/ovhcloud/bootstrap/` met lokale state, en `deploy/opentofu/ovhcloud/` met een S3-backend | De state-bucket kan niet in zijn eigen state staan. Spec §8 vraagt een bucket voor de state (`docs/specs/2026-12-19-pad-a-srdp-hhs-hr-design.md:188`) |
| O5 | OAuth2-serviceaccount (`OVH_CLIENT_ID`, `OVH_CLIENT_SECRET`) met een IAM-policy op één project | De OVH-provider ondersteunt OAuth2 met serviceaccounts die passen bij OVHcloud IAM, naast de oudere application key en consumer key (Context7, `/ovh/terraform-provider-ovh`, `docs/index.md`) |
| O6 | Echte secrets in `~/.config/srdp-hhs/ovhcloud.secrets` (mode 600). `deploy/opentofu/ovhcloud/secrets.sh` is een symlink daarheen | `AGENTS.md` zet demo-secrets buiten de repo. De Justfile houdt het contract `source ./secrets.sh` (`Justfile:179`), en `secrets.sh` staat al in `.gitignore:11` |
| O7 | De Helm-chart en de images blijven ongewijzigd. Images komen uit `ghcr.io/srdp-hub` | `srdp.toml:8` zet de registry. De Scaleway-stack las een eigen registry (`deploy/opentofu/scaleway/main.tf:45-47`); die is niet nodig |
| O8 | Het domein volgt het patroon `LOAD_BALANCER_IP.nip.io` | Dat patroon staat al in `deploy/kubernetes/srdp-chart/values-prod.example.yaml:3`. Er is dan geen eigen domein of DNS nodig |
| O9 | Een nieuwe ADR 0020. ADR 0019 krijgt de status superseded en blijft staan | De MADR-gewoonte bewaart de geschiedenis. Daardoor verandert AC 1 van #55 (§6) |
| O10 | `architecture/src/networking.c4` en `networking.views.c4` gaan weg | Beide bestanden tekenen alleen het ontwerp van ADR 0019 (`architecture/src/networking.c4:1`, ids `scw-hub` en `scw-dev` op `:25` en `:37`). Pad C tekent een nieuw netwerkplan |
| O11 | Het pad blijft `deploy/opentofu/ovhcloud/` en wordt geen `reference-deployments/ovhcloud/` | ADR 0017 plant die verhuizing (`docs/adr/0017-core-platform-and-reference-deployments.md:195-204`), maar AC 2 van #55 noemt `deploy/opentofu/ovhcloud/`. ADR 0020 noemt die afwijking |

## 2. OpenTofu

### 2.1 Bootstrap-stack

`deploy/opentofu/ovhcloud/bootstrap/` draait één keer, met lokale state.
`terraform.tfstate` staat al in `.gitignore:34`.

- `ovh_cloud_storage_object_bucket` voor de state, met versioning aan.
- `ovh_cloud_project_user` met de rol `objectstore_operator`, plus `ovh_cloud_project_user_s3_credential`.
- `ovh_cloud_project_user_s3_policy` die die gebruiker alleen toegang geeft tot de state-bucket.
- Outputs: bucketnaam, S3-endpoint, en de S3-sleutels als sensitive.

### 2.2 Hoofdstack

`deploy/opentofu/ovhcloud/` gebruikt `backend "s3"` met een partiële config in `backend.hcl`.
`backend.hcl` komt in `.gitignore`, en `backend.hcl.example` staat in git met alleen `CHANGE_ME_*`-waarden.
De backend gebruikt de S3-sleutels uit de bootstrap.

Resources:

- `ovh_cloud_project_kube` met het plan, de regio en de Kubernetes-versie als variabelen.
- `ovh_cloud_project_kube_nodepool` met autoscaling van 1 tot 3 nodes en de flavor als variabele.
- Een DuckLake-bucket plus twee S3-gebruikers, een writer en een reader, elk met een S3-policy op die bucket. Ze passen bij de Secrets `srdp-ducklake-s3-writer` en `srdp-ducklake-s3-reader` uit `.github/instructions/deploy.instructions.md`.
- Flux als twee `helm_release`-resources (`flux2` en `flux2-sync`), overgenomen uit `deploy/scaleway/modules/flux/main.tf:51-107`, met `git_path = "deploy/gitops/clusters/ovhcloud/demo"`. De `helm`-provider krijgt zijn verbinding uit `kubeconfig_attributes` van het cluster.

Outputs: `kubeconfig` (sensitive), de Kubernetes-versie, het S3-endpoint, de bucketnamen en de S3-sleutels van writer en reader (sensitive).

De omgevingsvariabelen van de provider komen in `secrets.sh.example`, met alleen `CHANGE_ME_*`-waarden.
Dat zijn `OVH_ENDPOINT`, `OVH_CLIENT_ID`, `OVH_CLIENT_SECRET`, `OVH_CLOUD_PROJECT_SERVICE`, en voor de backend `AWS_ACCESS_KEY_ID` en `AWS_SECRET_ACCESS_KEY`.

### 2.3 Nog te verifiëren bij het provisionen

- De naam van de MKS-regio in de EU en het bijbehorende S3-endpoint (vorm `s3.<regio>.io.cloud.ovh.net`).
- De MKS-plannen en de goedkoopste flavor die SRDP draagt.
- Of OVHcloud Object Storage conditional writes ondersteunt, zodat de S3-backend `use_lockfile` kan gebruiken. Zonder die steun draait de backend zonder lock, met één operator.
- De syntax van `set` in de `helm`-provider van de vastgepinde versie. De upstream-module gebruikt blokken (`deploy/scaleway/modules/flux/main.tf:68-71`).
- Of `just prod-uninstall` de load balancer van OVHcloud binnen 30 seconden vrijgeeft (`Justfile:222-224`).

De PR noemt de uitkomst van elk punt.

## 3. Justfile, Helm, Flux en pre-commit

### 3.1 Justfile

- `kubeconfig` (`Justfile:33`) wordt `deploy/opentofu/ovhcloud/kubeconfig.yaml`. `kubeconfig.yaml` staat al in `.gitignore:36`.
- Het recept `scaleway` en zijn kop (`Justfile:41-45`) gaan weg.
- Nieuw recept `prod-bootstrap` draait de bootstrap-stack.
- `prod-apply`, `prod-destroy` en `prod-use-kubeconfig` (`Justfile:177-188`) werken in `deploy/opentofu/ovhcloud`. `prod-apply` draait eerst `tofu init -backend-config=backend.hcl`.
- De tekst "releases Scaleway LB" (`Justfile:222`) noemt geen cloud meer.
- De variabelen `registry_args` en `prod_*_args` blijven, want `tests/deploy/test_chart.py:322` en `:411-428` lezen ze.

### 3.2 Helm

- `deploy/kubernetes/srdp-chart/values-prod.example.yaml:26-28` zet nu `s3.nl-ams.scw.cloud`, `urlStyle: vhost` en `nl-ams`. Dat wordt het S3-endpoint en de regio van OVHcloud. `git grep -i scaleway` vindt deze regels niet, dus de check staat apart in §5.
- `docs/06-deployment.md` beschrijft hoe de operator `srdp-ducklake-s3-writer` en `srdp-ducklake-s3-reader` maakt uit de outputs van de hoofdstack.

### 3.3 Flux

- Nieuw: `deploy/gitops/clusters/ovhcloud/demo/kustomization.yaml` met `../../../platform/base` als enige resource.
- `deploy/gitops/clusters/scaleway/{dev,stage,prod}/` gaan weg.
- Het commentaar in `deploy/gitops/platform/base/helmrelease.yaml:1-3` noemt geen cloud meer.
- `deploy/gitops/README.md` verwijst naar de OVHcloud-stack in plaats van `deploy/scaleway/modules/flux`, en het voorbeeld wordt `clusters/ovhcloud/<env>`.

### 3.4 Pre-commit

- `terraform_fmt` en `terraform_tflint` (`.pre-commit-config.yaml:28-34`) draaien op `^deploy/opentofu/ovhcloud/`.
- `.tflint.hcl` verhuist van `deploy/scaleway/` naar `deploy/opentofu/ovhcloud/`.
- `.yamllint` verhuist van `deploy/scaleway/` naar `deploy/gitops/`, en de yamllint-hook (`.pre-commit-config.yaml:36-41`) draait op `^deploy/gitops/`.
- De revs blijven vastgepind op 40 hex-tekens (`tests/deploy/test_pinning.py:107-115`).

## 4. Verwijderen, ADR's, docs en architectuur

### 4.1 Weg

- `deploy/scaleway/` (54 bestanden in git).
- `deploy/opentofu/scaleway/` (3 bestanden).
- `deploy/gitops/clusters/scaleway/` (3 leaves).
- `architecture/src/networking.c4` en `architecture/src/networking.views.c4` (O10).

### 4.2 ADR's

ADR 0020, "OVHcloud reference deployment", volgt de MADR-vorm van ADR 0019.
Hij is in het Engels, met status accepted en Corneel als beslisser.
Hij beschrijft O1 tot O8 en O11, en somt op wat naar pad C gaat.
Een sectie "Not verified" bevat de punten uit §2.3 die na het provisionen nog open zijn.

ADR 0019 krijgt `status: superseded by ADR-0020` in de frontmatter en één zin bovenaan met een link naar ADR 0020.
De inhoud blijft verder gelijk.

In ADR 0011 en 0013 tot en met 0018 worden de Scaleway-voorbeelden OVHcloud of neutraal.
Een link naar ADR 0019 blijft waar hij geschiedenis draagt, en wijst anders naar ADR 0020.

`docs/adr/index.md` krijgt een rij voor ADR 0020, en de rij van ADR 0019 krijgt de status Superseded.
`zensical.toml:40` krijgt een nav-regel voor ADR 0020.

### 4.3 Docs

`docs/06-deployment.md` krijgt een OVHcloud-gids in de stijl van ASD-STE100, in deze volgorde:

1. Account, Public Cloud-project en serviceaccount.
2. `just prod-bootstrap`.
3. `backend.hcl` invullen.
4. `just prod-apply` en `just prod-use-kubeconfig`.
5. De S3-Secrets maken uit de outputs.
6. `just prod-traefik-only`, daarna het nip.io-domein invullen.
7. `just prod-auth-only` en `just prod-full`.
8. Afbreken met `just prod-destroy`.

In `docs/01-prerequisites.md`, `02-platform-overview.md`, `07-troubleshooting.md`, `09-references.md` en `10-kubernetes-primer.md` worden de Scaleway-verwijzingen OVHcloud.

`.github/instructions/deploy.instructions.md:24` noemt `deploy/opentofu/ovhcloud/secrets.sh.example`.

### 4.4 Architectuur

- `architecture/src/deployment.c4:93` zegt "OVHcloud MKS today" in plaats van "Scaleway today".
- In `srdp.archimate` wijzen tien documentatie-URL's naar scaleway.com. Elke URL wordt de OVHcloud-tegenhanger, of gaat weg als die er niet is (Serverless Jobs).

### 4.5 Buiten scope

- `src/srdp/io/ducklake.py:111` en `tests/setup/test_bootstrap.py:452` noemen Scaleway als voorbeeld van een S3-server.
- `CHANGELOG.md` en `docs/research/` beschrijven het verleden.
- `deploy/opentofu/gcp/` noemt geen Scaleway.
- De HHs-code location `hhs-hr` in de chart. Pad B wisselt alleen de provider.

### 4.6 DEMO-CHANGES.md

Eén rij voor de vervanging van Scaleway door OVHcloud.
Eén rij per gewijzigde upstream-ADR (0011, 0013 tot en met 0019).

## 5. Testen en verificatie

### 5.1 Offline

Nieuw bestand `tests/deploy/test_ovhcloud.py`, naar het voorbeeld van `tests/deploy/test_pinning.py`:

- `secrets.sh.example` en `backend.hcl.example` bevatten alleen `CHANGE_ME_*`-waarden.
- `kubeconfig` en de recepten `prod-apply`, `prod-destroy` en `prod-use-kubeconfig` in de Justfile wijzen naar `deploy/opentofu/ovhcloud`.
- `git grep -il scaleway` vindt alleen de bestanden uit §4.5, ADR 0019 en ADR 0020.
- `values-prod.example.yaml` noemt geen `scw.cloud`.

Daarnaast draaien `tofu fmt -check` en `tofu validate` op beide stacks, na `tofu init -backend=false`.
Dat vraagt geen credentials.
Pre-commit draait `tflint` en `yamllint`, en de test-gate draait `uv run pytest -q`.

### 5.2 Live, als verse installatie

`just prod-bootstrap`, `prod-apply`, `prod-use-kubeconfig`, `prod-traefik-only`, `prod-auth-only` en `prod-full`, in die volgorde.

Controle:

- Flux reconcilet de leaf, te zien met `kubectl get kustomizations -n flux-system`.
- ESO draait in de namespace `external-secrets`.
- Alle SRDP-pods zijn Ready.
- De login op `auth.<ip>.nip.io` werkt.

De PR noemt de regio, het MKS-plan, de Kubernetes-versie en de uitkomst van elk recept.
Daarna stopt `just prod-destroy` de kosten.
Voor de demo bouwt dezelfde reeks recepten het cluster opnieuw op.

## 6. Wijziging aan #55

AC 1 wordt: "`git grep -i scaleway` vindt Scaleway alleen nog in de bestanden die onder 'Buiten scope' staan, in ADR 0019 (superseded) en in ADR 0020."
De andere criteria blijven.

## 7. Volgorde en wat de maintainer doet

1. Code, docs en offline checks op de branch. Dat kan meteen.
2. De maintainer maakt een OVHcloud-account met een Public Cloud-project, een betaalmiddel en een budgetalert. Daarvoor staat `needs-action` op #55.
3. De agent maakt het serviceaccount en de IAM-policy in de OVHcloud-console en zet de secret in `~/.config/srdp-hhs/ovhcloud.secrets`.
4. Live verificatie (§5.2), daarna de PR met het bewijs en een squash-merge.
