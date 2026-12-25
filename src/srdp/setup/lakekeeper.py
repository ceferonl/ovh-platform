"""Lakekeeper part of setup: the config checks of ``srdp-setup``, and the step ``lakekeeper-init``.

``python -m srdp.setup.lakekeeper`` runs the step when Lakekeeper is up, and ends at once when this deploy runs none.
It bootstraps the server as ``lakekeeper-admin``, creates the warehouse, and gives the writer and the reader their
privileges.
Each run sends the S3 key of Lakekeeper, and further changes only what is missing or too much, so it is safe to repeat.
"""

import http.client
import json
import logging
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field, Secret, ValidationError, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from srdp.io.iceberg import IcebergSettings
from srdp.io.lake import LakeSettings
from srdp.io.storage import IcebergS3Settings
from srdp.setup.config import CONFIG_PATH, log_config_error, setup_sources
from srdp.setup.garage import GarageTarget

logger = logging.getLogger(__name__)

LAKEKEEPER_PROFILE = "iceberg"
GARAGE_PROFILE = "s3"
OPENFGA = "openfga"
ALLOWALL = "allowall"
# The names that Lakekeeper gives its running backend, by the name in its configuration.
_RUNNING_BACKENDS = {OPENFGA: "openfga", ALLOWALL: "allow-all"}
WRITER_GRANTS = frozenset({"create", "modify"})
READER_GRANTS = frozenset({"select"})
REQUEST_TIMEOUT_SECONDS = 30
HEALTH_ATTEMPTS = 30
HEALTH_RETRY_DELAY_SECONDS = 2.0
_PLACEHOLDER = "CHANGE_ME_"
_DEFAULT_PORTS = {"http": ":80", "https": ":443"}


class LakekeeperSetupError(RuntimeError):
    """Lakekeeper or the issuer refused a call, or Lakekeeper has a state that setup must not change."""


# ---------------------------------------------------------------------------
# Config checks of srdp-setup
# ---------------------------------------------------------------------------


