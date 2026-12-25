"""``run_lakekeeper_init`` on a real Lakekeeper with OpenFGA and Zitadel, see ``just iceberg-probe-test``."""

import secrets
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from pydantic import Secret

from srdp.io.iceberg import IcebergCatalog, IcebergSettings
from srdp.io.storage import IcebergS3Settings
from srdp.setup.garage import GarageAdmin
from srdp.setup.lakekeeper import (
    LakekeeperInitSettings,
    LakekeeperSetupError,
    run_lakekeeper_init,
    warehouse_request,
)

if TYPE_CHECKING:
    from iceberg_probe_client import Account, HttpApi, ProbeSettings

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

    def catalog(self, account: "Account") -> IcebergCatalog:
        """The catalog with the login and the S3 key of an account."""
        from tests.lakekeeper import iceberg_settings, s3_settings

        return IcebergCatalog(
            iceberg_settings(self.probe, account, self.name), s3_settings(self.probe, account, self.name)
        )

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
    """Give a warehouse name that is not in use, and remove the warehouse with its files afterwards."""
    from iceberg_probe_client import lakekeeper_api, warehouse_id
    from tests.lakekeeper import delete_files, drop_everything, probe_bucket

    name = f"test-init-{uuid.uuid4().hex[:12]}"
    admin = lakekeeper_api(lakekeeper, "admin")
    warehouse = NewWarehouse(name=name, probe=lakekeeper, admin=admin)
    yield warehouse
    if created := warehouse_id(admin, name):
        # A test can leave the warehouse with a revoked key, and then no table can be dropped.
        credential = warehouse_request(warehouse.init.lakekeeper, warehouse.place)["storage-credential"]
        path = f"/management/v1/warehouse/{created}"
        admin.call("POST", f"{path}/storage-credential", {"new-storage-credential": credential})
        with warehouse.catalog("writer").connect() as conn:
            drop_everything(conn)
        delete_files(probe_bucket(lakekeeper), name)
        admin.call("DELETE", path)


@pytest.fixture
def garage(lakekeeper: "ProbeSettings") -> GarageAdmin:
    """Calls to the admin API of the Garage of the probe."""
    from iceberg_lakekeeper_setup import GARAGE_ADMIN_URL

    return GarageAdmin(GARAGE_ADMIN_URL, lakekeeper.garage_admin_token)


@pytest.fixture
def new_s3_key(garage: GarageAdmin) -> Iterator[Callable[[], tuple[str, str]]]:
    """Make S3 keys that can write to the bucket of the probe, and remove them afterwards."""
    from iceberg_probe_client import BUCKET

    bucket = garage.call("GetBucketInfo", globalAlias=BUCKET)
    assert bucket is not None
    made: list[str] = []

    def make() -> tuple[str, str]:
        key_id, secret = f"GK{secrets.token_hex(12)}", secrets.token_hex(32)
        made.append(key_id)
        garage.call("ImportKey", {"accessKeyId": key_id, "secretAccessKey": secret, "name": "test-init"})
        permissions = {"read": True, "write": True, "owner": False}
        garage.call("AllowBucketKey", {"bucketId": bucket["id"], "accessKeyId": key_id, "permissions": permissions})
        return key_id, secret

    yield make
    for key_id in made:
        garage.call("DeleteKey", {}, id=key_id)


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


def test_init_rotates_the_s3_key(
    new_warehouse: NewWarehouse, garage: GarageAdmin, new_s3_key: Callable[[], tuple[str, str]]
) -> None:
    """After a revoked key commits fail, and the next run of the step with a new key repairs them."""

    def place(key: tuple[str, str]) -> IcebergS3Settings:
        return new_warehouse.place.model_copy(update={"key_id": key[0], "secret": Secret(key[1])})

    writer = new_warehouse.catalog("writer")
    old, new = new_s3_key(), new_s3_key()
    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, place(old))
    with writer.connect() as conn:
        conn.execute("CREATE SCHEMA ducklake.gold")
        conn.execute("CREATE TABLE ducklake.gold.orders AS SELECT 1 AS amount")
    garage.call("DeleteKey", {}, id=old[0])
    with writer.connect() as conn, pytest.raises(Exception, match="No such key"):
        conn.execute("INSERT INTO ducklake.gold.orders VALUES (2)")
    with pytest.raises(LakekeeperSetupError, match="storage-credential: HTTP 400"):
        run_lakekeeper_init(new_warehouse.init, new_warehouse.login, place(old))

    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, place(new))

    with writer.connect() as conn:
        conn.execute("INSERT INTO ducklake.gold.orders VALUES (2)")
        assert conn.execute("SELECT amount FROM ducklake.gold.orders ORDER BY 1").fetchall() == [(1,), (2,)]


def test_init_refuses_other_endpoint(new_warehouse: NewWarehouse) -> None:
    """The endpoint that Lakekeeper stored is the same place, and another one stops the step."""
    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, new_warehouse.place)
    moved = new_warehouse.place.model_copy(update={"endpoint": "s3.elsewhere.test:3900"})

    with pytest.raises(LakekeeperSetupError, match=r"ICEBERG_S3_ENDPOINT .* is 'http://s3\.elsewhere\.test:3900'"):
        run_lakekeeper_init(new_warehouse.init, new_warehouse.login, moved)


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
    run_lakekeeper_init(new_warehouse.init, new_warehouse.login, new_warehouse.place)

    with new_warehouse.catalog("writer").connect() as conn:
        conn.execute("CREATE SCHEMA ducklake.gold")
        conn.execute("CREATE TABLE ducklake.gold.orders AS SELECT 7 AS amount")
    with new_warehouse.catalog("reader").connect() as conn:
        assert conn.execute("SELECT amount FROM ducklake.gold.orders").fetchall() == [(7,)]
        with pytest.raises(Exception, match="Forbidden"):
            conn.execute("DROP TABLE ducklake.gold.orders")
