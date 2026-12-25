"""Check the managed Kafka spike (#165) OpenTofu roots and recipes offline, without credentials."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "kafka-spike"
ACCESS_DIR = SPIKE_DIR / "access"
STATE_DIR = "$cfg"
SPIKE_DOCS = REPO_ROOT / "docs" / "research" / "2026-12-23-managed-kafka-ovhcloud"
COMPOSE = SPIKE_DOCS / "compose.yml"
SECRETS_MOUNT = "${HOME}/.config/platform/kafka-spike:/secrets:ro,z"
KAFKA_LINE_KEYS = ("brokers", "security-protocol", "sasl-mechanism", "sasl-jaas-config")
# Split so that the detect-private-key hook does not read a PEM header in this file.
PEM_KEY_LABEL = "PRIVATE" + " KEY"
# A Camel env placeholder with a default, such as {{env:NAME:default}}; the default can hold a colon.
ENV_DEFAULT = re.compile(r"\{\{env:[^:}]+:([^}]*)\}\}")


def run_tofu(stack: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in a stack directory, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={stack}", *args], capture_output=True, text=True, check=False
    )


def run_just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a just command in the repo root, or skip when just is not installed."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env
    )


def write_secrets(home: Path, dev_project: str, spike_lines: str) -> dict[str, str]:
    """Write dummy dev and spike secrets under a fake HOME and return the environment."""
    cfg = home / ".config" / "platform"
    cfg.mkdir(parents=True)
    (cfg / "ovhcloud-dev.secrets").write_text(f"TF_VAR_service_name={dev_project}\n")
    (cfg / "ovhcloud-kafka-spike.secrets").write_text(spike_lines)
    (cfg / "ovhcloud-admin.secrets").write_text("OVH_CLIENT_ID=x\nOVH_CLIENT_SECRET=y\n")
    return {**os.environ, "HOME": str(home), "PATH": os.environ["PATH"]}


def test_policy_binds_only_spike_client() -> None:
    """The access root has one policy, on the demo project, for the spike client only."""
    text = (ACCESS_DIR / "main.tf").read_text()
    assert text.count('resource "ovh_iam_policy"') == 1
    assert re.findall(r"identities\s*=\s*\[([^\]]*)\]", text) == ["ovh_me_api_oauth2_client.kafka_spike.identity"]
    assert re.search(r"resources\s*=\s*\[local\.demo_project_urn\]", text)


def test_access_refuses_dev_project(tmp_path: Path) -> None:
    """kafka-spike-access exits 1 with refuse when the demo ID equals the dev ID."""
    env = write_secrets(tmp_path, "same-project", "TF_VAR_service_name=same-project\nTF_VAR_client_cidr=192.0.2.1/32\n")
    result = run_just("kafka-spike-access", env=env)
    assert result.returncode == 1
    assert "refuse" in result.stderr


def test_access_needs_client_cidr(tmp_path: Path) -> None:
    """kafka-spike-access exits 1 when TF_VAR_client_cidr is missing."""
    env = write_secrets(tmp_path, "dev-project", "TF_VAR_service_name=demo-project\n")
    result = run_just("kafka-spike-access", env=env)
    assert result.returncode == 1
    assert "TF_VAR_client_cidr" in result.stderr


def test_spike_state_is_private() -> None:
    """kafka-spike-access uses umask 077 and its state under ~/.config/platform."""
    shown = run_just("--show", "kafka-spike-access").stdout
    assert "umask 077" in shown
    assert f"path={STATE_DIR}/ovhcloud-kafka-spike-access.tfstate" in shown


def test_spike_tofu_state_is_private() -> None:
    """_kafka-spike-tofu uses umask 077 and its state under ~/.config/platform."""
    shown = run_just("--show", "_kafka-spike-tofu").stdout
    assert "umask 077" in shown
    assert f"path={STATE_DIR}/ovhcloud-kafka-spike.tfstate" in shown


def test_kafka_spike_tofu_tests_pass() -> None:
    """Tofu test passes on the spike root and on its access root."""
    for stack, passed in ((SPIKE_DIR, 12), (ACCESS_DIR, 1)):
        init = run_tofu(stack, "init", "-backend=false", "-input=false")
        assert init.returncode == 0, init.stderr
        result = run_tofu(stack, "test")
        assert result.returncode == 0, result.stdout + result.stderr
        assert re.search(rf"\b{passed} passed\b", result.stdout), result.stdout


TFVARS_DEFAULT = 'kafka_version = "4.2"\nkafka_flavor  = "b3-8"\nphase3        = true\nfallback_vm   = false\nconnect_egress_extra = []\n'
WORKER_TEMPLATE = (
    REPO_ROOT / "docs" / "research" / "2026-12-23-managed-kafka-ovhcloud" / "connect-worker.properties.tmpl"
)


def home_env(home: Path) -> dict[str, str]:
    """Return the process environment with HOME set to a fake home."""
    return {**os.environ, "HOME": str(home)}


def tfvars_path(home: Path) -> Path:
    """Return the tfvars path under a fake home."""
    return home / ".config" / "platform" / "kafka-spike.tfvars"


def test_tfvars_defaults_when_absent(tmp_path: Path) -> None:
    """Without a tfvars file, _kafka-spike-tfvars writes the five defaults with mode 600."""
    result = run_just("_kafka-spike-tfvars", env=home_env(tmp_path))
    assert result.returncode == 0, result.stderr
    path = tfvars_path(tmp_path)
    assert path.read_text() == TFVARS_DEFAULT
    assert path.stat().st_mode & 0o777 == 0o600


def test_tfvars_changes_one_key(tmp_path: Path) -> None:
    """A change of kafka_version keeps phase3=false from the existing file."""
    path = tfvars_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(TFVARS_DEFAULT.replace("phase3        = true", "phase3        = false"))
    result = run_just("_kafka-spike-tfvars", "kafka_version=4.3", env=home_env(tmp_path))
    assert result.returncode == 0, result.stderr
    text = path.read_text()
    assert 'kafka_version = "4.3"' in text
    assert "phase3        = false" in text
    assert list(path.parent.iterdir()) == [path]


def test_tfvars_formats_egress_list(tmp_path: Path) -> None:
    """A comma list of IPv4 addresses becomes an HCL list of strings."""
    result = run_just("_kafka-spike-tfvars", "connect_egress_extra=192.0.2.1,192.0.2.2", env=home_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert 'connect_egress_extra = ["192.0.2.1", "192.0.2.2"]' in tfvars_path(tmp_path).read_text()


@pytest.mark.parametrize("change", ["foo=1", "phase3=yes", "kafka_version", "connect_egress_extra=10.0.0.0/8"])
def test_tfvars_rejects_bad_change(tmp_path: Path, change: str) -> None:
    """A bad change exits 1 and leaves the file unchanged."""
    path = tfvars_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(TFVARS_DEFAULT)
    result = run_just("_kafka-spike-tfvars", "phase3=false", change, env=home_env(tmp_path))
    assert result.returncode == 1
    assert change.split("=", maxsplit=1)[0] in result.stderr
    assert path.read_text() == TFVARS_DEFAULT


def test_destroy_checks_before_cleanup() -> None:
    """kafka-spike-destroy runs the GET checks before it removes the tfvars file."""
    shown = run_just("--show", "kafka-spike-destroy").stdout
    assert shown.index("database/kafkaConnect") < shown.index('rm -f "$cfg/kafka-spike.tfvars"')
    assert '--env-file "$dir/spike.env"' in shown
    assert "KAFKA_SPIKE_LOCAL_PG_PASSWORD=unused" in shown


def test_keystore_from_pem(tmp_path: Path) -> None:
    """_kafka-spike-keystore turns a PEM cert and key into a readable p12 with mode 600."""
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("needs openssl")
    keydir = tmp_path / ".config" / "platform" / "kafka-spike"
    keydir.mkdir(parents=True)
    pkcs8 = keydir / "k8.pem"
    # Fixed argv, no shell: every argument comes from this test module.
    for argv in (
        [
            *[openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=spike", "-days", "1"],
            *["-keyout", str(pkcs8), "-out", str(keydir / "spike-camel.cert")],
        ],
        [openssl, "pkey", "-traditional", "-in", str(pkcs8), "-out", str(keydir / "spike-camel.key")],
    ):
        subprocess.run(argv, capture_output=True, check=True)  # noqa: S603
    assert (keydir / "spike-camel.key").read_text().startswith(f"-----BEGIN RSA {PEM_KEY_LABEL}-----")
    result = run_just("_kafka-spike-keystore", "spike-camel", env=home_env(tmp_path))
    assert result.returncode == 0, result.stderr
    p12 = keydir / "spike-camel.p12"
    assert p12.exists()
    assert p12.stat().st_mode & 0o777 == 0o600
    assert (keydir / "spike-camel.key").read_text().startswith(f"-----BEGIN {PEM_KEY_LABEL}-----")
    check = subprocess.run(  # noqa: S603
        [openssl, "pkcs12", "-in", str(p12), "-passin", f"file:{keydir / 'keystore.password'}", "-noout"],
        capture_output=True,
        check=False,
    )
    assert check.returncode == 0


def write_bg_state(home: Path, **files: str) -> None:
    """Write bg state files, such as start=1000, under the fake home logs directory."""
    logs = home / ".config" / "platform" / "kafka-spike-logs"
    logs.mkdir(parents=True)
    for suffix, text in files.items():
        (logs / f"kafka-spike-apply.{suffix}").write_text(text)


def test_bg_wait_reports_running(tmp_path: Path) -> None:
    """kafka-spike-bg-wait exits 75 when the recipe has started and has no exit code."""
    write_bg_state(tmp_path, start="1000\n")
    result = run_just("kafka-spike-bg-wait", "kafka-spike-apply", "1", env=home_env(tmp_path))
    assert result.returncode == 75
    assert "still running after 1 s" in result.stdout


def test_bg_wait_not_started(tmp_path: Path) -> None:
    """kafka-spike-bg-wait exits 1 when the recipe has no start file."""
    result = run_just("kafka-spike-bg-wait", "kafka-spike-apply", "1", env=home_env(tmp_path))
    assert result.returncode == 1
    assert "not started" in result.stderr


def test_bg_wait_passes_exit_code(tmp_path: Path) -> None:
    """kafka-spike-bg-wait exits with the stored code and prints the duration."""
    write_bg_state(tmp_path, start="1000\n", end="1042\n", rc="3\n", log="x\n")
    result = run_just("kafka-spike-bg-wait", "kafka-spike-apply", "1", env=home_env(tmp_path))
    assert result.returncode == 3
    assert "duration: 42 s" in result.stdout


def test_bg_runs_only_spike_recipes(tmp_path: Path) -> None:
    """kafka-spike-bg refuses a recipe outside the three spike recipes."""
    result = run_just("kafka-spike-bg", "netproef-destroy", env=home_env(tmp_path))
    assert result.returncode == 1


def test_bg_refuses_second_start(tmp_path: Path) -> None:
    """kafka-spike-bg refuses a recipe that has a start file and no exit code."""
    write_bg_state(tmp_path, start="1000\n")
    result = run_just("kafka-spike-bg", "kafka-spike-apply", env=home_env(tmp_path))
    assert result.returncode == 1
    assert "running" in result.stderr


def test_bg_passes_args_as_parameters() -> None:
    """kafka-spike-bg hands the recipe args to bash as positional parameters."""
    shown = run_just("--show", "kafka-spike-bg").stdout
    assert 'bash "$logs" "$recipe" "$@"' in shown


def test_login_fails_without_token(tmp_path: Path) -> None:
    """Login exits non-zero with a short message when the token call yields no token."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_secrets(
        tmp_path,
        "dev-project",
        "TF_VAR_service_name=demo-project\nTF_VAR_client_cidr=192.0.2.1/32\n"
        "KAFKA_SPIKE_CLIENT_ID=cid\nKAFKA_SPIKE_CLIENT_SECRET=csecret\n",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "curl"
    stub.write_text('#!/bin/sh\ncat >/dev/null\necho \'{"error":"denied"}\'\n')
    stub.chmod(0o755)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    result = run_just("_kafka-spike-api", "GET", "/me", env=env)
    assert result.returncode != 0
    assert "login failed" in result.stderr
    assert "csecret" not in result.stderr + result.stdout