class LakekeeperSetup(BaseModel):
    """The ``[setup.lakekeeper]`` table of ``srdp.toml``.

    Attributes:
        enabled: Whether this deploy runs Lakekeeper. The Compose profile ``iceberg`` turns it on too.
        authorization: Whether Lakekeeper must check privileges. Only ``srdp.toml`` can turn it off.
        url: Address of Lakekeeper inside the deploy.
        warehouse: Name of the warehouse.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    authorization: bool = True
    url: str = ""
    warehouse: str = ""

    def with_profiles(self, compose_profiles: str | None) -> "LakekeeperSetup":
        """Return this table, turned on when ``COMPOSE_PROFILES`` holds the profile of Lakekeeper."""
        if not profile_active(compose_profiles, LAKEKEEPER_PROFILE):
            return self
        return self.model_copy(update={"enabled": True})


def profile_active(compose_profiles: str | None, profile: str) -> bool:
    """Tell whether ``COMPOSE_PROFILES`` turns on a profile. It is None outside Compose."""
    names = {name.strip() for name in (compose_profiles or "").split(",")}
    return not names.isdisjoint({profile, "*"})


def check_lake_format(lake: LakeSettings, setup: LakekeeperSetup, compose_profiles: str | None) -> None:
    """Refuse Iceberg without the services that it needs.

    Args:
        lake: The table format of the deploy.
        setup: The Lakekeeper config.
        compose_profiles: ``COMPOSE_PROFILES`` in Compose, or None in the chart.

    Raises:
        ValueError: If the format is Iceberg, and Lakekeeper or one of the two Compose profiles is off.
    """
    if lake.format != "iceberg":
        return
    in_compose = compose_profiles is not None
    profiles_active = all(profile_active(compose_profiles, name) for name in (LAKEKEEPER_PROFILE, GARAGE_PROFILE))
    if not setup.enabled or (in_compose and not profiles_active):
        msg = (
            "LAKE_FORMAT=iceberg needs Lakekeeper and Garage. "
            "Set COMPOSE_PROFILES=iceberg,s3 in Compose, or lakekeeper.enabled in the chart."
        )
        raise ValueError(msg)


def check_garage_step(garage: GarageTarget, compose_profiles: str | None) -> None:
    """Refuse the Compose profile ``iceberg`` without Garage, because setup then makes no bucket for the warehouse.

    Args:
        garage: The config of the Garage step.
        compose_profiles: ``COMPOSE_PROFILES`` in Compose, or None in the chart.

    Raises:
        ValueError: If the profile ``s3`` or the Garage step is off.
    """
    if not profile_active(compose_profiles, LAKEKEEPER_PROFILE):
        return
    if not profile_active(compose_profiles, GARAGE_PROFILE):
        msg = "The Compose profile iceberg needs the profile s3. Set COMPOSE_PROFILES=iceberg,s3."
        raise ValueError(msg)
    if not garage.enabled:
        msg = "The Compose profile iceberg needs the Garage step of setup. Set SETUP_GARAGE_ENABLED=true."
        raise ValueError(msg)


def check_lakekeeper_keys(setup: LakekeeperSetup, compose_profiles: str | None, keys_set: dict[str, str]) -> None:
    """Refuse an empty key of Lakekeeper or OpenFGA in Compose, because Lakekeeper itself accepts an empty one.

    Args:
        setup: The Lakekeeper config.
        compose_profiles: ``COMPOSE_PROFILES`` in Compose, or None in the chart, which checks this in its own pod.
        keys_set: Per variable of a key a flag that is empty when the key is. Setup never gets the key.

    Raises:
        ValueError: If Lakekeeper is on and a key is empty.
    """
    empty = [name for name, is_set in keys_set.items() if not is_set]
    if not setup.enabled or compose_profiles is None or not empty:
        return
    msg = f"{', '.join(empty)} is empty, and Lakekeeper needs it. Run just docker-secrets, which fills it in .env."
    raise ValueError(msg)


def check_authz_backend(setup: LakekeeperSetup, backend: str) -> None:
    """Refuse a Lakekeeper that checks no privileges, unless ``srdp.toml`` allows it.

    Args:
        setup: The Lakekeeper config.
        backend: ``LAKEKEEPER_AUTHZ_BACKEND``, which also configures Lakekeeper itself.

    Raises:
        ValueError: If ``authorization`` is on and the backend is not ``openfga``, or if the name is unknown.
    """
    if setup.authorization and backend != OPENFGA:
        msg = (
            f"LAKEKEEPER_AUTHZ_BACKEND is '{backend}', but [setup.lakekeeper] authorization is true in srdp.toml. "
            f"Use '{OPENFGA}', or turn authorization off in srdp.toml."
        )
        raise ValueError(msg)
    if backend not in _RUNNING_BACKENDS:
        msg = f"LAKEKEEPER_AUTHZ_BACKEND is '{backend}', use '{OPENFGA}' or '{ALLOWALL}'."
        raise ValueError(msg)


# ---------------------------------------------------------------------------
# Settings of lakekeeper-init
# ---------------------------------------------------------------------------


class LakekeeperInitSettings(BaseSettings):
    """The part of ``srdp.toml`` and the environment that ``lakekeeper-init`` reads.

    The login of ``lakekeeper-admin`` comes from ``IcebergSettings``, and the place of the warehouse from
    ``IcebergS3Settings``. The step gets only the user IDs of the writer and the reader, never their secrets.
    """

    model_config = SettingsConfigDict(
        env_prefix="SETUP_",
        env_nested_delimiter="__",
        env_nested_max_split=1,
        toml_file=CONFIG_PATH,
        toml_table_header=("setup",),
        extra="ignore",
        hide_input_in_errors=True,
    )

    lakekeeper: LakekeeperSetup = Field(default_factory=LakekeeperSetup)
    compose_profiles: str | None = Field(default=None, validation_alias="COMPOSE_PROFILES")
    authz_backend: str = Field(default=OPENFGA, validation_alias="LAKEKEEPER_AUTHZ_BACKEND")
    writer_user_id: str = Field(default="", validation_alias="LAKEKEEPER_WRITER_USER_ID")
    reader_user_id: str = Field(default="", validation_alias="LAKEKEEPER_READER_USER_ID")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,  # noqa: ARG003 -- fixed hook signature
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003 -- fixed hook signature
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003 -- fixed hook signature
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Read init kwargs, then env vars, then the TOML config file."""
        return setup_sources(settings_cls, init_settings)

    @model_validator(mode="after")
    def _turn_on_lakekeeper(self) -> "LakekeeperInitSettings":
        """Turn on Lakekeeper with its Compose profile, as in ``srdp-setup``."""
        self.lakekeeper = self.lakekeeper.with_profiles(self.compose_profiles)
        return self


