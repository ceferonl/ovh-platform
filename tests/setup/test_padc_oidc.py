"""Tests for storing the Zitadel OIDC client of oauth2-proxy in Secret Manager."""

import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from srdp.setup import padc_oidc
from srdp.setup.local_secrets import DemoSetup
from srdp.setup.okms_secrets import ENTRA_PATH
from srdp.setup.padc_oidc import OIDC_PATH, UC3_CLIENT_PATH, put_oidc_client, put_uc3_client, stored_client

ENTRA = {"tenant-id": "t1", "client-id": "e1", "client-secret": "s3cr3t", "hr-demo-user": "hr-demo@tenant.test"}
SETUP = DemoSetup(project_id="p1", accounts="CLIENT_ID_UC3=uc3-id\nCLIENT_SECRET_UC3=uc3-s3cr3t\n")
UC3_CLIENT = {"client-id": "uc3-id", "client-secret": "uc3-s3cr3t", "project-id": "p1"}


@dataclass
class FakeStore:
    """An in-memory secret store that records its writes."""

    data: dict[str, dict[str, object]] = field(default_factory=dict)
    writes: list[tuple[str, str, dict[str, object]]] = field(default_factory=list)

    def read(self, path: str) -> dict[str, object] | None:
        """Return the data on a path."""
        return self.data.get(path)

    def create(self, path: str, data: Mapping[str, object]) -> None:
        """Record a create."""
        self.writes.append(("create", path, dict(data)))
        self.data[path] = dict(data)

    def update(self, path: str, data: Mapping[str, object]) -> None:
        """Record an update."""
        self.writes.append(("update", path, dict(data)))
        self.data[path] = dict(data)


def test_put_keeps_cookie_secret() -> None:
    """The cookie secret on the path stays when the client is written."""
    store = FakeStore({OIDC_PATH: {"cookie-secret": "c"}})
    put_oidc_client(store, "id", "s")
    assert store.data[OIDC_PATH] == {"cookie-secret": "c", "client-id": "id", "client-secret": "s"}
    assert store.writes[0][0] == "update"


def test_put_creates_missing_path() -> None:
    """A missing path is created with both keys."""
    store = FakeStore()
    put_oidc_client(store, "id", "s")
    assert store.writes == [("create", OIDC_PATH, {"client-id": "id", "client-secret": "s"})]


def test_put_overwrites_old_client() -> None:
    """A new client replaces the old client ID."""
    store = FakeStore({OIDC_PATH: {"client-id": "old", "client-secret": "x"}})
    put_oidc_client(store, "new", "s")
    assert store.data[OIDC_PATH]["client-id"] == "new"


def test_stored_client_missing_path() -> None:
    """A missing path gives no client."""
    assert stored_client(FakeStore()) == (None, None)


def test_stored_client_reads_both_keys() -> None:
    """Both keys come back when the path has them."""
    store = FakeStore({OIDC_PATH: {"client-id": "i", "client-secret": "s"}})
    assert stored_client(store) == ("i", "s")


def test_stored_client_rejects_non_text() -> None:
    """A key that is not a string raises TypeError with the key name."""
    store = FakeStore({OIDC_PATH: {"client-id": 7, "client-secret": "s"}})
    with pytest.raises(TypeError, match="client-id"):
        stored_client(store)


@pytest.fixture
def demo_calls() -> list[tuple[object, ...]]:
    """Record the calls of the shared demo accounts step."""
    return []


@pytest.fixture
def idp_calls() -> list[tuple[object, ...]]:
    """Record the calls of the Entra IdP step."""
    return []