def test_cost_hidden_calls_no_api(tmp_path: Path) -> None:
    """With KAFKA_SPIKE_HIDE_COST=1, kafka-spike-cost prints one line without an amount and calls no API."""
    env = stub_curl(tmp_path, f"touch {tmp_path / 'called'}; exit 1")
    env["KAFKA_SPIKE_HIDE_COST"] = "1"
    result = run_just("kafka-spike-cost", env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "cost: hidden (KAFKA_SPIKE_HIDE_COST is set)\n"
    assert not (tmp_path / "called").exists()


@pytest.mark.parametrize("value", ["0", "", None], ids=["zero", "empty", "unset"])
def test_cost_not_hidden(tmp_path: Path, value: str | None) -> None:
    """With any other value or no variable, kafka-spike-cost goes on to log in."""
    env = stub_curl(tmp_path, f"touch {tmp_path / 'called'}; exit 1")
    env.pop("KAFKA_SPIKE_HIDE_COST", None)
    if value is not None:
        env["KAFKA_SPIKE_HIDE_COST"] = value
    result = run_just("kafka-spike-cost", env=env)
    assert (tmp_path / "called").exists()
    assert "hidden" not in result.stdout


def settle_env(tmp_path: Path, broker: str) -> dict[str, str]:
    """Return an environment whose API reports a finished upgrade to 4.3, and whose broker supports this version."""
    env = stub_curl(
        tmp_path,
        'cat >/dev/null 2>&1 || true\ncase "$*" in *oauth2*) echo \'{"access_token":"t"}\';; '
        '*/node) echo \'["a","b","c"]\';; *) echo \'{"version":"4.3","status":"READY"}\';; esac',
    )
    docker = tmp_path / "bin" / "docker"
    docker.write_text(f'#!/bin/sh\nprintf "Feature: metadata.version\\tSupportedMaxVersion: {broker}\\tEpoch: 1\\n"\n')
    docker.chmod(0o755)
    files = tmp_path / ".config/platform/kafka-spike"
    files.mkdir(parents=True, exist_ok=True)
    (files / "spike.env").write_text("KAFKA_SPIKE_KAFKA_ID='abc'\n")
    return {**env, "KAFKA_SPIKE_SETTLE_POLLS": "1"}


@pytest.mark.parametrize(("broker", "code"), [("4.3-IV0", 0), ("4.2-IV1", 1)], ids=["new-broker", "old-broker"])
def test_settle_asks_the_broker(tmp_path: Path, broker: str, code: int) -> None:
    """An API that reports READY on the new version is not enough while a broker runs the old one."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    result = run_just("kafka-spike-settle", "4.3", env=settle_env(tmp_path, broker))
    assert result.returncode == code, result.stderr
    assert ("settled on 4.3" in result.stdout.splitlines()) == (code == 0)


@pytest.mark.parametrize("value", ["1", None], ids=["set", "unset"])
def test_bg_passes_hide_cost(tmp_path: Path, value: str | None) -> None:
    """kafka-spike-bg gives the unit KAFKA_SPIKE_HIDE_COST when it is set, and leaves it out when it is not."""
    env = home_env(tmp_path)
    env.pop("KAFKA_SPIKE_HIDE_COST", None)
    if value is not None:
        env["KAFKA_SPIKE_HIDE_COST"] = value
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "systemd-run"
    stub.write_text(f'#!/bin/sh\nprintf "%s " "$@" > "{tmp_path / "args"}"\n')
    stub.chmod(0o755)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    result = run_just("kafka-spike-bg", "kafka-spike-apply", env=env)
    assert result.returncode == 0, result.stderr
    args = (tmp_path / "args").read_text()
    if value is None:
        assert "KAFKA_SPIKE_HIDE_COST" not in args
    else:
        assert f"--setenv=KAFKA_SPIKE_HIDE_COST={value} " in args


def test_worker_template_is_ssl_only() -> None:
    """The worker template uses SSL for the worker and its three clients, without SASL."""
    text = WORKER_TEMPLATE.read_text()
    lines = text.splitlines()
    for prefix in ("", "producer.", "consumer.", "admin."):
        assert f"{prefix}security.protocol=SSL" in lines
    assert "sasl" not in text.lower()
    assert text.count("replication.factor=3") == 3


def stub_curl(home: Path, body: str) -> dict[str, str]:
    """Write dummy spike secrets and a curl stub with the given shell body, and return the environment."""
    env = write_secrets(
        home,
        "dev-project",
        "TF_VAR_service_name=demo-project\nTF_VAR_client_cidr=192.0.2.1/32\n"
        "KAFKA_SPIKE_CLIENT_ID=cid\nKAFKA_SPIKE_CLIENT_SECRET=csecret\n",
    )
    bin_dir = home / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "curl"
    stub.write_text(f"#!/bin/sh\n{body}\n")
    stub.chmod(0o755)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    return env


def test_destroy_keeps_files_on_api_error(tmp_path: Path) -> None:
    """A failing list call makes kafka-spike-destroy exit non-zero and keep the tfvars file, with docker stubbed."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_curl(
        tmp_path,
        'cat >/dev/null 2>&1 || true\ncase "$*" in *oauth2*) echo \'{"access_token":"t"}\';; *) echo boom >&2; exit 22;; esac',
    )
    tofu = tmp_path / "bin" / "tofu"
    tofu.write_text("#!/bin/sh\nexit 0\n")
    tofu.chmod(0o755)
    docker = tmp_path / "bin" / "docker"
    docker.write_text(f'#!/bin/sh\necho "$*" >> "{tmp_path / "docker.log"}"\n')
    docker.chmod(0o755)
    tfvars = tfvars_path(tmp_path)
    tfvars.write_text(TFVARS_DEFAULT)
    result = run_just("kafka-spike-destroy", env=env)
    assert result.returncode != 0
    assert tfvars.exists()
    assert "no spike resource left" not in result.stdout
    compose = COMPOSE.relative_to(REPO_ROOT)
    assert (tmp_path / "docker.log").read_text() == f"compose -f {compose} --profile run down -v\n"


