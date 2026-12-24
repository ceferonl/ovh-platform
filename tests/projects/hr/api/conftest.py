# SPDX-License-Identifier: MPL-2.0
import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import unquote, urlparse

import jsonschema
import jwt
import polars as pl
import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from pydantic import SecretStr
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from api.auth import OeapiAuthSettings
from etl.gold_ods import ODS_TABLES
from srdp.layers import current_rows
from srdp.ods.tables import OdsSettings, connect, project
from srdp.setup.bootstrap import DatabaseTarget, SetupSettings, bootstrap_databases
from srdp.setup.catalog import setup_catalogs

if TYPE_CHECKING:
    from tests.conftest import Postgres

SOURCE_DIR = Path(__file__).parents[4] / "docs" / "reference" / "oeapi-v6" / "source"


def _retrieve(uri: str) -> Resource:
    """Read a referenced YAML schema from the pinned OEAPI source."""
    path = Path(unquote(urlparse(uri).path))
    return Resource.from_contents(yaml.safe_load(path.read_text()), default_specification=DRAFT202012)


@pytest.fixture
def oeapi_schema() -> Callable[[str, str], jsonschema.protocols.Validator]:
    """Build a validator for a subschema of an OEAPI v6 source file.

    The callable takes the file under `source/` and a JSON pointer into it.
    """

    def build(file: str, pointer: str) -> jsonschema.protocols.Validator:
        path = SOURCE_DIR / file
        registry = Registry(retrieve=_retrieve)
        schema = {"$ref": f"{path.as_uri()}#{pointer}"}
        return jsonschema.Draft202012Validator(schema, registry=registry, format_checker=jsonschema.FormatChecker())

    return build


ISSUER = "https://auth.example.test"
PROJECT = "project-1"
ROLE_CLAIM = f"urn:zitadel:iam:org:project:{PROJECT}:roles"
KID = "kid-1"


@pytest.fixture(scope="session")
def rsa_key() -> rsa.RSAPrivateKey:
    """RSA-2048 key that signs the test tokens."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def public_jwk(key: rsa.RSAPrivateKey, kid: str = KID) -> dict[str, str]:
    """Public JWK of a private key."""
    jwk = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    return {**jwk, "kid": kid, "use": "sig", "alg": "RS256"}


class FakeKeys:
    """Signing key source that returns one key or raises one error."""

    def __init__(self, key: rsa.RSAPrivateKey | None = None, error: Exception | None = None) -> None:
        """Store the key to return or the error to raise."""
        self._key = key
        self._error = error

    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK:
        """Return the public key, or raise the stored error."""
        del token
        if self._error is not None:
            raise self._error
        assert self._key is not None
        return jwt.PyJWK.from_dict(public_jwk(self._key))


def mint(claims: dict[str, object] | None, key: rsa.RSAPrivateKey, alg: str = "RS256") -> str:
    """Sign a token with default claims, overridden by `claims`."""
    defaults: dict[str, object] = {
        "iss": ISSUER,
        "aud": [PROJECT, "client-x"],
        "exp": int(time.time()) + 300,
        ROLE_CLAIM: {"hr-reader": {"org": "x"}},
    }
    return jwt.encode({**defaults, **(claims or {})}, key, algorithm=alg, headers={"kid": KID})


def settings(**overrides: object) -> OeapiAuthSettings:
    values: dict[str, object] = {"issuer": ISSUER, "project_id": PROJECT, "jwks_url": "https://127.0.0.1:1/keys"}
    return OeapiAuthSettings(**{**values, **overrides})


SUPERUSER_PW = "pw"
WRITER_PW = "wr ite'r\\pw"
READER_PW = "re ad'er\\pw"


class OdsRoles(NamedTuple):
    """Connection settings of the test ODS for its writer and its reader role."""

    writer: OdsSettings
    reader: OdsSettings


@pytest.fixture(scope="module")
def ods_roles(postgres_cluster: "Postgres") -> OdsRoles:
    """An empty `ods` database with the roles `ods_writer` and `ods_reader`, made by the setup step."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POSTGRES_PASSWORD", SUPERUSER_PW)
        setup = SetupSettings(  # ty: ignore[missing-argument]
            pg_host="127.0.0.1",
            pg_port=postgres_cluster.port,
            databases=[DatabaseTarget(name="ods", role="ods_writer", reader_role="ods_reader", ducklake_catalog=False)],
            passwords={"ods_writer": SecretStr(WRITER_PW), "ods_reader": SecretStr(READER_PW)},
        )
        bootstrap_databases(setup)
        setup_catalogs(setup)
    common = {"host": "127.0.0.1", "port": postgres_cluster.port, "db": "ods"}
    return OdsRoles(
        writer=OdsSettings(**common, user="ods_writer", password=SecretStr(WRITER_PW)),
        reader=OdsSettings(**common, user="ods_reader", password=SecretStr(READER_PW)),
    )


def project_gold(settings: OdsSettings, frames: Mapping[str, pl.DataFrame]) -> None:
    """Project the current rows of the Gold frames, by entity, into the ODS as the given role."""
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            for entity, table in ODS_TABLES.items():
                project(cur, table, current_rows(frames[entity]).select(table.columns))
        conn.commit()
    finally:
        conn.close()
