import duckdb
import pytest
from pydantic import ValidationError

from srdp.io.storage import (
    IcebergS3Settings,
    LocalStorageBackend,
    S3StorageBackend,
    S3StorageSettings,
    get_storage_backend,
)

S3 = {
    "bucket": "lake",
    "prefix": "dev",
    "endpoint": "s3.nl-ams.scw.cloud",
    "url_style": "path",
    "region": "nl-ams",
    "key_id": "SCWREADER",
    "secret": "reader-secret",
}


def _s3_backend(**overrides) -> S3StorageBackend:
    return S3StorageBackend(S3StorageSettings(_env_file=None, **{**S3, **overrides}))


def _invalid_fields(exc: pytest.ExceptionInfo[ValidationError]) -> set[str]:
    return {str(error["loc"][0]) for error in exc.value.errors()}


# Backend selection


def test_local_is_the_default_backend(tmp_path):
    backend = get_storage_backend("local", str(tmp_path / "lake"), None)

    assert isinstance(backend, LocalStorageBackend)
    assert backend.get_base_path() == str(tmp_path / "lake")


def test_s3_backend_uses_the_settings_it_gets():
    backend = get_storage_backend("s3", "unused", S3StorageSettings(_env_file=None, **S3))

    assert isinstance(backend, S3StorageBackend)
    assert backend.get_base_path() == "s3://lake/dev/"


def test_s3_backend_needs_settings():
    """Selecting s3 without settings is a ValueError."""
    with pytest.raises(ValueError, match="s3"):
        get_storage_backend("s3", "x", None)


def test_s3_settings_read_the_ducklake_s3_environment(monkeypatch):
    for key, value in S3.items():
        monkeypatch.setenv(f"DUCKLAKE_S3_{key.upper()}", value)

    assert S3StorageSettings(_env_file=None).bucket == "lake"


def test_s3_settings_refuse_to_start_without_their_values():
    with pytest.raises(ValidationError) as exc:
        S3StorageSettings(_env_file=None)

    assert _invalid_fields(exc) == {"bucket", "endpoint", "url_style", "region", "key_id", "secret"}


# S3 settings


@pytest.mark.parametrize("value", ["", "  "])
@pytest.mark.parametrize("field", ["bucket", "endpoint", "region", "key_id", "secret"])
def test_s3_treats_a_blank_setting_as_missing(field, value):
    """Compose's ``${VAR:-}`` passes an empty string; DuckDB would read it as "use the AWS default"."""
    with pytest.raises(ValidationError) as exc:
        S3StorageSettings(_env_file=None, **{**S3, field: value})

    assert _invalid_fields(exc) == {field}


@pytest.mark.parametrize("field", ["bucket", "endpoint", "url_style", "region", "key_id", "secret"])
def test_s3_treats_an_empty_required_setting_in_the_environment_as_missing(monkeypatch, field):
    for key, value in S3.items():
        monkeypatch.setenv(f"DUCKLAKE_S3_{key.upper()}", value)
    monkeypatch.setenv(f"DUCKLAKE_S3_{field.upper()}", "")

    with pytest.raises(ValidationError) as exc:
        S3StorageSettings(_env_file=None)

    assert _invalid_fields(exc) == {field}


def test_s3_falls_back_to_the_default_for_an_empty_optional_setting_in_the_environment(monkeypatch):
    for key, value in S3.items():
        monkeypatch.setenv(f"DUCKLAKE_S3_{key.upper()}", value)
    monkeypatch.setenv("DUCKLAKE_S3_USE_SSL", "")

    assert S3StorageSettings(_env_file=None).use_ssl is True


def test_s3_secret_is_stripped_like_the_key_id():
    """A pasted ``.env`` line can carry a trailing space or newline, which S3 would reject as a bad signature."""
    settings = S3StorageSettings(_env_file=None, **{**S3, "key_id": " SCWREADER ", "secret": " reader-secret\n"})

    assert settings.key_id == "SCWREADER"
    assert settings.secret.get_secret_value() == "reader-secret"