def test_files_keep_secret_out_of_argv() -> None:
    """_kafka-spike-client-env passes the keystore password to sed through a file, not an argument."""
    shown = run_just("--show", "_kafka-spike-client-env").stdout
    assert '-e "s|@KEYSTORE_PASSWORD@' not in shown
    assert "-f <(printf" in shown
    assert "KEYSTORE_PASSWORD='" in shown or "quoted KEYSTORE_PASSWORD" in shown


def load_compose() -> dict[str, object]:
    """Parse the spike Compose file."""
    return yaml.safe_load(COMPOSE.read_text())


def test_compose_is_own_project() -> None:
    """The spike Compose has its own project name and publishes no port."""
    data = load_compose()
    assert data["name"] == "kafka-spike"
    assert all("ports" not in service for service in data["services"].values())


def test_clients_run_as_root_with_ro_secrets() -> None:
    """connect, runner and camel run as 0:0 and mount the secrets read-only with :z."""
    services = load_compose()["services"]
    for name in ("connect", "runner", "camel"):
        assert services[name]["user"] == "0:0", name
        assert SECRETS_MOUNT in services[name]["volumes"], name


def test_connect_bypasses_start_sh() -> None:
    """The connect service starts connect-distributed.sh with the spike worker config."""
    connect = load_compose()["services"]["connect"]
    assert connect["entrypoint"] == [
        "/opt/kafka/bin/connect-distributed.sh",
        "/secrets/connect-worker.properties",
    ]


