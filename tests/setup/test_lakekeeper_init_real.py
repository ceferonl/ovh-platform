"""``run_lakekeeper_init`` on a real Lakekeeper with OpenFGA and Zitadel, see ``just iceberg-probe-test``."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from srdp.io.iceberg import IcebergCatalog, IcebergSettings
from srdp.io.storage import IcebergS3Settings
from srdp.setup.lakekeeper import LakekeeperInitSettings, LakekeeperSetupError, run_lakekeeper_init

if TYPE_CHECKING:
    from iceberg_probe_client import HttpApi, ProbeSettings

pytestmark = pytest.mark.lakekeeper


@dataclass(frozen=True)
class NewWarehouse:
    """The settings of a warehouse that does not exist yet, and a caller that is no part of the code under test.

    Attributes:
        name: The name of the warehouse, which is its key prefix too.
        probe: The settings of the probe stack.
        admin: Calls to Lakekeeper as its administrator.
    """

    name: str
    probe: "ProbeSettings"
    admin: "HttpApi"

    @property
    def init(self) -> LakekeeperInitSettings:
        """The settings of the step, with the authorization of a default deploy."""
        return LakekeeperInitSettings.model_validate(
            {
                "lakekeeper": {"enabled": True, "url": self.probe.lakekeeper_url, "warehouse": self.name},
                "LAKEKEEPER_WRITER_USER_ID": self.probe.clients["writer"].user_id,
                "LAKEKEEPER_READER_USER_ID": self.probe.clients["reader"].user_id,
            }
        )

    @property
    def login(self) -> IcebergSettings:
        """The login of the administrator."""
        from tests.lakekeeper import iceberg_settings

        return iceberg_settings(self.probe, "admin", self.name)

    @property
    def place(self) -> IcebergS3Settings:
        """The place of the warehouse, with the key that may write."""
        from tests.lakekeeper import s3_settings

        return s3_settings(self.probe, "writer", self.name)

    @property
    def assignments(self) -> str:
        """The path of the privileges on the warehouse."""
        from iceberg_probe_client import warehouse_id

        return f"/management/v1/permissions/warehouse/{warehouse_id(self.admin, self.name)}/assignments"

    def grants(self) -> set[tuple[str, str]]:
        """Return each privilege on the warehouse with the name of the account that has it."""
        names = {client.lakekeeper_id: name for name, client in self.probe.clients.items()}
        entries = self.admin.call("GET", self.assignments)["assignments"]
        return {(names[entry["user"]], entry["type"]) for entry in entries}


@pytest.fixture
def new_warehouse(lakekeeper: "ProbeSettings") -> Iterator[NewWarehouse]:
    """Give a warehouse name that is not in use, and remove the warehouse afterwards."""
    from iceberg_probe_client import lakekeeper_api, warehouse_id

    name = f"test-init-{uuid.uuid4().hex[:12]}"
    admin = lakekeeper_api(lakekeeper, "admin")
    yield NewWarehouse(name=name, probe=lakekeeper, admin=admin)
    if created := warehouse_id(admin, name):
        admin.call("DELETE", f"/management/v1/warehouse/{created}")


# lakekeeper-admin owns the warehouse that it creates.
EXPECTED = {("admin", "ownership"), ("writer", "create"), ("writer", "modify"), ("reader", "select")}


def test_init_rerun_keeps_warehouse(new_warehouse: NewWarehouse) -> None:
    """The first run makes the warehouse with its grants, and the second run changes nothing."""
    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, new_warehouse.place)
    first = new_warehouse.assignments
    assert new_warehouse.grants() == EXPECTED

    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, new_warehouse.place)

    assert new_warehouse.assignments == first
    assert new_warehouse.grants() == EXPECTED


def test_init_removes_surplus_grant(new_warehouse: NewWarehouse) -> None:
    """A reader that got modify by hand loses it, and a writer that lost create gets it back."""
    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, new_warehouse.place)
    clients = new_warehouse.probe.clients
    new_warehouse.admin.call(
        "POST",
        new_warehouse.assignments,
        {
            "writes": [{"type": "modify", "user": clients["reader"].lakekeeper_id}],
            "deletes": [{"type": "create", "user": clients["writer"].lakekeeper_id}],
        },
    )
    assert new_warehouse.grants() != EXPECTED

    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, new_warehouse.place)

    assert new_warehouse.grants() == EXPECTED


def test_init_refuses_other_prefix(new_warehouse: NewWarehouse) -> None:
    """An existing warehouse with another key prefix than the settings stops the step."""
    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, new_warehouse.place)
    moved = new_warehouse.place.model_copy(update={"prefix": "elsewhere"})

    with pytest.raises(LakekeeperSetupError, match="does not move a warehouse"):
        run_lakekeeper_init(new_warehouse.init, new_warehouse.login, moved)


def test_init_refuses_non_admin(new_warehouse: NewWarehouse) -> None:
    """An identity that did not bootstrap the server stops the step before it makes a warehouse."""
    from iceberg_probe_client import warehouse_id
    from tests.lakekeeper import iceberg_settings

    writer = iceberg_settings(new_warehouse.probe, "writer", new_warehouse.name)

    with pytest.raises(LakekeeperSetupError, match="bootstrapped by another identity"):
        run_lakekeeper_init(new_warehouse.init, writer, new_warehouse.place)

    assert warehouse_id(new_warehouse.admin, new_warehouse.name) is None


def test_init_result_serves_writer_and_reader(new_warehouse: NewWarehouse) -> None:
    """With the grants of the step, the writer makes a table, and the reader reads it but cannot drop it."""
    from tests.lakekeeper import iceberg_settings, s3_settings

    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, new_warehouse.place)
    writer, reader = (
        IcebergCatalog(
            iceberg_settings(new_warehouse.probe, account, new_warehouse.name),
            s3_settings(new_warehouse.probe, account, new_warehouse.name),
        )
        for account in ("writer", "reader")
    )
    with writer.connect() as conn:
        conn.execute("CREATE SCHEMA ducklake.gold")
        conn.execute("CREATE TABLE ducklake.gold.orders AS SELECT 7 AS amount")
        try:
            with reader.connect() as read:
                assert read.execute("SELECT amount FROM ducklake.gold.orders").fetchall() == [(7,)]
                with pytest.raises(Exception, match="Forbidden"):
                    read.execute("DROP TABLE ducklake.gold.orders")
        finally:
            conn.execute("DROP TABLE ducklake.gold.orders")
            conn.execute("DROP SCHEMA ducklake.gold")
