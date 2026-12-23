"""Offline tests for the browser-free part of `e2e/entra_session.py`."""

from pathlib import Path

import pytest
from entra_session import EntraCheckSettings, load_entra_user, settings_reason
from pydantic import ValidationError


def _write_secrets(path: Path, text: str, mode: int = 0o600) -> Path:
    path.write_text(text)
    path.chmod(mode)
    return path


def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text("synthetic")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SRDP_DOMAIN", "srdp.example.test")
    monkeypatch.setenv("SSL_CERT_FILE", str(ca_file))
    monkeypatch.delenv("SRDP_PROJECT_ID", raising=False)


def test_entra_user_from_secrets_file(tmp_path: Path) -> None:
    """A 600 file with both keys gives the user and the password."""
    path = _write_secrets(
        tmp_path / "entra-user.secrets",
        "ENTRA_USER_HR_DEMO=hr-demo@example.test\nENTRA_PASSWORD_HR_DEMO=synthetic-pw\n",
    )
    user = load_entra_user(path)
    assert user.user == "hr-demo@example.test"
    assert user.password.get_secret_value() == "synthetic-pw"


def test_entra_user_rejects_open_mode(tmp_path: Path) -> None:
    """A 644 secrets file raises PermissionError."""
    path = _write_secrets(
        tmp_path / "entra-user.secrets",
        "ENTRA_USER_HR_DEMO=u\nENTRA_PASSWORD_HR_DEMO=p\n",
        mode=0o644,
    )
    with pytest.raises(PermissionError):
        load_entra_user(path)


def test_entra_user_missing_file(tmp_path: Path) -> None:
    """A missing secrets file raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        load_entra_user(tmp_path / "absent.secrets")


def test_entra_user_names_missing_key(tmp_path: Path) -> None:
    """A file without the password raises KeyError with the key name."""
    path = _write_secrets(tmp_path / "entra-user.secrets", "ENTRA_USER_HR_DEMO=u\n")
    with pytest.raises(KeyError, match="ENTRA_PASSWORD_HR_DEMO"):
        load_entra_user(path)


def test_settings_read_project_id_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without SRDP_PROJECT_ID the project ID comes from deploy/docker/.env."""
    _env(monkeypatch, tmp_path)
    env_file = tmp_path / "deploy/docker/.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("SRDP_PROJECT_ID=123456789\n")
    settings = EntraCheckSettings()
    assert settings.project_id == "123456789"
    assert settings.api_url == "https://api.srdp.example.test"


def test_settings_project_id_env_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SRDP_PROJECT_ID wins over the .env file."""
    _env(monkeypatch, tmp_path)
    env_file = tmp_path / "deploy/docker/.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("SRDP_PROJECT_ID=123456789\n")
    monkeypatch.setenv("SRDP_PROJECT_ID", "987654321")
    assert EntraCheckSettings().project_id == "987654321"


def test_settings_reason_names_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ValidationError reason names the fields and no input."""
    _env(monkeypatch, tmp_path)
    monkeypatch.delenv("SRDP_DOMAIN")
    monkeypatch.setenv("SRDP_PROJECT_ID", "secret-looking-value")
    with pytest.raises(ValidationError) as caught:
        EntraCheckSettings()
    reason = settings_reason(caught.value)
    assert "domain" in reason
    assert "secret-looking-value" not in reason


def test_settings_reason_for_key_error() -> None:
    """A KeyError reason names the key."""
    assert settings_reason(KeyError("ENTRA_PASSWORD_HR_DEMO")) == "missing key ENTRA_PASSWORD_HR_DEMO in secrets file"