def kafka_lines(path: Path) -> dict[str, str]:
    """Return the camel.component.kafka lines of a properties file by key."""
    lines = {}
    for line in path.read_text().splitlines():
        for key in KAFKA_LINE_KEYS:
            if line.startswith(f"camel.component.kafka.{key} "):
                lines[key] = line
    return lines


def test_camel_kafka_lines_match_demo() -> None:
    """The spike Kafka lines equal the demo lines with every env placeholder at its default."""
    demo_lines = kafka_lines(REPO_ROOT / "integration/camel/src/main/resources/application.properties")
    demo = {key: ENV_DEFAULT.sub(r"\1", line) for key, line in demo_lines.items()}
    spike = kafka_lines(SPIKE_DOCS / "camel/src/main/resources/application.properties")
    assert set(demo) == set(KAFKA_LINE_KEYS)
    assert spike == demo


def test_local_connector_uses_spike_prefix() -> None:
    """The local connector writes to spike.hr-cdc with pgoutput and spike_pub."""
    config = json.loads((SPIKE_DOCS / "connector-local.json").read_text())
    assert config["topic.prefix"] == "spike.hr-cdc"
    assert config["plugin.name"] == "pgoutput"
    assert config["publication.name"] == "spike_pub"
    assert config["slot.name"] == "@SLOT@"