@pytest.fixture
def edges(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    demo_calls: list[tuple[object, ...]],
    idp_calls: list[tuple[object, ...]],
) -> None:
    """Replace the network and cluster edges of main."""
    monkeypatch.setenv("OVH_CLIENT_ID", "ovh-id")
    monkeypatch.setenv("OVH_CLIENT_SECRET", "ovh-secret")
    monkeypatch.setenv("OKMS_ID", "okms")
    monkeypatch.setenv("OKMS_REST_ENDPOINT", "https://okms.example")
    monkeypatch.setattr(padc_oidc, "fetch_token", lambda *_a: "tok")
    monkeypatch.setattr(padc_oidc, "gated_hosts", lambda _ns: ["a.example"])
    monkeypatch.setattr(padc_oidc, "secret_value", lambda *_a: "pat")
    monkeypatch.setattr(padc_oidc, "zitadel_admin", lambda *_a: object())
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("INTEGRATION_OKMS_ID", raising=False)
    monkeypatch.delenv("INTEGRATION_OKMS_REST_ENDPOINT", raising=False)

    def fake_demo_project(*args: object) -> DemoSetup:
        demo_calls.append(args)
        return SETUP

    monkeypatch.setattr(padc_oidc, "ensure_demo_project", fake_demo_project)
    monkeypatch.setattr(padc_oidc, "ensure_entra_idp", lambda *a: idp_calls.append(a))
    monkeypatch.setattr(padc_oidc, "zitadel_admin_api", lambda domain, token: ("admin", domain, token))


def _run_main(monkeypatch: pytest.MonkeyPatch, store: FakeStore, result: tuple[str, str] | None) -> list[str | None]:
    seen: list[str | None] = []

    def fake_provision(_api: object, _hosts: list[str], stored: str | None) -> tuple[str, str] | None:
        seen.append(stored)
        return result

    monkeypatch.setattr(padc_oidc, "provision_oidc", fake_provision)
    monkeypatch.setattr(padc_oidc, "OkmsClient", lambda *_a: store)
    padc_oidc.main(["srdp", "dev.example", "dev"])
    return seen


