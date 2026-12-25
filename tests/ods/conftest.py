# SPDX-License-Identifier: MPL-2.0
from typing import TYPE_CHECKING, NamedTuple

import pytest
from pydantic import SecretStr

from srdp.ods.tables import OdsSettings
from srdp.setup.bootstrap import DatabaseTarget, SetupSettings, bootstrap_databases
from srdp.setup.catalog import setup_catalogs

if TYPE_CHECKING:
    from tests.conftest import Postgres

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
