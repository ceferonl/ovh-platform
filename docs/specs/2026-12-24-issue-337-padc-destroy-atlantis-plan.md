# Destroy van een pad-C-omgeving via Atlantis: implementatieplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `just padc-down <env>` kopieert en leegt de lake-bucket en opent een PR van de agent-App met `envs/<env>/DESTROY`, waarna Atlantis een `plan -destroy` toont en toepast.

**Architecture:** Het markeerbestand is het enige signaal. `padc-tofu` kiest bij het markeerbestand `plan -destroy` en roept de plan guard in een destroy-modus aan. `padc-run` toetst het markeerbestand ook en laat een destroy van prod alleen door voor een vaste lijst van goedkeurders. Twee nieuwe setup-modules doen de bucket (boto3) en de PR (GitHub REST met een App-token), en `_padc-destroy` in de Justfile roept ze in volgorde aan.

**Tech Stack:** POSIX sh (hub-templates), OpenTofu 1.13.13 (`tofu test`), Python 3.11+ met alleen de standaardbibliotheek plus `boto3==1.44.21` en `pyjwt[crypto]==2.15.0` via `uv run --no-project --with`, pytest, Just.

**Spec:** `docs/specs/2026-12-24-issue-337-padc-destroy-atlantis-design.md`. Issue: #337.

## Global Constraints