def _check_init(settings: LakekeeperInitSettings, iceberg: IcebergSettings) -> None:
    """Refuse settings that cannot work, before the first call.

    Raises:
        ValueError: If a setting is missing, still a placeholder, or contradicts another one.
    """
    setup = settings.lakekeeper
    check_authz_backend(setup, settings.authz_backend)
    for name, value in (("url", setup.url), ("warehouse", setup.warehouse)):
        if not value:
            msg = f"Set {name} in [setup.lakekeeper] of srdp.toml."
            raise ValueError(msg)
    if iceberg.warehouse != setup.warehouse:
        msg = (
            f"ICEBERG_WAREHOUSE is '{iceberg.warehouse}', but warehouse in [setup.lakekeeper] is '{setup.warehouse}'. "
            "Give both the same name."
        )
        raise ValueError(msg)
    if not iceberg.authorization and settings.authz_backend != ALLOWALL:
        msg = f"ICEBERG_AUTHORIZATION=false sends no login, so it needs LAKEKEEPER_AUTHZ_BACKEND={ALLOWALL}."
        raise ValueError(msg)
    if iceberg.authorization:
        _need_account("ICEBERG_CLIENT_ID", iceberg.client_id or "")
    if settings.authz_backend == OPENFGA:
        _need_account("LAKEKEEPER_WRITER_USER_ID", settings.writer_user_id)
        _need_account("LAKEKEEPER_READER_USER_ID", settings.reader_user_id)
        if settings.writer_user_id == settings.reader_user_id:
            msg = "LAKEKEEPER_WRITER_USER_ID and LAKEKEEPER_READER_USER_ID are the same user. Give each its own."
            raise ValueError(msg)


def _need_account(name: str, value: str) -> None:
    """Refuse an empty value or the placeholder of a new install."""
    if not value or value.startswith(_PLACEHOLDER):
        msg = f"{name} has no account of Zitadel yet. Run just docker-lakekeeper, and start the stack again."
        raise ValueError(msg)


# ---------------------------------------------------------------------------
# Calls
# ---------------------------------------------------------------------------


class _Answer(BaseModel):
    """An answer of a server. An error about it does not show its content."""

    model_config = ConfigDict(hide_input_in_errors=True)


class _Token(_Answer):
    """The answer of the token endpoint."""

    access_token: Secret[str]


class _ServerInfo(_Answer):
    """The state of the server."""

    bootstrapped: bool
    authz_backend: str = Field(alias="authz-backend")


class _ServerAccess(_Answer):
    """What the caller may do on the server."""

    allowed_actions: list[str] = Field(alias="allowed-actions")


class _StorageProfile(_Answer):
    """The place of a warehouse."""

    bucket: str
    key_prefix: str | None = Field(default=None, alias="key-prefix")
    endpoint: str | None = None
    region: str | None = None
    path_style_access: bool | None = Field(default=None, alias="path-style-access")

    def settings(self) -> dict[str, str]:
        """Return the place by the variables that set it, in one form for each way to write it."""
        return {
            "ICEBERG_S3_BUCKET": self.bucket,
            "ICEBERG_S3_PREFIX": (self.key_prefix or "").strip("/"),
            "ICEBERG_S3_ENDPOINT (with ICEBERG_S3_USE_SSL)": _plain_url(self.endpoint or ""),
            "ICEBERG_S3_REGION": self.region or "",
            "ICEBERG_S3_URL_STYLE": "path" if self.path_style_access else "vhost",
        }


def _plain_url(address: str) -> str:
    """Return a URL with a lower case host, and without its default port and the slash at the end."""
    url = urllib.parse.urlsplit(address)
    host = url.netloc.lower().removesuffix(_DEFAULT_PORTS.get(url.scheme, ""))
    return urllib.parse.urlunsplit((url.scheme, host, url.path.rstrip("/"), "", ""))


class _Warehouse(_Answer):
    """One warehouse."""

    id: str
    name: str
    storage_profile: _StorageProfile = Field(alias="storage-profile")


class _Warehouses(_Answer):
    """The warehouses of the default project."""

    warehouses: list[_Warehouse]


class _Assignment(_Answer):
    """One privilege of a user or of a role."""

    type: str
    user: str | None = None


class _Assignments(_Answer):
    """The privileges that are given on one object itself."""

    assignments: list[_Assignment]


