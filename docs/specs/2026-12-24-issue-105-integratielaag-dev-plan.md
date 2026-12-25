# Integratielaag op het integratiecluster van dev: implementatieplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** De keten van pad D draait in dev zoals op Compose, en Flux rolt de integratielaag uit git uit.

**Architecture:** Een eigen OpenTofu-root `pad-d/envs/dev-kafka` maakt de managed Kafka op het privénetwerk en zet de certificaten per gebruiker in OKMS.
Een nieuwe chart `integration-chart` draait Kafka Connect, Camel UC3, Camel SOAP, de SFTP-ontvanger en de Gravitee-setup, en Gravitee komt uit de upstream-chart.
Elke client kent naast `SASL_PLAINTEXT` ook `SSL` met mTLS, en Compose houdt zijn huidige standaard.
Recepten zetten Kafka aan en uit, en de aanwezigheid van de Kafka-Secrets schakelt `hr` tussen pad A en CDC.

**Tech Stack:** OpenTofu met `ovh/ovh ~> 2.27`, Flux (HelmChart, HelmRelease), External Secrets 2.15.0, Helm 4, `just`, bash, Python 3.13 met `uv`, pydantic-settings, confluent-kafka, dlt, DuckLake, Camel 4.22 op Java 21, Debezium 3.8.0.Final in `dhi.io/kafka:4.4.0`, Gravitee CE 4.14.17.

**Spec:** `docs/specs/2026-12-23-issue-105-integratielaag-dev-design.md`.
Lees ook `docs/research/2026-12-23-managed-kafka-ovhcloud.md` (vraag 2 en "Verschillen met #105") en `docs/specs/2026-12-22-issue-104-integratiecluster-design.md`.

## Global Constraints