def test_s3_endpoint_with_a_scheme_is_refused():
    with pytest.raises(ValidationError, match="DUCKLAKE_S3_USE_SSL") as exc:
        S3StorageSettings(_env_file=None, **{**S3, "endpoint": "https://s3.nl-ams.scw.cloud"})

    assert _invalid_fields(exc) == {"endpoint"}


def test_iceberg_s3_reads_its_own_environment(monkeypatch):
    """The Iceberg variant reads ICEBERG_S3_*, also when DUCKLAKE_S3_* is set."""
    for key, value in S3.items():
        monkeypatch.setenv(f"DUCKLAKE_S3_{key.upper()}", "ducklake")
        monkeypatch.setenv(f"ICEBERG_S3_{key.upper()}", value)

    settings = IcebergS3Settings(_env_file=None)

    assert (settings.bucket, settings.prefix) == ("lake", "dev")


def test_iceberg_s3_names_all_missing_variables():
    """An empty environment names each required variable, and no optional one."""
    with pytest.raises(ValidationError) as exc:
        IcebergS3Settings(_env_file=None)

    [error] = exc.value.errors()
    assert error["msg"].endswith(
        "needs ICEBERG_S3_BUCKET, ICEBERG_S3_ENDPOINT, ICEBERG_S3_URL_STYLE, ICEBERG_S3_REGION, "
        "ICEBERG_S3_KEY_ID, ICEBERG_S3_SECRET"
    )


def test_iceberg_s3_missing_key_hides_the_secret(monkeypatch):
    """The error for one missing variable names only that one, and does not echo the secret."""
    for key, value in S3.items():
        monkeypatch.setenv(f"ICEBERG_S3_{key.upper()}", value)
    monkeypatch.setenv("ICEBERG_S3_KEY_ID", "")

    with pytest.raises(ValidationError, match=r"needs ICEBERG_S3_KEY_ID \[") as exc:
        IcebergS3Settings(_env_file=None)

    assert "reader-secret" not in str(exc.value)


def test_iceberg_s3_error_names_its_variable():
    """The refusal of a scheme names ICEBERG_S3_USE_SSL and not the DuckLake variable."""
    with pytest.raises(ValidationError, match="with ICEBERG_S3_USE_SSL"):
        IcebergS3Settings(_env_file=None, **{**S3, "endpoint": "https://s3.nl-ams.scw.cloud"})


# S3 backend


@pytest.mark.parametrize(
    ("prefix", "base_path"), [("dev", "s3://lake/dev/"), ("", "s3://lake/"), ("/dev/", "s3://lake/dev/")]
)
def test_s3_base_path_is_bucket_and_prefix(prefix, base_path):
    assert _s3_backend(prefix=prefix).get_base_path() == base_path


def _s3_secrets(conn) -> list[dict[str, str]]:
    rows = conn.execute("SELECT secret_string FROM duckdb_secrets() WHERE type = 's3'").fetchall()
    return [dict(pair.split("=", 1) for pair in row[0].split(";")) for row in rows]


def test_s3_connection_gets_a_secret_scoped_to_the_lake():
    conn = duckdb.connect()

    _s3_backend().configure_duckdb(conn)

    [secret] = _s3_secrets(conn)
    assert secret["scope"] == "s3://lake/dev/"
    assert secret["endpoint"] == "s3.nl-ams.scw.cloud"
    assert secret["url_style"] == "path"
    assert secret["region"] == "nl-ams"
    assert secret["use_ssl"] == "true"
    assert secret["key_id"] == "SCWREADER"


def test_a_quote_in_a_credential_cannot_break_out_of_the_secret_sql():
    conn = duckdb.connect()

    _s3_backend(key_id="a'b", secret="x'); DROP TABLE t; --").configure_duckdb(conn)  # noqa: S106  # injection probe

    [secret] = _s3_secrets(conn)
    assert secret["key_id"] == "a'b"


def test_a_settings_error_does_not_print_the_secret():
    """The error lands in startup logs, so it must not echo the key it was given."""
    with pytest.raises(ValidationError) as exc:
        S3StorageSettings(_env_file=None, bucket="lake", secret="do-not-log-me")  # noqa: S106  # leak probe

    assert "do-not-log-me" not in str(exc.value)