def _open(request: urllib.request.Request, context: ssl.SSLContext | None, hidden: Sequence[Secret[str]] = ()) -> bytes:
    """Send a request and return the body of the answer.

    Args:
        request: The request.
        context: The TLS trust, or None for the default one.
        hidden: Values that the error must not show, because an answer can repeat the request.

    Raises:
        LakekeeperSetupError: If the server cannot be reached or answers with an error status.
    """
    call = f"{request.get_method()} {request.full_url}"
    try:
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS, context=context) as response:  # noqa: S310 -- the address is deployment config, not user input
                return response.read()
        except urllib.error.HTTPError as err:
            detail = err.read().decode(errors="replace")
            for value in hidden:
                detail = detail.replace(value.get_secret_value(), "***")
            msg = f"{call}: HTTP {err.code} {detail}"
            raise LakekeeperSetupError(msg) from err
    except (OSError, http.client.HTTPException) as err:
        msg = f"{call}: {err}"
        raise LakekeeperSetupError(msg) from err


def _parse[Answer: _Answer](model: type[Answer], url: str, body: bytes) -> Answer:
    """Read the body of an answer into its model.

    Raises:
        LakekeeperSetupError: If the body has another form. The error does not show the body.
    """
    try:
        return model.model_validate_json(body)
    except ValidationError as err:
        problems = "; ".join(
            f"{'.'.join(map(str, error['loc'])) or 'body'}: {error['msg']}"
            for error in err.errors(include_input=False, include_url=False)
        )
        msg = f"{url} gave an unexpected answer. {problems}"
        raise LakekeeperSetupError(msg) from err


def _tls_context(ca_cert_file: str | None) -> ssl.SSLContext | None:
    """Return a TLS context that trusts only the CAs in the file, or None for the default trust.

    Raises:
        ValueError: If the file cannot be read.
    """
    if ca_cert_file is None:
        return None
    try:
        return ssl.create_default_context(cafile=ca_cert_file)
    except OSError as err:
        msg = f"ICEBERG_CA_CERT_FILE is '{ca_cert_file}', which is no readable file with certificates: {err}"
        raise ValueError(msg) from err


def _login(iceberg: IcebergSettings, context: ssl.SSLContext | None) -> Secret[str]:
    """Return an access token of the client in the settings, with the client credentials grant."""
    client_secret = iceberg.client_secret.get_secret_value() if iceberg.client_secret else ""
    form = {
        "grant_type": "client_credentials",
        "client_id": iceberg.client_id or "",
        "client_secret": client_secret,
        "scope": iceberg.oauth2_scope or "",
    }
    url = iceberg.oauth2_token_url or ""
    request = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode())  # noqa: S310 -- the address is deployment config, not user input
    return _parse(_Token, url, _open(request, context, [Secret(client_secret)])).access_token


class ManagementApi:
    """JSON calls to the management API of Lakekeeper.

    Args:
        url: Address of Lakekeeper.
        token: The access token, or None for a server that asks for none.
        context: The TLS trust, or None for the default one.
    """

    def __init__(self, url: str, token: Secret[str] | None, context: ssl.SSLContext | None) -> None:
        """See class docstring for the arguments."""
        self._url = f"{url.rstrip('/')}/management/v1"
        self._token = token
        self._context = context

    def get[Answer: _Answer](self, path: str, model: type[Answer]) -> Answer:
        """Return the answer of ``GET /management/v1/<path>`` as this model."""
        return _parse(model, f"{self._url}/{path}", self._send(path, None))

    def post(self, path: str, body: dict[str, object], hidden: Sequence[Secret[str]] = ()) -> None:
        """Send ``POST /management/v1/<path>``. An error does not show the ``hidden`` values."""
        self._send(path, json.dumps(body).encode(), hidden)

    def _send(self, path: str, data: bytes | None, hidden: Sequence[Secret[str]] = ()) -> bytes:
        headers = {"Content-Type": "application/json"}
        secrets = list(hidden)
        if self._token is not None:
            headers["Authorization"] = f"Bearer {self._token.get_secret_value()}"
            secrets.append(self._token)
        request = urllib.request.Request(f"{self._url}/{path}", data=data, headers=headers)  # noqa: S310 -- the address is deployment config, not user input
        return _open(request, self._context, secrets)


# ---------------------------------------------------------------------------
# lakekeeper-init
# ---------------------------------------------------------------------------