def test_main_keeps_valid_client(
    edges: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A valid stored client is not written again and its ID goes to stdout."""
    store = FakeStore({OIDC_PATH: {"client-id": "keep", "client-secret": "s"}, ENTRA_PATH: dict(ENTRA)})
    seen = _run_main(monkeypatch, store, None)
    assert seen == ["keep"]
    assert store.writes == []
    assert capsys.readouterr().out.strip() == "keep"


def test_main_replaces_unknown_client(
    edges: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A new client is written once, next to the cookie secret, and its ID goes to stdout."""
    store = FakeStore({OIDC_PATH: {"cookie-secret": "c"}, ENTRA_PATH: dict(ENTRA)})
    seen = _run_main(monkeypatch, store, ("new-id", "new-secret"))
    assert seen == [None]
    assert len(store.writes) == 1
    assert store.data[OIDC_PATH] == {"cookie-secret": "c", "client-id": "new-id", "client-secret": "new-secret"}
    captured = capsys.readouterr()
    assert captured.out.strip() == "new-id"
    assert "new-secret" not in captured.out + captured.err


def test_main_creates_demo_project_with_private_accounts(
    edges: None, monkeypatch: pytest.MonkeyPatch, demo_calls: list[tuple[object, ...]], tmp_path: Path
) -> None:
    """The demo accounts step runs once, in the namespace, with an accounts file that names the environment."""
    store = FakeStore({OIDC_PATH: {"client-id": "keep", "client-secret": "s"}, ENTRA_PATH: dict(ENTRA)})
    _run_main(monkeypatch, store, None)
    assert len(demo_calls) == 1
    _api, namespace, accounts, entra_user = demo_calls[0]
    assert namespace == "srdp"
    assert accounts == tmp_path / ".config" / "platform" / "padc-dev-accounts"
    assert entra_user == "hr-demo@tenant.test"


def test_main_sets_entra_idp(edges: None, monkeypatch: pytest.MonkeyPatch, idp_calls: list[tuple[object, ...]]) -> None:
    """The IdP step runs once, on the admin API of the domain, with the Entra values from Secret Manager."""
    store = FakeStore({OIDC_PATH: {"client-id": "keep", "client-secret": "s"}, ENTRA_PATH: dict(ENTRA)})
    _run_main(monkeypatch, store, None)
    assert len(idp_calls) == 1
    admin, text = idp_calls[0]
    assert admin == ("admin", "dev.example", "pat")
    assert "ENTRA_CLIENT_SECRET_ZITADEL=s3cr3t" in text
    assert "ENTRA_TENANT_ID=t1" in text
    assert "ENTRA_CLIENT_ID_ZITADEL=e1" in text


def test_main_passes_entra_user(
    edges: None, monkeypatch: pytest.MonkeyPatch, demo_calls: list[tuple[object, ...]]
) -> None:
    """The demo accounts step gets the Entra user from Secret Manager."""
    store = FakeStore({OIDC_PATH: {"client-id": "keep", "client-secret": "s"}, ENTRA_PATH: dict(ENTRA)})
    _run_main(monkeypatch, store, None)
    assert demo_calls[0][3] == "hr-demo@tenant.test"


def test_main_ignores_local_entra_file(
    edges: None, monkeypatch: pytest.MonkeyPatch, demo_calls: list[tuple[object, ...]], tmp_path: Path
) -> None:
    """A local entra-user.secrets does not change the user that comes from Secret Manager."""
    cfg = tmp_path / ".config" / "platform"
    cfg.mkdir(parents=True)
    (cfg / "entra-user.secrets").write_text("ENTRA_USER_HR_DEMO=local@tenant.test\n")
    store = FakeStore({OIDC_PATH: {"client-id": "keep", "client-secret": "s"}, ENTRA_PATH: dict(ENTRA)})
    _run_main(monkeypatch, store, None)
    assert demo_calls[0][3] == "hr-demo@tenant.test"


def test_main_stops_without_entra_path(edges: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing srdp-entra stops main before any write, and the message names the path."""
    store = FakeStore({OIDC_PATH: {"cookie-secret": "c"}})
    with pytest.raises(RuntimeError, match=ENTRA_PATH):
        _run_main(monkeypatch, store, ("new-id", "new-secret"))
    assert store.writes == []


def test_stored_entra_rejects_empty_field() -> None:
    """An empty hr-demo-user raises with the field and no secret value."""
    store = FakeStore({ENTRA_PATH: {**ENTRA, "hr-demo-user": ""}})
    with pytest.raises(RuntimeError, match="hr-demo-user") as err:
        padc_oidc.stored_entra(store)
    assert "s3cr3t" not in str(err.value)


def test_entra_login_hides_secret() -> None:
    """The repr of the Entra settings does not show the client secret."""
    assert "s3cr3t" not in repr(padc_oidc.stored_entra(FakeStore({ENTRA_PATH: dict(ENTRA)})))


def test_put_uc3_client_writes_once() -> None:
    """The first call writes the client with the project ID, and the second call writes nothing."""
    store = FakeStore()
    assert UC3_CLIENT_PATH == "integration/uc3-client"
    assert put_uc3_client(store, SETUP) is True
    assert store.data == {UC3_CLIENT_PATH: UC3_CLIENT}
    assert put_uc3_client(store, SETUP) is False
    assert len(store.writes) == 1


def test_put_uc3_client_needs_both_values() -> None:
    """Accounts without the client ID stop with the key name and without the secret."""
    store = FakeStore()
    with pytest.raises(RuntimeError, match="CLIENT_ID_UC3") as err:
        put_uc3_client(store, DemoSetup(project_id="p1", accounts="CLIENT_SECRET_UC3=uc3-s3cr3t\n"))
    assert "uc3-s3cr3t" not in str(err.value)
    assert store.writes == []


def _run_main_with_domains(monkeypatch: pytest.MonkeyPatch) -> dict[str, FakeStore]:
    """Run main with one store per OKMS domain and return the stores by domain ID."""
    platform = FakeStore({OIDC_PATH: {"client-id": "keep", "client-secret": "s"}, ENTRA_PATH: dict(ENTRA)})
    stores = {"okms": platform, "okms-i": FakeStore()}
    monkeypatch.setattr(padc_oidc, "provision_oidc", lambda *_a: None)
    monkeypatch.setattr(padc_oidc, "OkmsClient", lambda _endpoint, okms_id, _token: stores[okms_id])
    padc_oidc.main(["srdp", "dev.example", "dev"])
    return stores


def test_uc3_client_goes_to_integration_domain(
    edges: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The client goes only to the integration domain, and stdout holds only the ID of oauth2-proxy."""
    monkeypatch.setenv("INTEGRATION_OKMS_ID", "okms-i")
    monkeypatch.setenv("INTEGRATION_OKMS_REST_ENDPOINT", "https://okms-i.example")
    stores = _run_main_with_domains(monkeypatch)
    assert stores["okms-i"].data == {UC3_CLIENT_PATH: UC3_CLIENT}
    assert stores["okms"].writes == []
    captured = capsys.readouterr()
    assert captured.out == "keep\n"
    assert "uc3-s3cr3t" not in captured.err


@pytest.mark.parametrize("name", [None, "INTEGRATION_OKMS_ID", "INTEGRATION_OKMS_REST_ENDPOINT"])
def test_uc3_client_skipped_without_domain(edges: None, monkeypatch: pytest.MonkeyPatch, name: str | None) -> None:
    """Without both settings of the integration domain, main writes no UC3 client."""
    if name:
        monkeypatch.setenv(name, "okms-i")
    stores = _run_main_with_domains(monkeypatch)
    assert stores["okms-i"].writes == []
    assert stores["okms"].writes == []


def test_setup_modules_need_no_project() -> None:
    """padc_oidc and okms_secrets import with the stdlib only, as uv run --no-project runs them."""
    src = Path(__file__).resolve().parents[2] / "src"
    result = subprocess.run(
        [sys.executable, "-S", "-c", "import srdp.setup.padc_oidc, srdp.setup.okms_secrets"],
        env={"PYTHONPATH": str(src)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_old_accounts_file_gets_the_new_name(tmp_path: Path) -> None:
    """The one file with a prefix moves to the new name with its content and mode."""
    old = tmp_path / "old-padc-dev-accounts"
    old.write_text("CLIENT_ID_UC3=old-uc3-camel\n")
    old.chmod(0o600)
    path = padc_oidc.accounts_file(tmp_path, "dev")
    assert path == tmp_path / "padc-dev-accounts"
    assert path.read_text() == "CLIENT_ID_UC3=old-uc3-camel\n"
    assert path.stat().st_mode & 0o777 == 0o600
    assert not old.exists()


def test_new_accounts_file_is_kept(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """An existing new file is never overwritten, and the log names the ignored old one."""
    (tmp_path / "padc-dev-accounts").write_text("new")
    (tmp_path / "old-padc-dev-accounts").write_text("old")
    assert padc_oidc.accounts_file(tmp_path, "dev").read_text() == "new"
    assert (tmp_path / "old-padc-dev-accounts").read_text() == "old"
    assert "old-padc-dev-accounts" in caplog.text


def test_missing_folder_creates_nothing(tmp_path: Path) -> None:
    """A folder that does not exist gives the new path and stays absent."""
    folder = tmp_path / "absent"
    assert padc_oidc.accounts_file(folder, "dev") == folder / "padc-dev-accounts"
    assert not folder.exists()


def test_two_old_accounts_files_are_refused(tmp_path: Path) -> None:
    """Two candidates raise an error that names both files."""
    for prefix in ("a", "b"):
        (tmp_path / f"{prefix}-padc-dev-accounts").write_text("x")
    with pytest.raises(RuntimeError, match=r"a-padc-dev-accounts.*b-padc-dev-accounts"):
        padc_oidc.accounts_file(tmp_path, "dev")


def test_accounts_file_ignores_other_envs(tmp_path: Path) -> None:
    """A file of stage stays when dev is provisioned."""
    other = tmp_path / "old-padc-stage-accounts"
    other.write_text("x")
    assert not padc_oidc.accounts_file(tmp_path, "dev").exists()
    assert other.exists()