def test_run_rejects_unknown_target(tmp_path: Path) -> None:
    """kafka-spike-run exits 1 on an unknown target, before any login."""
    result = run_just("kafka-spike-run", "nonsense", env={**os.environ, "HOME": str(tmp_path)})
    assert result.returncode == 1
    assert "nonsense" in result.stderr
    assert "not found" not in result.stderr


@pytest.mark.parametrize("target", ["managed", "vm", "probe-start", "probe-stop"])
def test_run_accepts_live_targets(tmp_path: Path, target: str) -> None:
    """Every live target passes the name check and then needs the spike secrets."""
    result = run_just("kafka-spike-run", target, env={**os.environ, "HOME": str(tmp_path)})
    assert result.returncode == 1
    assert "not implemented" not in result.stderr
    assert "unknown target" not in result.stderr
    assert "not found" in result.stderr


def test_managed_connector_uses_managed_prefix() -> None:
    """The managed connector writes to spike.hr-cdc-managed and requires TLS to Postgres."""
    config = json.loads((SPIKE_DOCS / "connector-managed.json").read_text())
    assert config["topic.prefix"] == "spike.hr-cdc-managed"
    assert config["database.sslmode"] == "require"
    assert config["database.password"] == "@PASSWORD@"
    assert config["slot.name"] == "@SLOT@"
    local = json.loads((SPIKE_DOCS / "connector-local.json").read_text())
    assert set(config) - set(local) == {"database.sslmode"}
    assert set(local) <= set(config)


