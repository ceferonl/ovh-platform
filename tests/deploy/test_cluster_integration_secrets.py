"""Test the script that makes the Secrets integration-uc3 and integration-soap, without a cluster."""

import base64
import importlib.util
import json
import logging
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest
from tests.deploy.test_integration_in_cluster import SCRIPT_SECRETS, integration_secret_keys, needs_helm
from tests.setup.test_integration_keys import needs_openssl

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "cluster_integration_secrets.py"
ACCOUNTS = "CLIENT_ID_UC3=uc3-id\nCLIENT_SECRET_UC3=uc3-example\n"
UC3_KEYS = {
    "client-id",
    "client-secret",
    "project-id",
    "client-private-key",
    "host-private-key",
    "known_hosts",
    "authorized_keys",
}
SOAP_KEYS = {"sender-keystore-password", "truststore-password", "sender.p12", "untrusted.p12", "truststore.p12"}
# Answers each kubectl call from files in its own folder, and records the arguments and stdin.
STUB = """#!{python}
import json, pathlib, sys

folder = pathlib.Path(__file__).parent
args = sys.argv[1:]
with (folder / "calls.jsonl").open("a") as log:
    stdin = sys.stdin.read() if args[0] == "apply" else ""
    log.write(json.dumps({{"args": args, "stdin": stdin}}) + "\\n")
name = "apply" if args[0] == "apply" else f"{{args[1]}}-{{args[2]}}"
failure = folder / f"{{name}}.err"
if failure.exists():
    sys.stderr.write(failure.read_text().replace("<stdin>", stdin))
    sys.exit(1)
answer = folder / f"{{name}}.json"
if answer.exists():
    sys.stdout.write(answer.read_text())
elif args[0] == "get":
    sys.stderr.write(f'Error from server (NotFound): {{args[1]}}s "{{args[2]}}" not found\\n')
    sys.exit(1)
"""


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("cluster_integration_secrets", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """Return the script as a module."""
    return _load()


class KubectlStub:
    """A fake kubectl on PATH."""

    def __init__(self, folder: Path) -> None:
        """Keep the folder of the answers and the calls."""
        self.folder = folder

    def answer(self, name: str, document: dict) -> None:
        """Set the output of one call."""
        (self.folder / f"{name}.json").write_text(json.dumps(document))

    def fail(self, name: str, stderr: str) -> None:
        """Make one call fail with this error."""
        (self.folder / f"{name}.err").write_text(stderr)

    def calls(self) -> list[dict]:
        """Return every call with its arguments and stdin."""
        return [json.loads(line) for line in (self.folder / "calls.jsonl").read_text().splitlines()]

    def applied(self) -> list[dict]:
        """Return the apply calls."""
        return [call for call in self.calls() if call["args"][0] == "apply"]


@pytest.fixture
def kubectl_stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> KubectlStub:
    """Put a fake kubectl first on PATH, with the project ID ConfigMap and no Secrets."""
    folder = tmp_path / "bin"
    folder.mkdir()
    executable = folder / "kubectl"
    executable.write_text(STUB.format(python=sys.executable))
    executable.chmod(0o700)
    real = [str(Path(path).parent) for tool in ("openssl", "ssh-keygen") if (path := shutil.which(tool))]
    monkeypatch.setenv("PATH", ":".join([str(folder), *real]))
    stub = KubectlStub(folder)
    stub.answer("configmap-srdp-oeapi", {"data": {"project-id": "project-example"}})
    return stub


@pytest.fixture
def accounts_file(tmp_path: Path) -> Path:
    """Return an accounts file with the UC3 client."""
    path = tmp_path / "accounts.secrets"
    path.write_text(ACCOUNTS)
    path.chmod(0o600)
    return path


def _values(manifest: dict) -> dict[str, bytes]:
    return {key: base64.b64decode(value) for key, value in manifest["data"].items()}


def test_uc3_data_holds_the_chart_keys(script: ModuleType) -> None:
    """The client, the project and the SFTP keys, with base64 text for the private keys."""
    data = script.uc3_data({}, ACCOUNTS, "project-example")
    assert data["client-id"] == b"uc3-id"
    assert data["client-secret"] == b"uc3-example"
    assert data["project-id"] == b"project-example"
    assert data["known_hosts"].startswith(b"[uc3-sftp-receiver]:2222 ssh-ed25519 ")
    assert data["authorized_keys"].startswith(b"ssh-ed25519 ")
    for key in ("client-private-key", "host-private-key"):
        assert base64.b64decode(data[key], validate=True).startswith(b"-----BEGIN OPENSSH " + b"PRIVATE KEY-----")
    assert data["client-private-key"] != data["host-private-key"]
    assert set(data) == UC3_KEYS


def test_second_run_keeps_the_sftp_keys(script: ModuleType) -> None:
    """A second run changes nothing."""
    first = script.uc3_data({}, ACCOUNTS, "project-example")
    assert script.uc3_data(first, ACCOUNTS, "project-example") == first


def test_new_client_secret_replaces_the_old(script: ModuleType) -> None:
    """The accounts file wins over the Secret, and the SFTP keys stay."""
    first = script.uc3_data({}, ACCOUNTS, "project-example")
    second = script.uc3_data(first, ACCOUNTS.replace("uc3-example", "rotated"), "project-example")
    assert second["client-secret"] == b"rotated"
    assert second["client-private-key"] == first["client-private-key"]


@pytest.mark.parametrize("name", ["CLIENT_ID_UC3", "CLIENT_SECRET_UC3"])
def test_missing_uc3_client_is_named(script: ModuleType, name: str) -> None:
    """The error names the line and holds no value."""
    accounts = "\n".join(line for line in ACCOUNTS.splitlines() if not line.startswith(name))
    with pytest.raises(ValueError, match=name) as err:
        script.uc3_data({}, accounts, "project-example")
    assert "uc3-example" not in str(err.value)


@needs_openssl
def test_second_run_keeps_the_soap_keystores(script: ModuleType) -> None:
    """The keystores are raw PKCS12 bytes and are made once."""
    first = script.soap_data({})
    assert set(first) == SOAP_KEYS
    for key in ("sender.p12", "untrusted.p12", "truststore.p12"):
        assert first[key].startswith(b"\x30"), key
    assert len(first["sender-keystore-password"]) == len(first["truststore-password"]) == 24
    assert script.soap_data(first) == first


def test_partial_soap_secret_is_refused(script: ModuleType) -> None:
    """A half-filled Secret stops the run and names the missing keys."""
    existing = {"sender-keystore-password": b"example-password", "sender.p12": b"example"}
    with pytest.raises(ValueError, match=r"truststore-password, untrusted\.p12, truststore\.p12") as err:
        script.soap_data(existing)
    assert "example-password" not in str(err.value)


def test_manifest_holds_base64(script: ModuleType) -> None:
    """The manifest is a Secret in the namespace integration."""
    manifest = script.secret_manifest("integration-uc3", {"client-id": b"uc3-id"})
    assert manifest == {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": "integration-uc3", "namespace": "integration"},
        "type": "Opaque",
        "data": {"client-id": "dWMzLWlk"},
    }


@needs_helm
@needs_openssl
def test_keys_match_what_the_chart_reads(script: ModuleType) -> None:
    """The script makes exactly the keys that the integration chart reads from its two Secrets."""
    made = {("integration-uc3", key) for key in script.uc3_data({}, ACCOUNTS, "project-example")}
    made |= {("integration-soap", key) for key in script.soap_data({})}
    assert made == {(secret, key) for secret, key in integration_secret_keys() if secret in SCRIPT_SECRETS}


@needs_openssl
def test_main_sends_secrets_over_stdin(
    script: ModuleType,
    kubectl_stub: KubectlStub,
    accounts_file: Path,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Kubectl gets both manifests on stdin with a server-side apply, and no value is in an argument or the output."""
    caplog.set_level(logging.DEBUG)
    script.main([str(accounts_file)])

    applied = kubectl_stub.applied()
    expected = ["apply", "--server-side", "--field-manager=platform-integration-secrets", "--force-conflicts"]
    assert [call["args"] for call in applied] == [[*expected, "--filename", "-"]] * 2
    manifests = {m["metadata"]["name"]: m for m in (json.loads(call["stdin"]) for call in applied)}
    assert set(manifests) == SCRIPT_SECRETS
    values = {name: _values(manifest) for name, manifest in manifests.items()}
    assert set(values["integration-uc3"]) == UC3_KEYS
    assert set(values["integration-soap"]) == SOAP_KEYS
    assert values["integration-uc3"]["project-id"] == b"project-example"
    captured = capfd.readouterr()
    seen = captured.out + captured.err + caplog.text + json.dumps([call["args"] for call in kubectl_stub.calls()])
    secret_values = [b"uc3-example"] + [
        values[name][key]
        for name, key in (
            ("integration-uc3", "client-private-key"),
            ("integration-uc3", "host-private-key"),
            ("integration-soap", "sender-keystore-password"),
            ("integration-soap", "truststore-password"),
        )
    ]
    for value in secret_values:
        assert value.decode() not in seen
    for manifest in manifests.values():
        for encoded in manifest["data"].values():
            assert encoded not in seen


@needs_openssl
def test_main_keeps_the_live_secrets(script: ModuleType, kubectl_stub: KubectlStub, accounts_file: Path) -> None:
    """A second run applies the same manifests as the first."""
    script.main([str(accounts_file)])
    first = [json.loads(call["stdin"]) for call in kubectl_stub.applied()]
    for manifest in first:
        kubectl_stub.answer(f"secret-{manifest['metadata']['name']}", manifest)
    script.main([str(accounts_file)])
    assert [json.loads(call["stdin"]) for call in kubectl_stub.applied()][2:] == first


@pytest.mark.parametrize("name", ["secret-integration-uc3", "secret-integration-soap", "configmap-srdp-oeapi"])
def test_read_error_stops_before_a_write(
    script: ModuleType, kubectl_stub: KubectlStub, accounts_file: Path, name: str
) -> None:
    """Only NotFound means absent, so another error stops with its message and writes nothing."""
    kubectl_stub.fail(name, "Error from server (Forbidden): example refusal\n")
    with pytest.raises(RuntimeError, match="example refusal"):
        script.main([str(accounts_file)])
    assert not kubectl_stub.applied()


def test_missing_project_id_is_named(script: ModuleType, kubectl_stub: KubectlStub, accounts_file: Path) -> None:
    """Without the ConfigMap the run stops and writes nothing."""
    (kubectl_stub.folder / "configmap-srdp-oeapi.json").unlink()
    with pytest.raises(RuntimeError, match="srdp-oeapi"):
        script.main([str(accounts_file)])
    assert not kubectl_stub.applied()


@needs_openssl
def test_apply_error_holds_no_value(script: ModuleType, kubectl_stub: KubectlStub, accounts_file: Path) -> None:
    """An error of kubectl that quotes the manifest comes out without its values."""
    kubectl_stub.fail("apply", "error: example rejection of <stdin> with uc3-example\n")
    with pytest.raises(RuntimeError, match="example rejection") as err:
        script.main([str(accounts_file)])
    (call,) = kubectl_stub.applied()
    data = json.loads(call["stdin"])["data"]
    for encoded in data.values():
        assert encoded not in str(err.value)
    assert "uc3-example" not in str(err.value)


@needs_openssl
def test_check_reaches_no_cluster(script: ModuleType, kubectl_stub: KubectlStub, accounts_file: Path) -> None:
    """The check passes with a complete accounts file and the tools, and never calls kubectl."""
    script.main(["--check", str(accounts_file)])
    assert not (kubectl_stub.folder / "calls.jsonl").exists()


def test_check_names_a_missing_key(script: ModuleType, accounts_file: Path) -> None:
    """The check stops with one line that names the key and holds no value."""
    accounts_file.write_text("CLIENT_SECRET_UC3=uc3-example\n")
    with pytest.raises(SystemExit) as err:
        script.main(["--check", str(accounts_file)])
    assert err.value.code == "the accounts file has no value for CLIENT_ID_UC3"


@pytest.mark.parametrize("argv", [[], ["one", "two"], ["--check"], ["--check", "one", "two"]])
def test_main_wants_one_accounts_file(script: ModuleType, argv: list[str]) -> None:
    """Another number of arguments gives the usage line."""
    with pytest.raises(SystemExit, match="accounts_file"):
        script.main(argv)