- Dit plan heeft twee delen. Deel 1 (Task 1 tot en met 17) is deze branch en eindigt met een PR met `Refs #105`. Deel 2 (Task 18 en 19) start op `main` na de merge van deel 1.
- Flux van het integratiecluster volgt `main` (`pad-d/envs/dev/variables.tf:54-58`). De live uitrol gebeurt dus pas in deel 2, op de merge-commit van deel 1 (spec §8.2, r1-f12).
- De releaseversie van deel 2 is `0.1.0-rc.9`, met tag `platform-v0.1.0-rc.9`. De tag `platform-v0.1.0-rc.8` staat op `d5c1f10c`, maar zijn release-run stopte op de scan van `soap-stub` en publiceerde geen versie. Deel 1 pinde de chart `integration-chart` op `0.1.0-rc.8`, en deel 2 zet die pin op `0.1.0-rc.9`.
- Deel 1 verandert de pin van `srdp-chart` niet. #490 zette hem op `0.1.0-rc.7`, en deel 2 zet hem na de release op `0.1.0-rc.9`.
- Kafka: managed Kafka van OVHcloud, versie `4.3`, plan `production`, 3 nodes `b3-8` in `RBX`, op het privénetwerk van `pad-d/envs/dev`, in het project `var.integration_service_name` (D9-2, D9-11).
- De IP-restrictie van Kafka is de CIDR van het gedeelde subnet. Geen `/32` van de Beelink.
- `deletion_protection = false` op de Kafka-dienst, want `padd-kafka-down` verwijdert hem.
- Gravitee CE `4.14.17` uit `graviteeio/apim` met een vaste chartversie, images gepind op digest en buiten `dhi.io` (spec #97:88). MongoDB en Elasticsearch staan uit.
- De gateway heeft alleen een `ClusterIP`. Geen Ingress, geen LoadBalancer en geen NodePort (D9-9).
- Compose verandert niet. Elke nieuwe instelling heeft de huidige Compose-waarde als standaard, zoals `SASL_PLAINTEXT` en `kafka:9092`.
- De chart `integration-chart` maakt geen Secret. Elke pod leest Secrets met een vaste naam, die ESO maakt.
- Elke container van de chart draait met `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false` en `capabilities.drop: [ALL]`.
- De chart zet `kafkaConnect`, `uc3` en `camelSoap` standaard op 0 replica's. `soapStub` en `uc3SftpReceiver` staan standaard uit, en alleen de leaf `integration-dev` zet ze aan (D9-7).
- De ExternalSecrets voor Kafka zetten geen `deletionPolicy`, zodat de standaard `Retain` geldt (D9-15).
- Een remote property in een ExternalSecret bevat geen punt (`test_no_remote_property_holds_a_dot`).
- Geen secret in git, in een Helm-value, in een log, in de chat, in een issue of in een PR. Lokale secrets staan in `~/.config/platform/` met mode 600.
- Elk image van de chart staat op een `dhi.io`-basis, gepind op digest. Een build stage mag een ander gepind image gebruiken.
- Zet de kostenschatting per maand als comment op #105 voordat je een betaalde resource aanmaakt. Ruim Kafka op na elke live stap.
- Draai `lighthouse imports check` en de test-gate vóór elke commit. Een rode commit herstel je in een nieuwe commit.
- De testopdracht in dit plan heet `PYTEST`: `uv run --extra ducklake --extra openlineage --extra api --extra dbt --extra platform pytest -q`.
- Na elke wijziging aan een Compose-bestand draai je `uv run pytest tests/deploy/test_compose_beelink.py`. Dit plan wijzigt geen Compose-bestand, en Task 17 draait die test toch.
- Op de Beelink draai je geen `docker compose up` en geen `docker-*`-recept. Gebruik de `docker` CLI alleen voor `docker build` van een image (Task 8).
- Commitberichten en artefacten zijn Nederlands. Namen, commentaar en docstrings in code zijn Engels.

## Namen na #418

Dit plan is van vóór de hernoeming van #418, en is daarna bijgewerkt op de nieuwe namen.
Regelnummers in dit plan zijn van vóór #418. Zoek de plek op naam als een regelnummer niet klopt.
De naamtabel van #418 staat in de body van die PR. Dit plan voegt deze namen toe:

- De chart heet `integration-chart` en staat in `deploy/kubernetes/integration-chart`.
- De images heten `kafka-connect`, `uc3`, `camel`, `soap-stub`, `uc3-sftp-receiver` en `gravitee-setup`.
- De OKMS-paden voor het datacluster zijn `srdp/kafka` en `srdp/kafka-<user>`, en de Secrets in namespace `srdp` zijn `kafka-cdc-reader`, `kafka-publisher` en `kafka-lineage`.
- Het OKMS-pad van de Zitadel-client van UC3 is `integration/uc3-client`.
- De ConfigMap met de lineage-namespaces heet `srdp-uc3-lineage`, met chartwaarde `uc3Lineage`.

Nieuwe code krijgt geen naam met `hhs`. Live namen, zoals `srdp-hhs-demo` en `dev.hhs.demo-platform.eu`, blijven tot #356 en #358.

## Gebruikersstappen

Deel 1 heeft geen stap voor de gebruiker.
Deel 2 heeft één stap: de nieuwe ghcr-pakketten openbaar zetten.
Die pakketten bestaan pas na de eerste release-run, dus Task 18 vraagt dit met `lighthouse ask` direct na die run, vóór elke volgende stap.

## Review Focus

- Kafka staat uit en de Kafka-Secrets bestaan niet, terwijl `values-padc.yaml` wel `HR_CDC_SECURITY_PROTOCOL=SSL` zet. Verwacht: `hr` start in pad A, zonder fout. Task 6 en Task 10 testen dat.
- `SSL` is gekozen en het sleutelbestand ontbreekt. Verwacht: een `ValidationError` bij de start die het veld `ssl_key_location` noemt, geen fout van librdkafka in een run. Task 6 test dat.
- Een bron-rij verdwijnt tussen twee Kafka-generaties. Verwacht: Gold toont die rij niet meer als huidig. Task 7 test dat, en een rode test stopt de bouw (spec §6.3).
- `padd-kafka-down` draait twee keer, of na een halve eerdere run. Verwacht: de tweede run slaat de destroy over, verwijdert wat er nog is en eindigt met 0. Task 16 test dat.
- De reset van de CDC-generatie faalt in `padd-kafka-up`. Verwacht: geen herstart van `hr` en exitcode 1 (spec §10). Task 16 test dat.

---

## Deel 1: code en de proef op het privénetwerk

### Task 1: Rechten en uitvoer voor de Kafka-root

**Files:**
- Modify: `deploy/opentofu/ovhcloud/pad-c/access/main.tf:1-83`, `:121-140`, `:157-190`, `:276-294`
- Modify: `deploy/opentofu/ovhcloud/pad-c/access/tests/access.tftest.hcl:118-121`, `:171-197`, `:210-237`, `:250-258`
- Modify: `deploy/opentofu/ovhcloud/pad-d/envs/dev/outputs.tf`
- Test: `tests/deploy/test_pad_d.py`

**Interfaces:**
- Produces: local `padd_kafka_state_key = "pad-d/${var.env}-kafka.tfstate"` in `pad-c/access`.
- Produces: local `integration_kafka_actions` (list van IAM-acties), opgenomen in `ovh_iam_policy.apply_integration.allow`.
- Produces: outputs `network_id` en `subnet_id` van `pad-d/envs/dev`, met de ID's van `ovh_cloud_network_private_vrack.integration` en `ovh_cloud_network_private_vrack_subnet.integration`.

- [ ] **Step 1: Schrijf de falende tests in `tests/deploy/test_pad_d.py`**

```python
def test_plan_state_reads_padd_kafka_key() -> None:
    """The plan S3 policy reads pad-d/<env>-kafka.tfstate and holds its lock."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_cloud_project_user_s3_policy" "plan_state"')
    assert "local.padd_kafka_state_key" in block
    assert "${local.padd_kafka_state_key}.tflock" in block


def test_apply_integration_has_kafka_actions() -> None:
    """The apply policy on the demo project holds the Kafka actions, without a wildcard."""
    text = ACCESS_MAIN.read_text()
    assert "local.integration_kafka_actions" in hcl_block(text, 'resource "ovh_iam_policy" "apply_integration"')
    actions = re.findall(r'"(publicCloudProject:apiovh:[^"]+)"', kafka_actions_block(text))
    assert actions
    assert all(a.startswith("publicCloudProject:apiovh:database/") for a in actions)
    assert not [a for a in actions if "*" in a]


def test_apply_secrets_deletes_only_on_api() -> None:
    """The only delete action of apply_secrets is okms:apiovh:secret/delete."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_iam_policy" "apply_secrets"')
    assert [a for a in re.findall(r'"(okms:[^"]+)"', block) if "delete" in a] == ["okms:apiovh:secret/delete"]


def test_padd_dev_outputs_network_ids() -> None:
    """pad-d/envs/dev gives the network and subnet ID to the Kafka root."""
    outputs = root_text("dev", "outputs.tf")
    assert 'output "network_id"' in outputs
    assert 'output "subnet_id"' in outputs
```

`kafka_actions_block(text)` geeft de tekst van de lijst `integration_kafka_actions` in de `locals`, van de naam tot de eerste `]`.

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_pad_d.py -k "kafka or network_ids or deletes_only" -v`
Expected: 4 FAIL, omdat de locals en de outputs niet bestaan.

- [ ] **Step 3: Implementeer de rechten en de outputs**

Vul `integration_kafka_actions` met elke actie die `ovh/ovh` v2.27 aanroept voor `ovh_cloud_project_database` (engine `kafka`), `ovh_cloud_project_database_user`, `ovh_cloud_project_database_kafka_topic`, `ovh_cloud_project_database_kafka_acl` en de data sources `ovh_cloud_project_database_kafka_user_access` en `ovh_cloud_project_database_certificates`.
Neem de actie per API-pad uit `iamActions` in `https://eu.api.ovh.com/1.0/cloud.json`, en schrijf per resource een commentaar met de paden, zoals de bestaande lijst `integration_apply_actions` doet.
Een leesactie die niet onder `globalReadOnly` valt, zoals het ophalen van een gebruikerscertificaat, gaat ook in de `allow` van `ovh_iam_policy.plan_integration`, want `padd-kafka-plan` leest die data sources met het plan-account.
Zet `local.padd_kafka_state_key` in `ReadState` en `HoldLock` van `plan_state`, naast `padd_state_key`.
Voeg `"okms:apiovh:secret/delete"` toe aan `apply_secrets`, en pas de assertie in `access.tftest.hcl:118-121` aan zodat precies die ene delete-actie mag.
Drie andere asserties in `access.tftest.hcl` pinnen een exacte set die deze task verandert. Werk ze bij met de nieuwe verwachte waarde:
- `:171-197` (`plan_state`): `ReadState` krijgt ook `arn:aws:s3:::srdp-hhs-tfstate-0a1b2c3d/pad-d/dev-kafka.tfstate`, en `HoldLock` ook `.../pad-d/dev-kafka.tfstate.tflock`.
- `:210-237` (`apply_integration.allow`): de bestaande lijst plus elke actie uit `integration_kafka_actions`.
- `:250-258` (`plan_integration.allow`): `kube/kubeconfig/create` plus elke leesactie die je aan `plan_integration` toevoegt.
Elke 403 in Task 4 Step 4 die een actie toevoegt, voegt die actie ook toe aan de assertie van haar policy.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_pad_d.py tests/deploy/test_pad_c.py -v`
Expected: PASS, ook `test_padd_dev_root_tests_pass` en de `tofu test` van `pad-c/access`.

- [ ] **Step 5: Commit**

```bash
git add deploy/opentofu/ovhcloud/pad-c/access deploy/opentofu/ovhcloud/pad-d/envs/dev/outputs.tf tests/deploy/test_pad_d.py
git commit -m "feat(padd): rechten en netwerk-uitvoer voor de Kafka-root van dev (#105)"
```

### Task 2: De root `pad-d/envs/dev-kafka`

**Files:**
- Create: `deploy/opentofu/ovhcloud/pad-d/envs/dev-kafka/{main.tf,variables.tf,outputs.tf,versions.tf}`
- Create: `deploy/opentofu/ovhcloud/pad-d/envs/dev-kafka/tests/kafka.tftest.hcl`
- Create: `tests/deploy/test_pad_d_kafka.py`

**Interfaces:**
- Consumes: outputs `network_id`, `subnet_id` en `subnet_cidr` van `pad-d/dev.tfstate` (Task 1), via `terraform_remote_state` zoals `pad-d/envs/dev/main.tf:7-21`.
- Produces, variabelen: `integration_service_name`, `okms_id`, `integration_okms_id`, `state_bucket`, `state_s3_region`, `state_s3_endpoint` (alle `string`, zonder default), `kafka_version` (default `"4.3"`, alleen `4.2` of `4.3`), `kafka_flavor` (default `"b3-8"`, alleen `b3-8` of `b3-16`).
- Produces, backend: `s3` met `key = "pad-d/dev-kafka.tfstate"` en `use_lockfile = true`, zoals `pad-d/envs/dev/versions.tf`.
- Produces, gebruikers en hun OKMS-domein: `cdc-connect`, `uc3`, `camel-soap` en `verify` naar `integration/kafka-<user>` in `var.integration_okms_id`. `cdc-reader`, `publisher` en `lineage` naar `srdp/kafka-<user>` in `var.okms_id`. Elk pad heeft de velden `cert` en `key`.
- Produces, gedeelde paden: `integration/kafka` en `srdp/kafka`, elk met de velden `bootstrap` (`host:port`) en `ca-crt`.
- Produces, outputs: `bootstrap` (string), `kafka_port` (number), `kafka_version` (string), `ca` (sensitive), `verify_access` (sensitive, object met `cert` en `key`).

Topics, elk met `partitions = 1`, `replication = 3` en `min_insync_replicas = 2`:

| Topic | Retentie |
|---|---|
| `hr-cdc.public.organisation_unit`, `hr-cdc.public.employee`, `hr-cdc.public.contract` | voor altijd |
| `srdp.gold.materialized` | 168 uur, 67108864 bytes |
| `srdp.hr.contract.changed`, `srdp.hr.contract.changed.dlt` | 168 uur, 67108864 bytes |
| `srdp.uc3.dlt` | 720 uur, 67108864 bytes |
| `srdp.uc3.delivered` | 168 uur, 67108864 bytes |

ACL's, naar `deploy/docker/kafka-init.sh:52-74`:

| Gebruiker | Topic | Permission |
|---|---|---|
| `cdc-connect` | `hr-cdc.connect-*` | `admin` |
| `cdc-connect` | `hr-cdc.public.*` | `readwrite` |
| `cdc-reader` | `hr-cdc.public.*` | `read` |
| `publisher` | `srdp.gold.materialized` | `write` |
| `uc3` | `srdp.gold.materialized` | `read` |
| `uc3` | `srdp.uc3.dlt` | `readwrite` |
| `uc3` | `srdp.uc3.delivered` | `write` |
| `lineage` | `srdp.uc3.delivered` | `read` |
| `camel-soap` | `srdp.hr.contract.changed` | `write` |
| `camel-soap` | `srdp.hr.contract.changed.dlt` | `write` |
| `verify` | `srdp.hr.contract.changed` | `read` |

`subscriber` heeft geen client in dev en krijgt geen gebruiker.

- [ ] **Step 1: Schrijf de falende tftest en de pytest**

`kafka.tftest.hcl` gebruikt `mock_provider "ovh"`, een `override_data` op `data.terraform_remote_state.padd` met `network_id = "net-1"`, `subnet_id = "sub-1"` en `subnet_cidr = "10.10.0.0/20"`, en `command = plan`.
Eén `run`-blok met deze asserties:

- de dienst heeft `service_name = var.integration_service_name`, `engine = "kafka"`, `plan = "production"`, `deletion_protection = false` en drie `nodes`, elk met `network_id = "net-1"` en `subnet_id = "sub-1"`;
- de enige `ip_restrictions` is `10.10.0.0/20`;
- de set gebruikers is precies de zeven namen uit Interfaces;
- de sleutels van de ACL-resource zijn precies de elf regels uit de tabel;
- elk `ovh_okms_secret` met `okms_id = var.okms_id` heeft een pad dat begint met `srdp/kafka`, en elk met `var.integration_okms_id` een pad dat begint met `integration/kafka`.

`tests/deploy/test_pad_d_kafka.py`, met `pytestmark = pytest.mark.xdist_group("tofu")`:

```python
def test_kafka_root_tests_pass() -> None:
    """tofu test passes on pad-d/envs/dev-kafka, offline."""

def test_kafka_state_key_is_own() -> None:
    """The backend of the Kafka root uses pad-d/dev-kafka.tfstate."""

def test_kafka_root_holds_no_ip_literal() -> None:
    """No .tf file of the Kafka root holds an IP address or CIDR literal."""
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_pad_d_kafka.py -v`
Expected: FAIL, de root bestaat niet.

- [ ] **Step 3: Schrijf de root**

Neem de resources over uit `deploy/opentofu/ovhcloud/kafka-spike/kafka.tf:2-72`, met de verschillen uit spec §3.1.
Zet de retentie met de velden van `ovh_cloud_project_database_kafka_topic`. Controleer met `tofu validate` en de docs van de provider welke waarde "voor altijd" betekent.
Zet de bootstrap en de poort uit `endpoints` waar `component == "kafka"`, zoals `kafka-spike/outputs.tf`.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_pad_d_kafka.py -v`
Expected: PASS, en `tofu test` meldt `1 passed, 0 failed`.

- [ ] **Step 5: Commit**

```bash
git add deploy/opentofu/ovhcloud/pad-d/envs/dev-kafka tests/deploy/test_pad_d_kafka.py
git commit -m "feat(padd): OpenTofu-root voor de managed Kafka van dev (#105)"
```

### Task 3: Recepten `padd-kafka-plan` en `padd-kafka-probe`

**Files:**
- Modify: `Justfile:781-821` (`_ovhcloud-tofu`, `_ovhcloud-guarded-apply`), na `:870` (nieuwe recepten)
- Test: `tests/deploy/test_pad_d_kafka.py`

**Interfaces:**
- Produces: stack `pad-d-kafka` in `_ovhcloud-tofu`. Die draait tofu in `deploy/opentofu/ovhcloud/pad-d/envs/$env-kafka` en zet beide ESO-tokens uit.
- Produces: `_padd-kafka-tofu env account *args`. Het recept weigert elke env behalve `dev` met exitcode 1 en de melding `only dev has a Kafka root`. Het exporteert dezelfde `TF_VAR_*` als `_padd-tofu` en roept `_ovhcloud-tofu pad-d-kafka` aan.
- Produces: stack `pad-d-kafka` in `_ovhcloud-guarded-apply`, met wrapper `_padd-kafka-tofu`, retry `just padd-kafka-up $env --yes` en een lege beschermde prefix.
- Produces: `padd-kafka-plan env` (plan-account).
- Produces: `padd-kafka-probe env`. Het recept leest `bootstrap`, `ca` en `verify_access` met het plan-account, maakt in beide clusters in de namespace `default` een tijdelijk Secret `padd-kafka-probe` en een pod met `padd_netcheck_image`, en draait daar `openssl s_client -connect <bootstrap> -CAfile ... -cert ... -key ... -verify_return_error </dev/null`. Het meldt per cluster `kafka mTLS ok` of de fout, en een `trap` verwijdert pod en Secret, ook na een fout. De namespace `default` heeft geen egress-policy, dus de proef meet alleen het netwerk.
- Produces: in `padd-kafka-probe` een tweede proef op het integratiecluster, met de Java-client. Een pod met `dhi.io/kafka:4.4.0` op de digest van `deploy/docker/kafka-connect/Dockerfile:13` (Justfile-variabele `padd_kafka_client_image`) draait `kafka-broker-api-versions.sh --bootstrap-server <bootstrap> --command-config <bestand>`. Het bestand heeft `security.protocol=SSL`, `ssl.keystore.type=PEM`, `ssl.keystore.location` naar sleutel plus certificaat in één PEM-bestand, `ssl.truststore.type=PEM` en `ssl.truststore.location` naar de CA, zoals `worker_config` van Task 8 schrijft. Het recept meldt `kafka java PEM ok` of de fout.

- [ ] **Step 1: Schrijf de falende tests**

Bouw een fixture `kafka_sandbox` op `padd_sandbox` uit `tests/deploy/test_pad_d.py`, met de map `pad-d/envs/dev-kafka` en een stub `kubectl` die elke aanroep logt.

```python
def test_kafka_plan_uses_plan_account(kafka_sandbox: Sandbox) -> None:
    """padd-kafka-plan runs tofu in pad-d/envs/dev-kafka with the plan keys."""
    # assert call["dir"] ends with "pad-d/envs/dev-kafka", client == PLAN_ID, aws == PLAN_S3

def test_kafka_recipe_rejects_stage(kafka_sandbox: Sandbox) -> None:
    """padd-kafka-plan stage exits 1 and calls no tofu."""

def test_kafka_stack_sees_no_eso_token(kafka_sandbox: Sandbox) -> None:
    """The Kafka stack sees neither ESO token."""

def test_kafka_probe_removes_its_secret(kafka_sandbox: Sandbox) -> None:
    """The probe deletes pod and Secret in both clusters, also when openssl fails."""

def test_kafka_probe_runs_java_pem_client(kafka_sandbox: Sandbox) -> None:
    """The probe runs kafka-broker-api-versions.sh in padd_kafka_client_image with ssl.keystore.type=PEM."""
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_pad_d_kafka.py -v`
Expected: 5 FAIL met `Justfile does not contain recipe`.

- [ ] **Step 3: Implementeer de recepten**

Schrijf het tijdelijke certificaat met `umask 077` naar een `mktemp -d`, en geef het aan `kubectl create secret generic --from-file`. Druk geen certificaat of sleutel af.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_pad_d_kafka.py tests/deploy/test_pad_d.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add Justfile tests/deploy/test_pad_d_kafka.py
git commit -m "feat(padd): recepten om de Kafka-root te plannen en te testen (#105)"
```

### Task 4: Live proef op het privénetwerk

Deze task heeft geen commit. Hij levert de Kafka-poort en het formaat van de sleutel voor Task 5 en Task 8.

- [ ] **Step 1: Controleer de clusters**

Run: `just padc-use-kubeconfig dev && kubectl --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml get nodes`
Run: `just padd-use-kubeconfig dev && kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml get nodes`
Expected: elke node is `Ready`.
Staat een cluster niet in de state, bouw hem dan met `just padc-up dev` of `just padd-apply dev`.

- [ ] **Step 2: Zet de kosten op #105**

Run: `gh issue comment 105 --body-file <bestand>` met de tekst: Kafka `production` 3 × `b3-8` in RBX kost € 609,26 per maand zonder btw, de proef duurt ongeveer een uur en Kafka gaat daarna weer weg.

- [ ] **Step 3: Pas de rechten en de uitvoer toe**

Run: `just padc-access dev`
Run: `just padd-apply dev`
Expected: de plan guard slaagt, en de apply voegt alleen policy-wijzigingen en de outputs `network_id` en `subnet_id` toe.

- [ ] **Step 4: Maak Kafka**

Run: `just padd-kafka-plan dev`
Run: `just _ovhcloud-guarded-apply pad-d-kafka dev`
Expected: de apply eindigt zonder fout. Een 403 noemt een actie die in `integration_kafka_actions` of `plan_integration` ontbreekt. Voeg die actie toe in een nieuwe commit op Task 1, draai `just padc-access dev` en probeer opnieuw.

- [ ] **Step 5: Test vanaf beide clusters**

Run: `just padd-kafka-probe dev`
Expected: `kafka mTLS ok` voor het datacluster en voor het integratiecluster, en `kafka java PEM ok` voor het integratiecluster.
Faalt alleen de Java-proef, dan werkt PEM niet voor de Java-clients. Task 8 en Task 13 maken dan de PKCS#12-keystore in een init-container (spec §3.3). Noteer dat in Step 8.

- [ ] **Step 5b: Controleer logische replicatie op de Postgres van dev**

De Postgres van dev heeft plan `discovery` (`pad-c/envs/dev/main.tf:99`), en de spike bewees replicatie op `essential`.
Run, in een tijdelijke pod met `padd_netcheck_image` in de namespace `default` van het datacluster, als de admin uit de output van `pad-c/envs/dev`, met een tijdelijk Secret dat een `trap` weer verwijdert: `psql "<conn> sslmode=verify-full" -c "SHOW wal_level" -c "SHOW max_replication_slots"`.
Expected: `logical`, en een getal groter dan 0.
Geeft het iets anders, ruim dan Kafka op met Step 7, en stel daarna één vraag met `lighthouse ask`: plan `essential` voor de Postgres van dev, of stoppen. Stop daarna.

- [ ] **Step 6: Lees poort en sleutelformaat**

Run: `just _padd-kafka-tofu dev PLAN output -raw kafka_port`
Run: `just _padd-kafka-tofu dev PLAN output -json verify_access | jq -r .key | head -n 1`
Expected: een poortnummer, en één PEM-kopregel zonder `RSA` erin (PKCS#8). Druk niets anders van de sleutel af.
Een PEM-kopregel met `RSA` erin betekent PKCS#1. Task 8 heeft dan een omzetting nodig.

- [ ] **Step 7: Ruim Kafka op**

Run: `just _padd-kafka-tofu dev APPLY destroy -input=false -auto-approve`
Run: `just _padd-kafka-tofu dev PLAN state list`
Expected: een lege lijst.

- [ ] **Step 8: Meld de uitkomst op #105**

Zet de poort, de kopregel van de sleutel, de uitkomst per cluster en van de Java-proef, `wal_level` en de duur als comment op #105.
Faalt Step 5 voor een cluster, ruim dan eerst op met Step 7, en stel daarna één vraag met `lighthouse ask`.
Die vraag biedt als opties het publieke endpoint met een `/32` per gateway, een route via de gateway van dev, of stoppen. Stop daarna.

### Task 5: Kafka-poort en netwerkpolicies

**Files:**
- Modify: `deploy/opentofu/ovhcloud/pad-d/envs/dev/{variables.tf,main.tf:118-128,outputs.tf}`
- Modify: `deploy/gitops/clusters/ovhcloud/integration-dev/config/externalsecret-network.yaml:14-26`
- Modify: `deploy/gitops/clusters/ovhcloud/integration-dev/network/networkpolicies.yaml`
- Test: `tests/deploy/test_pad_d.py`, `tests/deploy/test_gitops.py:720-785`

**Interfaces:**
- Consumes: de poort uit Task 4, Step 6.
- Produces: variabele `kafka_port` (number, default de gemeten poort, validatie 1 tot en met 65535), het veld `"kafka-port" = tostring(var.kafka_port)` in `ovh_okms_secret.network`, en output `kafka_port`.
- Produces: sleutel `KAFKA_PORT` in het Secret `integration-network`, uit `integration/network` property `kafka-port`.
- Produces: policy `allow-kafka` in namespace `integration`, egress naar `${DATA_SUBNET_CIDR}` op TCP `${KAFKA_PORT:=0}`, en policy `allow-same-namespace` met `podSelector: {}` en egress `to: [{podSelector: {}}]`.

Stage en prod veranderen niet (#280).

- [ ] **Step 1: Schrijf de falende tests**

```python
# tests/deploy/test_pad_d.py
def test_padd_dev_network_secret_has_kafka_port() -> None:
    """integration/network of dev holds kafka-port, which allow-kafka substitutes."""

# tests/deploy/test_gitops.py
EXPECTED_INTEGRATION_POLICIES = {
    "integration-dev": {"default-deny-egress", "allow-dns", "allow-public", "allow-postgres",
                        "allow-kafka", "allow-same-namespace"},
    "integration-stage": {"default-deny-egress", "allow-dns", "allow-public", "allow-postgres"},
    "integration-prod": {"default-deny-egress", "allow-dns", "allow-public", "allow-postgres"},
}

def test_kafka_port_missing_opens_no_port() -> None:
    """Without KAFKA_PORT, allow-kafka renders port 0 in integration-dev."""

def test_same_namespace_policy_stays_inside() -> None:
    """allow-same-namespace selects only pods of its own namespace, with no ipBlock or namespaceSelector."""
```

Pas `test_allow_policies_per_namespace` aan naar `EXPECTED_INTEGRATION_POLICIES[leaf]`.
Pas `test_allowlist_opens_no_private_range` aan: een `ipBlock` op `${DATA_SUBNET_CIDR}` mag poort `${POSTGRES_PORT:=0}` of, alleen in `integration-dev`, poort `${KAFKA_PORT:=0}` hebben.

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_pad_d.py tests/deploy/test_gitops.py -k "kafka or policies or same_namespace or private_range" -v`
Expected: FAIL.

- [ ] **Step 3: Implementeer de variabele, het Secret en de policies**

Volg `allow-postgres` (`networkpolicies.yaml:56-71`) en de regels 1 en 2 van het commentaar bovenaan dat bestand.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_pad_d.py tests/deploy/test_gitops.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add deploy/opentofu/ovhcloud/pad-d/envs/dev deploy/gitops/clusters/ovhcloud/integration-dev tests/deploy
git commit -m "feat(padd): Kafka-poort en egress-policies van de integratielaag in dev (#105)"
```

### Task 6: Dagster-clients met `security_protocol`

**Files:**
- Create: `projects/hr/src/etl/kafka_auth.py`
- Modify: `projects/hr/src/etl/events.py:40-51`, `:180-198`
- Modify: `projects/hr/src/etl/cdc.py:172-179`, `:221-240`
- Modify: `projects/hr/src/etl/uc3.py:36-48`, `projects/hr/src/etl/uc3_delivery_sensor.py:59-80`
- Create: `tests/projects/hr/etl/test_kafka_auth.py`
- Modify: `tests/projects/hr/etl/test_events.py`, `test_cdc.py`, `test_uc3_delivery_sensor.py` waar ze de client-config vergelijken

**Interfaces:**
- Produces:

```python
class KafkaClientSettings(BaseSettings):
    """Where Kafka is and how a client signs in; a subclass sets the env_prefix."""

    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    bootstrap_servers: str
    security_protocol: Literal["SASL_PLAINTEXT", "SSL"] = "SASL_PLAINTEXT"
    username: str | None = None
    password: Secret[str] | None = None
    ssl_ca_location: FilePath | None = None
    ssl_certificate_location: FilePath | None = None
    ssl_key_location: FilePath | None = None


def kafka_auth_config(settings: KafkaClientSettings) -> dict[str, str]:
    """Return bootstrap.servers and the sign-in keys of librdkafka for the chosen protocol."""
```

- `KafkaClientSettings` heeft een `model_validator(mode="after")`. Bij `SASL_PLAINTEXT` zijn `username` en `password` verplicht. Bij `SSL` zijn de drie paden verplicht. De fout noemt elk ontbrekend veld.
- `kafka_auth_config` geeft bij `SASL_PLAINTEXT` de sleutels `bootstrap.servers`, `security.protocol`, `sasl.mechanism` (`PLAIN`), `sasl.username` en `sasl.password`. Bij `SSL` geeft hij `bootstrap.servers`, `security.protocol`, `ssl.ca.location`, `ssl.certificate.location` en `ssl.key.location`.
- `GoldEventSettings`, `CdcSettings` en `Uc3DeliveryEventSettings` erven van `KafkaClientSettings` en houden hun `env_prefix` (`GOLD_EVENTS_`, `HR_CDC_`, `UC3_EVENTS_`).
- `kafka_client_config`, `kafka_consumer` en `kafka_delivery_consumer` bouwen hun dict met `kafka_auth_config` plus hun eigen sleutels, zoals `group.id` en `client.id`.

- [ ] **Step 1: Schrijf de falende tests in `test_kafka_auth.py`**

```python
def test_sasl_is_the_default() -> None:
    """Without a protocol the settings use SASL_PLAINTEXT and need a password."""

def test_sasl_config_signs_in_with_plain() -> None:
    """SASL_PLAINTEXT gives PLAIN with the username and the password."""

def test_ssl_config_has_three_paths(tmp_path: Path) -> None:
    """SSL gives the three PEM paths and no sasl key."""

def test_ssl_missing_key_fails_at_start(tmp_path: Path) -> None:
    """SSL with a key path that does not exist raises a ValidationError naming ssl_key_location."""

def test_ssl_needs_no_password(tmp_path: Path) -> None:
    """SSL settings validate without username and password."""

@pytest.mark.parametrize(("cls", "prefix"), [(GoldEventSettings, "GOLD_EVENTS_"),
                                              (CdcSettings, "HR_CDC_"),
                                              (Uc3DeliveryEventSettings, "UC3_EVENTS_")])
def test_settings_keep_their_prefix(cls, prefix, tmp_path, monkeypatch) -> None:
    """Each settings class reads SECURITY_PROTOCOL and the SSL paths under its own prefix."""

def test_ssl_without_bootstrap_stays_pad_a(minimal_env, monkeypatch) -> None:
    """HR_CDC_SECURITY_PROTOCOL=SSL without HR_CDC_BOOTSTRAP_SERVERS builds pad A, with no CDC asset."""
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/projects/hr/etl/test_kafka_auth.py -v`
Expected: FAIL met `ModuleNotFoundError: No module named 'etl.kafka_auth'`.

- [ ] **Step 3: Implementeer `kafka_auth.py` en de drie subclasses**

Gebruik `sasl.mechanism` in alle drie de clients. `events.py` gebruikt nu `sasl.mechanisms`, en librdkafka kent beide namen.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/projects/hr -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add projects/hr/src/etl tests/projects/hr/etl
git commit -m "feat(hr): Kafka-clients kennen SSL met mTLS naast SASL (#105)"
```

### Task 7: Nieuwe CDC-generatie wissen (D9-19)

**Files:**
- Modify: `projects/hr/src/seed/lakehouse.py`
- Modify: `projects/hr/src/seed/__main__.py:19-55`
- Modify: `tests/projects/hr/etl/conftest.py:84-105`
- Test: `tests/projects/hr/etl/test_cdc_chain.py`, `tests/projects/hr/seed/test_lakehouse.py`, `tests/projects/hr/seed/test_main.py`

**Interfaces:**
- Produces: `drop_cdc_generation(settings: DuckLakeSettings) -> None` in `seed/lakehouse.py`. De functie verwijdert de tabellen `bronze.hr_cdc_<table>` voor elke tabel uit `seed.source.TABLES`, de rijen met `pipeline_name = 'hr_cdc'` uit `bronze._dlt_pipeline_state`, de rijen met `schema_name = 'hr_cdc'` uit `bronze._dlt_version`, en de lokale state van de pipeline `hr_cdc`. Een tabel die niet bestaat, slaat ze over.
- Produces: seed-commando `cdc-reset`, dat alleen `drop_cdc_generation(DuckLakeSettings())` draait en geen `SourceSettings` maakt.
- Produces: veld `new_generation: Callable[[], EventLog]` op `PadD` in de conftest. Het geeft een lege `EventLog` die vanaf dan achter `etl.cdc.kafka_consumer` zit, zodat de offsets weer bij 0 beginnen.

De run-pods van Dagster hebben een lege dlt-map (`dlt-state` is een `emptyDir`, `values-padc.yaml:415-416`), dus dlt haalt zijn state uit `bronze._dlt_pipeline_state`. Daarom wist de functie die rijen.

- [ ] **Step 1: Schrijf de falende tests**

```python
# test_cdc_chain.py
def test_new_generation_keeps_current_gold(pad_d, ducklake_settings):
    """A reset and a new snapshot from offset 0 keep the current Gold rows equal."""
    pad_d.log.snapshot(generate(), SNAPSHOT_TS_MS)
    pad_d.run()
    before = _current_gold(ducklake_settings)
    drop_cdc_generation(ducklake_settings)
    pad_d.new_generation().snapshot(generate(), CHANGE_MS)
    pad_d.run()
    after = _current_gold(ducklake_settings)
    for table, frame in before.items():
        assert_frame_equal(after[table], frame)


def test_new_generation_drops_vanished_row(pad_d, ducklake_settings):
    """An employee missing from the new snapshot has no current Gold row."""


def test_mode_switch_keeps_gold(mode_switch, ducklake_settings):
    """Pad A, then CDC from a new generation, then pad A again, give the same current Gold."""
```

`mode_switch` is een nieuwe fixture in de conftest. Hij geeft twee functies, `run_pad_a()` en `run_pad_d()`, die `etl.definitions` herladen met en zonder `HR_CDC_BOOTSTRAP_SERVERS`, tegen dezelfde DuckLake en dezelfde bron.

```python
# test_lakehouse.py
def test_drop_cdc_generation_keeps_ingest(ducklake_settings):
    """The reset removes the hr_cdc tables and the CDC state rows and keeps the hr_ingest rows."""

# test_main.py
def test_cdc_reset_needs_no_source(monkeypatch):
    """seed cdc-reset runs without HR_SOURCE_DSN and calls drop_cdc_generation once."""
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/projects/hr/etl/test_cdc_chain.py tests/projects/hr/seed -v`
Expected: FAIL met `ImportError` op `drop_cdc_generation`.

- [ ] **Step 3: Implementeer de reset**

Geef de schemanaam en de tabelnamen aan DuckDB alleen uit de vaste tuple. De pipeline-naam gaat als query-parameter.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/projects/hr -v`
Expected: PASS.
Blijft `test_new_generation_drops_vanished_row` of `test_mode_switch_keeps_gold` rood na een redelijke poging, stop dan. Meld het met de testuitvoer op #105, want dan klopt D9-8 niet (spec §6.3).

- [ ] **Step 5: Commit**

```bash
git add projects/hr/src/seed tests/projects/hr
git commit -m "feat(hr): seed cdc-reset begint een nieuwe CDC-generatie (#105)"
```

### Task 8: Kafka Connect en Camel lezen Kafka en de bron uit de omgeving

**Files:**
- Create: `deploy/docker/kafka-connect/connect-config.sh`
- Modify: `deploy/docker/kafka-connect/start.sh`, `deploy/docker/kafka-connect/Dockerfile:16`
- Modify: `integration/camel/src/main/resources/application.properties:15`, `:17-20`
- Modify: `integration/uc3/src/main/resources/application.properties:20-22`, `:33`, `:35-38`
- Create: `integration/camel/src/test/java/org/example/integration/soap/ApplicationPropertiesTest.java`
- Modify: `integration/uc3/src/test/java/org/example/integration/uc3/ApplicationPropertiesTest.java`
- Test: `tests/deploy/test_compose_integration.py`

**Interfaces:**
- Produces, `connect-config.sh` met drie bash-functies die naar stdout schrijven:
  - `worker_config` leest `KAFKA_BOOTSTRAP_SERVERS` (standaard `kafka:9092`), `KAFKA_SECURITY_PROTOCOL` (standaard `SASL_PLAINTEXT`, anders alleen `SSL`) en `KAFKA_CONNECT_REPLICATION_FACTOR` (standaard `1`). Bij `SASL_PLAINTEXT` schrijft het de regels van nu. Bij `SSL` eist het `KAFKA_SSL_CA_LOCATION`, `KAFKA_SSL_CERTIFICATE_LOCATION` en `KAFKA_SSL_KEY_LOCATION`, schrijft het sleutel en certificaat samen naar `/tmp/kafka-keystore.pem` met mode 600, en schrijft het vier keer (zonder voorvoegsel en met `producer.`, `consumer.` en `admin.`) de regels `security.protocol=SSL`, `ssl.keystore.type=PEM`, `ssl.keystore.location=/tmp/kafka-keystore.pem`, `ssl.truststore.type=PEM` en `ssl.truststore.location=$KAFKA_SSL_CA_LOCATION`.
  - `connector_config` schrijft de JSON van de connector. Het leest `HR_SOURCE_HOST` (standaard `hr-source`), `HR_SOURCE_PORT` (standaard `5432`) en `HR_SOURCE_DB` (standaard `hr`). Alleen met `HR_SOURCE_SSLMODE` zet het `database.sslmode` en `database.sslrootcert` uit `HR_SOURCE_SSLROOTCERT`.
  - `worker_config` leest `KAFKA_CDC_CONNECT_PASSWORD` alleen bij `SASL_PLAINTEXT`. De regel met `${KAFKA_CDC_CONNECT_PASSWORD:?}` op `start.sh:8` verhuist naar die tak, zodat `SSL` zonder dat wachtwoord start.
  - `wait_topic` schrijft de naam van de topic waarop `start.sh` wacht: `${KAFKA_CONNECT_WAIT_TOPIC-hr-cdc.connect-offsets}`, met `-` en niet `:-`, zodat een gezette lege waarde leeg blijft.
- Produces, `start.sh`: het wacht op de ACL's met de topic uit `wait_topic` op `$KAFKA_BOOTSTRAP_SERVERS`. Een lege naam slaat die wachtstap over, want op de managed Kafka maakt de worker die topic zelf.
- Produces, Camel: de Kafka-regels worden placeholders met de waarde van nu als standaard, zoals `{{env:KAFKA_BOOTSTRAP_SERVERS:kafka:9092}}` en `{{env:KAFKA_SECURITY_PROTOCOL:SASL_PLAINTEXT}}`. Voor `SSL` lezen beide apps een PEM-truststore uit `KAFKA_SSL_TRUSTSTORE_LOCATION` en sleutel en certificaat als PEM-tekst uit `KAFKA_SSL_KEYSTORE_KEY` en `KAFKA_SSL_KEYSTORE_CERTIFICATE_CHAIN`, via `camel.component.kafka.additional-properties[ssl.keystore.key]` en `[ssl.keystore.certificate.chain]`, met `ssl.keystore.type=PEM`. Een lege standaard laat Compose ongemoeid.
- Produces, Camel: de wachtwoord-placeholders van SASL krijgen een lege standaard, `{{env:KAFKA_UC3_PASSWORD:}}` en `{{env:KAFKA_CAMEL_SOAP_PASSWORD:}}`, want `sasl-jaas-config` lost ze ook bij `SSL` op en de chart zet ze niet. Compose zet beide variabelen, dus daar verandert niets.
- Produces, UC3: `uc3.sftp.uri` krijgt host en poort uit `{{env:UC3_SFTP_HOST:uc3-sftp-receiver}}` en `{{env:UC3_SFTP_PORT:2222}}`, en `uc3.ca-file` wordt `{{env:UC3_CA_FILE:/etc/certs/mkcert-root-ca.pem}}`.

Gaf Task 4 een PKCS#1-sleutel, dan accepteert Kafka hem niet als PEM.
Zet hem dan om met `openssl pkcs8 -topk8 -nocrypt` in een init-container met een `dhi.io`-image dat `openssl` heeft, gepind op digest.
Vind je zo'n image niet, stop dan en stel de keuze met `lighthouse ask`.

- [ ] **Step 1: Schrijf de falende tests**

```python
# tests/deploy/test_compose_integration.py
def test_connect_default_config_is_sasl() -> None:
    """worker_config without new env writes kafka:9092, SASL_PLAINTEXT four times and replication factor 1."""

def test_connect_ssl_config_repeats_per_prefix(tmp_path: Path) -> None:
    """With SSL each of the five SSL lines appears for "", producer., consumer. and admin., and no sasl line."""

def test_connect_ssl_without_key_fails(tmp_path: Path) -> None:
    """SSL without KAFKA_SSL_KEY_LOCATION exits non-zero and names the variable."""

def test_connector_default_is_compose_source() -> None:
    """connector_config without env points at hr-source:5432/hr and sets no sslmode."""

def test_connector_reads_source_from_env() -> None:
    """HR_SOURCE_* sets hostname, port, dbname, sslmode verify-full and sslrootcert."""

def test_connect_ssl_needs_no_sasl_password(tmp_path: Path) -> None:
    """SSL without KAFKA_CDC_CONNECT_PASSWORD writes the config and exits 0."""

def test_connect_empty_wait_topic_skips() -> None:
    """KAFKA_CONNECT_WAIT_TOPIC="" gives an empty name, and unset gives hr-cdc.connect-offsets."""
```

Elke test draait `bash -c 'source <path>/connect-config.sh; worker_config'` met een vaste omgeving.
In `ApplicationPropertiesTest` van beide apps komt een test die de ruwe placeholders met hun standaard controleert, zoals `{{env:KAFKA_BOOTSTRAP_SERVERS:kafka:9092}}`, en voor UC3 ook de SFTP-host, de poort en het CA-bestand.
Beide apps krijgen ook een test die de properties met een Camel `PropertiesComponent` oplost met alleen de env van `SSL`, zonder `KAFKA_UC3_PASSWORD` of `KAFKA_CAMEL_SOAP_PASSWORD`. Verwacht: elke `camel.component.kafka.*`-sleutel lost op zonder fout.

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_compose_integration.py -k "connect or connector" -v`
Expected: FAIL, `connect-config.sh` bestaat niet.

- [ ] **Step 3: Implementeer de scripts en de properties**

Zet `connect-config.sh` in de `COPY` van de Dockerfile naast `start.sh`. `start.sh` gebruikt `worker_config > /tmp/connect.properties` en `connector=$(connector_config)`.
Controleer of `PemTrust.sslContext` meer dan één certificaat uit een bundel leest. Zo niet, laat dan `UC3_CA_FILE` in dev naar één CA wijzen en noteer dat in Task 13.

- [ ] **Step 4: Draai de tests en de Java-builds**

Run: `PYTEST tests/deploy/test_compose_integration.py tests/deploy/test_compose_integration_uc3.py -v`
Expected: PASS.
Run: `docker build -f integration/uc3/Dockerfile -t uc3:test integration && docker build -f integration/camel/Dockerfile -t camel:test integration`
Expected: beide builds slagen, want `mvn -B verify` draait de Java-tests.
Run: `docker build -t kafka-connect:test deploy/docker/kafka-connect`
Expected: de build slaagt.

- [ ] **Step 5: Commit**

```bash
git add deploy/docker/kafka-connect integration tests/deploy/test_compose_integration.py
git commit -m "feat(padd): Connect en Camel lezen Kafka met SSL en de bron uit de omgeving (#105)"
```

### Task 9: De rol `hr_cdc` en de publicatie op de managed Postgres

**Files:**
- Modify: `deploy/opentofu/ovhcloud/pad-c/envs/dev/main.tf` (na `module "postgres"`), `deploy/opentofu/ovhcloud/pad-c/envs/dev/outputs.tf:145-154`
- Modify: `deploy/opentofu/ovhcloud/pad-c/modules/postgres/outputs.tf` (nieuwe output `cluster_id`, want `ovh_cloud_project_database_postgresql_user` heeft `cluster_id` nodig)
- Modify: `src/srdp/setup/okms_secrets.py:58` (`OPTIONAL_TOFU_PATHS`)
- Modify: `projects/hr/src/seed/source.py`, `projects/hr/src/seed/__main__.py`
- Modify: `deploy/kubernetes/srdp-chart/templates/hr-source-seed-job.yaml`, `deploy/kubernetes/srdp-chart/values.yaml:756-761`
- Modify: `deploy/gitops/clusters/ovhcloud/dev/apps/srdp-values.yaml`
- Test: `tests/projects/hr/seed/test_source.py`, `tests/setup/test_okms_secrets.py`, `tests/deploy/test_chart.py`, `tests/deploy/test_pad_c.py`

**Interfaces:**
- Produces: `ovh_cloud_project_database_postgresql_user.hr_cdc` met `name = "hr_cdc"` en `roles = ["replication"]` op de cluster van `module.postgres`.
- Produces: pad `srdp/srdp-hr-cdc` met het veld `password` in de output `okms_secrets`, en dat pad in `OPTIONAL_TOFU_PATHS`.
- Produces: `ensure_cdc_publication(conn: connection) -> None` in `seed/source.py`. De functie draait als de rol `hr` en doet vijf dingen: `GRANT CONNECT` op de huidige database aan `hr_cdc`, `GRANT USAGE ON SCHEMA public`, `GRANT SELECT` op de drie tabellen uit `TABLES`, `CREATE PUBLICATION hr_cdc FOR TABLE` met die drie tabellen als hij nog niet bestaat, en anders `ALTER PUBLICATION hr_cdc SET TABLE`. Zonder rol `hr_cdc` raist ze `SourceStateError` met `role hr_cdc does not exist, run just padc-apply dev`.
- Produces: seed-commando `cdc-publication`.
- Produces: chartwaarde `hrSource.cdcPublication` (standaard `false`). Met `true` draait de seed-Job `init-if-empty` als init-container en `cdc-publication` als container. De leaf `dev` zet hem op `true`.

- [ ] **Step 1: Schrijf de falende tests**

```python
# test_source.py
def test_cdc_publication_lists_source_tables(conn, cdc_role):
    """The publication hr_cdc holds exactly organisation_unit, employee and contract."""

def test_cdc_publication_is_idempotent(conn, cdc_role):
    """A second run changes nothing and raises nothing."""

def test_cdc_role_can_read_source(conn, cdc_role):
    """hr_cdc can connect to the source database and select from employee."""

def test_cdc_publication_needs_role(conn):
    """Without role hr_cdc the command raises SourceStateError naming padc-apply."""

# test_okms_secrets.py
def test_hr_cdc_path_is_optional():
    """srdp/srdp-hr-cdc is written when present and its absence is no error."""

# test_chart.py
def test_seed_job_adds_publication_when_enabled():
    """hrSource.cdcPublication=true gives init-if-empty as init container and cdc-publication as container."""

def test_seed_job_default_is_unchanged():
    """Without the value the seed Job runs only init-if-empty."""

# test_pad_c.py
def test_dev_postgres_has_replication_user():
    """pad-c/envs/dev makes hr_cdc with the role replication."""
```

`cdc_role` is een fixture die de rol `hr_cdc` met een synthetisch wachtwoord maakt en hem na de test weer weghaalt.

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/projects/hr/seed tests/setup/test_okms_secrets.py tests/deploy/test_chart.py tests/deploy/test_pad_c.py -k "cdc or hr_cdc or seed_job or replication" -v`
Expected: FAIL.

- [ ] **Step 3: Implementeer de rol, het pad, het commando en de Job**

Gebruik `psycopg2.sql.Identifier` voor de database- en tabelnamen, en geen gebruikersinvoer.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/projects/hr/seed tests/setup tests/deploy/test_chart.py tests/deploy/test_pad_c.py tests/deploy/test_gitops.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add deploy/opentofu/ovhcloud/pad-c/envs/dev deploy/opentofu/ovhcloud/pad-c/modules/postgres src/srdp/setup/okms_secrets.py projects/hr/src/seed deploy/kubernetes/srdp-chart deploy/gitops/clusters/ovhcloud/dev tests
git commit -m "feat(padc): replicatierol hr_cdc en publicatie van de HR-bron in dev (#105)"
```

### Task 10: Kafka-kant van `hr` en de database `gravitee` op pad C

**Files:**
- Modify: `deploy/kubernetes/srdp-chart/values-padc.yaml:22-41`, `:389-500` (item `hr`)
- Create: `deploy/kubernetes/srdp-chart/templates/uc3-lineage-configmap.yaml`
- Modify: `deploy/kubernetes/srdp-chart/values.yaml` (blok `uc3Lineage`)
- Modify: `deploy/gitops/srdp/ovhcloud/externalsecrets.yaml`
- Test: `tests/deploy/test_chart.py`, `tests/deploy/test_gitops.py`

**Interfaces:**
- Consumes: de OKMS-paden `srdp/kafka` en `srdp/kafka-<user>` uit Task 2.
- Produces, ExternalSecrets in namespace `srdp`: `kafka-cdc-reader`, `kafka-publisher` en `kafka-lineage`. Elk geeft de sleutels `bootstrap`, `ca.crt`, `client.crt` en `client.key`.
- Produces, env van `hr`:
  - `HR_CDC_BOOTSTRAP_SERVERS`, `GOLD_EVENTS_BOOTSTRAP_SERVERS` en `UC3_EVENTS_BOOTSTRAP_SERVERS` uit de sleutel `bootstrap` van hun Secret, elk met `optional: true`.
  - `<PREFIX>SECURITY_PROTOCOL=SSL` en `<PREFIX>SSL_CA_LOCATION`, `<PREFIX>SSL_CERTIFICATE_LOCATION` en `<PREFIX>SSL_KEY_LOCATION` onder `/etc/kafka/<user>/` voor de drie voorvoegsels.
  - drie Secret-volumes met `optional: true`, gekoppeld op `/etc/kafka/cdc-reader`, `/etc/kafka/publisher` en `/etc/kafka/lineage`.
  - `envConfigMaps` krijgt `srdp-uc3-lineage`.
- Produces: ConfigMap `srdp-uc3-lineage` als `uc3Lineage.enabled` waar is (standaard `false`, `values-padc.yaml` zet `true`), met `UC3_SFTP_LINEAGE_NAMESPACE=sftp://uc3-sftp-receiver:2222` en `UC3_OEAPI_LINEAGE_NAMESPACE=https://api.<global.domain>`.
- Produces: database `gravitee` met rol `gravitee` en `ducklake_catalog: false` in `setup.databases`, en `extraPasswords` met `role: gravitee`, `secret: srdp-gravitee` en `key: db-password`.

- [ ] **Step 1: Schrijf de falende tests**

```python
# test_chart.py, render met PADC_FILES en PADC_SCALARS
def test_padc_kafka_env_is_optional(padc):
    """Every env and volume of hr that reads a kafka- Secret has optional true."""

def test_padc_ssl_paths_match_mounts(padc):
    """Each SSL path of hr lies under the mount of the Secret of its Kafka user."""

def test_padc_setup_creates_gravitee_db(padc):
    """The setup ConfigMap lists gravitee with role gravitee and its password from srdp-gravitee."""

def test_uc3_lineage_uses_domain():
    """With global.domain dev.example the ConfigMap sets https://api.dev.example."""

# test_gitops.py
def test_kafka_secrets_keep_retain():
    """No ExternalSecret whose target starts with kafka- sets a deletionPolicy."""
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_chart.py tests/deploy/test_gitops.py -k "kafka or gravitee or lineage" -v`
Expected: FAIL.

- [ ] **Step 3: Implementeer de waarden, de ConfigMap en de ExternalSecrets**

Een Helm-overlay vervangt een hele lijst, dus voeg de items toe aan de bestaande lijsten van `hr` in `values-padc.yaml`.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_chart.py tests/deploy/test_gitops.py -v`
Expected: PASS, ook `test_values_pass_the_chart_schemas` en `test_leaf_render_has_unique_keys`.

- [ ] **Step 5: Commit**

```bash
git add deploy/kubernetes/srdp-chart deploy/gitops/srdp/ovhcloud tests/deploy
git commit -m "feat(padc): hr leest de Kafka-certificaten als ze er zijn, en database gravitee (#105)"
```

### Task 11: `padd-secrets` en `padc-oidc` vullen het integratiedomein

**Files:**
- Create: `src/srdp/setup/integration_keys.py`
- Modify: `src/srdp/setup/okms_integration.py`
- Modify: `src/srdp/setup/local_secrets.py:930-965` (`ensure_demo_project` geeft `DemoSetup` terug)
- Modify: `src/srdp/setup/padc_oidc.py:100-140`
- Test: `tests/setup/test_integration_keys.py`, `tests/setup/test_okms_integration.py`, `tests/setup/test_padc_oidc.py`

**Interfaces:**
- Produces, `okms_integration.py`: `Copy` krijgt `keys: tuple[str, ...]` in plaats van `key`, zodat één doelpad alle sleutels krijgt.

| Bron | Sleutels | Doel |
|---|---|---|
| `srdp/srdp-ods-pg-reader` | `password` | `integration/srdp-ods-pg-reader` |
| `srdp/srdp-uc3` | `db-password` | `integration/srdp-uc3` |
| `srdp/srdp-hr-cdc` | `password` | `integration/srdp-hr-cdc` |
| `srdp/srdp-gravitee` | `db-password`, `admin-password`, `jwt-secret`, `node-password` | `integration/srdp-gravitee` |
| `srdp/srdp-uc3-sftp` | `client-private-key`, `host-private-key` | `integration/srdp-uc3-sftp` |
| `srdp/srdp-soap` | `sender-keystore-password`, `truststore-password` | `integration/srdp-soap` |

- Produces, `integration_keys.py`:

```python
class SftpPublicKeys(BaseModel):
    known_hosts: str      # "[uc3-sftp-receiver]:2222 <host public key>\n"
    authorized_keys: str  # "<client public key>\n"

class SoapKeystores(BaseModel):
    sender_p12: str       # base64
    untrusted_p12: str    # base64
    truststore_p12: str   # base64

def sftp_public_keys(host_key_b64: str, client_key_b64: str) -> SftpPublicKeys: ...
def soap_keystores(sender_password: str, trust_password: str) -> SoapKeystores: ...
```

- `sftp_public_keys` gebruikt `ssh-keygen -y` op een tijdelijk bestand met mode 600, zoals `deploy/docker/uc3-sftp-receiver/keys.sh`.
- `soap_keystores` doet met `openssl` wat `deploy/docker/soap-keys-init.sh` met `keytool` doet: twee sleutelparen RSA 3072 met SHA256, 730 dagen geldig, met de naam `CN=soap-stub, O=Demo Hogeschool` en de aliassen `sender` en `untrusted`, en een truststore met alleen het certificaat van `sender`, gemaakt met `openssl pkcs12 -export -nokeys -jdktrust anyExtendedKeyUsage`. Wachtwoorden gaan via `-passout env:<naam>`, nooit als argument. OpenSSL lager dan 3.2 geeft een `RuntimeError` met de gevonden versie.
- `main` van `okms_integration` schrijft `integration/srdp-uc3-sftp-public` (`known-hosts`, `authorized-keys`) als de inhoud verschilt. Het schrijft `integration/srdp-soap-keys` (`sender-p12`, `untrusted-p12`, `truststore-p12`) alleen als het pad nog niet bestaat.
- Produces, `padc_oidc.py`: `put_uc3_client(store: SecretStore, setup: DemoSetup) -> bool` schrijft `integration/uc3-client` met `client-id`, `client-secret` (uit `CLIENT_ID_UC3` en `CLIENT_SECRET_UC3` van `setup.accounts`) en `project-id`, en geeft `True` als het schreef. `main` roept hem aan als `INTEGRATION_OKMS_ID` en `INTEGRATION_OKMS_REST_ENDPOINT` gezet zijn.

- [ ] **Step 1: Schrijf de falende tests**

```python
# test_integration_keys.py, skip zonder ssh-keygen of openssl >= 3.2
def test_sftp_public_keys_match_private(tmp_path): ...
def test_truststore_trusts_only_sender(): ...     # openssl pkcs12 -info toont één certificaat met het jdktrust-attribuut 2.16.840.1.113894.746875.1.1
def test_sender_keystore_opens_with_password(): ...
def test_passwords_never_in_argv(monkeypatch): ...  # vang subprocess.run, geen wachtwoord in een argument

# test_okms_integration.py
def test_copy_groups_keys_per_target(): ...
def test_soap_keys_stay_when_present(): ...
def test_public_keys_rewrite_on_change(): ...
def test_failed_read_writes_nothing(): ...          # bestaand gedrag, nu met meerdere sleutels

# test_padc_oidc.py
def test_uc3_client_goes_to_integration_domain(): ...
def test_uc3_client_skipped_without_domain(): ...
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/setup -k "integration or uc3_client or sftp or soap" -v`
Expected: FAIL.

- [ ] **Step 3: Implementeer de modules**

Houd de I/O aan de rand. `copy_secrets` blijft een functie die eerst alles leest en dan schrijft.
`test_padd_secrets_hides_both_eso_tokens` (`tests/deploy/test_pad_d.py:530`) moet groen blijven.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/setup tests/deploy/test_pad_d.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/srdp/setup tests/setup
git commit -m "feat(padd): padd-secrets en padc-oidc vullen het OKMS-domein van de integratielaag (#105)"
```

### Task 12: Gravitee-setup met een instelbare upstream en een eigen image

**Files:**
- Modify: `scripts/gravitee_setup.py:29`, `:40-47`, `:145-158`, `:470-480`
- Create: `deploy/docker/gravitee-setup.Dockerfile`
- Test: `tests/deploy/test_gravitee_setup.py`

**Interfaces:**
- Produces: veld `upstream: str` in `Settings`, uit `GRAVITEE_UPSTREAM` met standaard `http://api:8000`. Het endpoint van de API-definitie gebruikt `settings.upstream`, en `spec_url` is standaard `f"{upstream}/openapi.json"`.
- Produces: image `gravitee-setup` uit `deploy/docker/gravitee-setup.Dockerfile`, context de repo-root, `FROM dhi.io/python:3.13@sha256:43b01c42d91a2e2ae676f974778518661c2fa97cb2b85c3fc737f75545524eb9`, met het script op `/opt/gravitee-setup/gravitee_setup.py` en `ENTRYPOINT ["python3", "/opt/gravitee-setup/gravitee_setup.py"]`.

- Produces, OpenAPI-document in het image (spec §4.3, planreview r1-f2): de Dockerfile heeft een build stage zoals de builder van `projects/hr/api/Dockerfile:2-17`, op dezelfde gepinde images, met `uv sync --locked --no-dev --no-editable --extra ducklake --extra api` en de bestanden van `projects/hr/src/api/` en `etl/` die die Dockerfile kopieert. Die stage schrijft `app.openapi()` van `api.app` naar `/out/openapi.json`, met de synthetische env van `tests/projects/hr/api/test_app.py:16-36` (`OEAPI_ISSUER`, `OEAPI_PROJECT_ID`, `OEAPI_JWKS_URL`, `ODS_PG_USER`, `ODS_PG_PASSWORD`). Die waarden zijn geen secret en komen niet in het document. De runtime-stage kopieert het bestand naar `/opt/gravitee-setup/openapi.json`.
- Produces: `fetch_spec` leest ook een `file://`-URL. `urllib.request.urlopen` kan dat al, en een test bewijst het.
- Produces: `spec_url` komt uit `OEAPI_SPEC_URL`, met standaard `f"{upstream}/openapi.json"`. De chart van Task 13 zet `OEAPI_SPEC_URL=file:///opt/gravitee-setup/openapi.json`. Compose zet hem niet, dus daar blijft `http://api:8000/openapi.json`.

Compose blijft het script mounten (`docker-compose.integration.yml`, dienst `gravitee-setup`).
Een eigen image is de keuze van §4.3, want de chart kan geen bestand buiten zijn map lezen, en in pad C staat `/openapi.json` achter de login.

- [ ] **Step 1: Schrijf de falende tests**

```python
def test_upstream_defaults_to_compose_api(monkeypatch): ...
def test_upstream_from_env_sets_target_and_spec(monkeypatch): ...  # GRAVITEE_UPSTREAM=https://api.dev.example
def test_spec_url_overrides_upstream(monkeypatch): ...             # OEAPI_SPEC_URL=file:///x wint van GRAVITEE_UPSTREAM
def test_fetch_spec_reads_file_url(tmp_path): ...                  # file://<tmp>/openapi.json geeft het document terug
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_gravitee_setup.py -v`
Expected: de nieuwe tests FAIL, behalve `test_fetch_spec_reads_file_url` als `urlopen` `file://` al leest. Die test bewaakt dan het gedrag.

- [ ] **Step 3: Implementeer de instelling en de Dockerfile**

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_gravitee_setup.py tests/deploy/test_pinning.py -v`
Expected: PASS.
Run: `docker build -f deploy/docker/gravitee-setup.Dockerfile -t gravitee-setup:test .`
Expected: de build slaagt.
Run: `docker run --rm --entrypoint python3 gravitee-setup:test -c "import json; d = json.load(open('/opt/gravitee-setup/openapi.json')); assert {'/persons', '/organisations'} <= set(d['paths'])"`
Expected: exitcode 0.

- [ ] **Step 5: Commit**

```bash
git add scripts/gravitee_setup.py deploy/docker/gravitee-setup.Dockerfile tests/deploy/test_gravitee_setup.py
git commit -m "feat(padd): Gravitee-setup met instelbare upstream en een eigen image (#105)"
```

### Task 13: De chart `integration-chart`

**Files:**
- Create: `deploy/kubernetes/integration-chart/Chart.yaml`, `values.yaml`, `templates/_helpers.tpl`
- Create: `templates/kafka-connect.yaml`, `templates/uc3.yaml`, `templates/uc3-replay-cronjob.yaml`, `templates/camel-soap.yaml`, `templates/soap-stub-cronjob.yaml`, `templates/kafka-verify-cronjob.yaml`, `templates/uc3-sftp-receiver.yaml`, `templates/gravitee-setup-job.yaml`
- Create: `tests/deploy/test_integration_chart.py`, `templates/uc3-ca-configmap.yaml`, `files/uc3-ca.pem`

**Interfaces:**
- Produces, Gravitee-setup: de Job zet `OEAPI_SPEC_URL=file:///opt/gravitee-setup/openapi.json` (Task 12), en `GRAVITEE_UPSTREAM` uit `graviteeSetup.upstream`.
- Produces, SFTP-ontvanger: `sshd_config`, `entrypoint.sh` en Compose blijven gelijk. `StrictModes` van sshd controleert het bestand en elke bovenliggende map tot `/`, en weigert een map met group- of world-schrijfrecht. De root van een Secret-volume (`1777`), een `emptyDir` (`0777`) en `/tmp` hebben dat recht. Daarom koppelt de chart alleen het bestand: de sleutel `authorized_keys` van `integration-uc3` met `subPath: authorized_keys` op `/run/uc3-server-keys/authorized_keys`, uit een Secret-volume met `defaultMode: 0440`. De bovenliggende mappen `/run/uc3-server-keys`, `/run` en `/` komen dan uit het image en de runtime.
- Produces, CA van UC3: een ConfigMap `uc3-ca` uit `files/uc3-ca.pem`, gekoppeld op `/etc/uc3-ca/ca.pem`, en `UC3_CA_FILE=/etc/uc3-ca/ca.pem` als `uc3.caFile` leeg is. `PemTrust` vertrouwt precies één certificaat (`integration/uc3/src/main/java/org/example/integration/uc3/PemTrust.java:14-55`), en UC3 haalt zijn token over TLS bij `https://auth.<domain>`. Zoek de root-CA van die keten met `openssl s_client -connect auth.dev.hhs.demo-platform.eu:443 -showcerts </dev/null`, en zet het openbare PEM van die root (zoals ISRG Root X1) in `files/uc3-ca.pem`. Een root-certificaat is geen secret.
- Produces, `values.yaml`:

```yaml
global:
  registry: ghcr.io/ceferonl
  tag: "dev" # platform-release-tag
  domain: ""
kafkaConnect: {enabled: true, replicas: 0, replicationFactor: 3}
uc3: {enabled: true, replicas: 0, oeapiBaseUrl: "", caFile: ""}
uc3Replay: {enabled: false}
camelSoap: {enabled: true, replicas: 0}
soapStub: {enabled: false}
kafkaVerify: {enabled: true}
uc3SftpReceiver: {enabled: false, storage: 1Gi}
graviteeSetup: {enabled: true, managementUrl: "", upstream: ""}
```

- Produces, images: `<global.registry>/<naam>:<global.tag>` met de namen `kafka-connect`, `uc3`, `camel`, `soap-stub`, `uc3-sftp-receiver` en `gravitee-setup`.
- Produces, workloads:
  - Deployments `kafka-connect`, `uc3` en `camel-soap` met `replicas` uit de values.
  - Deployment `uc3-sftp-receiver` met strategy `Recreate`, een PVC `uc3-sftp-data` op `/srv/sftp`, en een Service `uc3-sftp-receiver` op poort 2222. Zo klopt de host in `known_hosts` en in `uc3.sftp.uri`.
  - Service `camel-soap` op poort 8080.
  - CronJobs `uc3-replay`, `soap-stub` en `kafka-verify` met `suspend: true` en `concurrencyPolicy: Forbid`. Een recept start ze met `kubectl create job --from=cronjob/<naam>`, dus Flux start ze nooit zelf.
  - Job `gravitee-setup` met de hook `post-install,post-upgrade` en `before-hook-creation`.
- Consumes, Secrets met een vaste naam:
  - `integration-db` met `PGHOST`, `PGPORT`, `ca.crt`, `UC3_PASSWORD` en `HR_CDC_PASSWORD`.
  - `kafka-cdc-connect`, `kafka-uc3`, `kafka-camel-soap` en `kafka-verify` met `bootstrap`, `ca.crt`, `client.crt` en `client.key`.
  - `integration-uc3` met `client-id`, `client-secret`, `project-id`, `client-private-key`, `known_hosts`, `host-private-key` en `authorized_keys`.
  - `integration-soap` met `sender-keystore-password`, `truststore-password`, `sender.p12`, `untrusted.p12` en `truststore.p12`.
  - `integration-gravitee` met `admin-password`.
- Elke `secretKeyRef` en elk Secret-volume naar een `kafka-*`-Secret heeft `optional: true`.
- UC3 krijgt `UC3_DB_URL=jdbc:postgresql://$(PGHOST):$(PGPORT)/uc3?sslmode=verify-full&sslrootcert=/etc/pg/ca.crt`, met `PGHOST` en `PGPORT` eerder in dezelfde env-lijst.
- Elke Kafka-client krijgt `KAFKA_SECURITY_PROTOCOL=SSL` en `KAFKA_BOOTSTRAP_SERVERS` uit de sleutel `bootstrap` van zijn Secret, en koppelt dat Secret op `/etc/kafka`.
- Kafka Connect krijgt `KAFKA_SSL_CA_LOCATION`, `KAFKA_SSL_CERTIFICATE_LOCATION` en `KAFKA_SSL_KEY_LOCATION` als paden onder `/etc/kafka` (Task 8).
- Camel UC3, Camel SOAP en de replay krijgen `KAFKA_SSL_TRUSTSTORE_LOCATION=/etc/kafka/ca.crt`, en `KAFKA_SSL_KEYSTORE_KEY` en `KAFKA_SSL_KEYSTORE_CERTIFICATE_CHAIN` als `secretKeyRef` op `client.key` en `client.crt` (Task 8).
- Kafka Connect krijgt `HR_SOURCE_HOST`, `HR_SOURCE_PORT`, `HR_SOURCE_DB=hr`, `HR_SOURCE_SSLMODE=verify-full`, `HR_SOURCE_SSLROOTCERT=/etc/pg/ca.crt`, `HR_SOURCE_CDC_PASSWORD`, `KAFKA_CONNECT_WAIT_TOPIC=""` en `KAFKA_CONNECT_REPLICATION_FACTOR`.
- Een lege verplichte waarde van een aanstaand onderdeel laat de render falen met `required`. Dat geldt voor `global.domain`, `uc3.oeapiBaseUrl`, `graviteeSetup.managementUrl` en `graviteeSetup.upstream`.
- De pod-securityContext heeft `runAsNonRoot: true`, `fsGroup: 65532` en `seccompProfile: RuntimeDefault`. Elke container heeft de securityContext uit Global Constraints en een `emptyDir` op `/tmp`. Controleer de `USER` van elk image met `docker inspect`, en zet `runAsUser: 65532` waar het image een naam gebruikt.

- [ ] **Step 1: Schrijf de falende tests**

`tests/deploy/test_integration_chart.py` rendert met `render(..., chart=INTEGRATION_CHART)` uit `tests/deploy/test_chart.py`, en zet de verplichte waarden met `set_values`.

```python
def test_default_scales_kafka_workloads_to_zero(): ...
def test_default_has_no_stub_or_receiver(): ...
def test_stub_and_receiver_follow_their_switch(): ...   # --set soapStub.enabled=true,uc3SftpReceiver.enabled=true
def test_every_container_is_hardened(): ...
def test_chart_renders_no_secret(): ...
def test_images_use_registry_and_release_tag(): ...     # registry == srdp.toml [deploy] project_registry
def test_kafka_secrets_are_optional(): ...
def test_replicas_value_sets_deployments(): ...
def test_on_demand_jobs_are_suspended(): ...
def test_required_values_fail_when_empty(): ...
def test_sftp_service_matches_known_hosts(): ...        # Service uc3-sftp-receiver:2222, gelijk aan de standaard in uc3.sftp.uri
def test_chart_lints(): ...                             # helm lint slaagt
def test_gravitee_setup_reads_bundled_spec(): ...       # OEAPI_SPEC_URL is file:///opt/gravitee-setup/openapi.json, niet https://api.<domain>
def test_uc3_ca_file_is_mounted(): ...                  # UC3_CA_FILE ligt onder de mount van ConfigMap uc3-ca, en het PEM heeft precies één certificaat
def test_sftp_keys_mounted_as_single_file(): ...        # mountPath gelijk aan AuthorizedKeysFile in sshd_config, met subPath authorized_keys en defaultMode 0440
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_integration_chart.py -v`
Expected: FAIL, de chart bestaat niet.

- [ ] **Step 3: Schrijf de chart**

Neem per onderdeel de env, de volumes en de commando's over van Compose (`docker-compose.integration.yml`, diensten `kafka-connect`, `camel`, `soap-stub`, `uc3-sftp-receiver`, `uc3-camel` en `uc3-replay` met hun anker `x-uc3-camel`, en `docker-compose.hr-integration.yml`, dienst `kafka-connect`), met de Secrets hierboven in plaats van `.env`.
Elk template begint met `{{- if .Values.<onderdeel>.enabled }}`.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_integration_chart.py tests/deploy/test_chart.py -v`
Expected: PASS.
Run: `docker build -t uc3-sftp-receiver:test deploy/docker/uc3-sftp-receiver && docker run --rm --entrypoint stat uc3-sftp-receiver:test -c '%a %U %n' / /run`
Expected: de build slaagt, en `/` en `/run` hebben geen group- of world-schrijfrecht en zijn van `root`. Heeft een van beide dat recht wel, stop dan en stel de keuze met `lighthouse ask`.
De live SFTP-login bewijst Task 19 Step 6 met `padd-uc3-check dev`.

- [ ] **Step 5: Commit**

```bash
git add deploy/kubernetes/integration-chart tests/deploy/test_integration_chart.py
git commit -m "feat(padd): chart integration-chart voor de integratielaag (#105)"
```

### Task 14: Uitbrengen van de images en de tweede chart

**Files:**
- Modify: `.github/workflows/platform-release.yml:25` (`PROJECT_IMAGES`), `:73-86` (matrix), `:302-355` (job `chart`), `:380-395` (job `verify`)
- Modify: `tests/deploy/test_platform_release.py`, `tests/deploy/test_pinning.py:153-170`

**Interfaces:**
- Produces, matrix van de job `build`:

| `name` | `context` | `dockerfile` |
|---|---|---|
| `kafka-connect` | `deploy/docker/kafka-connect` | `deploy/docker/kafka-connect/Dockerfile` |
| `uc3` | `integration` | `integration/uc3/Dockerfile` |
| `camel` | `integration` | `integration/camel/Dockerfile` |
| `soap-stub` | `integration` | `integration/soap-stub/Dockerfile` |
| `uc3-sftp-receiver` | `deploy/docker/uc3-sftp-receiver` | `deploy/docker/uc3-sftp-receiver/Dockerfile` |
| `gravitee-setup` | `.` | `deploy/docker/gravitee-setup.Dockerfile` |

- Produces, job `chart`: `pin-chart` op `deploy/kubernetes/integration-chart/values.yaml`, vóór de login. Daarna pakken, weigeren bij een bestaande versie, pushen en tekenen in een lus over `srdp-chart` en `integration-chart`.
- Produces, job `verify`: `charts/integration-chart` in de lijst met pakketten.
- Produces, `test_pinning.py`: `test_every_chart_image_has_a_digest` leest `deploy/kubernetes/*-chart/values*.yaml`. Een nieuwe test `test_every_gitops_release_image_has_a_digest` leest `spec.values` van elke HelmRelease onder `deploy/gitops/` met `chart_images`, en laat alleen de eigen images zonder digest toe.

- [ ] **Step 1: Pas de tests aan en schrijf de nieuwe**

```python
def test_workflow_builds_the_project_images() -> None: ...       # de set met de tien namen en Dockerfiles
def test_release_publishes_integration_chart() -> None: ...  # pin-chart op de chart-values, beide charts in push en verify
def test_every_gitops_release_image_has_a_digest() -> None: ...
```

Pas `test_chart_runs_repo_code_before_login` aan op het nieuwe aantal stappen met repo-code.

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_platform_release.py tests/deploy/test_pinning.py -v`
Expected: FAIL op de nieuwe en aangepaste tests.

- [ ] **Step 3: Pas de workflow aan**

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_platform_release.py tests/deploy/test_pinning.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/platform-release.yml tests/deploy/test_platform_release.py tests/deploy/test_pinning.py
git commit -m "ci(release): images en chart van de integratielaag uitbrengen (#105)"
```

### Task 15: Basis en leaf `integration-dev`

**Files:**
- Create: `deploy/gitops/integration/base/{kustomization.yaml,helmrepository-platform.yaml,helmchart.yaml,helmrelease-integration.yaml,helmrepository-gravitee.yaml,helmrelease-gravitee.yaml}`
- Modify: `deploy/gitops/clusters/ovhcloud/integration-dev/apps/{kustomization.yaml,externalsecret-db.yaml}`
- Create: `deploy/gitops/clusters/ovhcloud/integration-dev/apps/{externalsecret-kafka.yaml,externalsecret-gravitee.yaml,externalsecret-uc3.yaml,externalsecret-soap.yaml,integration-values.yaml}`
- Test: `tests/deploy/test_gitops.py`

De generieke delen staan in `deploy/gitops/integration/base/`, zoals `srdp/base` voor pad C.
De leaf heeft alleen de ExternalSecrets en een patch met de waarden van dev.
Zo kopieert #280 de leaf naar stage en prod met eigen waarden, en blijft `test_no_leaf_holds_a_secret_value` gelden, want er staat geen ConfigMap met `data` in de leaf.
Dit wijkt af van de boom in spec §5 en volgt het patroon van `srdp/base`.

**Interfaces:**
- Consumes: de chart van Task 13, de OKMS-paden van Task 2 en Task 11.
- Produces, in `base` (namespace `integration`):
  - HelmRepository `platform` (OCI `oci://ghcr.io/ceferonl/charts`).
  - HelmChart `integration-chart` met chart `integration-chart`, een versie die de leaf zet, en een cosign-controle zoals `srdp/base/helmchart.yaml`, met `subject` `^https://github\\.com/ceferonl/polder/\\.github/workflows/platform-release\\.yml@refs/tags/platform-v.*$`. De controle van `srdp/base` blijft op de oude workflow tot #356.
  - HelmRelease `integration` met `chartRef` naar die HelmChart, `dependsOn` op `gravitee`, `install.remediation.retries: 3`, en `valuesFrom` met `{kind: ConfigMap, name: integration-kafka-replicas, valuesKey: values.yaml, optional: true}`.
  - HelmRepository `graviteeio` (`https://helm.gravitee.io`) en HelmRelease `gravitee` met chart `apim` op een vaste versie die Gravitee `4.14.17` levert.
- Produces, waarden van `gravitee`:
  - management-API, gateway en portal aan, en de console uit.
  - `management.type: jdbc` en `ratelimit.type: jdbc` op de database `gravitee`, met de URL `jdbc:postgresql://$(PGHOST):$(PGPORT)/gravitee?sslmode=verify-full&sslrootcert=/etc/pg/ca.crt` en `PGHOST`, `PGPORT` en `GRAVITEE_DB_PASSWORD` uit `integration-db`.
  - Kubernetes vervangt `$(PGHOST)` alleen in de env van een container, niet in een bestand dat de chart `apim` schrijft. Zet de JDBC-URL daarom als env-variabele per component (zoals `gravitee_management_jdbc_url` en `gravitee_ratelimit_jdbc_url`), in de env-lijst na `PGHOST` en `PGPORT`. Controleer de namen met de render van `apim`.
  - MongoDB en Elasticsearch uit, en `analytics.type: none`.
  - de admin-gebruiker met zijn wachtwoord, het JWT-geheim en het node-wachtwoord uit `integration-gravitee`, zoals op Compose (`docker-compose.integration.yml`, diensten `gravitee-management-api` en `gravitee-gateway`).
  - elke Service van het type `ClusterIP`, en geen Ingress.
  - de images `graviteeio/apim-management-api`, `graviteeio/apim-gateway` en `graviteeio/apim-portal-ui` met tag `4.14.17` en de digests van `docker-compose.integration.yml`, diensten `gravitee-management-api`, `gravitee-gateway` en `gravitee-portal`.
- Produces, ExternalSecrets in de leaf:
  - `integration-db` krijgt `GRAVITEE_DB_PASSWORD` (`integration/srdp-gravitee` `db-password`) en `HR_CDC_PASSWORD` (`integration/srdp-hr-cdc` `password`).
  - `kafka-cdc-connect`, `kafka-uc3`, `kafka-camel-soap` en `kafka-verify`, uit `integration/kafka` en `integration/kafka-<user>`, zonder `deletionPolicy`.
  - `integration-gravitee` uit `integration/srdp-gravitee`.
  - `integration-uc3` uit `integration/uc3-client`, `integration/srdp-uc3-sftp` en `integration/srdp-uc3-sftp-public`.
  - `integration-soap` uit `integration/srdp-soap` en `integration/srdp-soap-keys`, met `decodingStrategy: Base64` voor de drie `.p12`-sleutels.
  - Elk nieuw ExternalSecret in de leaf gebruikt een lijst `data`, ook naast `dataFrom`, want `test_no_remote_property_holds_a_dot` leest `spec.data` van elk ExternalSecret in de leaf (`tests/deploy/test_gitops.py:835-844`).
- Produces, `integration-values.yaml`: een patch op HelmChart `integration-chart` met `version: "0.1.0-rc.8"`, en een patch op HelmRelease `integration` met `global.domain: dev.hhs.demo-platform.eu`, `uc3.oeapiBaseUrl` (de gateway-Service in de namespace, met poort en pad uit de render van de Gravitee-chart), `uc3.caFile` leeg zodat de ConfigMap `uc3-ca` van Task 13 geldt, `soapStub.enabled: true`, `uc3SftpReceiver.enabled: true`, `uc3Replay.enabled: true`, `graviteeSetup.managementUrl` (de management-Service) en `graviteeSetup.upstream: https://api.dev.hhs.demo-platform.eu`.

- [ ] **Step 1: Schrijf de falende tests**

```python
def test_integration_release_reads_replicas_configmap(): ...
def test_integration_release_waits_for_gravitee(): ...
def test_integration_chart_is_verified(): ...            # matchOIDCIdentity op platform-release.yml in ceferonl/polder
def test_integration_leaf_pins_a_release(): ...          # de leaf pint een geldige releaseversie
def test_gateway_has_no_public_entry(): ...              # geen Ingress, geen LoadBalancer, geen NodePort in de build en de Gravitee-waarden
def test_gravitee_has_no_mongo_or_elastic(): ...
def test_gravitee_admin_password_from_secret(): ...      # geen wachtwoord als letterlijke waarde, wel een secretKeyRef naar integration-gravitee
def test_soap_keystores_decode_base64(): ...
def test_leaf_values_render_the_chart(): ...             # render de chart met spec.values van de leaf: stub-CronJob en receiver bestaan, elke container is gehard
def test_gravitee_jdbc_url_in_env(): ...                 # de URL met $(PGHOST) staat in de env na PGHOST en PGPORT, en niet in een ConfigMap van apim
```

`test_integration_leaf_builds` en `test_padd_kustomization_order` blijven gelden.
`test_leaf_pins_one_version` blijft gelijk, want geen leaf verandert de pin van `srdp-chart`.

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_gitops.py -k "integration or gateway or gravitee or soap or leaf_values or jdbc" -v`
Expected: FAIL.

- [ ] **Step 3: Schrijf de basis en de leaf**

Lees de waarden van `apim` met `helm show values graviteeio/apim --version <versie>` en render de release met `helm template`, zodat elke sleutel bestaat (spec §12).

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy/test_gitops.py tests/deploy/test_pad_d.py tests/deploy/test_pinning.py tests/deploy/test_flux_chart.py -v`
Expected: PASS.
Run: `kubectl kustomize deploy/gitops/clusters/ovhcloud/integration-dev > /dev/null`
Expected: exitcode 0.

- [ ] **Step 5: Commit**

```bash
git add deploy/gitops tests/deploy/test_gitops.py
git commit -m "feat(padd): Flux rolt de integratielaag en Gravitee uit in dev (#105)"
```

### Task 16: Recepten om Kafka aan en uit te zetten en de keten te controleren

**Files:**
- Modify: `Justfile` (blok pad D, `padd-down` op `:888-932`, `padd-netcheck` op `:992-1060`)
- Modify: `src/srdp/setup/padd_netcheck.py:38-124`
- Modify: `projects/hr/src/seed/source.py`, `projects/hr/src/seed/__main__.py`
- Test: `tests/deploy/test_pad_d_kafka.py`, `tests/deploy/test_pad_d.py:386-413`, `tests/setup/test_padd_netcheck.py`, `tests/projects/hr/seed/test_source.py`

**Interfaces:**
- Consumes: Task 3 (`_padd-kafka-tofu`, guarded apply), Task 7 (`seed cdc-reset`), Task 13 (CronJobs, Deployments), Task 15 (ConfigMap-naam).
- Produces: variabele `padd_kafka_price := "609,26"` met als bron notitie #165, vraag 4.
- Produces: `padd-kafka-up env *flags` met de vlaggen `--yes` en `--issue <nr>`. Stappen, in deze volgorde:
  1. Druk de prijs per maand af. Zonder `--yes` eindigt het recept met exitcode 1, zonder tofu-aanroep.
  2. Guarded apply van `pad-d-kafka`.
  3. Vergelijk `kafka_port` van `dev-kafka` met `kafka_port` van `pad-d/envs/dev`, en stop bij een verschil.
  4. Annoteer `force-sync` op de ExternalSecrets `kafka-*` in `integration` en `kafka-*` in `srdp`, en wacht tot hun Secrets bestaan (120 s).
  5. Zet de ConfigMap `integration-kafka-replicas` met `values.yaml` = `{kafkaConnect: {replicas: 1}, uc3: {replicas: 1}, camelSoap: {replicas: 1}}`, draai `flux reconcile helmrelease integration -n integration`, en wacht tot `health.sh` in `deploy/kafka-connect` slaagt (`PADD_KAFKA_CONNECT_TIMEOUT`, standaard 600 s).
  6. Draai `python -m seed cdc-reset` in de Deployment van `hr` op het datacluster. Stop met exitcode 1 als dat faalt, zonder herstart.
  7. Herstart de Deployment van `hr` en wacht op `rollout status`.
  8. Met `--issue <nr>` zet het recept de prijs en de starttijd als comment op dat issue.
- Produces: `padd-kafka-down env`. Stappen, in deze volgorde:
  1. Verwijder de ConfigMap `integration-kafka-replicas` met `--ignore-not-found`, draai `flux reconcile helmrelease integration -n integration`, en wacht tot er geen pod van `kafka-connect` meer is.
  2. Verwijder het slot `hr_cdc` in een pod met `padd_netcheck_image` in `integration`, als de rol `hr_cdc`, met `SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = 'hr_cdc'`. Bij een fout stopt het recept met exitcode 1, vóór de destroy, en drukt het die SQL af.
  3. `destroy` van `pad-d-kafka`, alleen als de state resources heeft.
  4. Verwijder de Secrets `kafka-*` in `integration` en `kafka-*` in `srdp` met `--ignore-not-found`.
  5. Herstart de Deployment van `hr`.
  6. Druk de resources af die nog in de state van `pad-d/envs/dev` staan. De PR van deel 2 noemt hun prijs per maand.
- Produces: `padd-down env` roept eerst `just padd-kafka-down "$env"` aan als `dev` is en de state van `dev-kafka` resources heeft.
- Produces: `padd-soap-send env` start `kubectl create job --from=cronjob/soap-stub soap-send-<epoch>`, wacht tot die klaar is, en start daarna een Job uit `cronjob/kafka-verify`. Dat Job leest als `verify` met `kafka-console-consumer.sh --partition 0 --offset earliest` en `print.timestamp=true` op `srdp.hr.contract.changed`. Het recept slaagt als een bericht een tijdstempel na de start van de verzending heeft, en anders eindigt het met exitcode 1.
- Produces: `padd-uc3-replay env` start `kubectl create job --from=cronjob/uc3-replay uc3-replay-<epoch>` in `integration` en wacht tot die klaar is. Zo start de replay alleen via een recept (spec §4.1).
- Produces: seed-commando `cdc-toggle`. Het wisselt de achternaam van `CDC_STEP_EMPLOYEE_ID` tussen twee vaste waarden, zodat elke run een echte wijziging geeft.
- Produces: `padd-uc3-check env` noteert de bestanden in `/srv/sftp/upload/hr` van `uc3-sftp-receiver`, draait `python -m seed cdc-toggle` in `hr`, en wacht op een nieuw `.csv` met een `.done` (`PADD_UC3_CHECK_TIMEOUT`, standaard 1200 s, want het schema loopt elke tien minuten). Het drukt de naam en het aantal regels af.
- Produces, `padd_netcheck.py`: veld `kafka_bootstrap: str | None` in `Targets`. Met een waarde komen er twee checks bij: `kafka mTLS` met het certificaat van `verify` (verwacht een geslaagde handshake) en `kafka zonder certificaat` (verwacht een geweigerde handshake). `padd-netcheck` koppelt `kafka-verify` als optioneel volume op `/etc/kafka` en leest de bootstrap uit dat Secret.

De naam van de Deployment van `hr` volgt uit de Dagster-chart. Zoek hem met `helm template` op de waarden van pad C, en zet hem in een Justfile-variabele.

- [ ] **Step 1: Schrijf de falende tests**

```python
# tests/deploy/test_pad_d_kafka.py, met stubs voor tofu, kubectl, flux en gh
def test_kafka_up_needs_yes(...): ...                 # exit 1, prijs 609,26 in stdout, geen tofu-aanroep
def test_kafka_up_runs_in_order(...): ...             # apply, poortcheck, force-sync, ConfigMap, reconcile, health, cdc-reset, restart, comment
def test_kafka_up_stops_on_port_mismatch(...): ...
def test_kafka_up_stops_when_reset_fails(...): ...    # exit 1, geen "rollout restart"
def test_kafka_down_runs_in_order(...): ...           # ConfigMap weg, reconcile, slot, destroy, Secrets in beide clusters, restart
def test_kafka_down_twice_is_quiet(...): ...          # lege state: geen destroy, wel --ignore-not-found, exit 0
def test_kafka_down_stops_when_slot_drop_fails(...): ...  # exit 1, geen destroy, de SQL in stderr
def test_soap_send_uses_both_cronjobs(...): ...
def test_uc3_check_reports_new_file(...): ...         # stub toont een nieuw bestand bij de tweede poll
def test_uc3_replay_starts_job_from_cronjob(...): ... # kubectl create job --from=cronjob/uc3-replay, en wacht op complete

# tests/deploy/test_pad_d.py
def test_padd_down_runs_in_order(...): ...            # aangepast: padd-kafka-down vóór flux suspend als dev-kafka resources heeft

# tests/setup/test_padd_netcheck.py
def test_kafka_checks_only_with_bootstrap(): ...
def test_kafka_without_cert_expects_refusal(): ...

# tests/projects/hr/seed/test_source.py
def test_cdc_toggle_changes_surname_each_run(conn): ...
```

- [ ] **Step 2: Draai de tests en zie ze falen**

Run: `PYTEST tests/deploy/test_pad_d_kafka.py tests/deploy/test_pad_d.py tests/setup/test_padd_netcheck.py tests/projects/hr/seed -v`
Expected: FAIL op de nieuwe tests.

- [ ] **Step 3: Implementeer de recepten en de checks**

Elk recept begint met `_padc_prelude` en `umask 077`, en weigert elke env behalve `dev`.
Een `kubectl`- of `flux`-fout stopt het recept. Lees een lijst eerst in een variabele, zoals `padd-down` doet, zodat een fout de wachtlus niet beëindigt.

- [ ] **Step 4: Draai de tests en zie ze slagen**

Run: `PYTEST tests/deploy tests/setup tests/projects/hr/seed -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add Justfile src/srdp/setup/padd_netcheck.py projects/hr/src/seed tests
git commit -m "feat(padd): recepten om Kafka aan en uit te zetten en de keten in dev te controleren (#105)"
```

### Task 17: Documentatie, vervolgissue en push

**Files:**
- Modify: `DEMO-CHANGES.md`, `deploy/gitops/README.md`

- [ ] **Step 1: Werk de documentatie bij**

`DEMO-CHANGES.md` noemt elke wijziging van dit plan, per onderwerp in één regel.
`deploy/gitops/README.md` noemt `deploy/gitops/integration/base`, de bestanden onder `integration-dev/apps`, de ConfigMap `integration-kafka-replicas` die niet in git staat, en de rol van de recepten `padd-kafka-up` en `padd-kafka-down`.

- [ ] **Step 2: Maak het vervolgissue voor de publieke ingang van de gateway**

Gebruik de skill `lighthouse-write-issue`.
Het issue noemt ADR 0023:55, D9-9 en de load balancer die `srdp-hhs-demo` aan de tweede Traefik gaf, en het staat in milestone Pad D.

- [ ] **Step 3: Draai de volledige verificatie**

Run: `uv run python .lighthouse/scripts/gate_python.py -- PYTEST`
Run: `uv run pytest tests/deploy/test_compose_beelink.py`
Run: `lighthouse imports check`
Run: `helm lint deploy/kubernetes/integration-chart`
Run: `kubectl kustomize deploy/gitops/clusters/ovhcloud/integration-dev > /dev/null`
Expected: alles groen.

- [ ] **Step 4: Commit en push**

```bash
git add DEMO-CHANGES.md deploy/gitops/README.md
git commit -m "docs(padd): integratielaag in dev in DEMO-CHANGES en de gitops-README (#105)"
git push -u origin HEAD
```

Volg daarna de regels van de controller-run: stap V2b van `/lighthouse-write-pr`, en de handoff `next: /lighthouse-write-pr 105`.
De PR van deel 1 gebruikt `Refs #105`, want de live criteria volgen in deel 2.

---

## Deel 2: live in dev, na de merge van deel 1

Deel 2 start op `main` na de merge van deel 1, in een nieuwe worktree, met `/superpowers:executing-plans` op dit plan vanaf Task 18.

### Task 18: Release `0.1.0-rc.9`

Dev draait sinds #490 op een `platform-v*`-chart van `srdp-chart`, dus de voorwaarde op #356 is vervuld.
De pin van `srdp-chart` in dev en alle stappen van Task 19 wachten op #493, volgens de richting op #105 van 25 december 2026.

Flux volgt `main`. Pin na de tag `srdp-chart` in dev op `0.1.0-rc.9`, in een eigen PR. Flux haalt hem dan op, en de seed-hook `cdc-publication` faalt zonder de rol `hr_cdc` (Task 9). Daarom komen pad C en pad D vóór de tag.
Gravitee komt uit de upstream-chart en installeert al bij de merge, vóór de database `gravitee` bestaat. Die install faalt, en Task 19 Step 3 herstelt hem.

- [ ] **Step 0: Pas pad C en pad D toe, vóór de tag**

Run als eerste live stap, op `main` en direct na de merge van deel 1: `just padd-apply dev`.
Expected: `integration/network` krijgt de sleutel `kafka-port`, en de ExternalSecret `integration-network` en de Kustomization `config` worden weer `Ready`.
Tot die apply mist de ExternalSecret `integration-network` de sleutel `kafka-port`. `config` is dan niet `Ready`, en `network` en `apps` wachten. De bestaande policies blijven staan. Wacht hiervoor dus niet op #356.
Deze volgorde kan. `padd-apply` leest de state van pad C, maar gebruikt daaruit alleen outputs die er vóór deel 1 al waren. In Task 4 draaide `padd-apply` ook vanaf deze branch vóór een `padc-apply`.

`just padc-access dev` draaide al vanaf de branch van deel 1, in Task 4 op 2026-12-24 (comment op #105). Maak eerst een plan van `pad-c/access`, met stap 1 tot en met 5 en stap 8 uit "Repair a tainted OKMS domain" in `docs/06-deployment.md`. Sla de apply over als het plan geen wijziging toont. Toont het plan wel een wijziging, draai dan `just padc-access dev`, met een nieuw akkoord van de maintainer via `lighthouse ask`.
Een 403 in dat plan betekent dat het plan geen antwoord gaf. Je weet dan niet of er een wijziging is. Stop dan en vraag de maintainer wat je moet doen. Zonder extra leesrechten op `srdp-hhs-admin-tijdelijk` leest de refresh de OKMS-domeinen als verwijderd, en dat plan mag je nooit toepassen. Een nieuwe verruiming van die admin-policy vraagt een nieuw akkoord van de maintainer, met `lighthouse ask`.

Run daarna, op `main` en in deze volgorde: `just padc-apply dev`, `just padc-secrets dev`, `just padd-plan dev`, `just padd-secrets dev`, `just padc-oidc dev`.
Expected: elke stap eindigt zonder fout. `padc-apply` maakt `hr_cdc`, `padd-plan` toont geen wijziging, en de OKMS-paden `integration/srdp-gravitee`, `integration/srdp-hr-cdc` en `integration/uc3-client` bestaan. Toont `padd-plan` wel een wijziging, draai dan eerst `just padd-apply dev`.

Step 0 is gedaan op 25 december 2026, met lege plannen van `padd-plan` en `padc-plan`.

- [ ] **Step 1: Scan de Java-images en tag de merge-commit**

De CI scant de images van de integratielaag pas in de release-run, en die run stopt op een kritieke CVE met een fix.
Bouw daarom eerst `soap-stub`, `uc3` en `camel` met `docker build --load -f integration/<naam>/Dockerfile integration`, en scan elk image met `trivy image --severity CRITICAL --ignore-unfixed --ignorefile .trivyignore --exit-code 1`.
Expected: geen enkele kritieke CVE.

Run: `git fetch origin && git tag -l 'platform-v0.1.0-rc.9'`
Expected: geen uitvoer. Bestaat de tag al, stop dan en stel de keuze voor een nieuwe versie met `lighthouse ask`.
Run: `git tag -a platform-v0.1.0-rc.9 -m "Platform 0.1.0-rc.9" origin/main && git push origin platform-v0.1.0-rc.9`

- [ ] **Step 2: Vraag de gebruiker de pakketten openbaar te zetten**

Wacht tot de jobs `build`, `tag` en `chart` van `platform-release.yml` klaar zijn met `gh run view`.
Stel daarna één vraag met `lighthouse ask`. De vraag noemt de zeven pakketten `kafka-connect`, `uc3`, `camel`, `soap-stub`, `uc3-sftp-receiver`, `gravitee-setup` en `charts/integration-chart`, met per pakket de link naar zijn instellingen op `https://github.com/orgs/ceferonl/packages/container/<pakket>/settings`. Codeer een `/` in de pakketnaam als `%2F`, zoals `platform-release.yml:394`, dus `charts%2Fintegration-chart`. De opties zijn *gedaan* en *anders*. Stop daarna.

- [ ] **Step 3: Draai de job `verify` opnieuw**

Run: `gh run rerun <run-id> --job <verify-job-id>`
Expected: de job slaagt, en elk image en beide charts zijn zonder login te pullen en getekend.

### Task 19: Verse installatie en verificatie in dev

- [ ] **Step 1: Zet de kosten op #105**

Run: `gh issue comment 105 --body-file <bestand>` met Kafka (€ 609,26 per maand) en de verwachte duur.

- [ ] **Step 2: Controleer pad C en pad D**

Pad C en pad D zijn al toegepast in Task 18 Step 0.
Run: `just padc-plan dev` en `just padd-plan dev`
Expected: geen wijziging.

- [ ] **Step 2a: Bereid de upgrade van `srdp-chart` voor, vóór de merge van de pin**

De chart `0.1.0-rc.9` hernoemt de job, het schedule en de sensoren van `hr`. Het nieuwe schedule ziet een actieve run van `hr_chain_job` niet, en twee ketens kunnen dan dezelfde rijen laden.
Volg stap 1 tot en met 6 van "Upgrade to the new Dagster names" in `docs/06-deployment.md` vóór de merge, en stap 8 en 9 na de upgrade.
Run na de upgrade: `just padc-openmetadata-setup dev`, want `openmetadata_sensor` start gestopt.
Expected: `chain_schedule` staat aan, elke sensor heeft zijn oude status, en de eerste run van `chain_job` slaagt zonder `OOMKilled`. Run-pods hebben in deze chart voor het eerst een limiet, van 1536 Mi.
De chart zet ook `lake_maintenance_schedule` aan, elke dag om 04:30. Dat onderhoud verwijdert verlopen snapshots en ongebruikte Parquet-bestanden onder de prefix `dev`.

- [ ] **Step 3: Wacht op Flux**

Run: `flux --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml get helmreleases -n srdp`
Expected: `srdp` is `Ready` op `0.1.0-rc.9`. De setup-hook heeft dan de database `gravitee` gemaakt, en de seed-hook de publicatie `hr_cdc`.
Is `srdp` niet `Ready`, draai dan `flux --kubeconfig ~/.config/platform/kubeconfig-padc-dev.yaml reconcile helmrelease srdp -n srdp --force` en controleer opnieuw.
Run: `flux --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml reconcile helmrelease gravitee -n integration --force`
Run: `flux --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml reconcile helmrelease integration -n integration --force`
Run: `flux --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml get helmreleases -n integration`
Expected: `gravitee` en `integration` zijn `Ready`, met chart `integration-chart` `0.1.0-rc.9` en de revisie van de merge-commit.
Is een release na de geforceerde reconcile niet `Ready`, lees dan `flux events` en de pods. Een fout in de code herstel je in een PR met een nieuwe versie `0.1.0-rc.10`, via Task 18.

- [ ] **Step 3a: Meet de eerste start van de management-API en de verbindingen**

De management-API maakt bij de eerste start het databaseschema met Liquibase. Haar startup probe staat 300 s toe, en een kill in die tijd kan de lock van Liquibase in de database achterlaten.
Run: `kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml get pods -n integration` en `kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml logs deployment/gravitee-apim-api -n integration`
Expected: de pod van `gravitee-apim-api` is `Ready` met 0 herstarts. Noteer de tijd tussen de start van de container en `Ready`. Wacht de log op `DATABASECHANGELOGLOCK`, meld dat dan op #105 vóór je de lock weghaalt.
Meet daarna het aantal verbindingen op de gedeelde Postgres met `SELECT count(*) FROM pg_stat_activity`, vanuit een tijdelijke pod zoals in Task 4.
Expected: het aantal blijft ruim onder de limiet van 100. Vóór Gravitee waren er 31 in gebruik, en Gravitee houdt er naar verwachting ongeveer 30 vast (niet gemeten). Meet opnieuw na Step 4, want dan verbinden ook Debezium en UC3.

- [ ] **Step 4: Zet Kafka aan**

Run: `just padd-kafka-up dev --yes --issue 105`
Expected: de connector is `RUNNING`, de reset slaagt, en `hr` start opnieuw in de CDC-modus.

- [ ] **Step 5: Meet het geheugen**

Run: `kubectl --kubeconfig ~/.config/platform/kubeconfig-padd-dev.yaml top pods -n integration` en `top nodes`.
Expected: de node blijft onder 85 % geheugen. Daarboven verhoog je `desired_nodes` naar 2 in `pad-d/envs/dev/main.tf:87-92`, in een eigen PR.

- [ ] **Step 6: Controleer het netwerk en de keten**

Run: `just padd-netcheck dev`
Expected: elke check is `OK`, ook `kafka mTLS` en `kafka zonder certificaat`.
Run: `just padd-uc3-check dev`
Expected: een nieuw CSV-bestand met zijn naam en het aantal regels.
Run: `just padd-soap-send dev`
Expected: het canonieke event staat op `srdp.hr.contract.changed`.
Controleer dat Gravitee de standaard `admin`/`admin` weigert, met een `curl` naar de management-API vanuit een pod in `integration`.

- [ ] **Step 7: Verzamel de versies**

Noteer de Kubernetes-versie (`pad-d/envs/dev/main.tf:77` en `kubectl version`), Kafka (`kafka_version` van `dev-kafka`), Debezium `3.8.0.Final`, Camel uit `integration/pom.xml`, Gravitee `4.14.17` en de chartversie van `apim`, en de digest van elk image uit de job `verify`.

- [ ] **Step 8: Zet Kafka uit**

Run: `just padd-kafka-down dev`
Expected: exitcode 0, geen slot `hr_cdc` meer, een lege state van `dev-kafka`, en `hr` weer in pad A.

- [ ] **Step 9: Schrijf de verificatie en open de PR**

Maak `docs/research/2026-12-<dag>-issue-105-verificatie-dev.md` met de uitkomst van Step 3 tot en met Step 8 (ook de metingen van Step 3a), de versies van Step 7, wat er na Step 8 nog draait met de prijs per maand uit de catalogus, en de zin dat niemand een handmatige `helm install` draaide.
De PR noemt waar Debezium draait en waarom (D9-1), en gebruikt `Closes #105`.
Volg daarna de regels van de controller-run voor push, `/lighthouse-write-pr` en de handoff.