def warehouse_request(setup: LakekeeperSetup, s3: IcebergS3Settings) -> dict[str, object]:
    """Build the body of ``POST /management/v1/warehouse``, without STS and without remote signing.

    Args:
        setup: The config with the name of the warehouse.
        s3: The place of the warehouse, with the S3 key that Lakekeeper itself uses.

    Returns:
        The JSON body. It holds the S3 secret.
    """
    prefix = s3.prefix.strip("/")
    return {
        "warehouse-name": setup.warehouse,
        "storage-profile": {
            "type": "s3",
            "bucket": s3.bucket,
            **({"key-prefix": prefix} if prefix else {}),
            "endpoint": f"{'https' if s3.use_ssl else 'http'}://{s3.endpoint}",
            "region": s3.region,
            "path-style-access": s3.url_style == "path",
            "flavor": "s3-compat",
            "sts-enabled": False,
            "remote-signing-enabled": False,
        },
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": s3.key_id,
            "aws-secret-access-key": s3.secret.get_secret_value(),
        },
        "delete-profile": {"type": "hard"},
    }


def _wait_until_healthy(url: str, context: ssl.SSLContext | None) -> None:
    """Wait until Lakekeeper answers its health check.

    Raises:
        LakekeeperSetupError: If it does not within the attempts.
    """
    request = urllib.request.Request(f"{url.rstrip('/')}/health")  # noqa: S310 -- the address is deployment config, not user input
    for attempt in range(1, HEALTH_ATTEMPTS + 1):
        try:
            _open(request, context)
        except LakekeeperSetupError as err:
            if attempt == HEALTH_ATTEMPTS:
                raise
            logger.warning("Lakekeeper not ready yet (attempt %d/%d): %s", attempt, HEALTH_ATTEMPTS, err)
            time.sleep(HEALTH_RETRY_DELAY_SECONDS)
        else:
            return


def _check_running_backend(settings: LakekeeperInitSettings, info: _ServerInfo) -> None:
    """Refuse a server that runs another authorization backend than the checked settings.

    Raises:
        LakekeeperSetupError: If the backend differs.
    """
    names = {running: name for name, running in _RUNNING_BACKENDS.items()}
    running = names.get(info.authz_backend, info.authz_backend)
    if running != settings.authz_backend:
        msg = f"Lakekeeper runs with '{running}', but LAKEKEEPER_AUTHZ_BACKEND is '{settings.authz_backend}'."
        raise LakekeeperSetupError(msg)


def _ensure_bootstrap(api: ManagementApi, info: _ServerInfo, *, has_admin: bool) -> None:
    """Make the caller the administrator of a new server, or check that it is the one of an existing server.

    Raises:
        LakekeeperSetupError: If another identity bootstrapped the server.
    """
    if not info.bootstrapped:
        api.post("bootstrap", {"accept-terms-of-use": True})
        logger.info("Lakekeeper bootstrapped.")
        return
    if not has_admin:
        return
    access = api.get("permissions/server/access", _ServerAccess)
    if "grant_admin" not in access.allowed_actions:
        msg = (
            "Lakekeeper is bootstrapped by another identity than the one in ICEBERG_CLIENT_ID, which is no administrator. "
            "Use the identity of the bootstrap, or let it make this one an administrator."
        )
        raise LakekeeperSetupError(msg)


def _find_warehouse(api: ManagementApi, name: str) -> _Warehouse | None:
    """Return the warehouse with this name, or None when it does not exist."""
    found = api.get("warehouse", _Warehouses).warehouses
    return next((warehouse for warehouse in found if warehouse.name == name), None)


def _ensure_warehouse(api: ManagementApi, setup: LakekeeperSetup, s3: IcebergS3Settings) -> str:
    """Create the warehouse, or give the existing one the S3 key of the settings, and return its ID.

    Each run sends the key, also when it did not change. Lakekeeper stores it only when it can write with it.

    Raises:
        LakekeeperSetupError: If it exists at another place than the settings say, or if Lakekeeper refuses the key.
    """
    body = warehouse_request(setup, s3)
    hidden = [Secret(s3.secret.get_secret_value())]
    warehouse = _find_warehouse(api, setup.warehouse)
    if warehouse is not None:
        _check_place(warehouse, _StorageProfile.model_validate(body["storage-profile"]))
        path = f"warehouse/{warehouse.id}/storage-credential"
        api.post(path, {"new-storage-credential": body["storage-credential"]}, hidden)
        return warehouse.id
    api.post("warehouse", body, hidden)
    logger.info("Created warehouse '%s'.", setup.warehouse)
    warehouse = _find_warehouse(api, setup.warehouse)
    if warehouse is None:
        msg = f"Lakekeeper does not list the warehouse '{setup.warehouse}' that it just created."
        raise LakekeeperSetupError(msg)
    return warehouse.id