- Markeerbestand: `deploy/opentofu/ovhcloud/pad-c/envs/<env>/DESTROY`. Toets in beide scripts precies `[ -f X ] && [ ! -L X ]`.
- `DESTROY` als iets anders dan een gewoon bestand: `padc-tofu` exit 4, `padc-run` exit 2, bij plan en bij apply.
- Destroy-modus van de guard: elke actie is `["delete"]`, `["forget"]`, `["no-op"]`, of `["read"]` met `mode == "data"`; geen `delete` van een managed resource met `type == "ovh_okms_secret"`.
- Een ontbrekende `mode` telt als `managed`.
- Branch van de destroy-PR: `padc-destroy-<env>`. Basis: `main`.
- Kopie van de bucket: `~/.local/share/srdp-hhs/lake-<env>-<UTC>/`, met `<UTC>` als `date -u +%Y%m%dT%H%M%SZ`.
- App-bestanden: `$cfg/github-app-srdp-hhs-agent.pem` en `$cfg/github-app-srdp-hhs-agent.ids` met de sleutels `GITHUB_APP_ID_SRDP_HHS_AGENT` en `GITHUB_APP_INSTALLATION_ID_SRDP_HHS_AGENT`.
- Hub-variabele `atlantis_destroy_approvers`, standaard `["CorneeldH"]`, minstens één naam, elke naam `^[A-Za-z0-9-]+$` (dus geen `[bot]` en geen glob-tekens).
- Apply-commando in de uitvoer: `atlantis apply -d deploy/opentofu/ovhcloud/pad-c/envs/<env>`, op prod `atlantis-prod apply -d ...`. Nooit `-p`.
- Plan-commando in de uitvoer: `atlantis plan -d deploy/opentofu/ovhcloud/pad-c/envs/<env>`, op prod `atlantis-prod plan -d ...`. De autoplan bij het openen van de PR faalt, want `plan_requirements: [mergeable]` (`hub/templates/atlantis-repos.yaml.tftpl:5`) weigert een PR met lopende checks; Atlantis plant niet opnieuw als de checks groen worden (probe-PR #340 van #237). Het plan komt dus pas na een `plan`-commentaar bij groene checks.
- Nooit een sleutel van de bucket of een token in argv, stdout, stderr of een log. De sleutels gaan als omgevingsvariabelen naar `padc_lake`.
- Setup-modules draaien met `PYTHONPATH=src uv run --no-project`. `plan_guard.py` blijft alleen standaardbibliotheek en Python 3.11 (`tests/setup/test_plan_guard.py::test_guard_source_is_stdlib_py311`).
- Code, namen, docstrings en meldingen van scripts zijn Engels. Tekst in de PR van de App, `docs/` en `DEMO-CHANGES.md` is Nederlands, behalve `docs/06-deployment.md`, dat Engels is.
- Draai vóór elke commit `lighthouse imports check` naast de test-gate. Het plan wijzigt geen Compose-bestand, dus `tests/deploy/test_compose_beelink.py` hoeft niet apart.
- De regel van een lege destroy is `No changes. No objects need to be destroyed.`; dat is op 2026-12-24 nagemeten met OpenTofu v1.13.13 op een lege root.

## Review Focus

1. Een sleutel in de bucket met `..`, een absoluut pad of een `/` aan het eind. Verwacht: de kopie weigert `..` en absolute paden vóór het eerste bestand, en maakt van een sleutel op `/` alleen een map. Taak 5 toetst alle drie.
2. Een tweede `padc-down` nadat stap 4 halverwege stopte (branch bestaat, geen PR). Verwacht: `check` stopt vóór de kopie en zegt dat de operator de branch `padc-destroy-<env>` op origin weghaalt. Taak 6 toetst dit.
3. Een gevoelige output lekt naar argv of uitvoer. Verwacht: de waarde van `ducklake_writer_secret_access_key` staat niet in stdout, stderr of in de argv van `uv`. Taak 7 toetst dit met een stub die een herkenbare waarde teruggeeft.
4. Een bucket met meer dan 1000 objecten. Verwacht: de lijst volgt elke pagina, en het leegmaken stuurt batches van hoogstens 1000 sleutels. Taak 5 toetst dit met 2500 sleutels.
5. Een apply van een prod-destroy met een lege `USER_NAME`, met `srdp-hhs-agent[bot]`, of met een goedkeurder als glob. Verwacht: de eerste twee stoppen vóór `sudo`, en de hub weigert een naam met `*` of `[bot]`. Taak 3 toetst alle drie.

---

### Taak 1: Destroy-modus van de plan guard

**Files:**
- Modify: `src/srdp/setup/plan_guard.py`
- Test: `tests/setup/test_plan_guard.py`

**Interfaces:**
- Produces: argv-vorm `plan_guard <state_file> <plan_file> <retry> --destroy`. De constante `DESTROY_MODE = "--destroy"`. Exit 0 bij geen bevinding, 1 bij een bevinding, 2 bij een slechte aanroep, zoals nu.
- Produces: `find_destroy_violations(changes: list[ResourceChange]) -> list[Violation]` en `format_destroy_stop(violations: list[Violation]) -> str`.

- [ ] **Stap 1: Schrijf de falende tests** in `tests/setup/test_plan_guard.py`. Breid de helper `_change` uit met de optionele keyword-argumenten `resource_type: str | None` en `mode: str | None`, die `type` en `mode` in de change zetten als ze niet `None` zijn.

```python
def test_destroy_plan_passes() -> None:
    """Deletes, forgets, no-ops and reads of data sources are a destroy."""
    changes = [
        _change("module.cluster.ovh_cloud_project_kube.this", ["delete"]),
        _change("ovh_okms_secret.old", ["forget"], resource_type="ovh_okms_secret"),
        _change("ovh_okms_secret.kept", ["no-op"], resource_type="ovh_okms_secret"),
        _change("data.kubernetes_nodes.all", ["read"], mode="data"),
    ]
    assert find_destroy_violations(changes) == []

@pytest.mark.parametrize("actions", [["create"], ["update"], ["delete", "create"], ["create", "delete"]])
def test_destroy_stops_create_or_update(actions: list[str]) -> None:
    """A plan that makes or changes an object is no destroy."""
    (violation,) = find_destroy_violations([_change("module.network.x", actions)])
    assert violation.rule is DestroyRule.NOT_A_DESTROY

def test_destroy_stops_managed_read() -> None:
    """A read counts only for a data source; a missing mode counts as managed."""
    (violation,) = find_destroy_violations([_change("module.network.x", ["read"])])
    assert violation.rule is DestroyRule.NOT_A_DESTROY

@pytest.mark.parametrize("mode", ["managed", None])
def test_destroy_stops_secret_delete(mode: str | None) -> None:
    """A delete of ovh_okms_secret stops, also without a mode in the plan."""
    change = _change("module.secrets.ovh_okms_secret.db", ["delete"], resource_type="ovh_okms_secret", mode=mode)
    (violation,) = find_destroy_violations([change])
    assert violation.rule is DestroyRule.DELETES_SECRET

def test_destroy_allows_storage_delete() -> None:
    """The destroy mode lets module.storage. go."""
    assert find_destroy_violations([_change(BUCKET, ["delete"])]) == []

def test_destroy_message_names_state_rm() -> None:
    """The stop names the address, the rule and tofu state rm for a secret."""
    change = _change("module.secrets.ovh_okms_secret.db", ["delete"], resource_type="ovh_okms_secret")
    text = format_destroy_stop(find_destroy_violations([change]))
    assert "module.secrets.ovh_okms_secret.db (delete)" in text
    assert str(DestroyRule.DELETES_SECRET) in text
    assert "tofu state rm" in text

def test_main_destroy_mode(tmp_path: Path) -> None:
    """--destroy lets a pure destroy pass and stops a create."""
```

`test_main_destroy_mode` schrijft een lege state en twee planbestanden: één met alleen `["delete"]` onder `module.storage.` (exit 0), en één met `["create"]` (exit 1). `BUCKET` is de constante van `tests/deploy/test_padc_scripts.py`; definieer in dit testbestand een eigen `BUCKET = "module.storage.ovh_cloud_storage_object_bucket.ducklake"` als die er nog niet is.

- [ ] **Stap 2:** Run `uv run pytest tests/setup/test_plan_guard.py -q`. Verwacht: FAIL met `ImportError` op `find_destroy_violations`.

- [ ] **Stap 3: Bouw de destroy-modus** in `src/srdp/setup/plan_guard.py`.
  - `ResourceChange` krijgt `type: NotRequired[str]` en `mode: NotRequired[str]`.
  - `class DestroyRule(StrEnum)` met `NOT_A_DESTROY = "creates, changes or replaces an object"` en `DELETES_SECRET = "deletes a Secret Manager secret"`.
  - `@dataclass(frozen=True) class Violation` met `address: str`, `actions: tuple[str, ...]`, `rule: DestroyRule` en `describe() -> str`, die `"<address> (<actions met />): <rule>"` geeft.
  - `find_destroy_violations`: regel 1 eerst; een change die regel 1 breekt, krijgt geen tweede bevinding.
  - `format_destroy_stop`: kopregel `the destroy plan breaks a destroy rule, so padc-tofu does not apply it:`, daarna één regel per bevinding. Bij `DELETES_SECRET` het advies: `The apply account may not delete in Secret Manager. Remove each secret from the state with tofu state rm <address> on your own machine, then run atlantis plan on the destroy PR again.` Bij `NOT_A_DESTROY`: `A destroy PR changes nothing but the file DESTROY.`
  - `main`: bij `protected_prefix == DESTROY_MODE` gebruikt hij `find_destroy_violations` en `format_destroy_stop` in plaats van `find_false_recreates`. `USAGE` wordt `usage: plan_guard <state_file> <plan_file> <retry> <protected_prefix|--destroy>`. De moduledocstring noemt de destroy-modus in één zin.

- [ ] **Stap 4:** Run `uv run pytest tests/setup/test_plan_guard.py -q`. Verwacht: PASS, ook `test_guard_source_is_stdlib_py311`.

- [ ] **Stap 5: Commit.**

```bash
git add src/srdp/setup/plan_guard.py tests/setup/test_plan_guard.py
git commit -m "feat(plan-guard): destroy-modus voor een plan met DESTROY (#337)"
```

### Taak 2: `padc-tofu` plant en past een destroy toe

**Files:**
- Modify: `deploy/opentofu/ovhcloud/pad-c/hub/templates/padc-tofu.sh.tftpl:52-56` (na de toets van `$project`), `:92-96` (plan), `:109-116` (guard)
- Test: `tests/deploy/test_padc_scripts.py`

**Interfaces:**
- Consumes: `plan_guard ... --destroy` uit Taak 1.
- Produces: `padc-tofu` exit 4 bij een `DESTROY` die geen gewoon bestand is, met de melding `padc-tofu: DESTROY of <env> is not a regular file`.

- [ ] **Stap 1: Schrijf de falende tests** in `tests/deploy/test_padc_scripts.py`. Voeg een helper `mark_destroy(vm: PadcVm) -> None` toe, die `project_dir(vm, "dev") / "DESTROY"` schrijft met één regel tekst.

```python
def test_padc_tofu_plans_destroy_with_marker(padc_vm: PadcVm) -> None:
    """With DESTROY, the plan runs tofu plan -destroy."""
    mark_destroy(padc_vm)
    assert run_padc_run(padc_vm, "dev", "plan").returncode == 0
    assert any(a.startswith("plan -destroy ") for a in log_values(padc_vm, "args"))

def test_padc_tofu_plans_normal_without_marker(padc_vm: PadcVm) -> None:
    """Without DESTROY, the plan has no -destroy."""
    assert run_padc_run(padc_vm, "dev", "plan").returncode == 0
    assert not any("-destroy" in a for a in log_values(padc_vm, "args"))

def test_padc_tofu_destroy_applies_storage_delete(padc_vm: PadcVm) -> None:
    """With DESTROY, a plan that deletes the bucket applies."""
    # plan file, state with BUCKET, plan JSON with only ["delete"] of BUCKET
    ...
    assert any(a.startswith("apply") for a in log_values(padc_vm, "args"))

def test_padc_tofu_destroy_stops_secret_delete(padc_vm: PadcVm) -> None:
    """With DESTROY, a delete of ovh_okms_secret stops with rc 5 before apply."""
    # plan JSON with {"address": "...ovh_okms_secret.db", "type": "ovh_okms_secret", "change": {"actions": ["delete"]}}
    ...
    assert b"(rc 5)" in result.stderr
    assert not any(a.startswith("apply") for a in log_values(padc_vm, "args"))

def test_padc_tofu_storage_guard_without_marker(padc_vm: PadcVm) -> None:
    """Without DESTROY, a delete of the bucket still stops with rc 5."""

@pytest.mark.parametrize("kind", ["symlink", "directory"])
def test_padc_tofu_rejects_odd_marker(padc_vm: PadcVm, kind: str) -> None:
    """A DESTROY that is no regular file makes padc-tofu exit 4, before tofu."""
```

`test_padc_tofu_rejects_odd_marker` roept `padc-tofu` aan zonder `padc-run`, want `padc-run` stopt al eerder (Taak 3). Doe dat met de fake sudo: bouw met `tarfile` een tar van `checkout/deploy/opentofu/ovhcloud/pad-c` waarin `envs/dev/DESTROY` een symlink naar `main.tf` of een map is, en voer die als stdin aan `/bin/sh <tmp>/sudo -n -u padc-dev-plan <tmp>/padc-tofu dev plan`. Verwacht: rc 4, `not a regular file` in stderr, en `log_values(padc_vm, "args") == []`. Gebruik `padc_vm.run.parent` als `<tmp>`.

- [ ] **Stap 2:** Run `uv run pytest tests/deploy/test_padc_scripts.py -q -k "destroy or marker"`. Verwacht: FAIL op `plan -destroy`, op de guard en op rc 4.

- [ ] **Stap 3: Pas `padc-tofu.sh.tftpl` aan.**
  - Direct na de toets van `$project` (regel 52-56): zet `destroy=yes` als `[ -f "$project/DESTROY" ] && [ ! -L "$project/DESTROY" ]`; anders, als `[ -e "$project/DESTROY" ] || [ -L "$project/DESTROY" ]`, exit 4 met de melding uit de Interfaces. Anders `destroy=no`.
  - Plan: `tofu plan -destroy ...` bij `destroy=yes`, anders zoals nu. De overige argumenten blijven gelijk.
  - Apply: de guard krijgt als vierde argument `--destroy` bij `destroy=yes`, anders `module.storage.`.
  - Voeg in het kopcommentaar een regel toe: `DESTROY in the project directory makes the plan a destroy and puts the plan guard in destroy mode (#337).` en zet bij exit 4 `or DESTROY is no regular file`.
  - Let op: in een `.tftpl` schrijf je een shell-`${...}` als `$${...}`; `$destroy` zonder accolades is veilig.

- [ ] **Stap 4:** Run `uv run pytest tests/deploy/test_padc_scripts.py -q`. Verwacht: PASS, ook de bestaande tests.

- [ ] **Stap 5: Commit.**

```bash
git add deploy/opentofu/ovhcloud/pad-c/hub/templates/padc-tofu.sh.tftpl tests/deploy/test_padc_scripts.py
git commit -m "feat(padc-tofu): plan -destroy en destroy-guard bij DESTROY (#337)"
```

### Taak 3: `padc-run`, goedkeurders van prod en `when_modified`

**Files:**
- Modify: `deploy/opentofu/ovhcloud/pad-c/hub/templates/padc-run.sh.tftpl`
- Modify: `deploy/opentofu/ovhcloud/pad-c/hub/atlantis.tf` (variabele na `atlantis_command_users`, regel 50-59; `templatefile` op regel 129-133)
- Modify: `deploy/opentofu/ovhcloud/pad-c/atlantis-nonprod.yaml:10,14`, `deploy/opentofu/ovhcloud/pad-c/atlantis-prod.yaml:9`
- Test: `tests/deploy/test_padc_scripts.py`, `tests/deploy/test_atlantis_repo_config.py`, `deploy/opentofu/ovhcloud/pad-c/hub/tests/atlantis.tftest.hcl`, `tests/deploy/test_ovhcloud_padc_hub.py:327`

**Interfaces:**
- Consumes: exit 5 van `padc-tofu` (Taak 2).
- Produces: templatevariabele `destroy_approvers` (list of string) in `padc-run.sh.tftpl`. Hub-variabele `atlantis_destroy_approvers`.

- [ ] **Stap 1: Schrijf de falende tests.**

In `tests/deploy/test_padc_scripts.py`:
  - De fixture `padc_vm` rendert `padc-run` met `"destroy_approvers": ["CorneeldH"]` erbij.
  - `run_padc_run` krijgt een keyword-argument `user_name: str | None = None`, dat als `USER_NAME` in de omgeving gaat als het niet `None` is.
  - Een helper `add_prod(vm: PadcVm) -> None` maakt `envs/prod/main.tf` in de checkout, `etc/prod/{plan,apply}.secrets` en `backend.hcl` als bij dev, en `home/prod-plan` en `home/prod-apply`.

```python
@pytest.mark.parametrize("kind", ["symlink", "directory"])
@pytest.mark.parametrize("account", ["plan", "apply"])
def test_padc_run_rejects_odd_marker(padc_vm: PadcVm, kind: str, account: str) -> None:
    """A DESTROY that is no regular file stops padc-run with rc 2, before sudo."""
    ...
    assert result.returncode == 2
    assert not padc_vm.log.exists()

@pytest.mark.parametrize("user", [None, "", "srdp-hhs-agent[bot]", "corneeldh-other"])
def test_padc_run_prod_destroy_needs_approver(padc_vm: PadcVm, user: str | None) -> None:
    """A prod destroy by anyone outside the list stops before sudo."""
    ...
    assert result.returncode == 1
    assert b"CorneeldH" in result.stderr
    assert not padc_vm.log.exists()

def test_padc_run_prod_destroy_by_approver(padc_vm: PadcVm) -> None:
    """The apply of CorneeldH on a prod destroy reaches padc-prod-apply."""
    ...
    assert log_values(padc_vm, "user")[-1] == "padc-prod-apply"

def test_padc_run_dev_destroy_needs_no_approver(padc_vm: PadcVm) -> None:
    """A dev destroy by the agent App reaches padc-dev-apply."""

def test_padc_run_prod_apply_without_marker(padc_vm: PadcVm) -> None:
    """A prod apply without DESTROY needs no approver."""

def test_padc_run_destroy_stop_message(padc_vm: PadcVm) -> None:
    """rc 5 of a destroy names #337 and tofu state rm, and not #261."""

def test_padc_run_summary_of_empty_destroy(padc_vm: PadcVm) -> None:
    """The summary keeps the line of a destroy without objects."""
    replace_sudo(padc_vm, "#!/bin/sh\ncat > /dev/null\nprintf PLAN\necho 'No changes. No objects need to be destroyed.' >&2\n")
    ...
    assert summary == "No changes. No objects need to be destroyed.\n"
```

Een stop vóór `sudo` schrijft geen log, en `log_values` leest het log zonder toets op bestaan (`tests/deploy/test_padc_scripts.py:336-339`); toets daarom `not padc_vm.log.exists()`, zoals de bestaande tests op `:351`, `:611` en `:645`.

Voor de prod-tests met een plan-JSON die alleen verwijdert, schrijf een plan-bestand in `envs/prod/default.tfplan` en zet `padc_vm.plan_json` op een plan met één `["delete"]`.

In `tests/deploy/test_atlantis_repo_config.py`:

```python
@pytest.mark.parametrize("name", REPO_FILES)
def test_autoplan_watches_destroy_marker(name: str) -> None:
    """Every project plans on a change of *.tf and of DESTROY."""
    for project in load_projects(name):
        assert {"*.tf", "DESTROY"} <= set(project["autoplan"]["when_modified"])
```

In `atlantis.tftest.hcl` drie nieuwe runs:
  - `atlantis_padc_run_destroy_approvers` (`command = plan`): `local.atlantis_padc_run` bevat `CorneeldH) ;;`, bevat `$DIR/DESTROY`, en bevat `srdp-hhs-agent` niet.
  - `atlantis_rejects_bot_approver`: `atlantis_destroy_approvers = ["srdp-hhs-agent[bot]"]`, `expect_failures = [var.atlantis_destroy_approvers]`.
  - `atlantis_rejects_glob_approver`: `atlantis_destroy_approvers = ["*"]`, zelfde `expect_failures`.

Zet in `tests/deploy/test_ovhcloud_padc_hub.py:327` de telling van `47 passed` op `50 passed`.

Een lege lijst weigert dezelfde validatie (`length(...) > 0`); de run met `["*"]` dekt het pad van de regex, zodat een vierde run niet nodig is.

- [ ] **Stap 2:** Run `uv run pytest tests/deploy/test_padc_scripts.py tests/deploy/test_atlantis_repo_config.py tests/deploy/test_ovhcloud_padc_hub.py -q`. Verwacht: FAIL op de asserts van de nieuwe tests. `templatefile` accepteert een extra variabele, dus de render van de oude template met `destroy_approvers` faalt niet.

- [ ] **Stap 3: Pas `atlantis.tf` aan.** Voeg toe:

```hcl
variable "atlantis_destroy_approvers" {
  description = "GitHub user names whose atlantis-prod apply may run a destroy of prod (#337). A bot may not be one."
  type        = list(string)
  default     = ["CorneeldH"]

  validation {
    condition     = length(var.atlantis_destroy_approvers) > 0 && alltrue([for u in var.atlantis_destroy_approvers : can(regex("^[A-Za-z0-9-]+$", u))])
    error_message = "atlantis_destroy_approvers needs at least one GitHub user name, without a [bot] suffix or glob characters."
  }
}
```

Geef `destroy_approvers = var.atlantis_destroy_approvers` mee aan de `templatefile` van `padc-run`.

- [ ] **Stap 4: Pas `padc-run.sh.tftpl` aan.**
  - Na de toets van `real_dir` (regel 44-48): dezelfde toets van het markeerbestand als in Taak 2, op `$DIR/DESTROY`, met `exit 2` en de melding `padc-run: DESTROY in $expected is not a regular file`.
  - In de apply-tak, vóór `cp "$PLANFILE"`: bij `env = prod` en `destroy = yes` een `case "$${USER_NAME:-}" in ${join("|", destroy_approvers)}) ;; *) ... exit 1 ;; esac`. De melding: `padc-run: a destroy of prod needs atlantis-prod apply from ${join(", ", destroy_approvers)} (#337)`.
  - Bij rc 5 en `destroy = yes` een eigen melding in plaats van de melding van #261: `padc-run: the destroy plan of $env creates or changes an object, or deletes a Secret Manager secret (#337). Remove a secret from the state with tofu state rm on your own machine, then run atlantis plan on the destroy PR again.`
  - De `grep -E` van de samenvatting krijgt het alternatief `No changes\. No objects need to be destroyed\.`.
  - Het kopcommentaar krijgt één regel: `A prod apply with DESTROY runs only for a user in the fixed list of approvers, read from USER_NAME (#337).`

- [ ] **Stap 5:** Voeg `"DESTROY"` toe aan elke `when_modified` in `atlantis-nonprod.yaml` en `atlantis-prod.yaml`, als derde element.

- [ ] **Stap 6:** Run `uv run pytest tests/deploy/test_padc_scripts.py tests/deploy/test_atlantis_repo_config.py tests/deploy/test_ovhcloud_padc_hub.py -q`. Verwacht: PASS, met `50 passed` voor de atlantis-runs.

- [ ] **Stap 7: Commit.**

```bash
git add deploy/opentofu/ovhcloud/pad-c tests/deploy/test_padc_scripts.py tests/deploy/test_atlantis_repo_config.py tests/deploy/test_ovhcloud_padc_hub.py
git commit -m "feat(padc-run): markeerbestand, goedkeurders van prod en autoplan op DESTROY (#337)"
```

### Taak 4: `drain` ruimt de Flux-bronobjecten op

**Files:**
- Modify: `src/srdp/setup/padc_env.py` (constanten bij regel 29-34, `drain` op regel 289-312)
- Test: `tests/setup/test_padc_env.py`

**Interfaces:**
- Produces: constanten `HELM_CHART = "helmcharts.source.toolkit.fluxcd.io"` en `HELM_REPOSITORY = "helmrepositories.source.toolkit.fluxcd.io"`.

- [ ] **Stap 1: Schrijf de falende tests.** Voeg in `full_cluster()` een `HELM_CHART` (`flux-system`, `srdp-srdp`) en een `HELM_REPOSITORY` (`flux-system`, `srdp`) toe, en zet beide in `KIND_NAMES` (als `chart` en `repository`). Breid `test_drain_order` uit: na `"delete all persistentvolumeclaims"` volgen `"suspend release external-secrets"`, `"delete all helmcharts.source.toolkit.fluxcd.io"` en `"delete all helmrepositories.source.toolkit.fluxcd.io"`.

```python
def test_drain_waits_for_flux_sources() -> None:
    """A HelmChart that stays fails the drain and is named."""
    kubectl = FakeKubectl(full_cluster(), stuck=frozenset({HELM_CHART}))
    with pytest.raises(TimeoutError, match="flux-system/srdp-srdp"):
        run_drain(kubectl)
```

`FakeKubectl` leegt bij `--all` de lijst van de kind, behalve als die kind in `stuck` staat. Pas die tak daarop aan; de bestaande regel voor `persistentvolumes` blijft.

`test_drain_of_an_empty_cluster` blijft groen: zonder HelmReleases, charts en repositories zijn er geen events met `release`.

- [ ] **Stap 2:** Run `uv run pytest tests/setup/test_padc_env.py -q`. Verwacht: FAIL op de volgorde en op de timeout.

- [ ] **Stap 3: Breid `drain` uit.** Na het wachten op de volumes: zet elke HelmRelease die nog bestaat stil met `cluster.suspend(HELM_RELEASE, release, suspended=True)`; daarna `cluster.delete_all(HELM_CHART)`, `cluster.delete_all(HELM_REPOSITORY)`, en `waiter.until_empty("the Flux sources to go", ...)` over de labels van beide kinds. Werk de docstring van `drain` en van de module bij: de drain laat geen `HelmChart` of `HelmRepository` met een finalizer achter.

- [ ] **Stap 4:** Run `uv run pytest tests/setup/test_padc_env.py -q`. Verwacht: PASS.

- [ ] **Stap 5: Commit.**

```bash
git add src/srdp/setup/padc_env.py tests/setup/test_padc_env.py
git commit -m "feat(padc-env): drain verwijdert HelmChart en HelmRepository (#337)"
```

### Taak 5: Module `padc_lake`, kopie en leegmaken van de lake-bucket

**Files:**
- Create: `src/srdp/setup/padc_lake.py`
- Test: `tests/setup/test_padc_lake.py`

**Interfaces:**
- Produces: CLI `python -m srdp.setup.padc_lake copy <target_dir>` en `python -m srdp.setup.padc_lake empty`. Beide lezen `PADC_LAKE_BUCKET`, `PADC_LAKE_ENDPOINT`, `PADC_LAKE_REGION`, `PADC_LAKE_ACCESS_KEY_ID` en `PADC_LAKE_SECRET_ACCESS_KEY`. Exit 0 bij succes; elke fout eindigt met een melding zonder sleutel en een exit-code die niet 0 is.
- Produces (intern): `class Bucket(Protocol)` met `keys() -> list[str]`, `download(key: str, target: Path) -> None` en `delete(keys: list[str]) -> list[str]` (de sleutels die niet weg zijn); `archive(bucket: Bucket, root: Path) -> int`; `empty(bucket: Bucket) -> int`; `archive_target(root: Path, key: str) -> Path`; `class S3Bucket` met `__init__(self, client: S3Client, name: str)`; `read_settings(environ: Mapping[str, str]) -> LakeSettings`.

De module importeert boto3 niet bovenaan, want de testomgeving heeft geen boto3. `make_client(settings: LakeSettings, import_module: Callable[[str], ModuleType] = importlib.import_module) -> S3Client` maakt de client met `import_module("boto3").client("s3", endpoint_url=..., region_name=..., aws_access_key_id=..., aws_secret_access_key=..., config=import_module("botocore.config").Config(request_checksum_calculation="when_required", response_checksum_validation="when_required"))`, en `main` roept `make_client` aan. Zonder die `Config` stuurt boto3 sinds 1.36 bij `GetObject` de header `x-amz-checksum-mode`, en OVHcloud weigert die (`docs/research/2026-12-23-unity-catalog-duckdb-ovhcloud.md:118-119`, `spikes/storage-access/spike.py:170-177`). `S3Client` is een `Protocol` met de drie methoden die `S3Bucket` gebruikt: `get_paginator`, `download_file` en `delete_objects`.

- [ ] **Stap 1: Schrijf de falende tests** in `tests/setup/test_padc_lake.py`, met een `FakeBucket` (dict van sleutel naar bytes) en een `FakeS3Client` die pagina's van hoogstens 1000 sleutels geeft en elke `delete_objects`-batch logt.

```python
def test_archive_copies_every_key(tmp_path: Path) -> None:
    """Each key lands under the root at its own path; the count is the file count."""

def test_archive_needs_new_root(tmp_path: Path) -> None:
    """An existing root stops the copy before any download."""

@pytest.mark.parametrize("key", ["../escape", "/abs/path", "a/../../b", ""])
def test_archive_refuses_unsafe_key(tmp_path: Path, key: str) -> None:
    """A key outside the root stops the copy before the first download."""

def test_archive_folder_key_makes_dir(tmp_path: Path) -> None:
    """A key that ends in / gives a directory and no file."""

def test_empty_deletes_every_key() -> None:
    """After empty, the bucket has no key, and the count matches."""

def test_empty_reports_failed_keys() -> None:
    """A key that does not go away raises RuntimeError that names it."""

def test_empty_of_empty_bucket() -> None:
    """A second empty succeeds with 0."""

def test_s3_bucket_pages_and_batches() -> None:
    """2500 keys come from three pages and go in batches of at most 1000."""

def test_make_client_sets_checksum_when_required() -> None:
    """The client gets the endpoint, the keys and a Config with both checksum options on when_required."""
    # fake import_module die per modulenaam een namespace geeft en de kwargs van client() en Config() bewaart

def test_read_settings_names_missing() -> None:
    """A missing variable raises KeyError with its name and no value."""
    with pytest.raises(KeyError, match="PADC_LAKE_SECRET_ACCESS_KEY") as err:
        read_settings({"PADC_LAKE_ACCESS_KEY_ID": "id-value"})
    assert "id-value" not in str(err.value)
```

`archive_target` weigert met `ValueError` een lege sleutel, een sleutel die met `/` begint, en een sleutel waarvan `(root / key).resolve()` niet onder `root.resolve()` valt. `archive` toetst alle sleutels eerst en downloadt daarna, zodat een onveilige sleutel niets half kopieert.

- [ ] **Stap 2:** Run `uv run pytest tests/setup/test_padc_lake.py -q`. Verwacht: FAIL met `ModuleNotFoundError: srdp.setup.padc_lake`.

- [ ] **Stap 3: Schrijf `src/srdp/setup/padc_lake.py`.** De moduledocstring zegt wat de module doet, dat `just _padc-destroy <env>` hem aanroept, en dat de kopie een archief van de bestanden is zonder de DuckLake-catalogus. `LakeSettings` is een `@dataclass(frozen=True)` met de vijf waarden; `__repr__` toont de sleutels niet (`field(repr=False)`). `empty` stuurt batches van `DELETE_BATCH = 1000`, en leest na het verwijderen `keys()` opnieuw; blijft er iets over, dan `RuntimeError` met de eerste vijf sleutels. `main` logt met `logging.basicConfig(level=logging.INFO, format="%(message)s")` het aantal objecten en het doel, nooit een sleutel.

- [ ] **Stap 4:** Run `uv run pytest tests/setup/test_padc_lake.py -q` en `uv run ty check src/srdp/setup/padc_lake.py`. Verwacht: PASS en geen fout.

- [ ] **Stap 5: Commit.**

```bash
git add src/srdp/setup/padc_lake.py tests/setup/test_padc_lake.py
git commit -m "feat(setup): kopie en leegmaken van de lake-bucket voor de destroy (#337)"
```

### Taak 6: Module `padc_destroy_pr`, App-token en destroy-PR

**Files:**
- Create: `src/srdp/setup/padc_destroy_pr.py`
- Test: `tests/setup/test_padc_destroy_pr.py`

**Interfaces:**
- Produces: CLI `python -m srdp.setup.padc_destroy_pr check <env> <origin_url> <cfg_dir>` (exit 0 als `padc-destroy-<env>` niet op origin staat, anders exit 1 met de melding) en `python -m srdp.setup.padc_destroy_pr open <env> <origin_url> <cfg_dir>` (drukt alleen de `html_url` van de nieuwe PR af op stdout).
- Produces (intern): `parse_repo(url: str) -> str`, `read_app_ids(path: Path) -> AppIds` (NamedTuple `app_id`, `installation_id`), `app_jwt(app_id: str, private_key: str, now: int) -> str`, `installation_token(app_token: str, installation_id: str, urlopen: Callable[..., HTTPResponse] = urllib.request.urlopen) -> str`, `class GitHub` met `__init__(self, repo: str, token: str, urlopen: Callable[..., HTTPResponse] = urllib.request.urlopen)`, `ensure_no_destroy_branch(github: GitHub, env: str) -> None`, `open_destroy_pr(github: GitHub, env: str, now: datetime) -> str`, `class DestroyInProgressError(RuntimeError)`.

API-aanroepen, alle op `https://api.github.com` met `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28` en `REQUEST_TIMEOUT_SECONDS` uit `srdp.setup.okms_secrets`:

| Stap | Methode en pad | Body |
|---|---|---|
| token | `POST /app/installations/{installation_id}/access_tokens` met `Authorization: Bearer <jwt>` | geen |
| check | `GET /repos/{repo}/git/ref/heads/padc-destroy-{env}`; 404 betekent vrij | |
| check, bij 200 | `GET /repos/{repo}/pulls?head={owner}:padc-destroy-{env}&state=open` | |
| open | `GET /repos/{repo}/git/ref/heads/main` | |
| open | `POST /repos/{repo}/git/refs` | `{"ref": "refs/heads/padc-destroy-{env}", "sha": <sha van main>}` |
| open | `PUT /repos/{repo}/contents/deploy/opentofu/ovhcloud/pad-c/envs/{env}/DESTROY` | `{"message": "Destroy van {env} via Atlantis (#337)", "content": <base64>, "branch": "padc-destroy-{env}"}` |
| open | `POST /repos/{repo}/pulls` | `{"title": "Destroy van pad-C-omgeving {env}", "head": "padc-destroy-{env}", "base": "main", "body": <tekst>}` |

De inhoud van `DESTROY` is één regel: `Destroy van {env} via Atlantis, geopend door just padc-down {env} op {now:%Y-%m-%dT%H:%MZ} (#337).`
De PR-body zegt in het Nederlands dat de PR alleen het markeerbestand toevoegt, dat de lezer eerst het plan van Atlantis leest, en noemt het apply-commando uit de Global Constraints met `atlantis` of `atlantis-prod`.
De JWT heeft `iat = now - 60`, `exp = now + 540`, `iss = app_id`, algoritme `RS256`.

- [ ] **Stap 1: Schrijf de falende tests** in `tests/setup/test_padc_destroy_pr.py`, met een `FakeGitHubApi` als `urlopen` die per `(methode, pad)` een antwoord of een `HTTPError` geeft en elke aanvraag met body bewaart.

```python
@pytest.mark.parametrize("url", ["https://github.com/example/demo.git", "https://github.com/example/demo", "git@github.com:example/demo.git"])
def test_parse_repo(url: str) -> None:
    """Every origin form gives owner/name."""
    assert parse_repo(url) == "example/demo"

def test_parse_repo_rejects_other_host() -> None:
    """An origin outside github.com raises ValueError."""

def test_read_app_ids(tmp_path: Path) -> None:
    """The two keys of the .ids file give the App and installation id."""

def test_app_jwt_claims() -> None:
    """The JWT is RS256 with iss, iat 60 s back and exp 540 s ahead."""
    # Maak een RSA-sleutel met cryptography in de test, decodeer met jwt.decode(..., options={"verify_exp": False}).

def test_check_free_branch() -> None:
    """A 404 on the branch passes."""

def test_check_names_open_pr() -> None:
    """An existing branch with an open PR stops and names its URL."""

def test_check_branch_without_pr() -> None:
    """An existing branch without PR stops and says to delete the branch."""
    with pytest.raises(DestroyInProgressError, match="delete the branch padc-destroy-dev"):
        ...

def test_open_pr_requests_in_order() -> None:
    """open reads main, makes the branch, adds DESTROY and opens the PR."""
    # assert de volgorde van de vier aanvragen, de base64 van de inhoud, branch, base en de returned html_url

def test_open_pr_body_names_apply_command() -> None:
    """The body has atlantis apply -d for dev and atlantis-prod apply -d for prod."""

def test_token_not_in_error() -> None:
    """A failed request raises HTTPError whose text holds no token."""
```

- [ ] **Stap 2:** Run `uv run pytest tests/setup/test_padc_destroy_pr.py -q`. Verwacht: FAIL met `ModuleNotFoundError`.

- [ ] **Stap 3: Schrijf `src/srdp/setup/padc_destroy_pr.py`.** Antwoorden parse je in `TypedDict`s (`_Ref`, `_Pull`, `_Content`, `_Token`). `GitHub` heeft `get(path) -> object`, `exists(path) -> bool` (alleen 404 geeft `False`; elke andere `HTTPError` gaat door) en `send(method, path, body) -> object`. `main` valideert `env` tegen `dev|stage|prod`, leest de pem en de ids uit `<cfg_dir>`, maakt het token, en vangt alleen `DestroyInProgressError` af: die logt hij met `logger.error` en geeft exit 1. Een ontbrekend bestand of een `HTTPError` stopt met een traceback zonder token, zoals de andere setup-modules.

- [ ] **Stap 4:** Run `uv run pytest tests/setup/test_padc_destroy_pr.py -q` en `uv run ty check src/srdp/setup/padc_destroy_pr.py`. Verwacht: PASS en geen fout.

- [ ] **Stap 5: Commit.**

```bash
git add src/srdp/setup/padc_destroy_pr.py tests/setup/test_padc_destroy_pr.py
git commit -m "feat(setup): destroy-PR als de agent-App (#337)"
```

### Taak 7: `_padc-destroy` en de stop van `padc-up` in de Justfile

**Files:**
- Modify: `Justfile` (nieuwe fragmentvariabele bij `_padc_prelude` op regel 1068; `padc-up` op regel 2579; `_padc-destroy` op regel 2629-2636)
- Test: `tests/deploy/test_padc_rollout.py`

**Interfaces:**
- Consumes: de CLI's van Taak 5 en 6.
- Produces: fragment `_padc_destroy_on_main`, dat een functie `destroy_on_main <message>` definieert. De functie draait `git fetch --quiet origin main` en stopt met de melding als `git cat-file -e "origin/main:deploy/opentofu/ovhcloud/pad-c/envs/$env/DESTROY"` slaagt.

- [ ] **Stap 1: Schrijf de falende tests** in `tests/deploy/test_padc_rollout.py`.
  - Stub `git`: logt `git $*`; `remote get-url origin` geeft `https://github.com/example/demo.git`; `cat-file` geeft exit 0 als `$DESTROY_ON_MAIN` niet leeg is, anders 1; de rest exit 0.
  - Stub `just`: geeft bij `_padc-tofu <env> PLAN output -raw <name>` de waarde `value-of-<name>` terug.
  - Stub `uv`: logt ook `lake_secret=${PADC_LAKE_SECRET_ACCESS_KEY:+set}`; geeft bij `padc_destroy_pr open` de regel `https://github.com/example/demo/pull/7`; geeft exit 1 als `$FAIL_MODULE` niet leeg is en in `$*` staat.
  - `Rollout.calls` laat `git`-regels weg en zet `srdp.setup.<module> <cmd>` van `padc_lake` en `padc_destroy_pr` om in `module <module> <cmd>`; `padc_env` blijft `module <cmd>`. Een nieuwe property `git_calls` geeft de `git`-regels.
  - Vervang `test_destroy_fails_until_atlantis` door de tests hieronder; `test_destroy_runs_through_atlantis` is de opvolger die het criterium van het issue noemt. De Evidence-tabel van de PR noemt bij criterium 5 deze hernoeming.

```python
DESTROY_STEPS = [
    "module padc_destroy_pr check",
    "just _padc-tofu stage PLAN output -raw ducklake_bucket",
    "just _padc-tofu stage PLAN output -raw s3_host",
    "just _padc-tofu stage PLAN output -raw s3_region",
    "just _padc-tofu stage PLAN output -raw ducklake_writer_access_key_id",
    "just _padc-tofu stage PLAN output -raw ducklake_writer_secret_access_key",
    "module padc_lake copy",
    "module padc_lake empty",
    "module padc_destroy_pr open",
]

def test_destroy_runs_through_atlantis(rollout: Rollout) -> None:
    """The destroy copies, empties and opens the PR, then prints the apply command, without #337 stop."""
    result = rollout.run("_padc-destroy")
    assert result.returncode == 0, result.stderr
    assert rollout.calls == DESTROY_STEPS
    assert rollout.git_calls[:2] == ["git fetch --quiet origin main", "git cat-file -e origin/main:deploy/opentofu/ovhcloud/pad-c/envs/stage/DESTROY"]
    assert "https://github.com/example/demo/pull/7" in result.stdout
    assert "atlantis plan -d deploy/opentofu/ovhcloud/pad-c/envs/stage" in result.stdout
    assert "atlantis apply -d deploy/opentofu/ovhcloud/pad-c/envs/stage" in result.stdout

def test_destroy_copies_to_dated_dir(rollout: Rollout) -> None:
    """The copy goes to ~/.local/share/srdp-hhs/lake-stage-<UTC>/."""
    # regex op de uv-regel van copy: rf"{rollout.root}/\.local/share/srdp-hhs/lake-stage-\d{{8}}T\d{{6}}Z\b"

def test_destroy_hides_lake_key(rollout: Rollout) -> None:
    """The writer secret never shows in argv or output, and reaches the module as env."""
    result = rollout.run("_padc-destroy")
    log = (rollout.root / "log").read_text()
    secret = "value-of-ducklake_writer_secret_access_key"
    assert secret not in result.stdout + result.stderr
    assert not [line for line in log.splitlines() if line.startswith("uv ") and secret in line]
    assert "lake_secret=set" in log

def test_destroy_stops_on_marker_on_main(rollout: Rollout) -> None:
    """A DESTROY on origin/main stops before any step."""
    result = rollout.run("_padc-destroy", DESTROY_ON_MAIN="1")
    assert result.returncode != 0
    assert "not finished" in result.stderr
    assert rollout.calls == []

@pytest.mark.parametrize(("module", "done"), [("padc_destroy_pr check", 1), ("padc_lake copy", 7), ("padc_lake empty", 8), ("padc_destroy_pr open", 9)])
def test_destroy_stops_at_failed_step(rollout: Rollout, module: str, done: int) -> None:
    """A failed step stops the recipe, names the step, and runs nothing after it."""
    result = rollout.run("_padc-destroy", FAIL_MODULE=module)
    assert result.returncode != 0
    assert rollout.calls == DESTROY_STEPS[:done]

def test_destroy_prod_names_atlantis_prod(rollout: Rollout) -> None:
    """On prod, the next steps are atlantis-prod plan -d and atlantis-prod apply -d."""
    # schrijf ovhcloud-prod.secrets zoals de fixture voor stage, run met env="prod"

def test_up_stops_on_marker_on_main(rollout: Rollout) -> None:
    """padc-up stops while origin/main has DESTROY of the env."""
    result = rollout.run("padc-up", DESTROY_ON_MAIN="1")
    assert result.returncode != 0
    assert "DESTROY" in result.stderr
    assert rollout.calls == []
```

Bij `test_destroy_stops_at_failed_step` met `padc_lake copy` toetst de test ook dat `padc_lake empty` niet draaide; dat volgt uit de slice. `test_down_order`, `test_unknown_env_runs_nothing` (met `_padc-destroy`) en `test_nested_recipes_exist` blijven ongewijzigd en groen.

- [ ] **Stap 2:** Run `uv run pytest tests/deploy/test_padc_rollout.py -q`. Verwacht: FAIL, omdat `_padc-destroy` nog met `exit 1` stopt en `padc-up` geen `git` aanroept.

- [ ] **Stap 3: Schrijf de recepten.**
  - `_padc_destroy_on_main` volgt de stijl van `_tofu_guarded_apply`: een commentaarregel met wat het doet, en de functie.
  - `padc-up`: direct na `{{_padc_prelude}}` het fragment, en `destroy_on_main "origin/main has deploy/opentofu/ovhcloud/pad-c/envs/$env/DESTROY: merge the PR that removes it, then run just padc-up $env again"`.
  - `_padc-destroy`: commentaar boven het recept beschrijft de stappen; de regel `TODO(#337)` gaat weg. Het recept zet `umask 077`, draait de prelude en daarna in deze volgorde:
    1. `destroy_on_main "an earlier destroy of $env is not finished: origin/main has deploy/opentofu/ovhcloud/pad-c/envs/$env/DESTROY"`; `origin=$(git remote get-url origin)`; `padc_destroy_pr check "$env" "$origin" "$cfg"`.
    2. Lees de vijf outputs met `just _padc-tofu "$env" PLAN output -raw <name>` in lokale variabelen, elk met een eigen toewijzing (geen `export x=$(...)`, want dat verbergt een fout). Exporteer daarna `PADC_LAKE_BUCKET`, `PADC_LAKE_ENDPOINT="https://$s3_host"`, `PADC_LAKE_REGION`, `PADC_LAKE_ACCESS_KEY_ID` en `PADC_LAKE_SECRET_ACCESS_KEY`. Daarna `padc_lake copy "$HOME/.local/share/srdp-hhs/lake-$env-$(date -u +%Y%m%dT%H%M%SZ)"`.
    3. `padc_lake empty`; daarna `unset` van de vijf variabelen.
    4. `url=$(padc_destroy_pr open "$env" "$origin" "$cfg")`.
    5. Druk af: `Destroy PR of $env: $url`, `Wait for green checks, then comment: <command> plan -d deploy/opentofu/ovhcloud/pad-c/envs/$env`, `Read the plan in the PR.`, en `Then comment: <command> apply -d deploy/opentofu/ovhcloud/pad-c/envs/$env`, met `<command>` = `atlantis-prod` voor prod en `atlantis` voor dev en stage. De autoplan bij het openen faalt (Global Constraints), dus de uitvoer noemt het plan-commando.
  - De modules draaien als `PYTHONPATH=src uv run --no-project --with 'boto3==1.44.21' python -m srdp.setup.padc_lake ...` en `PYTHONPATH=src uv run --no-project --with 'pyjwt[crypto]==2.15.0' python -m srdp.setup.padc_destroy_pr ...`.
  - Elke fout in stap 1 tot 4 geeft `_padc-destroy: step <n> (<naam>) of $env failed; run just padc-down $env again after the fix` op stderr en exit 1. Bij stap 3 noemt de melding ook de kopie als bron voor herstel.
  - Werk het commentaar boven `padc-down` bij: het eindigt met de destroy-PR in plaats van een stop.

- [ ] **Stap 4:** Run `uv run pytest tests/deploy/test_padc_rollout.py tests/deploy/test_pad_d.py -q`. Verwacht: PASS.

- [ ] **Stap 5: Commit.**

```bash
git add Justfile tests/deploy/test_padc_rollout.py
git commit -m "feat(justfile): padc-down opent de destroy via Atlantis (#337)"
```

### Taak 8: Docs en DEMO-CHANGES

**Files:**
- Modify: `docs/06-deployment.md:429-486`
- Modify: `DEMO-CHANGES.md:299`, plus een nieuwe rij onder de laatste pad-C-rij

- [ ] **Stap 1: Herschrijf de destroy in `docs/06-deployment.md`** (Engels, ASD-STE100 voor procedures, één zin per regel).
  - Stap 7 van de lijst blijft; stap 7 noemt nu ook dat de drain elke overgebleven HelmRelease stilzet en de `HelmChart`- en `HelmRepository`-objecten verwijdert.
  - Stap 8 wordt: het recept controleert dat `origin/main` en origin geen open destroy hebben, kopieert de lake-bucket naar `~/.local/share/srdp-hhs/lake-<env>-<UTC>/`, maakt hem leeg en opent een PR van `srdp-hhs-agent` met `envs/<env>/DESTROY`.
  - Een nieuwe subparagraaf "Destroy through Atlantis" beschrijft: de autoplan bij het openen faalt op `mergeable`; geef na groene checks `atlantis plan -d deploy/opentofu/ovhcloud/pad-c/envs/<env>` en lees het plan in de PR; geef `atlantis apply -d deploy/opentofu/ovhcloud/pad-c/envs/<env>` (prod: `atlantis-prod`, alleen een goedkeurder uit `atlantis_destroy_approvers`); merge de PR na de apply en verwijder de branch `padc-destroy-<env>` (de repo verwijdert een head-branch niet bij de merge, en een volgende `padc-down` stopt anders bij `check`); open een tweede PR die `DESTROY` weghaalt en merge die zonder apply; daarna `just padc-up <env>`, dat stopt zolang `origin/main` `DESTROY` heeft.
  - Noem dat de kopie geen DuckLake-catalogus bevat, en dat een destroy die na stap 3 stopt een catalogus achterlaat die naar weggehaalde bestanden wijst.
  - Noem de stop van de guard bij een delete van `ovh_okms_secret` en het herstel met `tofu state rm` op de eigen machine.
  - De handmatige procedure (stap 1 tot 7) vervalt. De herstelregel met `-target=module.network` en de alinea over `just padc-secret-paths <env>` blijven.
  - Noem dat de hub-wijziging pas na `just padc-hub-apply` op de VM staat.
  - Noem dat een `padc-down` die na de drain stopt, de HelmRelease `external-secrets` stilgezet laat, en dat de operator dan `just padc-down <env>` opnieuw draait. `padc_env sync` zet een HelmRelease niet terug aan, dus `padc-up` wacht daar tot de timeout (`src/srdp/setup/padc_env.py:259-278`).

- [ ] **Stap 2:** Pas `DEMO-CHANGES.md:299` aan: de procedure verwijst naar de destroy via Atlantis (#337) en noemt alleen nog het herstel met `-target=module.network`. Voeg een rij toe voor `Justfile`, `src/srdp/setup/padc_lake.py`, `src/srdp/setup/padc_destroy_pr.py`, `src/srdp/setup/plan_guard.py`, `src/srdp/setup/padc_env.py` en de hub-templates: `padc-down` opent een destroy-PR met `DESTROY`, Atlantis plant `plan -destroy`, en een destroy van prod vraagt een goedkeurder (#337). Kolom "SRDP": `nee`.

- [ ] **Stap 3:** Run `uv run pytest tests/docs tests/deploy/test_ovhcloud.py tests/setup/test_plan_guard.py -q`. Verwacht: PASS. De koppen "Recover a falsely deleted object" en "Recover tainted DuckLake storage" blijven staan, want `plan_guard.py` en `padc-run` verwijzen ernaar. Controleer met `grep -n "comes with #337\|tot #337" docs/06-deployment.md DEMO-CHANGES.md` dat de uitvoer leeg is.

- [ ] **Stap 4: Commit.**

```bash
git add docs/06-deployment.md DEMO-CHANGES.md
git commit -m "docs: destroy van pad C via Atlantis (#337)"
```

- [ ] **Stap 5:** Run de hele suite zoals CI: `uv run --extra ducklake --extra openlineage --extra api --extra dbt --extra hhs pytest -q`, `uv run ruff check`, `uv run ty check` en `lighthouse imports check`. Verwacht: alles groen.

### Taak 9: Live destroy en herbouw van dev (na de merge)

Deze taak draait pas na de merge van de PR van Taak 1 tot 8, want de destroy-PR gaat uit van `main`, en Atlantis leest `when_modified` uit de repo-config van die PR.
Ze hoort bij de check na de merge (`/lighthouse-close-issue 337`) of bij een eigen run; de PR van deze branch gebruikt `Refs #337`, omdat criterium 3 pas hier bewezen wordt.

- [ ] **Stap 1:** Vraag de operator met `lighthouse ask` om de hub toe te passen (ADR 0021, C18), met `--command "just padc-hub-plan"` en `--command "just padc-hub-apply"`, opties *gedaan* en *anders*. Wacht op *gedaan*.
- [ ] **Stap 2:** Controleer met `lighthouse runs` dat geen andere run dev gebruikt, vooral #246 en #338. Draai `just padc-secret-paths dev` en bewaar de uitvoer buiten de repo.
- [ ] **Stap 3:** Draai `just padc-down dev`. Verwacht: een kopie onder `~/.local/share/srdp-hhs/lake-dev-<UTC>/`, en een PR-URL.
- [ ] **Stap 4:** De autoplan bij het openen faalt met `Pull request must be mergeable`. Geef als de agent-App na groene checks `atlantis plan -d deploy/opentofu/ovhcloud/pad-c/envs/dev` en lees het plan. Verwacht: `Plan: 0 to add, 0 to change, N to destroy.` Geef als de agent-App `atlantis apply -d deploy/opentofu/ovhcloud/pad-c/envs/dev`. Verwacht: `apply of dev finished`, en in de OVHcloud-console geen cluster, gateway, load balancer en Postgres van dev meer. Draai daarna `just padc-secret-paths dev` en vergelijk met stap 2. Verwacht: dezelfde versies.
- [ ] **Stap 5:** Merge de destroy-PR met `gh pr merge <nr> --squash --delete-branch`, zodat `padc-destroy-dev` van origin verdwijnt. Open een PR die `envs/dev/DESTROY` weghaalt, en merge die na groene checks.
- [ ] **Stap 6:** Draai `just padc-up dev`. Dev heeft een mesh router, dus het recept stopt waarschijnlijk met `the hub has changes`. Vraag dan de operator met `lighthouse ask` om de hub toe te passen, met `--command "just padc-hub-plan"` en `--command "just padc-hub-apply"`, opties *gedaan* en *anders*. Draai na *gedaan* `just padc-up dev` opnieuw. Verwacht: de herbouw slaagt. Nieuwe versies in Secret Manager na `padc-up` zijn verwacht, want `padc-secrets` schrijft elk gewijzigd pad (`docs/06-deployment.md:447`).
- [ ] **Stap 7:** Zet de URL van de destroy-PR en de uitkomst van stap 4 en 6 in een comment op #337.