def test_managed_body_goes_through_stdin() -> None:
    """kafka-spike-run sends the connector body with the password through stdin."""
    shown = run_just("--show", "kafka-spike-run").stdout
    assert re.search(r"_kafka-spike-api POST \S+ -", shown)
    assert "--arg password" not in shown


def test_redact_masks_password_fields(tmp_path: Path) -> None:
    """Redact replaces the value of a password field with <redacted>."""
    cfg = tmp_path / ".config" / "platform"
    cfg.mkdir(parents=True)
    (cfg / "ovhcloud-dev.secrets").write_text("TF_VAR_service_name=dev-project\n")
    (cfg / "ovhcloud-kafka-spike.secrets").write_text(
        "TF_VAR_service_name=demo-project\nTF_VAR_client_cidr=192.0.2.1/32\n"
    )
    prelude = run_just("--evaluate", "_kafka_spike_prelude").stdout
    env = {**os.environ, "HOME": str(tmp_path)}
    result = subprocess.run(  # noqa: S603
        ["bash", "-c", f"{prelude}\nredact"],  # noqa: S607
        input='{"database.password": "s3cr3t", "name": "x"}\n',
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "s3cr3t" not in result.stdout
    assert '"database.password": "<redacted>"' in result.stdout
    assert '"name": "x"' in result.stdout


def test_probe_start_refuses_old_connectors() -> None:
    """probe-start lists GET /connectors after RUNNING, and the trap deletes the connector unless the probe runs on."""
    shown = run_just("--show", "kafka-spike-run").stdout
    assert "connect_rest GET /connectors" in shown
    assert 'connect_rest DELETE "/connectors/$1"' in shown
    assert 'connector_delete "spike-local-$run"' in shown
    assert "keep" in shown


def test_probe_stop_signals_producer_first() -> None:
    """probe-stop stops the producer, and waits for it, before it stops the consumers."""
    shown = run_just("--show", "kafka-spike-run").stdout
    produce = shown.index("kill --signal TERM kafka-spike-probe-produce")
    wait = shown.index("docker wait kafka-spike-probe-produce")
    consume = shown.index("kill --signal TERM kafka-spike-probe-consume")
    assert produce < wait < consume
    assert "docker stop" not in shown


def test_managed_catalog_and_admin_fallback() -> None:
    """The managed target reads the connector catalog and resets the admin password only after permission denied."""
    shown = run_just("--show", "kafka-spike-run").stdout
    assert "Debezium PostgreSQL not in catalog" in shown
    assert "capabilities/connector" in shown
    assert "credentials/reset" in shown
    assert "permission denied" in shown
    assert "GRANT SELECT ON employee TO spike_cdc" in shown
    assert "--no-deps -e PGPASSWORD --entrypoint psql source" in shown


def test_client_env_writes_spike_files(tmp_path: Path) -> None:
    """_kafka-spike-client-env keeps the local Postgres password and quotes the extra stdin lines."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    keydir = tmp_path / ".config" / "platform" / "kafka-spike"
    keydir.mkdir(parents=True)
    (keydir / "keystore.password").write_text("kspw\n")
    (keydir / "spike.env").write_text("KAFKA_SPIKE_LOCAL_PG_PASSWORD='localpw'\n")
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [just, "_kafka-spike-client-env", "b1:9093"],
        cwd=REPO_ROOT,
        input="PG_ID=pg-1\nPG_PASSWORD=p$w#d\n",
        capture_output=True,
        text=True,
        check=False,
        env=home_env(tmp_path),
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert (keydir / "spike.env").read_text().splitlines() == [
        "KAFKA_SPIKE_BOOTSTRAP='b1:9093'",
        "KAFKA_SPIKE_KEYSTORE_PASSWORD='kspw'",
        "KAFKA_SPIKE_LOCAL_PG_PASSWORD='localpw'",
        "KAFKA_SPIKE_PG_ID='pg-1'",
        "KAFKA_SPIKE_PG_PASSWORD='p$w#d'",
    ]
    worker = (keydir / "connect-worker.properties").read_text()
    assert "bootstrap.servers=b1:9093" in worker
    assert "ssl.keystore.password=kspw" in worker
    assert "kspw" not in result.stdout + result.stderr
    assert (keydir / "connect-worker.properties").stat().st_mode & 0o777 == 0o600


def test_files_write_pg_id() -> None:
    """_kafka-spike-files writes the Postgres service ID that the admin fallback needs."""
    assert "PG_ID:pg_id" in run_just("--show", "_kafka-spike-files").stdout


def test_camel_ssl_is_set_by_system_properties() -> None:
    """Camel gets its SSL settings as JVM properties with placeholders, not as env names Camel Main ignores."""
    camel = load_compose()["services"]["camel"]
    options = camel["environment"]["JAVA_TOOL_OPTIONS"].split()
    assert "-Dcamel.component.kafka.security-protocol=SSL" in options
    assert "-Dcamel.component.kafka.ssl-keystore-password={{env:KAFKA_SPIKE_KEYSTORE_PASSWORD}}" in options
    assert not [name for name in camel["environment"] if name.startswith("CAMEL_COMPONENT_")]


def test_catalog_calls_fail_before_not_in_catalog() -> None:
    """A failed catalog call returns 1 before the recipe can print 'not in catalog' with exit 3."""
    shown = run_just("--show", "kafka-spike-run").stdout
    assert """ids=$(api GET "$(connect_base)/capabilities/connector" | jq -r '.[]') || return 1""" in shown
    assert 'capabilities/connector/$id" | jq' in shown
    detail = shown[shown.index("row=$(api GET") :].splitlines()[0]
    assert detail.endswith("|| return 1")


def test_probe_cleanup_and_slot_drop() -> None:
    """probe-start refuses a leftover probe, probe-stop removes probe.run, cleanup drops the slot."""
    shown = run_just("--show", "kafka-spike-run").stdout
    assert 'rm -f "$logs/probe.run"' in shown
    assert "docker container inspect kafka-spike-probe-produce" in shown
    assert "pg_drop_replication_slot" in shown
    assert "{{ _limit }} 60 docker wait kafka-spike-probe-produce" in shown
    assert "grep '^{' | tail -n 1" in shown


def test_vm_allows_client_on_postgres_port() -> None:
    """The VM init opens 5432 to the client IP, so the vm target can reach Postgres."""
    template = (SPIKE_DIR / "vm-init.yaml.tftpl").read_text()
    assert "ufw allow from ${client_ip} to any port 5432 proto tcp" in template


def test_availability_shows_essential_postgres(tmp_path: Path) -> None:
    """kafka-spike-availability prints the public essential db1-4 PostgreSQL 18 lines of every region."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    rows = [
        {
            "engine": "postgresql",
            "version": "18",
            "plan": "essential",
            "flavor": "db1-4",
            "region": "GRA",
            "network": "public",
            "status": "STABLE",
        },
        {
            "engine": "postgresql",
            "version": "18",
            "plan": "essential",
            "flavor": "db1-4",
            "region": "GRA",
            "network": "private",
            "status": "STABLE",
        },
        {
            "engine": "postgresql",
            "version": "17",
            "plan": "essential",
            "flavor": "db1-4",
            "region": "SBG",
            "network": "public",
            "status": "STABLE",
        },
        {
            "engine": "postgresql",
            "version": "18",
            "plan": "discovery",
            "flavor": "b3-4",
            "region": "RBX",
            "network": "public",
            "status": "STABLE",
        },
    ]
    env = stub_curl(
        tmp_path,
        f'cat >/dev/null 2>&1 || true\ncase "$*" in *oauth2*) echo \'{{"access_token":"t"}}\';; '
        f"*) echo '{json.dumps(rows)}';; esac",
    )
    result = run_just("kafka-spike-availability", env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["postgresql 18 essential db1-4 GRA STABLE"]


def test_availability_shows_every_rbx_kafka_plan(tmp_path: Path) -> None:
    """kafka-spike-availability prints every Kafka and Kafka Connect line in RBX, of every plan."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    base = {"version": "4.3", "region": "RBX", "network": "public", "status": "STABLE"}
    rows = [
        {**base, "engine": "kafka", "plan": "production", "flavor": "b3-8"},
        {**base, "engine": "kafka", "plan": "business", "flavor": "db1-4"},
        {**base, "engine": "kafka", "plan": "essential", "flavor": "db1-4", "network": "private"},
        {**base, "engine": "kafka", "plan": "business", "flavor": "db1-4", "region": "GRA"},
        {**base, "engine": "kafkaConnect", "plan": "discovery", "flavor": "b3-8"},
    ]
    env = stub_curl(
        tmp_path,
        f'cat >/dev/null 2>&1 || true\ncase "$*" in *oauth2*) echo \'{{"access_token":"t"}}\';; '
        f"*) echo '{json.dumps(rows)}';; esac",
    )
    result = run_just("kafka-spike-availability", env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "kafka 4.3 production b3-8 RBX public STABLE",
        "kafka 4.3 business db1-4 RBX public STABLE",
        "kafka 4.3 essential db1-4 RBX private STABLE",
        "kafkaConnect 4.3 discovery b3-8 RBX public STABLE",
    ]


def stub_tofu(home: Path, body: str) -> dict[str, str]:
    """Write dummy spike secrets, a curl stub and a tofu stub with the given shell body, and return the environment."""
    env = stub_curl(home, "exit 0")
    tofu = home / "bin" / "tofu"
    tofu.write_text(f"#!/bin/sh\n{body}\n")
    tofu.chmod(0o755)
    return env


@pytest.mark.parametrize("recipe", ["kafka-spike-access", "kafka-spike-access-destroy"])
def test_access_tofu_output_is_redacted(recipe: str, tmp_path: Path) -> None:
    """The tofu output of the access recipes goes through redact, so the project ID is hidden."""
    env = stub_tofu(tmp_path, 'echo "urn:v1:eu:resource:publicCloudProject:demo-project"; exit 1')
    result = run_just(recipe, env=env)
    assert result.returncode != 0
    assert "demo-project" not in result.stdout + result.stderr
    assert "publicCloudProject:platform-demo" in result.stdout


def test_access_destroy_keeps_keys_on_tofu_error(tmp_path: Path) -> None:
    """A failing tofu destroy makes kafka-spike-access-destroy exit non-zero and keep the client lines."""
    env = stub_tofu(tmp_path, "exit 1")
    result = run_just("kafka-spike-access-destroy", env=env)
    assert result.returncode != 0
    secrets = tmp_path / ".config" / "platform" / "ovhcloud-kafka-spike.secrets"
    assert "KAFKA_SPIKE_CLIENT_ID=cid" in secrets.read_text()


@pytest.mark.parametrize("recipe", ["kafka-spike-access", "kafka-spike-access-destroy"])
def test_admin_secrets_keep_demo_project(recipe: str, tmp_path: Path) -> None:
    """A TF_VAR_service_name in the admin secrets does not replace the checked demo project for tofu."""
    seen = tmp_path / "seen"
    env = stub_tofu(tmp_path, f'printf "%s" "$TF_VAR_service_name" > {seen}; exit 1')
    admin = tmp_path / ".config" / "platform" / "ovhcloud-admin.secrets"
    admin.write_text("OVH_CLIENT_ID=x\nOVH_CLIENT_SECRET=y\nTF_VAR_service_name=other-project\n")
    run_just(recipe, env=env)
    assert seen.read_text() == "demo-project"


def test_camel_roundtrip_prints_received_line() -> None:
    """camel_roundtrip prints the received line of the run, so the run log holds the proof."""
    shown = run_just("--show", "kafka-spike-run").stdout
    assert 'grep "CAMEL-SPIKE received spike-$run" <<< "$out"' in shown
    assert 'grep -q "CAMEL-SPIKE' not in shown


@pytest.mark.parametrize("recipe", ["kafka-spike-run", "kafka-spike-destroy"])
def test_compose_down_removes_profile_volumes(recipe: str) -> None:
    """Every compose down of the spike loads profile run, so the uv-cache volume of the runner goes too."""
    downs = [line for line in run_just("--show", recipe).stdout.splitlines() if "down -v" in line]
    assert downs
    assert all("--profile run down -v" in line for line in downs)


def test_access_destroy_removes_empty_dir(tmp_path: Path) -> None:
    """kafka-spike-access-destroy removes the client lines and the empty secrets dir the prelude makes."""
    env = stub_curl(tmp_path, "exit 0")
    tofu = tmp_path / "bin" / "tofu"
    tofu.write_text("#!/bin/sh\nexit 0\n")
    tofu.chmod(0o755)
    cfg = tmp_path / ".config" / "platform"
    result = run_just("kafka-spike-access-destroy", env=env)
    assert result.returncode == 0, result.stderr
    assert "KAFKA_SPIKE_CLIENT_" not in (cfg / "ovhcloud-kafka-spike.secrets").read_text()
    assert not list(cfg.glob("*.bak"))
    assert not (cfg / "kafka-spike").exists()