def _check_place(warehouse: _Warehouse, wanted: _StorageProfile) -> None:
    """Refuse a warehouse at another place than the clients use.

    Raises:
        LakekeeperSetupError: If the bucket, prefix, endpoint, region or URL style differs.
    """
    current = warehouse.storage_profile.settings()
    differences = [
        f"{name} is '{value}', the warehouse has '{current[name]}'."
        for name, value in wanted.settings().items()
        if value != current[name]
    ]
    if differences:
        msg = (
            f"Warehouse '{warehouse.name}' is at another place than the settings say. {' '.join(differences)} "
            "Setup does not move a warehouse. Restore the settings, or give the new place its own warehouse name."
        )
        raise LakekeeperSetupError(msg)


def _set_grants(api: ManagementApi, warehouse_id: str, user_id: str, wanted: frozenset[str]) -> None:
    """Give a user of Zitadel exactly these privileges on the warehouse itself, and take away any other."""
    user = f"oidc~{user_id}"
    path = f"permissions/warehouse/{warehouse_id}/assignments"
    assignments = api.get(path, _Assignments).assignments
    current = {entry.type for entry in assignments if entry.user == user}
    missing, surplus = sorted(wanted - current), sorted(current - wanted)
    if not missing and not surplus:
        return
    api.post(
        path,
        {
            "writes": [{"type": relation, "user": user} for relation in missing],
            "deletes": [{"type": relation, "user": user} for relation in surplus],
        },
    )
    logger.info("User %s: added %s, removed %s.", user, ", ".join(missing) or "-", ", ".join(surplus) or "-")


def run_lakekeeper_init(settings: LakekeeperInitSettings, iceberg: IcebergSettings, s3: IcebergS3Settings) -> None:
    """Prepare Lakekeeper: bootstrap, warehouse, and the privileges of the writer and the reader.

    Without an authorization model, as with ``allowall``, there are no privileges to give.

    Args:
        settings: The Lakekeeper config, with the user IDs of the writer and the reader.
        iceberg: The login of ``lakekeeper-admin``.
        s3: The place of the warehouse, with the S3 key of Lakekeeper.

    Raises:
        ValueError: If a setting is missing or contradicts another one.
        LakekeeperSetupError: If a call fails, or the server has a state that the step must not change.
    """
    _check_init(settings, iceberg)
    setup = settings.lakekeeper
    context = _tls_context(iceberg.ca_cert_file)
    _wait_until_healthy(setup.url, context)
    api = ManagementApi(setup.url, _login(iceberg, context) if iceberg.authorization else None, context)
    info = api.get("info", _ServerInfo)
    _check_running_backend(settings, info)
    has_grants = settings.authz_backend == OPENFGA
    _ensure_bootstrap(api, info, has_admin=has_grants)
    warehouse_id = _ensure_warehouse(api, setup, s3)
    if has_grants:
        _set_grants(api, warehouse_id, settings.writer_user_id, WRITER_GRANTS)
        _set_grants(api, warehouse_id, settings.reader_user_id, READER_GRANTS)
    else:
        logger.info("Lakekeeper runs with '%s', so there are no privileges to give.", settings.authz_backend)
    logger.info("Warehouse '%s' is ready.", setup.warehouse)


def main() -> None:
    """Read the settings and run ``lakekeeper-init``, or end when this deploy runs no Lakekeeper."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = LakekeeperInitSettings()
        if not settings.lakekeeper.enabled:
            logger.info("Lakekeeper is off, so there is nothing to prepare.")
            return
        run_lakekeeper_init(settings, IcebergSettings(), IcebergS3Settings())
    except ValueError as err:
        log_config_error(logger, err)
        sys.exit(1)
    except LakekeeperSetupError as err:
        logger.error("%s", err)  # noqa: TRY400 -- the message is the whole diagnosis
        sys.exit(1)


if __name__ == "__main__":
    main()
